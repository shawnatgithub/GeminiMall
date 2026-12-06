# -*- coding: utf-8 -*-
"""上传刷新包 → revision 生命周期 (spec §2 状态机 / §7.2 状态机 / §7.3 包去重)。"""
import io
import json
import zipfile
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest
from sqlalchemy import func, select, update

from app import events, releases
from app.models import (AuditLog, FloorBaseline, FloorReleasePointer, NodeInstance, OutboxEvent,
                        PlanRevision, Space, SpaceAdjudication, SpaceCondition)
from refresh_fixture import make_package


def upload(client, headers, data, *, filename="L3_refresh.zip"):
    return client.post("/api/revisions/packages", headers=headers,
                       files={"file": (filename, io.BytesIO(data), "application/zip")})


def test_upload_stores_package_and_opens_a_revision(client, admin, db, rev_env):
    data = make_package(floor="L3")
    r = upload(client, admin, data)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "uploaded" and body["floor"] == "L3" and body["zone_count"] == 2
    assert body["is_current"] is False and body["decided_count"] is None
    assert "revisions" in body["package_path"] and Path(body["package_path"]).is_file()
    assert Path(body["package_path"]).read_bytes() == data
    with rev_env.session() as s:
        rev = s.get(PlanRevision, body["revision_id"])
        assert rev.status == "uploaded" and rev.source_dxf == "L3_new.dxf"
        assert sorted(rev.geom_hashes) and len(rev.geom_hashes) == 2


def test_repeat_upload_is_an_idempotent_replay(client, admin, db, rev_env):
    data = make_package(floor="L3")
    first = upload(client, admin, data).json()
    second = upload(client, admin, data)
    assert second.status_code == 200 and second.json()["idempotent_replay"] is True
    assert second.json()["revision_id"] == first["revision_id"]
    with rev_env.session() as s:
        assert len(s.scalars(select(PlanRevision)).all()) == 1


def test_second_open_package_for_same_floor_is_refused(client, admin, db, rev_env):
    """一层同时只允许一个在飞刷新 (spec §7.2), 与它几何是否相同无关。"""
    upload(client, admin, make_package(floor="L3"))
    r = upload(client, admin, make_package(floor="L3", variant=1))
    assert r.status_code == 409 and r.json()["code"] == "REFRESH_IN_PROGRESS"
    assert r.json()["details"]["status"] == "uploaded"


def test_other_floor_is_not_blocked_by_an_open_revision(client, admin, db, rev_env):
    upload(client, admin, make_package(floor="L3"))
    assert upload(client, admin, make_package(floor="L4")).status_code == 200


def test_geometry_equal_to_current_release_is_rejected(client, admin, db, rev_env):
    """包去重闸: 同几何二次上传拒收 (spec §7.3)。422 因为它跟其它包错误同一类。"""
    data = make_package(floor="L3")
    rev_env.mark_published(floor="L3", data=data, geom_hashes=sorted(_load(data).geom_hashes))
    r = upload(client, admin, make_package(floor="L3", variant=2))
    assert r.status_code == 422 and r.json()["code"] == "GEOMETRY_UNCHANGED"
    with rev_env.session() as s:
        assert s.scalar(select(func.count()).select_from(PlanRevision)) == 1


def test_a_changed_geometry_publishes_a_new_revision(client, admin, db, rev_env):
    data = make_package(floor="L3")
    rev_env.mark_published(floor="L3", data=data,
                           geom_hashes=sorted(_load(data).geom_hashes))
    r = upload(client, admin, make_package(floor="L3", variant=3, shift_geometry=True))
    assert r.status_code == 200, r.text


def test_oversized_package_is_rejected_before_parsing(client, admin, db, rev_env, monkeypatch):
    from app.routers import revisions
    monkeypatch.setattr(revisions, "MAX_UPLOAD_BYTES", 1024)
    r = upload(client, admin, make_package(floor="L3"))
    assert r.status_code == 413 and r.json()["code"] == "PACKAGE_TOO_LARGE"


@pytest.mark.parametrize("tamper,code", [
    ("", ""), ("L3_base.svg", "MANIFEST_MISMATCH")])
def test_broken_package_returns_envelope_code(client, admin, db, rev_env, tamper, code):
    data = make_package(floor="L3", tamper=tamper) if tamper else b"not a zip at all"
    r = upload(client, admin, data)
    assert r.status_code == 422
    assert r.json()["code"] == (code or "PACKAGE_UNSAFE")
    assert "traceback" not in r.text.lower()


def test_viewer_cannot_upload_and_admin_can_read(client, admin, viewer, db, rev_env):
    assert upload(client, viewer, make_package(floor="L3")).status_code == 403
    body = upload(client, admin, make_package(floor="L3")).json()
    assert client.get(f"/api/revisions/{body['revision_id']}",
                      headers=viewer).status_code == 200
    assert client.get("/api/revisions", headers=viewer).status_code == 200


def test_upload_does_not_move_pointer_or_data_revision(client, admin, db, rev_env):
    """uploaded 不切指针、不算数据变更 (spec §7.2): 刷新完成前线上维持原状。"""
    with rev_env.session() as s:
        before = events.cursor_state(s, rev_env.project_id)
    upload(client, admin, make_package(floor="L3"))
    with rev_env.session() as s:
        after = events.cursor_state(s, rev_env.project_id)
        assert s.get(FloorReleasePointer, (rev_env.project_id, "L3")) is None
    assert after["cursor"] == before["cursor"] + 1
    assert after["data_revision"] == before["data_revision"]


def test_abandon_closes_revision_and_leaves_pointer(client, admin, db, rev_env):
    body = upload(client, admin, make_package(floor="L3")).json()
    r = client.post(f"/api/revisions/{body['revision_id']}/abandon", headers=admin,
                    json={"reason": "图纸拿错了"})
    assert r.status_code == 200 and r.json()["status"] == "abandoned"
    # 放弃后同一份包可以重新开启一次刷新
    assert upload(client, admin, make_package(floor="L3")).status_code == 200


def test_abandoning_a_published_revision_is_refused(client, admin, db, rev_env):
    data = make_package(floor="L3")
    rid = rev_env.mark_published(floor="L3", data=data, geom_hashes=sorted(_load(data).geom_hashes))
    r = client.post(f"/api/revisions/{rid}/abandon", headers=admin, json={})
    assert r.status_code == 409 and r.json()["code"] == "INVALID_TRANSITION"


def test_unknown_revision_returns_404_envelope(client, admin, db, rev_env):
    assert client.get("/api/revisions/0000000000000000", headers=admin).json()["code"] \
        == "REVISION_NOT_FOUND"
    assert client.post("/api/revisions/0000000000000000/abandon", headers=admin,
                       json={}).json()["code"] == "REVISION_NOT_FOUND"


def _load(data: bytes):
    from app.revision_package import load_package
    return load_package(data)


def test_peek_floor_accepts_slash_prefixed_manifest_entry():
    """回归 (评审 Finding 2): _checked_names 把 "./revision.json" 归一成清单令牌放行,
    但按字符串读会 KeyError; peek_floor 必须绑定归一后的 ZipInfo 来读。"""
    from app.revision_package import peek_floor
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("./revision.json", json.dumps({"floor": "L3"}))
        z.writestr("L3_base.svg", "<svg/>")
    assert peek_floor(buf.getvalue()) == "L3"


def test_peek_floor_rejects_non_object_manifest():
    """回归 (评审 Finding 2): 合法 JSON 但是列表 —— 不得把裸 AttributeError 泄给
    只接 PackageError 的路由, 应转成 MANIFEST_MISMATCH。"""
    from app.revision_package import PackageError, peek_floor
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("revision.json", json.dumps(["not", "an", "object"]))
        z.writestr("x.txt", "y")
    with pytest.raises(PackageError) as exc:
        peek_floor(buf.getvalue())
    assert exc.value.code == "MANIFEST_MISMATCH"


def test_upload_takes_per_floor_refresh_resource_lock(client, admin, db, rev_env):
    """回归 (评审 Finding 1): 上传必须拿住该层刷新资源行锁, 把"查在飞→建在飞"串行化
    (spec §7.2); 锁会建出 ProjectResource 行并让 advance 产出真实 refresh_version。"""
    from app.models import ProjectResource
    body = upload(client, admin, make_package(floor="L3")).json()
    assert isinstance(body["refresh_version"], int)
    with rev_env.session() as s:
        row = s.get(ProjectResource, (rev_env.project_id, releases.refresh_resource("L3")))
        assert row is not None


def adjudicate(client, headers, rid, rows, *, expected_version=None):
    body = {"adjudications": rows}
    if expected_version is not None:
        body["expected_version"] = expected_version
    return client.put(f"/api/revisions/{rid}/adjudications", headers=headers, json=body)


def zones(client, headers, rid):
    r = client.get(f"/api/revisions/{rid}/zones", headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def open_revision(client, admin, floor="L3", **kw):
    return upload(client, admin, make_package(floor=floor, **kw)).json()["revision_id"]


def make_space(*, code, floor="L3", status="active", leasing="L101", area=None):
    """直接落一个 Space 行: 走 POST /api/spaces 需要租约头, 那是与本任务无关的复杂度。

    svg_element_id 一律带 TEST, 且层固定在 L3/L4 —— 两者都是 `rev_env.cleanup()` 的回收条件,
    少一个条件就会让 test_codes.py 的"97 个 active 空间"断言变红。
    """
    from app.config import PROJECT_ID
    from app.collaboration import initialize_shop
    from app.db import SessionLocal
    from app.models import Space
    with SessionLocal() as s:
        sp = Space(project_id=PROJECT_ID, space_code=code, leasing_code=leasing, floor=floor,
                   status=status, svg_element_id=f"TEST-{code}", svg_file=f"{floor}_release.svg",
                   area_m2=area, area_drawn_m2=area, updated_by="test")
        s.add(sp)
        s.flush()
        initialize_shop(s, sp)
        s.commit()
        return sp.space_uid


def test_zone_view_lists_document_order_and_states(client, admin, rev_env):
    rid = open_revision(client, admin)
    body = zones(client, admin, rid)
    assert body["zone_count"] == 2 and body["adjudicated_count"] == 0
    assert body["refresh_version"] == 1                        # Task 6 上传时已 advance 一次
    assert [i["zone_serial"] for i in body["items"]] == ["L3-ZONE-01", "L3-ZONE-02"]
    assert [i["state"] for i in body["items"]] == ["unique", "multi"]
    assert body["items"][0]["suggested_space_code"] == "L3-SHOP-101"
    assert body["items"][1]["how"] == "分区内有 2 个编号文字"
    assert body["items"][0]["adjudication"] is None
    assert body["provenance"]["source_dxf"] == "L3_new.dxf"
    assert body["pending_spaces"] == []


def test_adopting_a_suggestion_resolves_the_uid_server_side(client, admin, rev_env):
    uid = make_space(code="L3-SHOP-101")
    rid = open_revision(client, admin)
    r = adjudicate(client, admin, rid, [{"zone_serial": "L3-ZONE-01", "outcome": "adopted_suggestion"}])
    assert r.status_code == 200, r.text
    with rev_env.session() as s:
        adj = s.scalar(select(SpaceAdjudication).where(SpaceAdjudication.revision_id == rid))
        assert adj.outcome == "adopted_suggestion" and adj.space_uid == uid
        assert adj.cad_code == "NL101"                        # 图纸原文自动留痕
        assert adj.proposed_space_code is None and adj.adjudicated_by == "admin"
        log = s.scalar(select(AuditLog).where(AuditLog.object_id == rid,
                                              AuditLog.action == "adjudicate"))
        assert log.source == "adjudication"


def test_client_supplied_uid_is_rejected_on_adoption(client, admin, rev_env):
    """采纳的含义是接受管线建议; 收下客户端塞进来的 uid 就是留一条静默改身份的旁路。"""
    uid = make_space(code="L3-SHOP-101")
    rid = open_revision(client, admin)
    r = adjudicate(client, admin, rid, [{"zone_serial": "L3-ZONE-01", "outcome": "adopted_suggestion",
                                         "space_uid": uid}])
    assert r.status_code == 422 and r.json()["code"] == "ADOPTION_IS_SERVER_RESOLVED"


def test_non_unique_suggestion_cannot_be_adopted(client, admin, rev_env):
    make_space(code="L3-SHOP-101")
    rid = open_revision(client, admin)
    r = adjudicate(client, admin, rid, [{"zone_serial": "L3-ZONE-02", "outcome": "adopted_suggestion"}])
    assert r.status_code == 422 and r.json()["code"] == "SUGGESTION_NOT_ADOPTABLE"
    assert r.json()["details"]["state"] == "multi"


def test_adoption_needs_a_master_data_row_to_land_on(client, admin, rev_env):
    """库里没有 L3-SHOP-101 时采纳必须失败: 建议不得凭空变成身份 (决策 1)。"""
    rid = open_revision(client, admin)
    r = adjudicate(client, admin, rid, [{"zone_serial": "L3-ZONE-01", "outcome": "adopted_suggestion"}])
    assert r.status_code == 422 and r.json()["code"] == "SUGGESTION_NOT_ADOPTABLE"
    assert r.json()["details"]["suggested_space_code"] == "L3-SHOP-101"


def test_manual_code_only_claims_an_active_space_on_the_same_floor(client, admin, rev_env):
    rid = open_revision(client, admin)
    r = adjudicate(client, admin, rid, [{"zone_serial": "L3-ZONE-01", "outcome": "manual_code",
                                         "space_uid": "00000000-0000-0000-0000-000000000000"}])
    assert r.status_code == 422 and r.json()["code"] == "UID_NOT_CLAIMABLE"
    assert r.json()["details"]["reason"] == "not_found"
    elsewhere = make_space(code="L4-SHOP-101", floor="L4", leasing="L401")
    r = adjudicate(client, admin, rid, [{"zone_serial": "L3-ZONE-01", "outcome": "manual_code",
                                         "space_uid": elsewhere}])
    assert r.json()["details"]["reason"] == "floor_mismatch"
    gone = make_space(code="L3-SHOP-109", status="archived")
    r = adjudicate(client, admin, rid, [{"zone_serial": "L3-ZONE-01", "outcome": "manual_code",
                                         "space_uid": gone}])
    assert r.status_code == 422 and r.json()["details"]["reason"] == "archived"


def test_new_space_stores_proposed_codes_and_no_uid(client, admin, rev_env):
    rid = open_revision(client, admin)
    r = adjudicate(client, admin, rid, [{"zone_serial": "L3-ZONE-02", "outcome": "new_space",
                                         "proposed_space_code": "L3-SHOP-140a",
                                         "proposed_leasing_code": "L140a"}])
    assert r.status_code == 200, r.text
    with rev_env.session() as s:
        adj = s.scalar(select(SpaceAdjudication).where(SpaceAdjudication.zone_serial == "L3-ZONE-02"))
        assert adj.space_uid is None and adj.proposed_space_code == "L3-SHOP-140a"
    for bad, code in (({"proposed_space_code": "L3-SHOP-140"}, "PROPOSED_CODE_REQUIRED"),
                      ({"proposed_space_code": "L3-SHOP-140-1", "proposed_leasing_code": "L140-1"},
                       "BAD_PROPOSED_CODE"),
                      ({"space_uid": make_space(code="L3-SHOP-101")}, "NEW_SPACE_TAKES_NO_UID")):
        r = adjudicate(client, admin, rid, [{"zone_serial": "L3-ZONE-02", "outcome": "new_space", **bad}])
        assert r.status_code == 422 and r.json()["code"] == code, code


def test_new_space_intake_folds_uppercase_proposal(client, admin, rev_env):
    """待决定 2: 裁决录入也是写入边界 —— 提 L3-SHOP-140A, 暂存行得是 L3-SHOP-140a。"""
    rid = open_revision(client, admin)
    r = adjudicate(client, admin, rid, [{"zone_serial": "L3-ZONE-02", "outcome": "new_space",
                                         "proposed_space_code": "L3-SHOP-140A",
                                         "proposed_leasing_code": "L140A"}])
    assert r.status_code == 200, r.text
    with rev_env.session() as s:
        adj = s.scalar(select(SpaceAdjudication).where(SpaceAdjudication.zone_serial == "L3-ZONE-02"))
        assert (adj.proposed_space_code, adj.proposed_leasing_code) == ("L3-SHOP-140a", "L140a")


def test_confirm_refolds_legacy_uppercase_adjudication(client, admin, rev_env):
    """口径切换前落库的裁决行是大写: confirm 读时必须重折叠。

    否则大写会被原样带进新建 Space 与发布版 SVG 的 data-leasing-code ——
    那道属性是前端直接拿去显示的，入库后再没机会修正。
    """
    rid = open_revision(client, admin)
    adjudicate(client, admin, rid, [
        {"zone_serial": "L3-ZONE-01", "outcome": "new_space",
         "proposed_space_code": "L3-SHOP-140a", "proposed_leasing_code": "L140a"},
        {"zone_serial": "L3-ZONE-02", "outcome": "new_space",
         "proposed_space_code": "L3-SHOP-140b", "proposed_leasing_code": "L140b"}])
    with rev_env.session() as s:
        s.execute(update(SpaceAdjudication).values(
            proposed_space_code=func.upper(SpaceAdjudication.proposed_space_code),
            proposed_leasing_code=func.upper(SpaceAdjudication.proposed_leasing_code)))
        s.commit()
    r = confirm(client, admin, rid)
    assert r.status_code == 200 and r.json()["created"] == 2, r.text
    with rev_env.session() as s:
        rows = s.scalars(select(Space).where(Space.floor == "L3")).all()
        assert sorted(sp.space_code for sp in rows) == ["L3-SHOP-140a", "L3-SHOP-140b"]
        assert sorted(sp.leasing_code for sp in rows) == ["L140a", "L140b"]


def test_one_uid_cannot_be_claimed_by_two_serials(client, admin, rev_env):
    """等数换号的静默错配就靠这条挡住 (spec §5 闸 2), 它与 DB 的 uq_adj_uid 互为备份。"""
    uid = make_space(code="L3-SHOP-101")
    rid = open_revision(client, admin)
    assert adjudicate(client, admin, rid, [{"zone_serial": "L3-ZONE-01", "outcome": "manual_code",
                                            "space_uid": uid}]).status_code == 200
    r = adjudicate(client, admin, rid, [{"zone_serial": "L3-ZONE-02", "outcome": "manual_code",
                                         "space_uid": uid}])
    assert r.status_code == 409 and r.json()["code"] == "UID_CLAIMED"
    assert r.json()["details"]["zone_serial"] == "L3-ZONE-01"
    with rev_env.session() as s:
        rows = s.scalars(select(SpaceAdjudication).order_by(SpaceAdjudication.zone_serial)).all()
        assert [x.outcome for x in rows] == ["manual_code"]          # 第二次提交一行未写


def test_retract_is_explicit_and_unlisted_serials_survive(client, admin, rev_env):
    uid = make_space(code="L3-SHOP-101")
    rid = open_revision(client, admin)
    assert adjudicate(client, admin, rid, [
        {"zone_serial": "L3-ZONE-01", "outcome": "manual_code", "space_uid": uid},
        {"zone_serial": "L3-ZONE-02", "outcome": "not_on_plan"}]).status_code == 200
    r = adjudicate(client, admin, rid, [{"zone_serial": "L3-ZONE-02", "outcome": None}])
    assert r.status_code == 200 and r.json()["adjudicated_count"] == 1
    with rev_env.session() as s:
        rows = s.scalars(select(SpaceAdjudication).order_by(SpaceAdjudication.zone_serial)).all()
        assert [x.zone_serial for x in rows] == ["L3-ZONE-01"]
    r = adjudicate(client, admin, rid, [{"zone_serial": "L3-ZONE-02", "outcome": "not_on_plan",
                                         "proposed_leasing_code": "L140a"}])
    assert r.status_code == 422 and r.json()["code"] == "NOT_ON_PLAN_TAKES_NO_CODE"


def test_saving_moves_to_adjudicating_and_cas_protects_two_editors(client, admin, rev_env):
    make_space(code="L3-SHOP-101")
    rid = open_revision(client, admin)
    # 版本从裁决页的 GET 拿 —— 那才是两位并发管理员各自读到的共同基线;
    # 不能拿写入自己返回的新版本 (那永远是当前值, 拿它去提必定不冲突)。
    version = zones(client, admin, rid)["refresh_version"]
    first = adjudicate(client, admin, rid,
                       [{"zone_serial": "L3-ZONE-01", "outcome": "adopted_suggestion"}],
                       expected_version=version)
    assert first.status_code == 200 and first.json()["status"] == "adjudicating"
    assert first.json()["refresh_version"] == version + 1          # 提交即前进一位
    stale = adjudicate(client, admin, rid, [{"zone_serial": "L3-ZONE-01", "outcome": "not_on_plan"}],
                       expected_version=version)                    # 另一位仍以旧基线提交
    assert stale.status_code == 409 and stale.json()["code"] == "VERSION_CONFLICT"
    ok = adjudicate(client, admin, rid, [{"zone_serial": "L3-ZONE-01", "outcome": "not_on_plan"}],
                    expected_version=version + 1)                   # 重读后拿到新版本
    assert ok.status_code == 200 and ok.json()["refresh_version"] == version + 2
    with rev_env.session() as s:
        assert s.get(PlanRevision, rid).status == "adjudicating"


def test_one_bad_row_blocks_the_whole_batch(client, admin, rev_env):
    """半成品裁决会被 confirm 闸的"分区数 == 裁决数"读成"判完了", 所以必须整批原子。"""
    uid = make_space(code="L3-SHOP-101")
    rid = open_revision(client, admin)
    r = adjudicate(client, admin, rid, [
        {"zone_serial": "L3-ZONE-01", "outcome": "manual_code", "space_uid": uid},
        {"zone_serial": "L3-ZONE-99", "outcome": "not_on_plan"}])
    assert r.status_code == 422 and r.json()["code"] == "UNKNOWN_ZONE"
    with rev_env.session() as s:
        assert s.scalar(select(func.count()).select_from(SpaceAdjudication).where(
            SpaceAdjudication.revision_id == rid)) == 0


def test_published_revision_refuses_adjudication_and_viewer_can_only_read(client, admin, viewer, rev_env):
    data = make_package(floor="L3")
    rid = rev_env.mark_published(floor="L3", data=data, geom_hashes=sorted(_load(data).geom_hashes))
    r = adjudicate(client, admin, rid, [{"zone_serial": "L3-ZONE-01", "outcome": "not_on_plan"}])
    assert r.status_code == 409 and r.json()["code"] == "INVALID_TRANSITION"
    assert adjudicate(client, viewer, rid, [
        {"zone_serial": "L3-ZONE-01", "outcome": "not_on_plan"}]).status_code == 403
    assert zones(client, viewer, rid)["items"][0]["zone_serial"] == "L3-ZONE-01"


def test_reupload_restores_a_missing_package_file(client, admin, rev_env):
    """revisions/ 被当缓存清掉不该把在飞刷新卡死: 同字节重传即恢复 (内容寻址的实用红利)。"""
    data = make_package(floor="L3")
    body = upload(client, admin, data).json()
    path = Path(body["package_path"])
    path.unlink()
    r = upload(client, admin, data)
    assert r.status_code == 200 and path.is_file()
    assert r.json()["idempotent_replay"] is True
    assert zones(client, admin, body["revision_id"])["zone_count"] == 2


def test_valid_uid_swap_between_two_serials_is_persisted(client, admin, rev_env):
    """整批改判 (A→uid1,B→uid2) 对调为 (A→uid2,B→uid1): 校验放行后, 落库不能因
    uq_adj_uid 在"逐分区删一条插一条"的中途撞车而泄 500 (评审 Major 1)。"""
    u1 = make_space(code="L3-SHOP-101")
    u2 = make_space(code="L3-SHOP-102")
    rid = open_revision(client, admin)
    assert adjudicate(client, admin, rid, [
        {"zone_serial": "L3-ZONE-01", "outcome": "manual_code", "space_uid": u1},
        {"zone_serial": "L3-ZONE-02", "outcome": "manual_code", "space_uid": u2}]).status_code == 200
    r = adjudicate(client, admin, rid, [
        {"zone_serial": "L3-ZONE-01", "outcome": "manual_code", "space_uid": u2},
        {"zone_serial": "L3-ZONE-02", "outcome": "manual_code", "space_uid": u1}])
    assert r.status_code == 200, r.text
    with rev_env.session() as s:
        rows = {x.zone_serial: x.space_uid for x in s.scalars(select(SpaceAdjudication).where(
            SpaceAdjudication.revision_id == rid))}
        assert rows == {"L3-ZONE-01": u2, "L3-ZONE-02": u1}


def test_corrupt_persisted_package_read_by_adjudication_returns_409_not_500(client, admin, rev_env):
    """落盘包事后被磁盘损坏/非包字节污染时, 裁决读写不得泄 500 (spec §7.2 只接
    409/422 面): package_of 必须把 load_package 的 PackageError 归一为 PACKAGE_DRIFT。"""
    data = make_package(floor="L3")
    body = upload(client, admin, data).json()
    rid = body["revision_id"]
    Path(body["package_path"]).write_bytes(b"corrupted, not a zip")
    r = client.get(f"/api/revisions/{rid}/zones", headers=admin)   # 绕过 zones() 的 200 硬断言
    assert r.status_code == 409 and r.json()["code"] == "PACKAGE_DRIFT"
    r = adjudicate(client, admin, rid, [{"zone_serial": "L3-ZONE-01", "outcome": "not_on_plan"}])
    assert r.status_code == 409 and r.json()["code"] == "PACKAGE_DRIFT"


def confirm(client, headers, rid, *, expected_version=None):
    body = {} if expected_version is None else {"expected_version": expected_version}
    return client.post(f"/api/revisions/{rid}/confirm", headers=headers, json=body)


def judge(client, admin, rid):
    """把两个分区一次判完 (夹具包里 ZONE-01 是 unique, ZONE-02 是 multi)，返回资源位版本。"""
    r = adjudicate(client, admin, rid, [
        {"zone_serial": "L3-ZONE-01", "outcome": "adopted_suggestion"},
        {"zone_serial": "L3-ZONE-02", "outcome": "not_on_plan"}])
    assert r.status_code == 200, r.text
    return r.json()["refresh_version"]


def test_confirm_requires_every_zone_adjudicated(client, admin, rev_env):
    uid = make_space(code="L3-SHOP-101")
    rid = open_revision(client, admin)
    assert adjudicate(client, admin, rid, [{"zone_serial": "L3-ZONE-01", "outcome": "manual_code",
                                            "space_uid": uid}]).status_code == 200
    r = confirm(client, admin, rid)
    assert r.status_code == 409 and r.json()["code"] == "ADJUDICATION_INCOMPLETE"
    assert r.json()["details"]["missing"] == ["L3-ZONE-02"]
    assert r.json()["details"]["adjudicated"] == 1
    # 不重发 ZONE-01: 本次没提到的分区保持原判定 (Task 7 取舍 4)
    assert adjudicate(client, admin, rid, [{"zone_serial": "L3-ZONE-02",
                                            "outcome": "not_on_plan"}]).status_code == 200
    assert confirm(client, admin, rid).status_code == 200


def test_confirm_writes_plan_fields_only_and_keeps_codes_and_ledger_area(client, admin, rev_env):
    """图纸口径进 `area_drawn_m2`; 台账 `area_m2` 与编号一律不动 (§4 / §7.5 / 决策 4)。"""
    uid = make_space(code="L3-SHOP-101", area=88.0)
    rid = open_revision(client, admin)
    judge(client, admin, rid)
    assert confirm(client, admin, rid).status_code == 200
    with rev_env.session() as s:
        sp = s.get(Space, uid)
        assert sp.svg_element_id == "L3-ZONE-01" and sp.cad_code == "NL101"
        assert float(sp.area_drawn_m2) == 120.5 and float(sp.area_m2) == 88.0
        assert (sp.space_code, sp.leasing_code) == ("L3-SHOP-101", "L101")
        assert (float(sp.cx_m), float(sp.cy_m)) == (5.0, 5.0)
        assert sp.version == 2                          # bump_version 已走, 乐观锁未失效
        # 确认不切指针: 只有 publish 才能改变线上 (spec §7.2)
        assert s.get(FloorReleasePointer, (rev_env.project_id, "L3")) is None


def test_confirm_creates_new_spaces_without_nodes_conditions_and_backfills_uid(client, admin, rev_env):
    """§3.2 图上有、库中无: 裁决时只存暂存编号, confirm 才建 Space, 升两行都不继承。"""
    rid = open_revision(client, admin)
    adjudicate(client, admin, rid, [
        {"zone_serial": "L3-ZONE-01", "outcome": "new_space",
         "proposed_space_code": "L3-SHOP-140a", "proposed_leasing_code": "L140a"},
        {"zone_serial": "L3-ZONE-02", "outcome": "new_space",
         "proposed_space_code": "L3-SHOP-140b", "proposed_leasing_code": "L140b"}])
    r = confirm(client, admin, rid)
    assert r.status_code == 200 and r.json()["created"] == 2
    with rev_env.session() as s:
        rows = s.scalars(select(Space).where(Space.floor == "L3").order_by(Space.space_code)).all()
        assert [sp.space_code for sp in rows] == ["L3-SHOP-140a", "L3-SHOP-140b"]
        assert all(sp.area_m2 is None and float(sp.area_drawn_m2) in (120.5, 300.0) for sp in rows)
        assert all(sp.business_format is None for sp in rows)
        for sp in rows:
            for model in (NodeInstance, SpaceCondition):
                assert s.scalar(select(func.count()).select_from(model).where(
                    model.space_uid == sp.space_uid)) == 0, model
            adj = s.scalar(select(SpaceAdjudication).where(SpaceAdjudication.space_uid == sp.space_uid))
            assert adj is not None                      # 身份闭环: 裁决行现在指得到新建铺位


def test_confirm_refuses_colliding_proposed_codes(client, admin, rev_env):
    """两个入口: 与未参与认领的在册铺位撞号, 以及一批里两个新铺互相撞号。

    用 `L3-SHOP-101A` / `L3-SHOP-101a` 这对而不是改成小写输入: 全小写过不了 Task 3 的格式契约,
    会在裁决那一步就被拒, 测不到 confirm 的大小写不敏感查重。
    """
    make_space(code="L3-SHOP-101A", leasing="L101A")
    rid = open_revision(client, admin)
    adjudicate(client, admin, rid, [
        {"zone_serial": "L3-ZONE-01", "outcome": "new_space",
         "proposed_space_code": "L3-SHOP-101a", "proposed_leasing_code": "L101a"},
        {"zone_serial": "L3-ZONE-02", "outcome": "not_on_plan"}])
    r = confirm(client, admin, rid)
    assert r.status_code == 409 and r.json()["code"] == "CODE_EXISTS"
    assert r.json()["details"]["space_code"] == "L3-SHOP-101a"
    rid2 = open_revision(client, admin, floor="L4")
    adjudicate(client, admin, rid2, [
        {"zone_serial": "L4-ZONE-01", "outcome": "new_space",
         "proposed_space_code": "L4-SHOP-150", "proposed_leasing_code": "L150"},
        {"zone_serial": "L4-ZONE-02", "outcome": "new_space",
         "proposed_space_code": "L4-SHOP-150", "proposed_leasing_code": "L151"}])
    r = confirm(client, admin, rid2)
    assert r.json()["details"]["conflicting_zone_serial"] == "L4-ZONE-01"


def test_confirm_refuses_a_claimed_shop_being_edited_by_someone_else(client, admin, rev_env):
    uid = make_space(code="L3-SHOP-101")
    rid = open_revision(client, admin)
    judge(client, admin, rid)
    held = client.post(f"/api/spaces/{uid}/lease/acquire", headers=admin,
                       json={"edit_session_id": "someone-elses-session"})
    assert held.status_code == 200, held.text
    r = confirm(client, admin, rid)
    assert r.status_code == 409 and r.json()["code"] == "LEASE_BUSY"
    with rev_env.session() as s:
        assert s.get(PlanRevision, rid).status == "adjudicating"     # 整单未落库


def test_first_confirm_establishes_the_floor_baseline(client, admin, rev_env):
    """§6: 首次建库与后续刷新是同一条路径, 首个 confirmed 自动成为基准版, 后续不改指向。"""
    uid = make_space(code="L3-SHOP-101")
    rid = open_revision(client, admin)
    judge(client, admin, rid)
    body = confirm(client, admin, rid).json()
    assert body["baseline_established"] is True
    with rev_env.session() as s:
        base = s.get(FloorBaseline, (rev_env.project_id, "L3"))
        assert base.revision_id == rid and base.confirmed_by == "admin"
    # confirmed 仍是非终态, 按 spec §7.2 "一层只允许一个非终态 revision" 继续占住在飞锁
    # (计划 Agent-Limitation: "confirmed 后无回退入口, 重判需先放弃本次刷新"), 故先放弃本次刷新。
    assert client.post(f"/api/revisions/{rid}/abandon", headers=admin,
                       json={"reason": "验证基准指向不随二次确认改变"}).status_code == 200
    rid2 = open_revision(client, admin, floor="L3", variant=1)   # 只改 probe 字节 ⇒ 新 revision_id
    assert rid2 != rid
    adjudicate(client, admin, rid2, [
        {"zone_serial": "L3-ZONE-01", "outcome": "manual_code", "space_uid": uid},
        {"zone_serial": "L3-ZONE-02", "outcome": "not_on_plan"}])
    assert confirm(client, admin, rid2).json()["baseline_established"] is False
    with rev_env.session() as s:
        assert s.get(FloorBaseline, (rev_env.project_id, "L3")).revision_id == rid


def test_confirm_advances_data_revision_and_emits_events(client, admin, rev_env):
    uid = make_space(code="L3-SHOP-101")
    rid = open_revision(client, admin)
    judge(client, admin, rid)
    with rev_env.session() as s:
        before = events.cursor_state(s, rev_env.project_id)
    assert confirm(client, admin, rid).status_code == 200
    with rev_env.session() as s:
        after = events.cursor_state(s, rev_env.project_id)
        kinds = set(s.scalars(select(OutboxEvent.kind).where(
            OutboxEvent.project_id == rev_env.project_id,
            OutboxEvent.cursor > before["cursor"])).all())
    assert after["data_revision"] > before["data_revision"]        # 主数据变了 (spec §7.2)
    assert {"plan_revision_confirmed", "shop_changed"} <= kinds


def test_confirm_is_cas_protected_and_idempotent_refused(client, admin, viewer, rev_env):
    """judge 后资源位版本必 ≥ 2 (上传 advance 一次, 裁决再 advance 一次), 所以 version-1 合法。"""
    uid = make_space(code="L3-SHOP-101")
    rid = open_revision(client, admin)
    version = judge(client, admin, rid)
    assert confirm(client, admin, rid, expected_version=version - 1).json()["code"] \
        == "VERSION_CONFLICT"
    ok = confirm(client, admin, rid, expected_version=version)
    assert ok.status_code == 200 and ok.json()["status"] == "confirmed"
    again = confirm(client, admin, rid)
    assert again.status_code == 409 and again.json()["code"] == "INVALID_TRANSITION"
    assert client.post(f"/api/revisions/{rid}/confirm", headers=viewer).status_code == 403


def test_confirm_refuses_adjudication_rows_from_a_stale_serial(client, admin, rev_env):
    """闸的靶子不是 Task 7 (它自己不会写脏行), 而是绕过 API 进来的脏数据。"""
    from app.config import PROJECT_ID
    uid = make_space(code="L3-SHOP-101")
    rid = open_revision(client, admin)
    judge(client, admin, rid)
    with rev_env.session() as s:
        s.add(SpaceAdjudication(project_id=PROJECT_ID, revision_id=rid,
                                zone_serial="L3-ZONE-77", outcome="not_on_plan"))
        s.commit()
    r = confirm(client, admin, rid)
    assert r.status_code == 409 and r.json()["code"] == "STALE_ADJUDICATION"
    assert r.json()["details"]["zone_serials"] == ["L3-ZONE-77"]


def test_confirm_reports_a_claim_that_changed_underneath_the_adjudication(client, admin, rev_env):
    """裁决与确认之间主数据可被人改 (决策 4), confirm 必须重查认领行而不是相信快照。"""
    uid = make_space(code="L3-SHOP-101")
    rid = open_revision(client, admin)
    judge(client, admin, rid)
    with rev_env.session() as s:               # 绕过 API 直接归档 = 模拟另一个管理员的写入
        s.execute(update(Space).where(Space.space_uid == uid).values(status="archived"))
        s.commit()
    r = confirm(client, admin, rid)
    assert r.status_code == 409 and r.json()["code"] == "CLAIM_STALE"
    assert r.json()["details"]["reason"] == "archived"


def test_zone_view_reports_pending_spaces_after_confirm(client, admin, rev_env):
    """§3.2 未落图队列: 库中有、图上无的铺位不得被自动归档。"""
    make_space(code="L3-SHOP-101")
    extra = make_space(code="L3-SHOP-188")
    rid = open_revision(client, admin)
    rows = [{"zone_serial": "L3-ZONE-01", "outcome": "adopted_suggestion"},
            {"zone_serial": "L3-ZONE-02", "outcome": "not_on_plan"}]
    adjudicate(client, admin, rid, rows)
    body = zones(client, admin, rid)
    assert [p["space_uid"] for p in body["pending_spaces"]] == [extra]
    assert confirm(client, admin, rid).status_code == 200
    with rev_env.session() as s:
        assert s.get(Space, extra).status == "active"          # 没人点 archive 就没人能归档它


def test_confirm_refuses_a_new_code_colliding_with_a_claimed_active_shop(client, admin, rev_env):
    """认领在册铺位不释放它的编号 (取舍 3), 所以 new_space 提的号撞上"本批正被认领的在册号"
    同样是重复 active 编号: confirm 须 CODE_EXISTS, 而不是静默落两条只差大小写的 active (评审 Major 1)。"""
    uid = make_space(code="L3-SHOP-101A", leasing="L101A")
    rid = open_revision(client, admin)
    adjudicate(client, admin, rid, [
        {"zone_serial": "L3-ZONE-01", "outcome": "new_space",
         "proposed_space_code": "L3-SHOP-101a", "proposed_leasing_code": "L101a"},
        {"zone_serial": "L3-ZONE-02", "outcome": "manual_code", "space_uid": uid}])
    r = confirm(client, admin, rid)
    assert r.status_code == 409 and r.json()["code"] == "CODE_EXISTS", r.text
    with rev_env.session() as s:
        rows = s.scalars(select(Space).where(
            func.lower(Space.space_code) == "l3-shop-101a", Space.status == "active")).all()
        assert [sp.space_uid for sp in rows] == [uid]          # 整单未落库, 没多出一条


def test_confirm_refuses_a_new_code_equal_to_an_active_shop_on_another_floor(client, admin, rev_env):
    """编号全项目唯一 (uq_space_code_active = project_id+space_code+status), 不是逐层唯一:
    confirm 的撞号查重须跨层, 否则跨层同号绕过应用层、撞 DB 唯一约束泄 500 (评审 Major 2)。"""
    make_space(code="L4-SHOP-150", floor="L4", leasing="L150")
    rid = open_revision(client, admin, floor="L3")
    adjudicate(client, admin, rid, [
        {"zone_serial": "L3-ZONE-01", "outcome": "new_space",
         "proposed_space_code": "L4-SHOP-150", "proposed_leasing_code": "L150"},
        {"zone_serial": "L3-ZONE-02", "outcome": "not_on_plan"}])
    r = confirm(client, admin, rid)
    assert r.status_code == 409 and r.json()["code"] == "CODE_EXISTS", r.text


def publish(client, headers, rid, *, expected_version=None):
    body = {} if expected_version is None else {"expected_version": expected_version}
    return client.post(f"/api/revisions/{rid}/publish", headers=headers, json=body)


def confirmed_revision(client, admin, *, floor="L3", area=None, existing_uid=None, **kw):
    """跑完 上传→裁决→confirm, 返回 (revision_id, 被认领铺位 uid)。

    发布用例的前置状态全是这一条, 因此写成助手而不是复制五遍: 它必须走真实 API ——
    本任务要证明的正是"confirm 之后磁盘上那个包 + 库里那些裁决行"足以重建身份表。
    第二次刷新沿用同一 uid (existing_uid): 同层同 code 再建一行会撞 active 唯一约束,
    而"同一个铺位出现在前后两版图"才是现实场景。
    """
    uid = existing_uid or make_space(code=f"{floor}-SHOP-101", floor=floor, area=area)
    rid = open_revision(client, admin, floor, **kw)
    r = adjudicate(client, admin, rid, [
        {"zone_serial": f"{floor}-ZONE-01", "outcome": "adopted_suggestion"},
        {"zone_serial": f"{floor}-ZONE-02", "outcome": "not_on_plan"}])
    assert r.status_code == 200, r.text
    assert confirm(client, admin, rid).status_code == 200
    return rid, uid


def test_publish_moves_pointer_to_uid_derived_artifact(client, admin, rev_env):
    rid, uid = confirmed_revision(client, admin)
    r = publish(client, admin, rid)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "published" and body["report"]["passed"] is True
    assert body["superseded_revision_id"] is None and Path(body["artifact_path"]).is_file()
    with rev_env.session() as s:
        rev = s.get(PlanRevision, rid)
        pointer = s.get(FloorReleasePointer, (rev_env.project_id, "L3"))
        assert rev.status == "published" and rev.published_at is not None
        assert pointer.revision_id == rid
        assert pointer.artifact_path == str(releases.artifact_file("L3", rid))
        xml = Path(pointer.artifact_path).read_text(encoding="utf-8")
    assert f'id="space-{uid}"' in xml and 'data-zone-serial="L3-ZONE-01"' in xml
    assert f'data-revision="{rid}"' in xml and 'id="L3-ZONE-01"' not in xml


def test_publish_leaves_the_gate_report_beside_the_artifact(client, admin, rev_env):
    rid, uid = confirmed_revision(client, admin)
    with rev_env.session() as s:
        before = s.get(Space, uid).version
    assert publish(client, admin, rid).status_code == 200
    report = json.loads(releases.report_file("L3", rid).read_text(encoding="utf-8"))
    assert report["passed"] is True and report["revision_id"] == rid
    assert report["gates"]["ids_derived_from_uid"] and report["space_count"] == 2
    with rev_env.session() as s:
        assert s.get(Space, uid).version == before      # 发布只换指针, 主数据一行不动


def test_publish_requires_a_confirmed_revision(client, admin, rev_env):
    rid = open_revision(client, admin)
    r = publish(client, admin, rid)
    assert r.status_code == 409 and r.json()["code"] == "INVALID_TRANSITION"
    assert r.json()["details"]["status"] == "uploaded"
    make_space(code="L3-SHOP-101")
    assert judge(client, admin, rid) > 0
    assert publish(client, admin, rid).json()["details"]["status"] == "adjudicating"
    assert client.post(f"/api/revisions/{rid}/abandon", headers=admin, json={}).status_code == 200
    assert publish(client, admin, rid).json()["code"] == "INVALID_TRANSITION"


def test_a_failed_gate_leaves_pointer_and_status_untouched(client, admin, rev_env):
    """台账面积与图纸差 90 倍: 面积闸 (spec §5 闸 4) 必须拦住, 且线上一行不动。"""
    rid, _ = confirmed_revision(client, admin, area=9000.0)
    r = publish(client, admin, rid)
    assert r.status_code == 409 and r.json()["code"] == "RELEASE_GATE_FAILED"
    assert any("偏差" in e for e in r.json()["details"]["report"]["errors"])
    with rev_env.session() as s:
        assert s.get(PlanRevision, rid).status == "confirmed"
        assert s.get(FloorReleasePointer, (rev_env.project_id, "L3")) is None
    assert releases.report_file("L3", rid).is_file()    # 失败报告留盘当证据


def test_publish_supersedes_the_previous_revision(client, admin, rev_env):
    rid_a, uid = confirmed_revision(client, admin)
    assert publish(client, admin, rid_a).status_code == 200
    # 第二个包必须真的改几何: 同几何会被 Task 6 的包去重闸先拒
    rid_b, _ = confirmed_revision(client, admin, existing_uid=uid, variant=7, shift_geometry=True)
    r = publish(client, admin, rid_b)
    assert r.status_code == 200 and r.json()["superseded_revision_id"] == rid_a
    with rev_env.session() as s:
        assert s.get(PlanRevision, rid_a).status == "superseded"
        assert s.get(PlanRevision, rid_b).status == "published"
        assert s.get(FloorReleasePointer, (rev_env.project_id, "L3")).revision_id == rid_b


def test_republishing_a_superseded_revision_is_the_rollback_channel(client, admin, rev_env):
    """回滚 = 把旧 revision 再发一次 (Task 6 拒绝放弃已发布版时承诺的就是这条路)。"""
    rid_a, uid = confirmed_revision(client, admin)
    publish(client, admin, rid_a)
    rid_b, _ = confirmed_revision(client, admin, existing_uid=uid, variant=8, shift_geometry=True)
    publish(client, admin, rid_b)
    r = publish(client, admin, rid_a)
    assert r.status_code == 200, r.text
    assert r.json()["superseded_revision_id"] == rid_b
    with rev_env.session() as s:
        pointer = s.get(FloorReleasePointer, (rev_env.project_id, "L3"))
        assert pointer.revision_id == rid_a
        assert s.get(PlanRevision, rid_b).status == "superseded"
        xml = Path(pointer.artifact_path).read_text(encoding="utf-8")
    assert f'data-revision="{rid_a}"' in xml


def test_publish_replaces_pointer_set_by_mark_published(client, admin, rev_env):
    """后门产物只是字符串 "<svg/>"; 真发布必须把它换成构建器写出的文件 —— 本用例证明后门没骗人。"""
    data = make_package(floor="L4")
    backdoor = rev_env.mark_published(floor="L4", data=data,
                                      geom_hashes=sorted(_load(data).geom_hashes))
    rid, _ = confirmed_revision(client, admin, floor="L4", shift_geometry=True)
    r = publish(client, admin, rid)
    assert r.status_code == 200 and r.json()["superseded_revision_id"] == backdoor
    with rev_env.session() as s:
        pointer = s.get(FloorReleasePointer, (rev_env.project_id, "L4"))
        assert pointer.revision_id == rid
        assert pointer.artifact_path != str(releases.artifact_file("L4", backdoor))
        xml = Path(pointer.artifact_path).read_text(encoding="utf-8")
    assert xml != "<svg/>" and 'id="space-' in xml


def test_publish_is_cas_protected_and_admin_only(client, admin, viewer, rev_env):
    rid, _ = confirmed_revision(client, admin)
    version = zones(client, admin, rid)["refresh_version"]
    assert publish(client, admin, rid, expected_version=version - 1).json()["code"] \
        == "VERSION_CONFLICT"
    assert publish(client, admin, rid, expected_version=version).status_code == 200
    assert publish(client, admin, rid).json()["code"] == "INVALID_TRANSITION"   # 已是生效版
    assert client.post(f"/api/revisions/{rid}/publish", headers=viewer).status_code == 403


def test_publish_advances_data_revision_and_emits_event(client, admin, rev_env):
    rid, _ = confirmed_revision(client, admin)
    with rev_env.session() as s:
        before = events.cursor_state(s, rev_env.project_id)
    assert publish(client, admin, rid).status_code == 200
    with rev_env.session() as s:
        after = events.cursor_state(s, rev_env.project_id)
        kinds = set(s.scalars(select(OutboxEvent.kind).where(
            OutboxEvent.project_id == rev_env.project_id,
            OutboxEvent.cursor > before["cursor"])).all())
    assert after["data_revision"] > before["data_revision"]    # 线上底图换了文件
    assert kinds == {"plan_revision_published"}


def test_a_not_on_plan_zone_keeps_its_shape_and_gets_no_identity(client, admin, rev_env):
    """图上确实有这块地、业务上不是租区: 图形保留, 身份一律不注入 (spec §1)。"""
    rid, uid = confirmed_revision(client, admin)
    assert publish(client, admin, rid).status_code == 200
    root = ET.fromstring(releases.artifact_file("L3", rid).read_text(encoding="utf-8"))
    by_serial = {el.get("data-zone-serial"): el for el in root.iter()
                 if "space" in (el.get("class") or "").split()}
    assert set(by_serial) == {"L3-ZONE-01", "L3-ZONE-02"}
    assert by_serial["L3-ZONE-01"].get("data-space-uid") == uid
    assert by_serial["L3-ZONE-02"].get("data-space-uid") is None
    assert by_serial["L3-ZONE-02"].get("data-space-code") is None    # 源图空占位也一并清掉
    assert by_serial["L3-ZONE-02"].get("d")


def test_publish_refuses_a_claim_archived_after_confirm(client, admin, rev_env):
    """confirm 到 publish 之间业务侧仍可写入 (决策 4): 归档一个铺位不能让它从图上消失。"""
    rid, uid = confirmed_revision(client, admin)
    with rev_env.session() as s:
        s.execute(update(Space).where(Space.space_uid == uid).values(status="archived"))
        s.commit()
    r = publish(client, admin, rid)
    assert r.status_code == 409 and r.json()["code"] == "STALE_CLAIM"
    assert r.json()["details"]["stale"] == [{"zone_serial": "L3-ZONE-01", "space_uid": uid,
                                             "reason": "archived"}]
    with rev_env.session() as s:
        assert s.get(FloorReleasePointer, (rev_env.project_id, "L3")) is None


def test_missing_ledger_area_publishes_as_unverified(client, admin, rev_env):
    """决策 10: 首次建库后台账面积必为空 —— 记 unverified 而非失败。"""
    rid, _ = confirmed_revision(client, admin, area=None)
    r = publish(client, admin, rid)
    assert r.status_code == 200, r.text
    assert r.json()["report"]["area_unverified"] == 1 and r.json()["report"]["errors"] == []


def test_map_svg_is_served_from_the_pointer(client, admin, rev_env):
    """Task 11: 同一个 URL 现在按指针读文件, 不再拼固定文件名。"""
    rid, uid = confirmed_revision(client, admin)
    assert publish(client, admin, rid).status_code == 200
    served = client.get('/api/map/svg/L3', headers=admin)
    assert served.status_code == 200, served.text
    assert served.headers['content-type'].startswith('image/svg+xml')
    assert f'id="space-{uid}"' in served.text and f'data-revision="{rid}"' in served.text

    absent = client.get('/api/map/svg/L4', headers=admin)
    assert absent.status_code == 404 and absent.json()['code'] == 'SVG_NOT_FOUND'
    # 指针还在、文件已丢 ⇒ 同一个 404, 绝不回退到某个固定目录里的旧产物
    releases.artifact_file('L3', rid).unlink()
    dropped = client.get('/api/map/svg/L3', headers=admin)
    assert dropped.status_code == 404 and dropped.json()['code'] == 'SVG_NOT_FOUND'


def test_base_svg_serves_the_candidate_from_the_package(client, admin, rev_env):
    """裁决期磁盘上没有底图文件, 只能从不可变包里读 (Plan 3 Task 2)。

    断言点选所需的分区 id 在 body 里 —— 前端按 id="L3-ZONE-NN" 绑点击,
    这个属性缺失会让整页可看不可选, 属于必须钉住的接口契约。
    """
    rid = upload(client, admin, make_package(floor="L3")).json()["revision_id"]
    r = client.get(f"/api/revisions/{rid}/base-svg", headers=admin)
    assert r.status_code == 200, r.text
    assert r.headers["content-type"].startswith("image/svg+xml")
    assert r.headers["cache-control"] == "no-cache"
    body = r.text
    assert 'id="L3-ZONE-01"' in body and 'id="L3-ZONE-02"' in body
    # 候选底图还没发布: 分区 id 仍是管线流水号, 不是发布版的 id="space-{uid}"
    # (夹具里带 data-space-code, 所以不能只比 "space-")
    assert 'id="space-' not in body


def test_base_svg_unknown_revision(client, admin):
    """查不存在的包走 _owned 的 404; 错误体是顶层信封, 不是 detail 嵌套。"""
    r = client.get("/api/revisions/0000000000000000/base-svg", headers=admin)
    assert r.status_code == 404 and r.json()["code"] == "REVISION_NOT_FOUND"


def test_base_svg_needs_login(client):
    assert client.get("/api/revisions/x/base-svg").status_code == 401
