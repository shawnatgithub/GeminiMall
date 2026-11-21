from datetime import datetime, timedelta, timezone
from importlib import import_module
import json

import pytest
from sqlalchemy import MetaData, create_engine, delete


NOW = datetime(2030, 5, 1, 12, tzinfo=timezone.utc)


def monitor():
    return import_module('scripts.monitor')


def test_database_monitor_detects_stalled_jobs_and_replay_gaps_without_mutating_data():
    from app.models import EventCursor, ImportBatch, OutboxEvent
    metadata = MetaData()
    batches, events, cursors = [model.__table__.to_metadata(metadata)
                               for model in (ImportBatch, OutboxEvent, EventCursor)]
    engine = create_engine('sqlite://')
    metadata.create_all(engine)
    with engine.begin() as db:
        for index, state in enumerate(['queued', 'running', 'failed']):
            db.execute(batches.insert().values(batch_id=str(index), project_id='test', template_version='1',
                file_hash=str(index), idempotency_key=str(index), operator='private', status=state,
                confirmed_at=NOW - timedelta(minutes=10), claim_expires_at=NOW - timedelta(seconds=1),
                completed_at=NOW - timedelta(seconds=10)))
        db.execute(cursors.insert().values(project_id='test', cursor=2, replay_floor=0))
        for cursor, age in [(1, timedelta(days=8)), (2, timedelta())]:
            db.execute(events.insert().values(project_id='test', cursor=cursor, kind='changed',
                                               created_at=NOW - age))
        before = monitor().business_metrics(db, NOW)
        assert before['stale_queued_jobs'] == 1
        assert before['expired_running_jobs'] == 1
        assert before['recent_failed_jobs'] == 1
        assert before['expired_events'] == 1
        assert before['event_cursor_gaps'] == 0
        assert before['retained_events'] == 2
        assert monitor().business_metrics(db, NOW) == before
        db.execute(delete(events).where(events.c.cursor == 2))
        assert monitor().business_metrics(db, NOW)['event_cursor_gaps'] == 1
    engine.dispose()


def test_request_window_uses_rotated_logs_excludes_old_samples_and_sse_lifetime(tmp_path):
    rows = [
        {'kind': 'request', 'at': (NOW - timedelta(hours=1)).isoformat(), 'status': 500,
         'duration_ms': 10000, 'stream': False, 'route': '/api/spaces'},
        {'kind': 'request', 'at': NOW.isoformat(), 'status': 200, 'duration_ms': 100,
         'stream': True, 'route': '/api/events'},
        {'kind': 'request', 'at': NOW.isoformat(), 'status': 500, 'duration_ms': 3100,
         'stream': False, 'route': '/api/spaces'},
    ]
    (tmp_path / 'requests.jsonl.1').write_text(json.dumps(rows[0]) + '\n' + json.dumps(rows[1]) + '\n')
    (tmp_path / 'requests.jsonl').write_text(json.dumps(rows[2]) + '\n{"partial":')
    result = monitor().request_metrics(tmp_path, NOW)
    assert result['samples'] == 2
    assert result['errors'] == 1
    assert result['slow'] == 1
    assert result['p95_ms'] == 3100
    assert result['malformed'] == 0


def healthy_metrics():
    return {'readiness': True,
        'database': {'bytes': 1024, 'slow_transactions': 0, 'stale_queued_jobs': 0,
                     'expired_running_jobs': 0, 'recent_failed_jobs': 0, 'expired_events': 0,
                     'event_cursor_gaps': 0, 'retained_events': 10},
        'disks': [{'free_bytes': 10 * 1024 ** 3, 'free_percent': 50}],
        'requests': {'samples': 1, 'errors': 0, 'slow': 0, 'p95_ms': 1, 'malformed': 0},
        'backup': {'status': 'backup_verified', 'age_seconds': 3600, 'retained_sets': 30}}


@pytest.mark.parametrize('component,field,value,gate', [
    ('database', 'bytes', 2049, 'database_capacity'),
    ('database', 'slow_transactions', 1, 'database_queries'),
    ('database', 'stale_queued_jobs', 1, 'import_jobs'),
    ('database', 'expired_running_jobs', 1, 'import_jobs'),
    ('database', 'recent_failed_jobs', 1, 'import_jobs'),
    ('database', 'event_cursor_gaps', 1, 'events'),
    ('database', 'expired_events', 1, 'events'),
    ('database', 'retained_events', 300001, 'events'),
    ('requests', 'errors', 1, 'request_errors'),
    ('requests', 'slow', 1, 'request_latency'),
    ('requests', 'samples', 0, 'request_telemetry'),
    ('requests', 'malformed', 1, 'request_telemetry'),
    ('backup', 'age_seconds', 86401, 'backup_freshness'),
    ('backup', 'age_seconds', -1, 'backup_freshness'),
    ('backup', 'retained_sets', 29, 'backup_retention'),
])
def test_monitor_fails_each_required_operational_gate(component, field, value, gate):
    metrics = healthy_metrics()
    assert all(monitor().evaluate(metrics, database_budget_bytes=2048).values())
    metrics[component][field] = value
    assert monitor().evaluate(metrics, database_budget_bytes=2048)[gate] is False


def test_missing_dependency_and_low_disk_space_never_report_healthy():
    assert not any(monitor().evaluate({}, database_budget_bytes=2048).values())
    metrics = healthy_metrics()
    metrics['disks'][0]['free_bytes'] = 1
    assert monitor().evaluate(metrics, database_budget_bytes=2048)['disk_capacity'] is False
    metrics['readiness'] = False
    assert monitor().evaluate(metrics, database_budget_bytes=2048)['readiness'] is False


def test_monitor_cli_records_failure_and_never_prints_credentials(tmp_path, monkeypatch, capsys):
    module = monitor()
    report = tmp_path / 'monitor.json'
    monkeypatch.setenv('MONITOR_DATABASE_BUDGET_BYTES', '2048')
    monkeypatch.setattr(module, 'collect', lambda: healthy_metrics())
    assert module.main(['--report', str(report)]) == 0
    assert json.loads(report.read_text())['status'] == 'healthy'
    def unavailable(): raise RuntimeError('private password and connection string')
    monkeypatch.setattr(module, 'collect', unavailable)
    assert module.main(['--report', str(report)]) == 1
    assert json.loads(report.read_text())['status'] == 'unhealthy'
    assert 'private' not in report.read_text() + capsys.readouterr().out


@pytest.mark.parametrize('payload,expected', [
    ({'status': 'ready', 'checks': {'database': True}}, True),
    ({'status': 'ready', 'checks': {}}, False),
    ({'status': 'ready', 'checks': {'database': False}}, False),
    ({'status': 'not_ready', 'checks': {'database': True}}, False),
    ({'status': 'ready', 'checks': {'database': 'false'}}, False),
])
def test_readiness_probe_validates_actual_http_response(payload, expected):
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from threading import Thread
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(json.dumps(payload).encode())
        def log_message(self, *args): pass
    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        assert monitor().probe_readiness(f'http://127.0.0.1:{server.server_port}/ready') is expected
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def test_collector_preserves_independent_checks_when_database_is_unavailable(tmp_path, monkeypatch):
    module = monitor()
    from datetime import datetime
    now = datetime.now(timezone.utc)
    (tmp_path / 'requests.jsonl').write_text(json.dumps({'kind': 'request', 'at': now.isoformat(),
        'status': 200, 'duration_ms': 1}) + '\n')
    backup = tmp_path / 'backup.json'
    backup.write_text(json.dumps({'status': 'backup_verified', 'as_of': now.isoformat(),
                                  'retained_sets': 30}))
    monkeypatch.setenv('MONITOR_READINESS_URL', 'http://127.0.0.1:1/ready')
    monkeypatch.setenv('MONITOR_DATABASE_URL', 'sqlite://')
    monkeypatch.setenv('MONITOR_REQUEST_DIR', str(tmp_path))
    monkeypatch.setenv('MONITOR_DISK_PATHS', json.dumps([str(tmp_path)]))
    monkeypatch.setenv('MONITOR_BACKUP_REPORT', str(backup))
    result = module.collect()
    assert result['readiness'] is False
    assert result['database'] is None
    assert result['requests']['samples'] == 1
    assert result['disks'][0]['free_bytes'] > 0
    assert result['backup']['retained_sets'] == 30
    assert 0 <= result['backup']['age_seconds'] < 10
    assert 'sqlite' not in json.dumps(result)
    monkeypatch.setenv('MONITOR_REQUEST_DIR', str(tmp_path / 'missing'))
    monkeypatch.setenv('MONITOR_DISK_PATHS', json.dumps([str(tmp_path / 'missing')]))
    monkeypatch.setenv('MONITOR_BACKUP_REPORT', str(tmp_path / 'missing'))
    result = module.collect()
    checks = module.evaluate(result, database_budget_bytes=2048)
    assert not any(checks.values())


def test_readiness_request_generated_during_collection_is_not_misclassified_as_future(tmp_path, monkeypatch):
    module = monitor()
    def probe(url):
        (tmp_path / 'requests.jsonl').write_text(json.dumps({'kind': 'request',
            'at': datetime.now(timezone.utc).isoformat(), 'status': 200, 'duration_ms': 1}) + '\n')
        return True
    monkeypatch.setattr(module, 'probe_readiness', probe)
    monkeypatch.setenv('MONITOR_DATABASE_URL', 'sqlite://')
    monkeypatch.setenv('MONITOR_REQUEST_DIR', str(tmp_path))
    result = module.collect()
    assert result['requests']['samples'] == 1
    assert result['requests']['malformed'] == 0


def test_corrupt_complete_request_lines_fail_telemetry_and_future_data_is_not_healthy(tmp_path):
    rows = ['broken', json.dumps({'kind': 'request', 'at': NOW.isoformat(), 'status': 200,
                                 'duration_ms': float('nan')}),
            json.dumps({'kind': 'request', 'at': (NOW + timedelta(days=1)).isoformat(),
                        'status': 200, 'duration_ms': 1})]
    (tmp_path / 'requests.jsonl').write_text('\n'.join(rows) + '\n')
    result = monitor().request_metrics(tmp_path, NOW)
    assert result['malformed'] == 3
    assert result['samples'] == 0
    assert not monitor().evaluate({'requests': result}, database_budget_bytes=2048)['request_telemetry']


def test_postgres_monitor_runs_on_disposable_qualification_database():
    import os
    from app.db import engine
    if not os.environ.get('CHOUKAI_TEST_POSTGRES_URL'):
        pytest.skip('Requires isolated PostgreSQL qualification')
    metrics = monitor().database_metrics(engine, NOW)
    assert metrics['bytes'] > 0
    assert metrics['slow_transactions'] >= 0
