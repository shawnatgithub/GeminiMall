# -*- coding: utf-8 -*-
"""上传刷新包 → revision 生命周期 (spec §2 状态机 / §7.2 状态机 / §7.3 包去重)。"""
import io
import json
import zipfile
from pathlib import Path

import pytest
from sqlalchemy import func, select

from app import events, releases
from app.models import FloorReleasePointer, PlanRevision, Space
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
