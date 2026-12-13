"""Durable, commit-ordered event replay with bounded connections and retention."""
from __future__ import annotations

import asyncio
import json
import logging
from datetime import timedelta

from fastapi import HTTPException
from sqlalchemy import delete, func, select, update
from starlette.concurrency import run_in_threadpool

from .collaboration import _iso, database_now
from .db import SessionLocal
from .models import EventCursor, OutboxEvent, ShopLease, ShopRevision, Space, User
from .security import authenticated_user

log = logging.getLogger('choukai.events')


def cursor_state(db, project_id):
    row = db.execute(select(EventCursor.cursor, EventCursor.data_revision, EventCursor.replay_floor)
                     .where(EventCursor.project_id == project_id)).first()
    return {'cursor': row[0], 'data_revision': row[1], 'replay_floor': row[2]} if row else {
        'cursor': 0, 'data_revision': 0, 'replay_floor': 0}


def public_event(row):
    # Never serialize arbitrary outbox payloads or editing credentials.
    payload = {}
    if row.kind in ('lease_acquired', 'lease_renewed'):
        payload = {k: row.payload.get(k) for k in ('busy', 'owner', 'generation', 'expires_at', 'server_time')}
        owner = payload.get('owner')
        payload['owner'] = {k: owner.get(k) for k in ('username', 'name')} if isinstance(owner, dict) else None
    return {'cursor': row.cursor, 'kind': row.kind, 'space_uid': row.space_uid,
            'revision': row.revision, 'payload': payload}


def event_batch(db, project_id, after, limit=200):
    head = cursor_state(db, project_id)
    result = {**head, 'resync': after < head['replay_floor'] or after > head['cursor'], 'events': []}
    if result['resync']:
        return result
    rows = db.scalars(select(OutboxEvent).where(OutboxEvent.project_id == project_id,
        OutboxEvent.cursor > after, OutboxEvent.cursor <= head['cursor'])
        .order_by(OutboxEvent.cursor).limit(limit)).all()
    # Retention may race the read. A missing prefix requires a fresh snapshot.
    if (after < head['cursor'] and not rows) or any(r.cursor != after + i + 1 for i, r in enumerate(rows)):
        result['resync'] = True
    else:
        result['events'] = [public_event(r) for r in rows]
        now = database_now(db).isoformat()
        for event in result['events']:
            if event['kind'] in ('lease_acquired', 'lease_renewed'):
                event['payload']['server_time'] = now
    return result


def snapshot(db, user, layer, floor):
    from .routers.mapstate import compute_map
    # This is a conservative replay floor, read BEFORE all snapshot data.
    # Concurrent commits may already be reflected below and will replay as
    # harmless duplicates; no commit can fall between the snapshot and stream.
    head = cursor_state(db, user.project_id)
    now = database_now(db)
    revisions = dict(db.execute(select(ShopRevision.space_uid, ShopRevision.revision)
        .where(ShopRevision.project_id == user.project_id)).all())
    leases = {}
    rows = db.execute(select(ShopLease, User).join(User, User.id == ShopLease.owner_user_id)
        .join(Space, Space.space_uid == ShopLease.space_uid).where(
            ShopLease.project_id == user.project_id, ShopLease.expires_at > now, Space.status == 'active')).all()
    for lease, owner in rows:
        leases[lease.space_uid] = {'busy': True, 'owner': {'username': owner.username, 'name': owner.name},
            'generation': lease.generation, 'expires_at': _iso(lease.expires_at), 'server_time': now.isoformat()}
    return {**head, 'server_time': now.isoformat(), 'revisions': revisions, 'leases': leases,
            'map': compute_map(db, layer, floor, user.role, user.project_id)}


def read_for_stream(request, creds, after):
    # Authentication and account/password gating are rechecked on every poll.
    # No DB connection or transaction remains open while waiting for a browser.
    with SessionLocal() as db:
        user = authenticated_user(request, creds, db)
        return event_batch(db, user.project_id, after)


def frame(event, data, cursor=None):
    prefix = f'id: {cursor}\n' if cursor is not None else ''
    return prefix + f'event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n'


async def stream_events(request, creds, after):
    heartbeat = 0
    while not await request.is_disconnected():
        try:
            batch = await run_in_threadpool(read_for_stream, request, creds, after)
        except HTTPException:
            yield frame('auth_required', {'message': 'Revalidate authentication'})
            return
        if batch['resync']:
            yield frame('resync', {'message': 'Replay cursor expired; reload snapshot'})
            return
        for event in batch['events']:
            after = event['cursor']
            yield frame('change', event, after)
        if not heartbeat % 15:
            yield ': heartbeat\n\n'
        heartbeat += 1
        if len(batch['events']) < 200:
            await asyncio.sleep(1)


def prune_events(db, project_id):
    head = db.scalar(update(EventCursor).where(EventCursor.project_id == project_id)
                     .values(cursor=EventCursor.cursor).returning(EventCursor.cursor))
    if head is None:
        return
    earliest = db.scalar(select(func.min(OutboxEvent.cursor)).where(
        OutboxEvent.project_id == project_id, OutboxEvent.created_at >= database_now(db) - timedelta(days=7)))
    floor = earliest - 1 if earliest is not None else head
    db.execute(delete(OutboxEvent).where(OutboxEvent.project_id == project_id, OutboxEvent.cursor <= floor))
    db.execute(update(EventCursor).where(EventCursor.project_id == project_id)
               .values(replay_floor=floor))


def prune_all():
    with SessionLocal() as db:
        projects = db.scalars(select(EventCursor.project_id)).all()
    for project in projects:
        with SessionLocal() as db:
            prune_events(db, project)
            db.commit()


async def retention_loop():
    while True:
        try:
            await run_in_threadpool(prune_all)
        except Exception:
            log.exception('Event retention failed')
        await asyncio.sleep(3600)
