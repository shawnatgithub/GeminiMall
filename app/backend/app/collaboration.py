"""Database-backed ownership and atomic publication; callers own the transaction."""
from __future__ import annotations

import hashlib
import secrets
from datetime import timedelta, timezone

from fastapi import HTTPException
from sqlalchemy import DateTime, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from .models import EventCursor, OutboxEvent, ProjectResource, ShopLease, ShopRevision, Space, User
from .security import WRITE_ROLES

LEASE_SECONDS = 60
RENEW_SECONDS = 20


def _error(code, message, details=None):
    return HTTPException(409, detail={"code": code, "message": message, "details": details})


def database_now(db: Session):
    expression = func.clock_timestamp() if db.bind.dialect.name == "postgresql" else func.current_timestamp(type_=DateTime())
    value = db.scalar(select(expression))
    return _utc(value)


def _clock(db):
    return func.clock_timestamp() if db.bind.dialect.name == "postgresql" else func.current_timestamp()


def _expiry(db):
    if db.bind.dialect.name == "postgresql":
        return func.clock_timestamp() + timedelta(seconds=LEASE_SECONDS)
    return func.datetime("now", f"+{LEASE_SECONDS} seconds", type_=DateTime())


def _insert_missing(db, model, **values):
    insert = pg_insert if db.bind.dialect.name == "postgresql" else sqlite_insert
    db.execute(insert(model).values(**values).on_conflict_do_nothing())


def resource_version(db, project_id, resource):
    return db.scalar(select(ProjectResource.version).where(
        ProjectResource.project_id == project_id, ProjectResource.resource == resource)) or 0


def lock_project_resource(db, project_id, resource, expected=None):
    # Lock order: project resources, sorted shops, then event cursor. Never use
    # the event counter as a configuration lock: that inverts ordinary saves.
    _insert_missing(db, ProjectResource, project_id=project_id, resource=resource)
    version = db.scalar(update(ProjectResource).where(
        ProjectResource.project_id == project_id, ProjectResource.resource == resource,
    ).values(version=ProjectResource.version).returning(ProjectResource.version))
    if expected is not None and version != expected:
        raise _error("VERSION_CONFLICT", "Shared configuration changed; reload before saving",
                     {"current_version": version})
    return version


def advance_project_resource(db, project_id, resource):
    return db.scalar(update(ProjectResource).where(
        ProjectResource.project_id == project_id, ProjectResource.resource == resource,
    ).values(version=ProjectResource.version + 1).returning(ProjectResource.version))


def initialize_shop(db, shop):
    for model in (ShopLease, ShopRevision):
        _insert_missing(db, model, project_id=shop.project_id, space_uid=shop.space_uid)


def _shop(db, user, uid):
    shop = db.get(Space, uid)
    if shop is None or shop.project_id != user.project_id or shop.status != "active":
        raise HTTPException(404, detail={"code": "SPACE_NOT_FOUND", "message": "Shop not found or archived"})
    return shop


def _writer(user):
    if user.status != "active" or user.role not in WRITE_ROLES or (user.role != "admin" and not user.managed_layers):
        raise HTTPException(403, detail={"code": "FORBIDDEN", "message": "Editing permission required"})


def _key(user, uid):
    return (ShopLease.project_id == user.project_id, ShopLease.space_uid == uid)


def _utc(value):
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def _iso(value):
    return _utc(value).isoformat() if value is not None else None


def lease_status(db, user, uid):
    _shop(db, user, uid)
    lease = db.get(ShopLease, (user.project_id, uid), populate_existing=True)
    now = database_now(db)
    busy = bool(lease and lease.owner_user_id and lease.expires_at
                and _utc(lease.expires_at) > now)
    owner = db.get(User, lease.owner_user_id) if busy else None
    return {"space_uid": uid, "busy": busy,
            "owner": {"username": owner.username, "name": owner.name} if owner else None,
            "generation": lease.generation if lease else 0,
            "expires_at": _iso(lease.expires_at) if busy else None,
            "server_time": now.isoformat(), "renew_after_seconds": RENEW_SECONDS}


def publish_event(db, project_id, kind, uid=None, revision=None, payload=None, *, data_changed=False):
    # Allocate from a transactional counter, not a sequence: this row remains locked
    # until commit, so a higher cursor can never become visible before a lower one.
    _insert_missing(db, EventCursor, project_id=project_id)
    cursor = db.scalar(update(EventCursor).where(EventCursor.project_id == project_id).values(
        cursor=EventCursor.cursor + 1,
        data_revision=EventCursor.data_revision + (1 if data_changed else 0),
    ).returning(EventCursor.cursor))
    db.add(OutboxEvent(project_id=project_id, cursor=cursor, kind=kind, space_uid=uid,
                       revision=revision, payload=payload or {}, created_at=database_now(db)))
    return cursor


def acquire_lease(db, user, uid, edit_session_id, *, notify=True):
    _writer(user)
    shop = _shop(db, user, uid)
    initialize_shop(db, shop)
    token = secrets.token_urlsafe(32)
    result = db.execute(update(ShopLease).where(*_key(user, uid), or_(
        ShopLease.owner_user_id.is_(None), ShopLease.expires_at <= _clock(db),
    )).values(owner_user_id=user.id, edit_session_id=edit_session_id,
              token_hash=hashlib.sha256(token.encode()).hexdigest(),
              generation=ShopLease.generation + 1, expires_at=_expiry(db)))
    if result.rowcount != 1:
        raise _error("LEASE_BUSY", "Another editor owns this shop", lease_status(db, user, uid))
    state = lease_status(db, user, uid)
    if notify:
        publish_event(db, user.project_id, "lease_acquired", uid, payload=state)
    revision = db.get(ShopRevision, (user.project_id, uid)).revision
    return {**state, "edit_session_id": edit_session_id, "token": token, "revision": revision}


def _proof(user, uid, credentials):
    if not credentials or not all(credentials.get(k) for k in ("edit_session_id", "token", "generation")):
        raise _error("LEASE_REQUIRED", "Start editing to acquire shop ownership")
    return (*_key(user, uid), ShopLease.owner_user_id == user.id,
            ShopLease.edit_session_id == credentials["edit_session_id"],
            ShopLease.generation == credentials["generation"],
            ShopLease.token_hash == hashlib.sha256(credentials["token"].encode()).hexdigest())


def require_lease(db, user, uid, credentials):
    _writer(user)
    # The conditional UPDATE locks this resource against renewal/reclamation until
    # the business transaction commits. PostgreSQL rechecks after a contending wait.
    result = db.execute(update(ShopLease).where(*_proof(user, uid, credentials),
        ShopLease.expires_at > _clock(db)).values(generation=ShopLease.generation))
    if result.rowcount != 1:
        raise _error("LEASE_LOST", "Editing ownership expired or changed; reacquire and reconcile")


def renew_lease(db, user, uid, credentials):
    _shop(db, user, uid)
    require_lease(db, user, uid, credentials)
    db.execute(update(ShopLease).where(*_proof(user, uid, credentials)).values(expires_at=_expiry(db)))
    state = lease_status(db, user, uid)
    publish_event(db, user.project_id, "lease_renewed", uid, payload=state)
    return state


def _clear_lease(db, user, uid):
    db.execute(update(ShopLease).where(*_key(user, uid)).values(
        owner_user_id=None, edit_session_id=None, token_hash=None, expires_at=None))


def release_lease(db, user, uid, credentials):
    _writer(user)
    result = db.execute(update(ShopLease).where(*_proof(user, uid, credentials)).values(
        owner_user_id=None, edit_session_id=None, token_hash=None, expires_at=None))
    if result.rowcount != 1:
        raise _error("LEASE_LOST", "Editing ownership already changed")
    publish_event(db, user.project_id, "lease_released", uid)
    return {"ok": True}


def begin_ui_mutation(db, user, uid, request):
    try:
        generation = int(request.headers.get("X-Lease-Generation", "0"))
    except ValueError:
        raise _error("LEASE_REQUIRED", "A valid editing fence is required")
    begin_shop_mutation(db, user, uid, {
        "edit_session_id": request.headers.get("X-Edit-Session"),
        "token": request.headers.get("X-Lease-Token"), "generation": generation,
    })


def begin_shop_mutation(db, user, uid, credentials):
    require_lease(db, user, uid, credentials)
    _shop(db, user, uid)
    db.info.setdefault("shop_mutations", {})[(user.project_id, uid)] = dict(credentials)


def reserve_shops(db, user, uids):
    """Reserve an entire command in sorted order; callers must roll back on failure."""
    ordered = sorted(set(uids))
    session_id = "command-" + secrets.token_hex(16)
    for uid in ordered:
        lease = acquire_lease(db, user, uid, session_id, notify=False)
        begin_shop_mutation(db, user, uid, lease)
    return ordered


def publish_shop_change(db, project_id, uid):
    revision = db.scalar(update(ShopRevision).where(
        ShopRevision.project_id == project_id, ShopRevision.space_uid == uid,
    ).values(revision=ShopRevision.revision + 1).returning(ShopRevision.revision))
    if revision is None:
        raise RuntimeError("Shop revision missing; transaction cannot be published")
    publish_event(db, project_id, "shop_changed", uid, revision, data_changed=True)


def finish_shop_mutations(db, user, uids):
    reservations = db.info.get("shop_mutations", {})
    ordered = sorted(set(uids))
    for uid in ordered:
        credentials = reservations.get((user.project_id, uid))
        require_lease(db, user, uid, credentials)
    db.flush()
    for uid in ordered:
        _clear_lease(db, user, uid)
    # All resource locks are held before touching the commit-order counter.
    for uid in ordered:
        publish_shop_change(db, user.project_id, uid)
    db.flush()
    for uid in ordered:
        reservations.pop((user.project_id, uid), None)
