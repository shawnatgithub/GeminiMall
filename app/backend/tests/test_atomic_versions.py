"""Lost-update regressions using independent database sessions."""
from datetime import date

import pytest
from sqlalchemy import select
from sqlalchemy.orm.exc import StaleDataError

from app.audit import write_audit
from app.common import bump_version, check_version
from app.db import SessionLocal
from app.models import AuditLog, NodeInstance, RectificationIssue, Space, SpaceCondition


@pytest.fixture(params=[Space, NodeInstance, SpaceCondition, RectificationIssue])
def persisted_record(request):
    with SessionLocal() as db:
        shop = Space(space_code=f"test-{request.param.__name__}", leasing_code="L999", floor="L1")
        db.add(shop)
        db.flush()
        model = request.param
        if model is Space:
            obj, field = shop, "name"
        elif model is NodeInstance:
            obj = NodeInstance(space_uid=shop.space_uid, layer_id="leasing", node_key="ls_intent")
            field = "remark"
        elif model is SpaceCondition:
            obj = SpaceCondition(space_uid=shop.space_uid, condition_key="power_density")
            field = "remark"
        else:
            obj = RectificationIssue(space_uid=shop.space_uid, issue_desc="initial", risk_level="高",
                                     target_close_date=date(2026, 12, 1))
            field = "issue_desc"
        db.add(obj)
        db.commit()
        key = obj.space_uid if model is Space else obj.id
    yield model, key, field
    with SessionLocal() as db:
        obj = db.get(model, key)
        if obj is not None and model is not Space:
            db.delete(obj)
            # SessionLocal disables autoflush and no ORM relationship orders
            # these deletes, so flush the child row out before deleting the
            # parent Space; one flush would name-sort Space first and violate
            # the space_conditions FK on PostgreSQL.
            db.flush()
        parent = db.get(Space, shop.space_uid)
        if parent is not None:
            db.delete(parent)
        db.commit()


def test_stale_update_rolls_back_data_and_audit(persisted_record):
    model, key, field = persisted_record
    with SessionLocal() as first, SessionLocal() as second:
        winner, stale = first.get(model, key), second.get(model, key)
        # Both requests pass the existing application-level check before either commits.
        check_version(winner, 1, [field])
        check_version(stale, 1, [field])
        setattr(winner, field, "winner")
        bump_version(winner, "first")
        first.commit()
        setattr(stale, field, "stale")
        bump_version(stale, "second")
        write_audit(second, object_type="concurrency_test", object_id=key,
                    action="update", operator="second", after={field: "stale"})
        with pytest.raises(StaleDataError):
            second.commit()
        second.rollback()
    with SessionLocal() as verify:
        saved = verify.get(model, key)
        assert getattr(saved, field) == "winner"
        assert saved.version == 2
        assert verify.scalar(select(AuditLog).where(
            AuditLog.object_type == "concurrency_test", AuditLog.object_id == key)) is None


def test_stale_delete_cannot_remove_a_later_update(persisted_record):
    model, key, field = persisted_record
    with SessionLocal() as first, SessionLocal() as second:
        winner, stale = first.get(model, key), second.get(model, key)
        setattr(winner, field, "winner")
        bump_version(winner, "first")
        first.commit()
        second.delete(stale)
        with pytest.raises(StaleDataError):
            second.commit()
        second.rollback()
    with SessionLocal() as verify:
        assert getattr(verify.get(model, key), field) == "winner"


def test_racing_api_write_returns_actionable_conflict(client, admin, monkeypatch):
    from app.routers import spaces
    from test_api import _editing, _new_space

    shop = _new_space(client, admin)
    original_check = spaces.check_version

    def commit_other_writer(obj, version, fields):
        original_check(obj, version, fields)
        with SessionLocal() as other:
            current = other.get(Space, obj.space_uid)
            current.name = "Concurrent winner"
            bump_version(current, "other")
            other.commit()

    monkeypatch.setattr(spaces, "check_version", commit_other_writer)
    result = client.patch(f"/api/spaces/{shop['space_uid']}",
                              headers=_editing(client, admin, shop["space_uid"]),
                          json={"version": 1, "name": "Losing writer"})
    assert result.status_code == 409, result.text
    assert result.json()["code"] == "VERSION_CONFLICT"
    assert result.json()["details"]["current_version"] == 2
    assert result.json()["details"]["latest"]["name"] == "Concurrent winner"
    with SessionLocal() as db:
        assert db.scalar(select(AuditLog).where(
            AuditLog.object_id == shop["space_uid"], AuditLog.action == "update")) is None
