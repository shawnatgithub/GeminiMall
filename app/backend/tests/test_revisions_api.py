# -*- coding: utf-8 -*-
"""上传刷新包 → revision 生命周期 (spec §2 状态机 / §7.2 状态机 / §7.3 包去重)。"""
import io
import json
import zipfile
from pathlib import Path

import pytest
from sqlalchemy import func, select

from app import events, releases
from app.models import AuditLog, FloorReleasePointer, PlanRevision, Space, SpaceAdjudication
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


def open_revision(client, admin, floor="L3"):
    return upload(client, admin, make_package(floor=floor)).json()["revision_id"]


def make_space(*, code, floor="L3", status="active", leasing="L101"):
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
                   updated_by="test")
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
