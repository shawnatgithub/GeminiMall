"""Shared-resource writes must be conditional and all-or-nothing."""
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from threading import Barrier
import uuid

import pytest
from sqlalchemy import select

from app.db import SessionLocal
from app.models import (AuditLog, ConditionCatalog, EventCursor, FormatSpecMatrix,
                        OutboxEvent, ShopLease, ShopRevision, Space, SpaceCondition)
from test_api import _editing, _new_space
from test_leases import acquire, proof


@pytest.fixture
def matrix_case():
    key = "test_" + uuid.uuid4().hex[:20]
    with SessionLocal() as db:
        db.add(ConditionCatalog(condition_key=key, condition_name="Test standard", value_type="numeric",
                                operator="NUMERIC_GTE", required_default=True))
        row = FormatSpecMatrix(business_format=key, area_min=0, area_max=200,
                               condition_key=key, standard_value="100", value_source="recommended")
        db.add(row)
        shops = [Space(space_code=f"{key}-{i}", leasing_code="L999", floor="L1",
                       business_format=key, area_m2=100) for i in range(2)]
        db.add_all(shops)
        db.flush()
        conditions = [SpaceCondition(space_uid=s.space_uid, condition_key=key, standard_value="100",
                                     actual_value="150", value_source="recommended", required=False,
                                     remark="Keep facts", planned_date=date(2026, 6, 1)) for s in shops]
        db.add_all(conditions)
        db.commit()
        yield {"key": key, "row": row.id, "uids": sorted(s.space_uid for s in shops),
               "conditions": [c.id for c in conditions]}


def signoff(client, admin, case, version=1):
    return client.put("/api/format-spec-matrix", headers=admin, json={
        "condition_keys": [case["key"]], "versions": {case["row"]: version}, "signed_by": "Manager"})


def test_matrix_signoff_rejects_busy_shop_without_any_side_effect(client, admin, matrix_case):
    case = matrix_case
    lease = acquire(client, admin, case["uids"][-1]).json()
    with SessionLocal() as db:
        before = db.query(AuditLog).count()
        cursor = db.get(EventCursor, "choukai-mvp").cursor
    result = signoff(client, admin, case)
    assert result.status_code == 409, result.text
    assert result.json()["code"] == "LEASE_BUSY"
    with SessionLocal() as db:
        assert db.get(FormatSpecMatrix, case["row"]).value_source == "recommended"
        assert all(db.get(SpaceCondition, cid).version == 1 for cid in case["conditions"])
        first = db.get(ShopLease, ("choukai-mvp", case["uids"][0]))
        assert first is None or first.owner_user_id is None
        assert db.query(AuditLog).count() == before
        assert db.get(EventCursor, "choukai-mvp").cursor == cursor
    client.post(f"/api/spaces/{case['uids'][-1]}/lease/release", headers=admin, json=proof(lease))


def test_signoff_audits_and_versions_each_cascade_and_preserves_facts(client, admin, matrix_case):
    case = matrix_case
    result = signoff(client, admin, case)
    assert result.status_code == 200, result.text
    assert result.json()["instances_updated"] == 2
    with SessionLocal() as db:
        assert db.get(FormatSpecMatrix, case["row"]).version == 2
        for cid in case["conditions"]:
            condition = db.get(SpaceCondition, cid)
            assert (condition.version, condition.required, condition.value_source) == (2, True, "business")
            assert condition.actual_value == "150" and condition.remark == "Keep facts"
            assert condition.planned_date == date(2026, 6, 1)
            assert condition.status == "就绪"
            audit = db.scalar(select(AuditLog).where(AuditLog.object_id == cid))
            assert audit.before["version"] == 1 and audit.after["version"] == 2
        for uid in case["uids"]:
            assert db.get(ShopRevision, ("choukai-mvp", uid)).revision == 1
            assert db.get(ShopLease, ("choukai-mvp", uid)).owner_user_id is None
            assert db.scalar(select(OutboxEvent).where(OutboxEvent.space_uid == uid,
                                                       OutboxEvent.kind == "shop_changed")) is not None
    assert signoff(client, admin, case).status_code == 409


def test_signoff_stale_matrix_rejects_before_cascading(client, admin, matrix_case):
    result = signoff(client, admin, matrix_case, version=999)
    assert result.status_code == 409, result.text
    assert result.json()["code"] == "VERSION_CONFLICT"
    with SessionLocal() as db:
        assert db.get(FormatSpecMatrix, matrix_case["row"]).version == 1


def test_new_shop_publishes_creation_and_initializes_collaboration(client, admin):
    uid = _new_space(client, admin)["space_uid"]
    with SessionLocal() as db:
        assert db.get(ShopLease, ("choukai-mvp", uid)) is not None
        assert db.get(ShopRevision, ("choukai-mvp", uid)).revision == 1
        event = db.scalar(select(OutboxEvent).where(OutboxEvent.space_uid == uid))
        assert event.kind == "shop_changed" and event.revision == 1
        audit = db.scalar(select(AuditLog).where(AuditLog.object_id == uid, AuditLog.action == "create"))
        assert audit.after["space_uid"] == uid and audit.after["version"] == 1


def test_same_code_allocation_has_one_winner(client, admin):
    from fastapi.testclient import TestClient
    from app.main import app
    barrier = Barrier(2)
    body = {"space_code": "B1-SHOP-998", "leasing_code": "B998", "floor": "B1",
            "svg_element_id": "B1-ZONE-CONCURRENT"}

    def create(_):
        with TestClient(app, raise_server_exceptions=False) as other:
            barrier.wait(timeout=5)
            response = other.post("/api/spaces", headers=admin, json=body)
            return response.status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(create, range(2))) == [200, 409]
    with SessionLocal() as db:
        assert db.query(Space).filter_by(space_code=body["space_code"]).count() == 1


def test_visibility_save_rejects_stale_snapshot(client, admin):
    original = client.get("/api/field-visibility", headers=admin).json()
    body = {"version": original.get("version", 0), "rules": original["rules"]}
    assert client.put("/api/field-visibility", headers=admin, json=body).status_code == 200
    result = client.put("/api/field-visibility", headers=admin, json=body)
    assert result.status_code == 409, result.text
    assert result.json()["code"] == "VERSION_CONFLICT"


@pytest.fixture
def restored_visibility(client, admin):
    from sqlalchemy import delete
    from app.models import FieldVisibility
    original = client.get('/api/field-visibility', headers=admin).json()['rules']
    try:
        yield
    finally:
        # PUT is an upsert; omitted rules would otherwise leak into later tests.
        with SessionLocal() as db:
            db.execute(delete(FieldVisibility))
            db.add_all(FieldVisibility(**rule) for rule in original)
            db.commit()


def test_visibility_read_never_pairs_old_rules_with_a_newer_version(client, admin, monkeypatch, restored_visibility):
    from app.models import User
    from app.routers.admin import get_visibility

    before = client.get('/api/field-visibility', headers=admin).json()
    rules = [{"field_name": "brand_name", "role": "viewer", "visible": False}]
    assert client.put('/api/field-visibility', headers=admin,
                      json={"version": before['version'], "rules": rules}).status_code == 200
    version = before['version'] + 1
    with SessionLocal() as db:
        user = db.scalar(select(User).where(User.username == 'admin'))
        original = db.scalars

        def interleave(statement, *args, **kwargs):
            result = original(statement, *args, **kwargs)
            rows = result.all()
            response = client.put('/api/field-visibility', headers=admin, json={
                "version": version,
                "rules": [{"field_name": "brand_name", "role": "viewer", "visible": True}]})
            assert response.status_code == 200

            class Materialized:
                def all(self):
                    return rows
            return Materialized()

        monkeypatch.setattr(db, 'scalars', interleave)
        snapshot = get_visibility(user, db)
        old = next(r for r in snapshot['rules'] if r['field_name'] == 'brand_name' and r['role'] == 'viewer')
        assert old['visible'] is False
        assert snapshot['version'] == version
    rejected = client.put('/api/field-visibility', headers=admin, json=snapshot)
    assert rejected.status_code == 409


def test_user_updates_require_current_record_version(client, admin):
    result = client.post("/api/users", headers=admin, json={"username": uuid.uuid4().hex,
        "name": "Test", "role": "viewer", "password": "Testing@2026"})
    assert result.status_code == 200
    user = result.json()
    body = {"version": user["version"], "name": "Winner"}
    assert client.patch(f"/api/users/{user['id']}", headers=admin, json=body).status_code == 200
    result = client.patch(f"/api/users/{user['id']}", headers=admin, json={**body, "name": "Stale"})
    assert result.status_code == 409, result.text
    assert result.json()["code"] == "VERSION_CONFLICT"


def test_archiving_is_versioned_and_releases_ownership(client, admin):
    shop = _new_space(client, admin)
    uid = shop["space_uid"]
    response = client.patch(f"/api/spaces/{uid}", headers=_editing(client, admin, uid),
                            json={"version": 1, "status": "archived"})
    assert response.status_code == 200, response.text
    with SessionLocal() as db:
        assert db.get(Space, uid).status == "archived"
        assert db.get(ShopLease, ("choukai-mvp", uid)).owner_user_id is None
        audit = db.scalar(select(AuditLog).where(AuditLog.object_id == uid, AuditLog.action == "update"))
        assert audit.before["status"] == "active" and audit.after["status"] == "archived"
        assert audit.after["version"] == 2
