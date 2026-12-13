"""Read-only operational checks; explicit configuration, sanitized evidence, fail closed."""
from datetime import datetime, timedelta, timezone
import argparse
import json
import math
import os
from pathlib import Path
import shutil
from urllib.request import urlopen

from sqlalchemy import MetaData, Table, and_, create_engine, func, or_, select, text

from .recovery import postgres_url, write_report


WINDOW = timedelta(minutes=5)


def timestamp(value):
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        raise ValueError('A timezone is required')
    return parsed.astimezone(timezone.utc)


def business_metrics(connection, now):
    metadata = MetaData()
    batches, events, cursors = [Table(name, metadata, autoload_with=connection)
        for name in ('import_batches', 'outbox_events', 'event_cursors')]

    def count(table, *conditions):
        return connection.scalar(select(func.count()).select_from(table).where(*conditions))

    # Count only aggregate health information, never fetch payloads or operator identities.
    replay_range = and_(events.c.project_id == cursors.c.project_id,
                        events.c.cursor > cursors.c.replay_floor, events.c.cursor <= cursors.c.cursor)
    counts = select(cursors.c.cursor, cursors.c.replay_floor, func.count(events.c.cursor)).select_from(
        cursors.outerjoin(events, replay_range)).group_by(
            cursors.c.project_id, cursors.c.cursor, cursors.c.replay_floor)
    gaps = sum(max(1, abs(head - floor - retained))
               for head, floor, retained in connection.execute(counts)
               if floor < 0 or head < floor or head - floor != retained)
    # Out-of-range and orphan rows are also a replay integrity failure.
    gaps += count(events.outerjoin(cursors, events.c.project_id == cursors.c.project_id),
                  or_(cursors.c.project_id.is_(None), events.c.cursor <= cursors.c.replay_floor,
                      events.c.cursor > cursors.c.cursor))
    return {
        'stale_queued_jobs': count(batches, batches.c.status == 'queued',
            or_(batches.c.confirmed_at.is_(None), batches.c.confirmed_at < now - WINDOW)),
        'expired_running_jobs': count(batches, batches.c.status == 'running',
            or_(batches.c.claim_expires_at.is_(None), batches.c.claim_expires_at <= now)),
        'recent_failed_jobs': count(batches, batches.c.status.in_(['failed', 'interrupted']),
            or_(batches.c.completed_at.is_(None), batches.c.completed_at >= now - WINDOW)),
        # The hourly retention loop gets two hours of grace, not an unbounded backlog.
        'expired_events': count(events, events.c.created_at < now - timedelta(days=7, hours=2)),
        'event_cursor_gaps': gaps,
        'retained_events': count(events),
    }


def database_metrics(engine, now=None):
    if engine.dialect.name != 'postgresql':
        raise ValueError('Operational monitoring requires PostgreSQL')
    with engine.connect().execution_options(isolation_level='REPEATABLE READ',
                                            postgresql_readonly=True) as connection:
        with connection.begin():
            connection.execute(text("SET LOCAL statement_timeout = '5s'"))
            connection.execute(text("SET LOCAL lock_timeout = '1s'"))
            connection.execute(text("SET LOCAL TIME ZONE 'UTC'"))
            if not connection.scalar(text("SELECT pg_has_role(current_user, 'pg_read_all_stats', 'USAGE')")):
                raise ValueError('Monitoring statistics permission is required')
            result = business_metrics(connection, now or connection.scalar(text('SELECT now()')))
            result['bytes'] = connection.scalar(text('SELECT pg_database_size(current_database())'))
            result['slow_transactions'] = connection.scalar(text("""
                SELECT count(*) FROM pg_stat_activity
                WHERE datname = current_database() AND pid <> pg_backend_pid()
                  AND (state = 'active' AND query_start < now() - interval '3 seconds'
                    OR state LIKE 'idle in transaction%' AND xact_start < now() - interval '30 seconds')
            """))
            return result


def request_metrics(directory, now):
    durations, errors, malformed = [], 0, 0
    directory = Path(directory)
    if not directory.is_dir():
        raise ValueError('Request telemetry directory is unavailable')
    for suffix in ('', '.1', '.2'):
        path = directory / ('requests.jsonl' + suffix)
        try:
            with path.open('r', encoding='utf-8') as stream:
                if os.fstat(stream.fileno()).st_size > 6 * 1024 * 1024:
                    raise ValueError('Unexpected telemetry size')
                for line in stream:
                    if not line.endswith('\n') and not suffix:
                        break  # The writer may be partway through its last record.
                    try:
                        row = json.loads(line)
                        at = timestamp(row['at'])
                        duration, status = row['duration_ms'], row['status']
                        if (row['kind'] != 'request' or not in_range(duration, 0, 86400000)
                                or type(status) is not int or not 100 <= status <= 599
                                or at > now + timedelta(seconds=5)):
                            raise ValueError('Invalid request telemetry')
                        if at >= now - WINDOW:
                            durations.append(duration)
                            errors += status >= 500
                    except (KeyError, TypeError, ValueError, AttributeError):
                        malformed += 1
        except FileNotFoundError:
            continue  # Rotation can race opening an optional backup file.
    durations.sort()
    return {'samples': len(durations), 'errors': errors, 'malformed': malformed,
            'slow': sum(duration > 3000 for duration in durations),
            'p95_ms': durations[math.ceil(len(durations) * .95) - 1] if durations else None}


def probe_readiness(url):
    try:
        with urlopen(url, timeout=4) as response:
            payload = json.loads(response.read(65537))
            checks = payload.get('checks')
            return (response.status == 200 and payload.get('status') == 'ready'
                    and isinstance(checks, dict) and bool(checks)
                    and all(value is True for value in checks.values()))
    except Exception:
        return False


def in_range(value, low, high):
    return type(value) in (int, float) and math.isfinite(value) and low <= value <= high


def evaluate(metrics, *, database_budget_bytes):
    db, requests, backup = (metrics.get(key) or {} for key in ('database', 'requests', 'backup'))
    disks = metrics.get('disks') or []
    telemetry = (in_range(requests.get('samples'), 1, math.inf) and requests.get('malformed') == 0)
    return {
        'readiness': metrics.get('readiness') is True,
        'database_capacity': (in_range(database_budget_bytes, 1, math.inf)
                              and in_range(db.get('bytes'), 1, database_budget_bytes)),
        'database_queries': db.get('slow_transactions') == 0,
        'import_jobs': all(db.get(key) == 0 for key in
                          ('stale_queued_jobs', 'expired_running_jobs', 'recent_failed_jobs')),
        'events': (db.get('event_cursor_gaps') == 0 and db.get('expired_events') == 0
                   and in_range(db.get('retained_events'), 0, 300000)),
        'disk_capacity': bool(disks) and all(in_range(d.get('free_bytes'), 2 * 1024 ** 3, math.inf)
                                           and in_range(d.get('free_percent'), 15, 100) for d in disks),
        'request_telemetry': telemetry,
        'request_errors': telemetry and requests.get('errors') == 0,
        'request_latency': telemetry and requests.get('slow') == 0 and in_range(requests.get('p95_ms'), 0, 3000),
        'backup_freshness': backup.get('status') == 'backup_verified' and in_range(backup.get('age_seconds'), 0, 86400),
        'backup_retention': backup.get('status') == 'backup_verified' and in_range(backup.get('retained_sets'), 30, math.inf),
    }


def collect():
    metrics = {'readiness': probe_readiness(os.environ.get('MONITOR_READINESS_URL', '')),
               'database': None, 'disks': None, 'requests': None, 'backup': None}
    engine = None
    try:
        url = postgres_url(os.environ['MONITOR_DATABASE_URL'])
        engine = create_engine(url, connect_args={'connect_timeout': 5})
        metrics['database'] = database_metrics(engine)
    except Exception:
        pass
    finally:
        if engine is not None:
            engine.dispose()
    # Probe requests themselves are logged; sample time follows those probes.
    # The reader also allows five seconds for concurrent writes/host clock skew.
    now = datetime.now(timezone.utc)
    try:
        metrics['requests'] = request_metrics(os.environ['MONITOR_REQUEST_DIR'], now)
    except Exception:
        pass
    try:
        paths = json.loads(os.environ['MONITOR_DISK_PATHS'])
        if not isinstance(paths, list) or not paths:
            raise ValueError('Explicit disk paths are required')
        disks = [shutil.disk_usage(path) for path in paths]
        metrics['disks'] = [{'free_bytes': d.free, 'free_percent': 100 * d.free / d.total} for d in disks]
    except Exception:
        pass
    try:
        with Path(os.environ['MONITOR_BACKUP_REPORT']).open(encoding='utf-8') as stream:
            report = json.loads(stream.read(65537))
        metrics['backup'] = {'status': 'backup_verified' if report['status'] == 'backup_verified' else 'invalid',
                            'age_seconds': (now - timestamp(report['as_of'])).total_seconds(),
                            'retained_sets': int(report['retained_sets'])}
    except Exception:
        pass
    return metrics


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--report', type=Path, required=True)
    arguments = parser.parse_args(argv)
    previous_mask = os.umask(0o077)
    try:
        try:
            checks = evaluate(collect(), database_budget_bytes=int(os.environ['MONITOR_DATABASE_BUDGET_BYTES']))
        except Exception:
            checks = evaluate({}, database_budget_bytes=0)
        report = {'status': 'healthy' if all(checks.values()) else 'unhealthy',
                  'checked_at': datetime.now(timezone.utc).isoformat(), 'checks': checks}
        write_report(arguments.report, report)
        # Only named boolean gates are emitted, never connection errors or raw input.
        print(json.dumps(report))
        return 0 if report['status'] == 'healthy' else 1
    except Exception:
        print(json.dumps({'status': 'unhealthy', 'message': 'Monitoring evidence could not be written'}))
        return 1
    finally:
        os.umask(previous_mask)


if __name__ == '__main__':
    raise SystemExit(main())
