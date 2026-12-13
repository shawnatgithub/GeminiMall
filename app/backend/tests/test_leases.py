"""Shop-wide ownership, fencing, and transactional publication contracts."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from threading import Barrier
import uuid

import pytest
from fastapi import HTTPException
from sqlalchemy import select, text

from app.audit import write_audit
from app.common import bump_version
from app.db import SessionLocal
from app.models import (EventCursor, NodeInstance, OutboxEvent, RectificationIssue,
                        ShopLease, ShopRevision, Space, User)
from test_api import _new_space


def acquire(client, headers, uid, session=None):
    return client.post(f"/api/spaces/{uid}/lease/acquire", headers=headers,
                       json={"edit_session_id": session or str(uuid.uuid4())})


def proof(lease):
    return {k: lease[k] for k in ("edit_session_id", "token", "generation")}


def expire(uid):
    with SessionLocal() as db:
        lease = db.scalar(select(ShopLease).where(ShopLease.space_uid == uid))
        lease.expires_at = datetime(2000, 1, 1, tzinfo=timezone.utc)
        db.commit()


def test_viewing_does_not_allocate_a_lease(client, admin, viewer):
    shop = _new_space(client, admin)
    uid = shop["space_uid"]
    with SessionLocal() as db:
        before = db.query(ShopLease).count()
    response = client.get(f"/api/spaces/{uid}/lease", headers=viewer)
    assert response.status_code == 200, response.text
    assert response.json()["busy"] is False
    with SessionLocal() as db:
        assert db.query(ShopLease).count() == before


def test_same_shop_is_exclusive_between_users_and_tabs(client, admin, patrol, viewer):
    uid = _new_space(client, admin)["space_uid"]
    first = acquire(client, admin, uid)
    assert first.status_code == 200, first.text
    lease = first.json()
    assert lease["generation"] == 1 and len(lease["token"]) >= 32
    for actor in (admin, patrol):
        result = acquire(client, actor, uid)
        assert result.status_code == 409, result.text
        assert result.json()["code"] == "LEASE_BUSY"
        assert result.json()["details"]["owner"]["username"] == "admin"
    visible = client.get(f"/api/spaces/{uid}/lease", headers=viewer).json()
    assert visible["busy"] is True
    assert not {"token", "token_hash", "edit_session_id"}.intersection(visible)
    assert acquire(client, viewer, uid).status_code == 403
    with SessionLocal() as db:
        stored = db.get(ShopLease, ("choukai-mvp", uid))
        assert stored.token_hash != lease["token"]
        events = db.scalars(select(OutboxEvent).where(OutboxEvent.space_uid == uid)).all()
        assert sorted(event.kind for event in events) == ["lease_acquired", "shop_changed"]
        assert lease["token"] not in str([event.payload for event in events])


def test_different_shops_have_independent_ownership(client, admin, patrol):
    one = _new_space(client, admin)["space_uid"]
    two = _new_space(client, admin)["space_uid"]
    assert acquire(client, admin, one).status_code == 200
    assert acquire(client, patrol, two).status_code == 200


def test_expiry_reclaims_with_a_new_fence_and_rejects_old_proof(client, admin, patrol):
    uid = _new_space(client, admin)["space_uid"]
    first = acquire(client, admin, uid)
    assert first.status_code == 200, first.text
    old = first.json()
    expire(uid)
    second = acquire(client, patrol, uid)
    assert second.status_code == 200, second.text
    new = second.json()
    assert new["generation"] == old["generation"] + 1
    for action in ("renew", "release"):
        stale = client.post(f"/api/spaces/{uid}/lease/{action}", headers=admin, json=proof(old))
        assert stale.status_code == 409
        assert stale.json()["code"] == "LEASE_LOST"
    renewed = client.post(f"/api/spaces/{uid}/lease/renew", headers=patrol, json=proof(new))
    assert renewed.status_code == 200, renewed.text
    released = client.post(f"/api/spaces/{uid}/lease/release", headers=patrol, json=proof(new))
    assert released.status_code == 200, released.text
    assert client.get(f"/api/spaces/{uid}/lease", headers=admin).json()["busy"] is False


@pytest.mark.parametrize("field,value", [("token", "wrong"), ("edit_session_id", "another-tab"), ("generation", 99)])
def test_renew_requires_the_complete_proof(client, admin, field, value):
    uid = _new_space(client, admin)["space_uid"]
    response = acquire(client, admin, uid)
    assert response.status_code == 200, response.text
    body = proof(response.json())
    body[field] = value
    result = client.post(f"/api/spaces/{uid}/lease/renew", headers=admin, json=body)
    assert result.status_code == 409


def test_expired_owner_cannot_renew_without_reacquiring(client, admin):
    uid = _new_space(client, admin)["space_uid"]
    response = acquire(client, admin, uid)
    assert response.status_code == 200, response.text
    expire(uid)
    result = client.post(f"/api/spaces/{uid}/lease/renew", headers=admin, json=proof(response.json()))
    assert result.status_code == 409


def test_mutation_data_audit_revision_event_and_release_are_atomic(client, admin):
    from app.collaboration import begin_shop_mutation, finish_shop_mutations
    uid = _new_space(client, admin)["space_uid"]
    response = acquire(client, admin, uid)
    assert response.status_code == 200, response.text
    credentials = proof(response.json())
    with SessionLocal() as db:
        user = db.scalar(select(User).where(User.username == "admin"))
        before_cursor = db.get(EventCursor, user.project_id).cursor
        begin_shop_mutation(db, user, uid, credentials)
        shop = db.get(Space, uid)
        shop.name = "Atomic winner"
        bump_version(shop, user.username)
        write_audit(db, object_type="space", object_id=uid, action="update", operator=user.username,
                    after={"name": shop.name, "version": shop.version})
        finish_shop_mutations(db, user, [uid])
        db.rollback()
    with SessionLocal() as db:
        assert db.get(Space, uid).name != "Atomic winner"
        assert db.get(ShopLease, ("choukai-mvp", uid)).owner_user_id is not None
        assert db.get(ShopRevision, ("choukai-mvp", uid)).revision == 1
        assert db.get(EventCursor, "choukai-mvp").cursor == before_cursor
        assert db.scalar(text("SELECT count(*) FROM audit_logs WHERE object_id=:uid AND action='update'"), {"uid": uid}) == 0
        user = db.scalar(select(User).where(User.username == "admin"))
        begin_shop_mutation(db, user, uid, credentials)
        shop = db.get(Space, uid)
        shop.name = "Atomic winner"
        bump_version(shop, user.username)
        write_audit(db, object_type="space", object_id=uid, action="update", operator=user.username,
                    after={"name": shop.name, "version": shop.version})
        finish_shop_mutations(db, user, [uid])
        db.commit()
    with SessionLocal() as db:
        assert db.get(Space, uid).name == "Atomic winner"
        assert db.get(ShopRevision, ("choukai-mvp", uid)).revision == 2
        assert db.get(ShopLease, ("choukai-mvp", uid)).owner_user_id is None
        event = db.get(OutboxEvent, ("choukai-mvp", before_cursor + 1))
        assert (event.kind, event.space_uid, event.revision) == ("shop_changed", uid, 2)
        assert db.get(EventCursor, "choukai-mvp").data_revision >= 1
        assert db.scalar(text("SELECT count(*) FROM audit_logs WHERE object_id=:uid AND action='update'"), {"uid": uid}) == 1


def test_acquisition_has_one_winner_on_independent_connections(client, admin):
    from app.collaboration import acquire_lease
    uid = _new_space(client, admin)["space_uid"]
    barrier = Barrier(2)

    def compete(session_id):
        with SessionLocal() as db:
            user = db.scalar(select(User).where(User.username == "admin"))
            barrier.wait(timeout=5)
            try:
                result = acquire_lease(db, user, uid, session_id)
                db.commit()
                return result["generation"]
            except HTTPException as exc:
                db.rollback()
                return exc.detail["code"]

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(compete, ["concurrent-tab-a", "concurrent-tab-b"]))
    assert outcomes.count(1) == 1
    assert outcomes.count("LEASE_BUSY") == 1


def test_proof_is_bound_to_authenticated_owner(client, admin, patrol):
    uid = _new_space(client, admin)["space_uid"]
    response = acquire(client, admin, uid)
    assert response.status_code == 200, response.text
    result = client.post(f"/api/spaces/{uid}/lease/renew", headers=patrol, json=proof(response.json()))
    assert result.status_code == 409


def test_timezone_serialization_preserves_the_expiry_instant():
    from app.collaboration import _iso
    local_expiry = datetime(2026, 6, 1, 18, 0, tzinfo=timezone(timedelta(hours=8)))
    assert _iso(local_expiry) == "2026-06-01T10:00:00+00:00"


@pytest.mark.parametrize("action", ["shop", "archive", "code", "node_create", "node_update", "node_delete",
                                     "condition_create", "condition_update", "issue_create", "issue_update"])
def test_manual_write_paths_require_ownership(client, admin, action):
    uid = _new_space(client, admin)["space_uid"]
    with SessionLocal() as db:
        db.add(NodeInstance(space_uid=uid, layer_id="leasing", node_key="ls_intent"))
        issue = RectificationIssue(space_uid=uid, issue_desc="Existing issue", risk_level="高",
                                   target_close_date=datetime(2026, 12, 1).date())
        db.add(issue)
        db.commit()
        issue_id = issue.id
        before_audits = db.scalar(text("SELECT count(*) FROM audit_logs"))
    cases = {
        "shop": ("PATCH", "", {"version": 1, "name": "Must not save"}),
        "archive": ("PATCH", "", {"version": 1, "status": "archived"}),
        "code": ("POST", "/code-change", {"version": 1, "space_code": "L1-SHOP-998", "leasing_code": "L998", "reason": "Test"}),
        "node_create": ("POST", "/nodes", {"layer_id": "leasing", "node_key": "ls_location"}),
        "node_update": ("PATCH", "/nodes/ls_intent", {"version": 1, "status": "completed"}),
        "node_delete": ("DELETE", "/nodes/ls_intent?version=1&layer=leasing", None),
        "condition_create": ("POST", "/conditions", {"condition_key": "gas_dn", "planned_date": "2026-12-01"}),
        "condition_update": ("PATCH", "/conditions/power_density", {"version": 1, "actual_value": "200"}),
        "issue_create": ("POST", "/issues", {"issue_desc": "New issue", "risk_level": "高", "target_close_date": "2026-12-01"}),
        "issue_update": ("PATCH", f"/issues/{issue_id}", {"version": 1, "status": "已销项"}),
    }
    method, path, body = cases[action]
    result = client.request(method, f"/api/spaces/{uid}{path}", headers=admin, json=body)
    assert result.status_code == 409, result.text
    assert result.json()["code"] == "LEASE_REQUIRED"
    with SessionLocal() as db:
        assert db.get(Space, uid).version == 1
        assert db.scalar(text("SELECT count(*) FROM audit_logs")) == before_audits


def test_api_save_releases_lease_and_publishes_the_shop_revision(client, admin):
    uid = _new_space(client, admin)["space_uid"]
    response = acquire(client, admin, uid)
    assert response.status_code == 200, response.text
    credentials = response.json()
    headers = {**admin, "X-Edit-Session": credentials["edit_session_id"],
               "X-Lease-Token": credentials["token"], "X-Lease-Generation": str(credentials["generation"])}
    saved = client.patch(f"/api/spaces/{uid}", headers=headers, json={"version": 1, "name": "Saved"})
    assert saved.status_code == 200, saved.text
    assert client.get(f"/api/spaces/{uid}/lease", headers=admin).json()["busy"] is False
    again = client.patch(f"/api/spaces/{uid}", headers=headers, json={"version": 2, "name": "Stale repeat"})
    assert again.status_code == 409
    with SessionLocal() as db:
        assert db.get(ShopRevision, ("choukai-mvp", uid)).revision == 2
        assert db.get(Space, uid).name == "Saved"


def test_mutation_rejects_missing_or_stale_ownership(client, admin):
    from app.collaboration import begin_shop_mutation
    uid = _new_space(client, admin)["space_uid"]
    acquired = acquire(client, admin, uid)
    assert acquired.status_code == 200, acquired.text
    expired = proof(acquired.json())
    expire(uid)
    for credentials in ({}, expired):
        with SessionLocal() as db:
            user = db.scalar(select(User).where(User.username == "admin"))
            with pytest.raises(HTTPException) as error:
                begin_shop_mutation(db, user, uid, credentials)
            assert error.value.status_code == 409
