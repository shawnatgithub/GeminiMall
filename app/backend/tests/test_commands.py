"""Explicit multi-record saves share one lease, transaction, and revision."""
import pytest
from sqlalchemy import select

from app.db import SessionLocal
from app.models import AuditLog, EventCursor, NodeInstance, OutboxEvent, ShopLease, ShopRevision
from test_api import _editing, _new_space


def test_multirecord_save_publishes_once_and_audits_every_record(client, admin):
    uid = _new_space(client, admin)["space_uid"]
    headers = _editing(client, admin, uid)
    response = client.post(f"/api/spaces/{uid}/commands", headers=headers, json={"operations": [
        {"action": "node_create", "body": {"layer_id": "leasing", "node_key": "ls_intent", "status": "completed"}},
        {"action": "node_create", "body": {"layer_id": "tc", "node_key": "tc_handover", "planned_date": "2026-06-01"}},
        {"action": "condition_update", "key": "power_density", "body": {"version": 1, "actual_value": "999"}},
        {"action": "issue_create", "body": {"issue_desc": "Obstruction", "risk_level": "高", "target_close_date": "2026-06-01"}},
    ]})
    assert response.status_code == 200, response.text
    assert len(response.json()["results"]) == 4
    with SessionLocal() as db:
        assert db.get(ShopRevision, ("choukai-mvp", uid)).revision == 2
        assert db.get(ShopLease, ("choukai-mvp", uid)).owner_user_id is None
        assert db.query(OutboxEvent).filter_by(space_uid=uid, kind="shop_changed").count() == 2
        for result in response.json()["results"]:
            audit = db.scalars(select(AuditLog).where(AuditLog.object_id == result["id"])
                               .order_by(AuditLog.created_at.desc())).first()
            assert audit.after["version"] == result["version"]
            assert audit.after["space_uid"] == uid
            assert audit.after["id"] == result["id"]


@pytest.mark.parametrize("failure", ["validation", "version", "permission"])
def test_late_command_failure_rolls_back_earlier_records_audits_and_release(client, admin, patrol, failure):
    uid = _new_space(client, admin)["space_uid"]
    actor = patrol if failure == "permission" else admin
    headers = _editing(client, actor, uid)
    first = {"action": "issue_create", "body": {"issue_desc": "Must roll back", "risk_level": "高", "target_close_date": "2026-06-01"}}
    if failure == "validation":
        second = {"action": "node_create", "body": {"layer_id": "tc", "node_key": "tc_handover", "planned_date": "invalid"}}
        expected = 422
    elif failure == "version":
        second = {"action": "condition_update", "key": "power_density", "body": {"version": 999, "actual_value": "900"}}
        expected = 409
    else:
        second = {"action": "condition_update", "key": "power_density", "body": {"version": 1, "standard_value": "1"}}
        expected = 403
    with SessionLocal() as db:
        audits = db.query(AuditLog).count()
        cursor = db.get(EventCursor, "choukai-mvp").cursor
    response = client.post(f"/api/spaces/{uid}/commands", headers=headers, json={"operations": [first, second]})
    assert response.status_code == expected, response.text
    assert client.get(f"/api/spaces/{uid}/issues", headers=admin).json()["issues"] == []
    with SessionLocal() as db:
        assert db.query(AuditLog).count() == audits
        assert db.get(EventCursor, "choukai-mvp").cursor == cursor
        assert db.get(ShopLease, ("choukai-mvp", uid)).owner_user_id is not None
        assert db.get(ShopRevision, ("choukai-mvp", uid)).revision == 1


def test_command_does_not_grant_layer_or_master_data_permissions(client, admin, biz_leasing):
    uid = _new_space(client, admin)["space_uid"]
    headers = _editing(client, biz_leasing, uid)
    result = client.post(f"/api/spaces/{uid}/commands", headers=headers, json={"operations": [
        {"action": "node_create", "body": {"layer_id": "tc", "node_key": "tc_handover"}}]})
    assert result.status_code == 403, result.text
    with SessionLocal() as db:
        assert db.query(NodeInstance).filter_by(space_uid=uid).count() == 0
    result = client.post(f"/api/spaces/{uid}/commands", headers=headers, json={"operations": [
        {"action": "node_create", "body": {"layer_id": "leasing", "node_key": "ls_intent", "area_m2": 999}}]})
    assert result.status_code == 403, result.text
    assert result.json()["code"] == "MASTER_DATA_FORBIDDEN"


def test_command_without_lease_is_rejected(client, admin):
    uid = _new_space(client, admin)["space_uid"]
    response = client.post(f"/api/spaces/{uid}/commands", headers=admin, json={"operations": [
        {"action": "node_create", "body": {"layer_id": "leasing", "node_key": "ls_intent"}}]})
    assert response.status_code == 409, response.text
    assert response.json()["code"] == "LEASE_REQUIRED"
