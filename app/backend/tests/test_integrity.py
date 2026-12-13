"""Regression coverage for preservation, permission boundaries, and valid imports."""
from datetime import date

import pytest
from sqlalchemy import select

from app.audit import snapshot
from app.conditions import generate_conditions
from app.excelio import CLEAR, parse_workbook, precheck
from app.models import AuditLog, FormatSpecMatrix, ImportBatch, SpaceCondition, User
from test_api import _editing, _new_space
from test_conditions import _mk_space
from test_import import _confirm, _precheck, _wb


def _conditions(client, admin, uid):
    return client.get(f"/api/spaces/{uid}/conditions", headers=admin).json()["conditions"]


def test_name_edit_with_unchanged_master_values_preserves_all_conditions(client, admin):
    sp = _new_space(client, admin)
    uid = sp["space_uid"]
    cond = next(c for c in _conditions(client, admin, uid) if c["condition_key"] == "power_density")
    response = client.patch(f"/api/spaces/{uid}/conditions/power_density", headers=_editing(client, admin, uid), json={
        "version": cond["version"], "actual_value": "9999", "ready_at": "2026-04-02",
        "planned_date": "2026-03-31", "remark": "Verified onsite"})
    assert response.status_code == 200, response.text
    before = _conditions(client, admin, uid)
    response = client.patch(f"/api/spaces/{uid}", headers=_editing(client, admin, uid), json={
        "version": sp["version"], "name": "New name", "area_m2": sp["area_m2"],
        "business_format": sp["business_format"]})
    assert response.status_code == 200, response.text
    assert _conditions(client, admin, uid) == before


def test_area_change_preserves_condition_identity_and_facts(client, admin, db):
    sp = _new_space(client, admin)
    uid = sp["space_uid"]
    cond = next(c for c in _conditions(client, admin, uid) if c["condition_key"] == "fresh_air_total")
    response = client.patch(f"/api/spaces/{uid}/conditions/{cond['condition_key']}", headers=_editing(client, admin, uid), json={
        "version": cond["version"], "actual_value": "99999", "ready_at": "2026-04-02",
        "planned_date": "2026-03-31", "remark": "Preserve measurement"})
    assert response.status_code == 200
    before = response.json()
    response = client.patch(f"/api/spaces/{uid}", headers=_editing(client, admin, uid), json={
        "version": sp["version"], "area_m2": 240})
    assert response.status_code == 200, response.text
    after = next(c for c in _conditions(client, admin, uid) if c["condition_key"] == cond["condition_key"])
    for field in ("id", "actual_value", "ready_at", "planned_date", "remark"):
        assert after[field] == before[field], field
    assert after["standard_value"] != before["standard_value"]
    assert after["version"] > before["version"]
    logs = db.scalars(select(AuditLog).where(AuditLog.object_id == cond["id"])).all()
    assert any(log.before and log.before.get("standard_value") == before["standard_value"]
               and log.after.get("version") == after["version"] for log in logs)


def test_condition_merge_recalculates_without_overwriting_custom_conditions(db):
    sp = _mk_space(db, "零售-首层", 120)
    generate_conditions(db, sp)
    cond = db.scalar(select(SpaceCondition).where(SpaceCondition.space_uid == sp.space_uid,
                                                 SpaceCondition.condition_key == "power_density"))
    custom = db.scalar(select(SpaceCondition).where(SpaceCondition.space_uid == sp.space_uid,
                                                   SpaceCondition.condition_key == "temp_power"))
    custom.source = "custom"
    custom.standard_value = "custom standard"
    cond.standard_value = "100"
    cond.actual_value = "150"
    cond.status = "就绪"
    cond.ready_at = date(2026, 4, 2)
    cond.planned_date = date(2026, 3, 31)
    cond.remark = "Do not discard"
    matrix = db.scalar(select(FormatSpecMatrix).where(FormatSpecMatrix.business_format == sp.business_format,
        FormatSpecMatrix.area_min == 100, FormatSpecMatrix.condition_key == "power_density"))
    matrix.standard_value = "200"
    db.flush()
    identity, version = cond.id, cond.version
    custom_before = snapshot(custom, [c.name for c in SpaceCondition.__table__.columns])
    generate_conditions(db, sp, operator="admin")
    assert cond.id == identity
    assert cond.standard_value == "200"
    assert cond.actual_value == "150" and cond.remark == "Do not discard"
    assert cond.planned_date == date(2026, 3, 31)
    assert cond.status == "未就绪" and cond.ready_at is None
    assert cond.version == version + 1
    assert snapshot(custom, list(custom_before)) == custom_before
    generate_conditions(db, sp, operator="admin")
    assert cond.version == version + 1
    db.rollback()


def test_format_change_deactivates_obsolete_standard_without_deleting_facts(db):
    sp = _mk_space(db, "正餐-燃气", 120)
    generate_conditions(db, sp)
    gas = db.scalar(select(SpaceCondition).where(SpaceCondition.space_uid == sp.space_uid,
                                                SpaceCondition.condition_key == "gas_dn"))
    gas.actual_value = "DN50"
    gas.remark = "Existing gas installation"
    db.flush()
    identity = gas.id
    sp.business_format = "零售-首层"
    generate_conditions(db, sp, operator="admin")
    assert gas.id == identity and gas.actual_value == "DN50"
    assert gas.remark == "Existing gas installation"
    assert gas.is_applicable is False and gas.required is False
    sp.business_format = "正餐-燃气"
    generate_conditions(db, sp, operator="admin")
    assert gas.is_applicable is True and gas.id == identity
    assert gas.required is False  # Unsigned recommendations stay optional.
    db.rollback()


@pytest.mark.parametrize("role", ["biz_leasing", "patrol", "viewer"])
def test_nonadmins_cannot_mutate_master_fields(client, admin, request, role):
    headers = request.getfixturevalue(role)
    sp = _new_space(client, admin)
    uid = sp["space_uid"]
    before = client.get(f"/api/spaces/{uid}", headers=admin).json()
    for field, value in (("area_m2", 300), ("business_format", "超市")):
        response = client.patch(f"/api/spaces/{uid}", headers=headers,
                                json={"version": sp["version"], field: value})
        assert response.status_code == 403
    response = client.post(f"/api/spaces/{uid}/code-change", headers=headers, json={
        "version": sp["version"], "space_code": "L1-SHOP-999", "leasing_code": "L998", "reason": "Test"})
    assert response.status_code == 403
    assert client.get(f"/api/spaces/{uid}", headers=admin).json() == before


def test_biz_import_rejects_format_change_but_accepts_operational_row(client, admin, biz_leasing):
    sp = _new_space(client, admin)
    data = _wb({"空间业务属性": [[sp["space_code"], "超市", "Forbidden change", "", "", ""]],
                "节点数据": [[sp["space_code"], "leasing", "ls_intent", "2026-06-01", "", "in_progress", "", ""]]})
    batch = _precheck(client, biz_leasing, data).json()
    assert batch["stats"]["errors"] == 1
    errors = client.get(f"/api/import/tasks/{batch['batch_id']}/errors", headers=admin).json()["items"]
    assert errors[0]["field"] == "business_format" and "permission" in errors[0]["reason"].lower()
    _confirm(client, admin, batch["batch_id"])
    after = client.get(f"/api/spaces/{sp['space_uid']}", headers=admin).json()
    assert after["business_format"] == sp["business_format"] and after["name"] == sp["name"]
    nodes = client.get(f"/api/spaces/{sp['space_uid']}/nodes?layer=leasing", headers=admin).json()["nodes"]
    assert next(n for n in nodes if n["node_key"] == "ls_intent")["status"] == "in_progress"


def test_unchanged_import_format_is_context_not_an_assignment(client, admin, biz_leasing, db):
    sp = _new_space(client, admin)
    data = _wb({"空间业务属性": [[sp["space_code"], sp["business_format"], "Allowed name", "", "", ""]]})
    batch = _precheck(client, biz_leasing, data).json()
    assert batch["stats"]["errors"] == 0
    stored = db.get(ImportBatch, batch["batch_id"])
    assert not stored.payload["空间业务属性"][0].get("business_format")
    _confirm(client, biz_leasing, batch["batch_id"])
    after = client.get(f"/api/spaces/{sp['space_uid']}", headers=admin).json()
    assert after["business_format"] == sp["business_format"] and after["name"] == "Allowed name"


@pytest.mark.parametrize("sheet,row", [
    ("节点数据", ["", "leasing", "ls_intent", "not-a-date", "", "in_progress", "", ""]),
    ("交付条件", ["", "power_density", "standard", "", "", "2026-02-30", "", "200", ""]),
    ("整改事项", ["", "Invalid date issue", "高", "", "invalid", "2026-06-01", "未整改", ""]),
])
def test_invalid_dates_never_enter_executable_payload(client, admin, db, sheet, row):
    sp = _new_space(client, admin)
    row = [sp["space_code"], *row[1:]]
    user = db.scalar(select(User).where(User.username == "admin"))
    result = precheck(db, parse_workbook(_wb({sheet: [row]})), user)
    assert result["errors"]
    assert result["payload"][sheet] == []


def test_clear_planned_date_remains_valid_import(client, admin, db):
    sp = _new_space(client, admin)
    row = [sp["space_code"], "leasing", "ls_intent", CLEAR, "", "", "", ""]
    user = db.scalar(select(User).where(User.username == "admin"))
    result = precheck(db, parse_workbook(_wb({"节点数据": [row]})), user)
    assert result["errors"] == []
    assert len(result["payload"]["节点数据"]) == 1


def test_new_issue_import_populates_required_fields_before_insert(client, admin):
    sp = _new_space(client, admin)
    row = [sp["space_code"], "Fire door obstruction", "高", "Inspector", "2026-04-01", "2026-04-30", "未整改", ""]
    batch = _precheck(client, admin, _wb({"整改事项": [row]})).json()
    assert batch["stats"]["errors"] == 0
    _confirm(client, admin, batch["batch_id"])
    status = client.get(f"/api/import/tasks/{batch['batch_id']}", headers=admin).json()
    assert status["status"] == "done", status
    issues = client.get(f"/api/spaces/{sp['space_uid']}/issues", headers=admin).json()["issues"]
    assert len(issues) == 1
    assert issues[0]["issue_desc"] == row[1] and issues[0]["target_close_date"] == row[5]


def test_placeholder_is_read_only_until_manager_creates_complete_node(client, admin, patrol):
    sp = _new_space(client, admin)
    url = f"/api/spaces/{sp['space_uid']}/nodes"
    nodes = client.get(url + "?layer=leasing", headers=admin).json()["nodes"]
    placeholder = next(n for n in nodes if n["node_key"] == "ls_intent")
    assert placeholder.get("exists") is False and placeholder.get("id") is None
    body = {"layer_id": "leasing", "node_key": "ls_intent", "planned_date": "2026-04-01",
            "actual_date": "2026-04-02", "status": "completed", "remark": "Initial complete record"}
    assert client.post(url, headers=patrol, json=body).status_code == 403
    response = client.post(url, headers=_editing(client, admin, sp["space_uid"]), json=body)
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "completed" and response.json()["actual_date"] == "2026-04-02"
    assert response.json()["exists"] is True and response.json()["version"] == 1


def test_legacy_batch_without_recovery_manifest_cannot_roll_back(client, admin):
    sp = _new_space(client, admin)
    batch = _precheck(client, admin, _wb({"空间业务属性": [[sp["space_code"], "", "Imported name", "", "", ""]]})).json()
    _confirm(client, admin, batch["batch_id"])
    from app.db import SessionLocal
    with SessionLocal() as db:
        db.get(ImportBatch, batch['batch_id']).rollback_manifest = None
        db.commit()
    response = client.post(f"/api/import/batches/{batch['batch_id']}/rollback", headers=admin)
    assert response.status_code == 409
    assert client.get(f"/api/spaces/{sp['space_uid']}", headers=admin).json()["name"] == "Imported name"
