import asyncio
from importlib import import_module
import json
from types import SimpleNamespace

import pytest


@pytest.mark.parametrize('streaming', [False, True])
def test_telemetry_times_responses_without_recording_business_or_auth_data(tmp_path, monkeypatch, streaming):
    module = import_module('app.observability')
    clock = iter([10.0, 10.2])
    monkeypatch.setattr(module, 'perf_counter', lambda: next(clock))
    handler = module.configure_request_logging(tmp_path)
    messages = []
    async def send(message): messages.append(message)
    async def receive(): return {'type': 'http.request', 'body': b'private business value'}
    async def application(scope, receive, send):
        scope['route'] = SimpleNamespace(path='/api/shops/{uid}')
        await send({'type': 'http.response.start', 'status': 200,
                    'headers': [(b'content-type', b'text/event-stream' if streaming else b'application/json')]})
        if streaming:
            # A long-lived stream must have a handshake sample before it ends.
            assert (tmp_path / 'requests.jsonl').read_text()
        await send({'type': 'http.response.body', 'body': b'private business value', 'more_body': False})
    scope = {'type': 'http', 'path': '/api/shops/private', 'query_string': b'token=private',
             'headers': [(b'authorization', b'Bearer private')]}
    try:
        asyncio.run(module.RequestTelemetry(application)(scope, receive, send))
    finally:
        module.stop_request_logging(handler)
    contents = (tmp_path / 'requests.jsonl').read_text()
    rows = [json.loads(line) for line in contents.splitlines()]
    assert len(rows) == 1
    assert rows[0]['status'] == 200
    assert rows[0]['duration_ms'] == 200
    assert rows[0]['stream'] is streaming
    assert rows[0]['route'] == '/api/shops/{uid}'
    assert 'private' not in contents
    assert messages[-1]['body'] == b'private business value'


def test_telemetry_records_unhandled_failures_and_rotates_logs(tmp_path, monkeypatch):
    module = import_module('app.observability')
    handler = module.configure_request_logging(tmp_path, max_bytes=400, backup_count=2)
    async def broken(scope, receive, send):
        raise RuntimeError('private error detail')
    async def unused(*args): pass
    try:
        for _ in range(20):
            with pytest.raises(RuntimeError):
                asyncio.run(module.RequestTelemetry(broken)({'type': 'http', 'path': '/private'}, unused, unused))
    finally:
        module.stop_request_logging(handler)
    paths = list(tmp_path.glob('requests.jsonl*'))
    assert len(paths) <= 3
    rows = [json.loads(line) for path in paths for line in path.read_text().splitlines()]
    assert rows and all(row['status'] == 500 for row in rows)
    assert all(row['route'] == 'unmatched' for row in rows)
    assert 'private' not in ''.join(path.read_text() for path in paths)


def test_application_records_health_requests_in_isolated_operations_log(client):
    from app.config import DATA_DIR
    response = client.get('/api/health/live?private=value')
    assert response.status_code == 200
    path = DATA_DIR / 'operations' / 'requests.jsonl'
    assert path.exists()
    records = [json.loads(line) for line in path.read_text().splitlines()]
    assert any(row['route'] == '/api/health/live' and row['status'] == 200 for row in records)
    assert 'private=value' not in path.read_text()
