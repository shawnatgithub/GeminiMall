"""Durable synchronization must not depend on in-process cache invalidation."""
import asyncio
from datetime import timedelta

from sqlalchemy import select
from starlette.requests import Request
from fastapi.security import HTTPAuthorizationCredentials

from app.collaboration import database_now, publish_event
from app.db import SessionLocal
from app.models import EventCursor, OutboxEvent, Space, User
from test_api import _new_space, _editing


def test_snapshot_is_authenticated_and_contains_replay_floor(client, admin):
    assert client.get('/api/collaboration/snapshot').status_code == 401
    shop = _new_space(client, admin)
    result = client.get('/api/collaboration/snapshot', headers=admin, params={'layer': 'tc', 'floor': 'L1'})
    assert result.status_code == 200, result.text
    data = result.json()
    assert data['cursor'] > 0 and data['data_revision'] > 0
    assert data['revisions'][shop['space_uid']] == 1
    assert any(row['space_uid'] == shop['space_uid'] for row in data['map']['items'])
    assert 'token' not in str(data)


def test_revision_invalidates_map_cache_without_process_bump(client, admin):
    shop = _new_space(client, admin)
    query = {'layer': 'tc', 'floor': 'L1'}
    first = client.get('/api/map/state', headers=admin, params=query).json()
    with SessionLocal() as db:
        row = db.get(Space, shop['space_uid'])
        row.name = 'Committed in another worker'
        row.version += 1
        publish_event(db, row.project_id, 'shop_changed', row.space_uid, data_changed=True)
        db.commit()
    second = client.get('/api/map/state', headers=admin, params=query).json()
    current = next(i for i in second['items'] if i['space_uid'] == shop['space_uid'])
    assert current['name'] == 'Committed in another worker'
    assert second['data_revision'] > first['data_revision']


def test_replay_is_ordered_and_does_not_publish_tokens_or_arbitrary_payloads(client, admin):
    from app.events import event_batch
    shop = _new_space(client, admin)
    snap = client.get('/api/collaboration/snapshot', headers=admin).json()
    headers = _editing(client, admin, shop['space_uid'])
    assert client.patch(f"/api/spaces/{shop['space_uid']}", headers=headers,
                        json={'version': 1, 'name': 'Confidential brand'}).status_code == 200
    with SessionLocal() as db:
        publish_event(db, 'choukai-mvp', 'shop_changed', shop['space_uid'], payload={'token': 'never-send', 'name': 'Private'}, data_changed=True)
        db.commit()
        batch = event_batch(db, 'choukai-mvp', snap['cursor'])
    events = batch['events']
    assert [e['kind'] for e in events] == ['lease_acquired', 'shop_changed', 'shop_changed']
    assert [e['cursor'] for e in events] == sorted(e['cursor'] for e in events)
    assert not any(text in str(events) for text in ('never-send', 'Private', 'Confidential brand', 'token_hash', 'edit_session_id'))
    with SessionLocal() as db:
        assert event_batch(db, 'choukai-mvp', events[-1]['cursor'])['events'] == []


def test_expired_or_future_cursor_requires_snapshot_and_retains_seven_days(client, admin):
    from app.events import event_batch, prune_events
    with SessionLocal() as db:
        project = 'isolated-event-retention'
        old = publish_event(db, project, 'shop_changed')
        db.flush()
        row = db.get(OutboxEvent, (project, old))
        row.created_at = database_now(db) - timedelta(days=8)
        recent = publish_event(db, project, 'shop_changed')
        db.commit()
        prune_events(db, project); db.commit()
        assert db.get(OutboxEvent, (project, old)) is None
        assert db.get(OutboxEvent, (project, recent)) is not None
        assert event_batch(db, project, 0)['resync'] is True
        assert event_batch(db, project, old)['events'][0]['cursor'] == recent
        assert event_batch(db, project, recent + 100)['resync'] is True


def test_rolled_back_event_never_reaches_replay(client, admin):
    from app.events import event_batch
    with SessionLocal() as db:
        initial = db.get(EventCursor, 'choukai-mvp').cursor
        publish_event(db, 'choukai-mvp', 'shop_changed', 'rolled-back')
        db.flush(); db.rollback()
        batch = event_batch(db, 'choukai-mvp', initial)
        assert batch['events'] == [] and batch['cursor'] == initial


def test_stream_frames_replay_and_rechecks_authentication(client, admin):
    from app.events import stream_events
    from app.security import decode_token, revoke_token
    token = admin['Authorization'].split(' ', 1)[1]
    creds = HTTPAuthorizationCredentials(scheme='Bearer', credentials=token)
    async def receive():
        await asyncio.sleep(10)
        return {'type': 'http.disconnect'}

    request = Request({'type': 'http', 'method': 'GET', 'path': '/api/collaboration/events', 'headers': []}, receive)
    with SessionLocal() as db:
        cursor = db.get(EventCursor, 'choukai-mvp').cursor
        publish_event(db, 'choukai-mvp', 'configuration_changed', data_changed=True)
        db.commit()

    async def read():
        stream = stream_events(request, creds, cursor)
        first = await anext(stream)
        await stream.aclose()
        return first

    frame = asyncio.run(read())
    assert 'event: change\n' in frame and f'id: {cursor + 1}\n' in frame
    assert 'configuration_changed' in frame
    # Use a separate token so the session-scoped fixture remains usable.
    from app.security import issue_token
    with SessionLocal() as db:
        token2 = issue_token(db.scalar(select(User).where(User.username == 'admin')))
    payload = decode_token(token2)
    revoke_token(payload['jti'], payload['exp'])

    async def revoked():
        stream = stream_events(request, HTTPAuthorizationCredentials(scheme='Bearer', credentials=token2), cursor)
        frame = await anext(stream)
        await stream.aclose()
        return frame

    assert 'event: auth_required\n' in asyncio.run(revoked())


def test_stream_route_authenticates_and_resets_future_cursor(client, admin):
    assert client.get('/api/collaboration/events').status_code == 401
    assert client.get('/api/collaboration/events?after=-1', headers=admin).status_code == 422
    result = client.get('/api/collaboration/events?after=99999999', headers=admin)
    assert result.status_code == 200
    assert result.headers['content-type'].startswith('text/event-stream')
    assert result.headers['x-accel-buffering'] == 'no'
    assert 'event: resync\n' in result.text


def test_replayed_lease_uses_current_database_time_not_its_acquisition_time(client, admin):
    from app.events import event_batch
    with SessionLocal() as db:
        now = database_now(db)
        project = 'delayed-lease-replay'
        publish_event(db, project, 'lease_acquired', 'a', payload={
            'busy': True, 'owner': {'name': 'Alex'}, 'generation': 1,
            'server_time': (now - timedelta(minutes=10)).isoformat(),
            'expires_at': (now - timedelta(minutes=9)).isoformat()})
        db.commit()
        lease = event_batch(db, project, 0)['events'][0]['payload']
        assert lease['server_time'] >= now.isoformat()
        assert lease['expires_at'] < lease['server_time']


def test_business_day_change_is_durable_idempotent_and_invalidates_map(client, admin, monkeypatch):
    from datetime import date
    from app.events import cursor_state, event_batch
    from app.routers import mapstate
    project = 'choukai-mvp'
    monkeypatch.setattr(mapstate.st, 'today', lambda: date(2030, 5, 1))
    with SessionLocal.begin() as db:
        before = cursor_state(db, project)
        mapstate.publish_day_change(db, project)
    with SessionLocal.begin() as db:
        mapstate.publish_day_change(db, project)
        first = event_batch(db, project, before['cursor'])
        assert [e['kind'] for e in first['events']] == ['business_day_changed']
        assert first['data_revision'] == before['data_revision'] + 1
    monkeypatch.setattr(mapstate.st, 'today', lambda: date(2030, 5, 2))
    with SessionLocal.begin() as db:
        mapstate.publish_day_change(db, project)
    with SessionLocal() as db:
        assert len(event_batch(db, project, before['cursor'])['events']) == 2
    current = client.get('/api/map/state?layer=punchlist&floor=L1', headers=admin).json()
    assert current['as_of'] == '2030-05-02'
    assert current['data_revision'] == before['data_revision'] + 2


def test_day_change_loop_retries_failure_and_checks_on_restart(monkeypatch):
    from app.routers import mapstate
    attempts, sleeps = [], []
    def recalc():
        attempts.append(True)
        if len(attempts) == 1:
            raise RuntimeError('Transient database outage')
    async def sleep(seconds):
        sleeps.append(seconds)
        if len(sleeps) == 2:
            raise asyncio.CancelledError()
    monkeypatch.setattr(mapstate, 'recalc_day', recalc)
    monkeypatch.setattr(mapstate.asyncio, 'sleep', sleep)
    async def run():
        try:
            await mapstate.daily_recalc_loop()
        except asyncio.CancelledError:
            pass
    asyncio.run(run())
    assert len(attempts) == 2
    assert sleeps[0] == 60
    assert sleeps[1] > 0


def test_snapshot_owner_has_timezone_but_no_edit_credentials(client, admin):
    shop = _new_space(client, admin)
    _editing(client, admin, shop['space_uid'])
    result = client.get('/api/collaboration/snapshot', headers=admin).json()
    lease = result['leases'][shop['space_uid']]
    assert lease['busy'] is True and lease['owner']['username'] == 'admin'
    assert lease['expires_at'].endswith('+00:00')
    assert not any(key in str(result) for key in ('edit_session_id', 'token_hash', "'token'"))
