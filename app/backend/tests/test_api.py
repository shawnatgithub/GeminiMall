"""API 集成：认证闸 / 字段可见性 / 乐观锁 / 重开原因 / 巡场字段限制 / 分页 / 错误信封。"""
import uuid
from itertools import count


_space_codes = count(700)


def _new_space(client, admin):
    code = f"L1-SHOP-{next(_space_codes):03d}"
    r = client.post("/api/spaces", headers=admin, json={
        "space_code": code, "leasing_code": "L999", "floor": "L1",
        "svg_element_id": f"L1-ZONE-TEST-{uuid.uuid4().hex[:4]}", "area_m2": 120.0,
        "business_format": "零售-首层", "name": "测试铺"})
    assert r.status_code == 200, r.text
    return r.json()


def _editing(client, headers, uid):
    """Explicitly enter an editor; raw requests remain available for rejection tests."""
    response = client.post(f"/api/spaces/{uid}/lease/acquire", headers=headers,
                           json={"edit_session_id": uuid.uuid4().hex})
    assert response.status_code == 200, response.text
    lease = response.json()
    return {**headers, "X-Edit-Session": lease["edit_session_id"],
            "X-Lease-Token": lease["token"], "X-Lease-Generation": str(lease["generation"])}


# ---------------------------------------------------------------- 认证
def test_unauthenticated_401(client):
    r = client.get("/api/map/state?layer=leasing")
    assert r.status_code == 401
    assert r.json()["code"] == "UNAUTHENTICATED"


def test_bad_credentials_401(client):
    r = client.post("/api/auth/login", json={"username": "admin", "password": "wrong"})
    assert r.status_code == 401
    assert r.json()["code"] == "BAD_CREDENTIALS"


def test_forced_password_change_gate(client):
    # 新建账号首登必须改密
    r = client.post("/api/auth/login", json={"username": "biz_tc", "password": "Biz@2026"})
    if r.status_code == 401:
        r = client.post("/api/auth/login", json={"username": "biz_tc", "password": "Biz@2026x"})
    tok = r.json()["token"]
    h = {"Authorization": f"Bearer {tok}"}
    if r.json()["must_change_password"]:
        r2 = client.get("/api/map/state?layer=leasing", headers=h)
        assert r2.status_code == 403
        assert r2.json()["code"] == "PASSWORD_CHANGE_REQUIRED"


def test_logout_revokes_token(client, admin):
    r = client.post("/api/auth/logout", headers=admin)
    assert r.status_code == 200
    r2 = client.get("/api/users/me", headers=admin)
    assert r2.status_code == 401
    assert r2.json()["code"] == "TOKEN_REVOKED"


# ---------------------------------------------------------------- 字段可见性
def test_viewer_field_filtering(client, admin, viewer):
    sp = _new_space(client, admin)
    response = client.patch(f"/api/spaces/{sp['space_uid']}",
                            headers=_editing(client, admin, sp["space_uid"]),
                            json={"version": sp["version"], "brand_name": "秘密品牌"})
    assert response.status_code == 200, response.text
    r = client.get(f"/api/spaces/{sp['space_uid']}", headers=viewer)
    assert r.status_code == 200
    data = r.json()
    assert "brand_name" not in data and "area_m2" not in data
    assert data["space_code"] == sp["space_code"]
    # admin 可见
    ra = client.get(f"/api/spaces/{sp['space_uid']}", headers=admin)
    assert ra.json()["brand_name"] == "秘密品牌"


def test_map_state_viewer_filtering(client, viewer):
    r = client.get("/api/map/state?layer=leasing&floor=L1", headers=viewer)
    assert r.status_code == 200
    for it in r.json()["items"]:
        assert "brand_name" not in it and "area_m2" not in it


# ---------------------------------------------------------------- 乐观锁
def test_optimistic_lock_409(client, admin):
    sp = _new_space(client, admin)
    r = client.patch(f"/api/spaces/{sp['space_uid']}", headers=admin,
                     json={"version": sp["version"] + 99, "name": "x"})
    assert r.status_code == 409
    d = r.json()
    assert d["code"] == "VERSION_CONFLICT"
    assert d["details"]["current_version"] == sp["version"]
    assert "latest" in d["details"]


def test_version_required_400(client, admin):
    sp = _new_space(client, admin)
    r = client.patch(f"/api/spaces/{sp['space_uid']}", headers=admin, json={"name": "x"})
    assert r.status_code in (400, 422)
    assert r.json()["code"] == "VALIDATION_ERROR"
    assert r.json()["details"][0]["loc"] == ["body", "version"]


# ---------------------------------------------------------------- 节点重开 / 巡场限制
def _mk_node(client, admin, uid):
    r = client.post(f"/api/spaces/{uid}/nodes", headers=_editing(client, admin, uid),
                    json={"layer_id": "leasing", "node_key": "ls_intent",
                          "planned_date": "2026-12-01"})
    assert r.status_code == 200, r.text
    return r.json()


def test_reopen_requires_reason(client, admin):
    sp = _new_space(client, admin)
    node = _mk_node(client, admin, sp["space_uid"])
    r = client.patch(f"/api/spaces/{sp['space_uid']}/nodes/ls_intent",
                     headers=_editing(client, admin, sp["space_uid"]),
                     json={"version": node["version"], "status": "completed"})
    assert r.status_code == 200
    assert r.json()["actual_date"]  # 自动填实际日期
    v = r.json()["version"]
    editing = _editing(client, admin, sp["space_uid"])
    r2 = client.patch(f"/api/spaces/{sp['space_uid']}/nodes/ls_intent", headers=editing,
                      json={"version": v, "status": "in_progress"})
    assert r2.status_code == 422
    assert r2.json()["code"] == "REASON_REQUIRED"
    r3 = client.patch(f"/api/spaces/{sp['space_uid']}/nodes/ls_intent", headers=editing,
                      json={"version": v, "status": "in_progress", "reason": "录入错误"})
    assert r3.status_code == 200


def test_patrol_cannot_edit_planned_date(client, admin, patrol):
    sp = _new_space(client, admin)
    node = _mk_node(client, admin, sp["space_uid"])
    r = client.patch(f"/api/spaces/{sp['space_uid']}/nodes/ls_intent", headers=patrol,
                     json={"version": node["version"], "planned_date": "2027-01-01"})
    assert r.status_code == 403
    assert r.json()["code"] == "FIELD_FORBIDDEN"
    # 巡场可改 status
    r2 = client.patch(f"/api/spaces/{sp['space_uid']}/nodes/ls_intent",
                          headers=_editing(client, patrol, sp["space_uid"]),
                      json={"version": node["version"], "status": "in_progress"})
    assert r2.status_code == 200


def test_viewer_cannot_write(client, admin, viewer):
    sp = _new_space(client, admin)
    r = client.patch(f"/api/spaces/{sp['space_uid']}", headers=viewer,
                     json={"version": sp["version"], "name": "x"})
    assert r.status_code == 403


def test_biz_leasing_cannot_write_tc(client, admin, biz_leasing):
    sp = _new_space(client, admin)
    r = client.post(f"/api/spaces/{sp['space_uid']}/nodes", headers=biz_leasing,
                    json={"layer_id": "tc", "node_key": "tc_handover"})
    assert r.status_code == 403
    assert r.json()["code"] == "LAYER_FORBIDDEN"


# ---------------------------------------------------------------- 编号变更 / 分页 / 错误信封
def test_code_change_requires_reason(client, admin):
    sp = _new_space(client, admin)
    r = client.post(f"/api/spaces/{sp['space_uid']}/code-change", headers=admin,
                    json={"version": sp["version"], "space_code": "L1-SHOP-999",
                          "leasing_code": "L999", "reason": ""})
    assert r.status_code == 422
    assert r.json()["code"] == "REASON_REQUIRED"


def test_code_change_keeps_element_id(client, admin):
    sp = _new_space(client, admin)
    new_code = f"L1-SHOP-{next(_space_codes):03d}"
    r = client.post(f"/api/spaces/{sp['space_uid']}/code-change",
                    headers=_editing(client, admin, sp["space_uid"]),
                    json={"version": sp["version"], "space_code": new_code,
                          "leasing_code": "L888", "reason": "拆分调整"})
    assert r.status_code == 200
    assert r.json()["space_code"] == new_code
    assert r.json()["svg_element_id"] == sp["svg_element_id"]  # 冻结不变


def test_pagination(client, admin):
    r = client.get("/api/spaces?page=1&page_size=10", headers=admin)
    assert r.status_code == 200
    d = r.json()
    assert d["page_size"] == 10 and len(d["items"]) <= 10
    assert d["total"] >= 97
    r2 = client.get("/api/spaces?page=1&page_size=999", headers=admin)
    assert r2.status_code == 422  # 超上限


def test_error_envelope(client, admin):
    r = client.get(f"/api/spaces/{uuid.uuid4()}", headers=admin)
    assert r.status_code == 404
    d = r.json()
    assert set(d.keys()) >= {"code", "message"}