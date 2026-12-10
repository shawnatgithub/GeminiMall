"""Explicit PostgreSQL/restic recovery tooling; never imports the application DB.

Credentials come from the operator's environment, never command-line arguments.
Restore always allocates a new database on a dedicated recovery control server.
"""
import argparse
from contextlib import contextmanager
from datetime import date, datetime, timezone
from decimal import Decimal
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import re
import subprocess
import time
from urllib.parse import urlsplit
import uuid
import xml.etree.ElementTree as ET

from sqlalchemy import MetaData, create_engine, select, text
from sqlalchemy.engine import make_url


SNAPSHOT_ID = re.compile(r'^[0-9a-f]{64}$')
SAFE_NAME = re.compile(r'[A-Za-z0-9_.-]+')
FLOOR_TOKEN = re.compile(r'[BL]\d')
REVISION_TOKEN = re.compile(r'[0-9a-f]{16}')


def validate_repository(repository):
    host = None
    if repository.startswith(('s3:https://', 'rest:https://')):
        host = urlsplit(repository.split(':', 1)[1]).hostname
    elif repository.startswith('sftp:'):
        address = repository[5:]
        if address.startswith('//'):
            host = urlsplit('ssh:' + address).hostname
        else:
            host = address.split(':', 1)[0].split('@')[-1]
    if not host or host.lower() in {'localhost', 'db', 'api', 'proxy', 'host.docker.internal'}:
        raise ValueError('An encrypted remote backup repository is required')
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return
    if address.is_loopback or address.is_unspecified or address.is_link_local:
        raise ValueError('An encrypted remote backup repository is required')


def postgres_url(value):
    url = make_url(value)
    if url.get_backend_name() != 'postgresql' or not url.database:
        raise ValueError('An explicit PostgreSQL database URL is required')
    return url.set(drivername='postgresql+psycopg')


def restore_control_url(value):
    url = make_url(value)
    if url.get_backend_name() != 'postgresql' or url.database != 'choukai_restore_control':
        raise ValueError('Restore requires an explicit choukai_restore_control database')
    return url.set(drivername='postgresql+psycopg')


def postgres_environment(value):
    url = postgres_url(value)
    environment = {k: v for k, v in os.environ.items() if not k.startswith('PG')}
    for key, value in {'PGHOST': url.host, 'PGPORT': url.port or 5432,
                       'PGUSER': url.username, 'PGPASSWORD': url.password,
                       'PGDATABASE': url.database}.items():
        if value is not None:
            environment[key] = str(value)
    for key, value in url.query.items():
        if key not in {'sslmode', 'sslrootcert', 'sslcert', 'sslkey', 'connect_timeout', 'options'}:
            raise ValueError('Unsupported PostgreSQL connection option')
        environment['PG' + key.upper()] = value
    environment.setdefault('PGCONNECT_TIMEOUT', '10')
    return environment


def run(args, *, env=None, timeout=10800):
    try:
        result = subprocess.run(args, env=env, capture_output=True, text=True,
                                encoding='utf-8', timeout=timeout, check=False)
    except (OSError, subprocess.TimeoutExpired):
        raise RuntimeError(f'{Path(args[0]).name} unavailable or timed out') from None
    if result.returncode:
        # Tool stderr can contain URLs/passwords, table values and private paths.
        raise RuntimeError(f'{Path(args[0]).name} failed (exit {result.returncode})')
    return result.stdout


def canonical(value):
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, (bytes, memoryview)):
        return bytes(value).hex()
    raise TypeError(f'Unsupported database value type: {type(value).__name__}')


def database_fingerprint(connection):
    metadata = MetaData()
    metadata.reflect(connection)
    tables = {}
    for name, table in sorted(metadata.tables.items()):
        # Sorting row digests also covers tables without a primary key, preserving
        # duplicate multiplicity without buffering confidential row values.
        digests = []
        for row in connection.execute(select(table)).mappings():
            encoded = json.dumps(dict(row), sort_keys=True, ensure_ascii=False,
                                 separators=(',', ':'), default=canonical).encode('utf-8')
            digests.append(hashlib.sha256(encoded).digest())
        digest = hashlib.sha256(b''.join(sorted(digests))).hexdigest()
        tables[name] = {'rows': len(digests), 'sha256': digest,
                        'columns': sorted(table.c.keys())}
    return tables


def file_hash(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def verify_bundle(directory):
    directory = Path(directory)
    root = directory.resolve()
    manifest_path = directory / 'manifest.json'
    if manifest_path.is_symlink():
        raise ValueError('Invalid manifest path')
    manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
    if manifest.get('format') != 1 or not manifest.get('database'):
        raise ValueError('Unsupported recovery manifest')
    for name, expected in manifest.get('files', {}).items():
        parts = str(name).split('/')
        # 字符类本身匹配 "..", 所以必须逐段拒绝, 不能只判整个名字。
        if not all(SAFE_NAME.fullmatch(part) and part not in {'.', '..'} for part in parts):
            raise ValueError('Unsafe recovery file path')
        path = directory / name
        if path.is_symlink() or not path.is_file():
            raise ValueError('Recovery file checksum mismatch')
        # 扁平名改嵌套后新引入的缝: 只判叶子会漏过被链接/挂载到卷外的
        # 祖先目录 (叶子仍是普通文件), resolve 兜底保证它仍在包根之内。
        if not path.resolve().is_relative_to(root):
            raise ValueError('Unsafe recovery file path')
        if file_hash(path) != expected:
            raise ValueError('Recovery file checksum mismatch')
    if 'database.dump' not in manifest.get('files', {}):
        raise ValueError('Recovery archive is missing')
    return manifest


def upload_bundle(directory, host, project):
    verify_bundle(directory)
    if not all(re.fullmatch(r'[A-Za-z0-9_.-]+', value) for value in (host, project)):
        raise ValueError('Stable backup host/project identifiers are required')
    tags = 'choukai,' + project
    selector = ['--host', host, '--tag', tags]
    output = run(['restic', 'backup', str(Path(directory).resolve()), '--json',
                  '--group-by', 'host,tags', *selector])
    summaries = [record for line in output.splitlines() if line.strip()
                 for record in [json.loads(line)] if record.get('message_type') == 'summary']
    snapshot = summaries[-1].get('snapshot_id', '') if summaries else ''
    if not SNAPSHOT_ID.fullmatch(snapshot):
        raise RuntimeError('Backup did not produce an explicit snapshot ID')
    run(['restic', 'check'])
    run(['restic', 'forget', '--keep-last', '30', '--group-by', 'host,tags', *selector])
    retained = json.loads(run(['restic', 'snapshots', '--json', *selector]))
    if snapshot not in {row['id'] for row in retained}:
        raise RuntimeError('New backup is missing from the repository')
    return {'snapshot_id': snapshot, 'retained_sets': len(retained),
            'retention_qualified': len(retained) >= 30}


def recovery_gates(as_of, incident_at, elapsed_seconds):
    point = datetime.fromisoformat(as_of)
    if point.tzinfo is None or incident_at.tzinfo is None:
        raise ValueError('Recovery timestamps require explicit timezones')
    age = (incident_at - point).total_seconds()
    return {'rpo_within_24_hours': 0 <= age <= 86400,
            'rto_within_4_hours': 0 <= elapsed_seconds <= 14400}


@contextmanager
def read_snapshot(engine):
    if engine.dialect.name != 'postgresql':
        raise ValueError('Recovery requires PostgreSQL 15+')
    with engine.connect().execution_options(isolation_level='REPEATABLE READ',
                                            postgresql_readonly=True) as connection:
        with connection.begin():
            if connection.dialect.server_version_info < (15,):
                raise ValueError('Recovery requires PostgreSQL 15+')
            connection.execute(text("SET LOCAL TIME ZONE 'UTC'"))
            snapshot = connection.scalar(text('SELECT pg_export_snapshot()'))
            as_of = connection.scalar(text('SELECT transaction_timestamp()')).isoformat()
            yield connection, snapshot, as_of


def bundle_key(recorded_path):
    """API 侧记录的绝对产物路径 → 备份卷内相对键。

    只认 revisions/{floor}/{revision_id}/{floor}_release.svg 这一种形状: 这一段字符串会变成
    落盘路径与 manifest 键, 是本工具里唯一来自数据库的外部输入, 因此宁可拒绝也不"顺手补全"。
    """
    parts = [p for p in str(recorded_path).replace('\\', '/').split('/') if p]
    if len(parts) < 4 or parts[-4] != 'revisions' or any(p in {'.', '..'} for p in parts):
        raise ValueError('Release asset path is not revision addressable')
    floor, revision, name = parts[-3], parts[-2], parts[-1]
    if not FLOOR_TOKEN.fullmatch(floor) or not REVISION_TOKEN.fullmatch(revision) \
            or name != f'{floor}_release.svg':
        raise ValueError('Release asset path is not revision addressable')
    return '/'.join(parts[-4:])


def create_bundle(engine, directory, data_directory, application_revision):
    """备份 = 快照 dump + 每层当前生效指针所指的产物, 两者按同一次快照校验。"""
    if not application_revision or not application_revision.strip():
        raise ValueError('The deployed application revision is required')
    directory = Path(directory)
    data_root = Path(data_directory).resolve()
    directory.mkdir(mode=0o700, parents=True, exist_ok=False)
    with read_snapshot(engine) as (connection, snapshot, as_of):
        pointers = list(connection.execute(text(
            "SELECT p.floor, p.revision_id, p.artifact_path FROM floor_release_pointers p "
            "JOIN plan_revisions r ON r.revision_id = p.revision_id AND r.floor = p.floor "
            "WHERE r.status = 'published' ORDER BY p.floor")))
        if not pointers:
            raise ValueError('No published release revision to back up')
        keys = []
        for pointer in pointers:
            key = bundle_key(pointer.artifact_path)
            source = Path(data_directory) / key
            # 同 verify_bundle: 只判叶子会被一个链接到卷外的祖先目录绕过, resolve 兜底。
            if source.is_symlink() or not source.is_file() \
                    or not source.resolve().is_relative_to(data_root) \
                    or source.stat().st_size > 2 * 1024 * 1024:
                raise ValueError('Invalid release asset')
            contents = source.read_bytes()
            if b'<!DOCTYPE' in contents.upper() or b'<!ENTITY' in contents.upper():
                raise ValueError('Invalid release asset')
            root = ET.fromstring(contents)
            if root.get('data-release') != '1' or root.get('data-revision') != pointer.revision_id:
                raise ValueError('Release asset revision stamp mismatch')
            drawn = [node for node in root.iter() if 'space' in (node.get('class') or '').split()]
            pairs = {(node.get('data-zone-serial') or node.get('id'), node.get('data-space-uid') or '')
                     for node in drawn}
            if len(drawn) != len(pairs):
                raise ValueError('Release/database identity mismatch')   # 同一配对被画了两遍
            claimed = {(row.zone_serial, row.space_uid or '') for row in connection.execute(
                text("SELECT zone_serial, space_uid FROM space_adjudications WHERE revision_id = :r"),
                {'r': pointer.revision_id}).mappings()}
            if not pairs or pairs != claimed:
                raise ValueError('Release/database identity mismatch')
            target = directory / key
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(contents)
            keys.append(key)
        fingerprint = database_fingerprint(connection)
        run(['pg_dump', '--format=custom', '--no-password', '--no-owner', '--no-privileges',
             '--snapshot=' + snapshot, '--file', str(directory / 'database.dump')],
            env=postgres_environment(engine.url))
    files = {'database.dump': file_hash(directory / 'database.dump')}
    files.update({key: file_hash(directory / key) for key in keys})
    manifest = {'format': 1, 'as_of': as_of, 'application_revision': application_revision,
                'database': fingerprint, 'files': files}
    (directory / 'manifest.json').write_text(json.dumps(manifest, indent=2), encoding='utf-8')
    return manifest


def download_bundle(snapshot, directory):
    if not SNAPSHOT_ID.fullmatch(snapshot):
        raise ValueError('An explicit full snapshot ID is required; latest is not allowed')
    directory = Path(directory)
    directory.mkdir(mode=0o700, parents=True, exist_ok=False)
    records = json.loads(run(['restic', 'snapshots', snapshot, '--json']))
    if len(records) != 1 or records[0].get('id') != snapshot or len(records[0].get('paths', [])) != 1:
        raise ValueError('Backup snapshot must contain exactly one absolute bundle path')
    path = records[0]['paths'][0]
    if not path.startswith('/') or '..' in path.split('/'):
        raise ValueError('Invalid snapshot path; recovery tooling requires Linux absolute paths')
    run(['restic', 'check', '--read-data'])
    run(['restic', 'restore', snapshot + ':' + path, '--target', str(directory)])


def allocate_restore_database(control):
    url = restore_control_url(control)
    control_engine = create_engine(url, isolation_level='AUTOCOMMIT')
    name = 'choukai_restore_' + uuid.uuid4().hex
    try:
        with control_engine.connect() as connection:
            if connection.dialect.server_version_info < (15,):
                raise ValueError('Recovery requires PostgreSQL 15+')
            connection.exec_driver_sql(f'CREATE DATABASE "{name}" TEMPLATE template0')
    finally:
        control_engine.dispose()
    target = url.set(database=name)
    # Intentionally retained for application qualification, including failed drills.
    # This tool has no overwrite, drop, clean or restore-into-existing option.
    return target, create_engine(target)


def restore_bundle(directory, control):
    control = restore_control_url(control)
    manifest = verify_bundle(directory)
    target, engine = allocate_restore_database(control)
    try:
        run(['pg_restore', '--no-password', '--single-transaction', '--exit-on-error',
             '--no-owner', '--no-privileges', '--dbname', target.database,
             str(Path(directory) / 'database.dump')], env=postgres_environment(target))
        with engine.connect() as connection:
            if connection.dialect.name == 'postgresql':
                connection.execute(text("SET LOCAL TIME ZONE 'UTC'"))
            if database_fingerprint(connection) != manifest['database']:
                raise ValueError('Restored database fingerprint differs from backup')
        return target.database
    finally:
        engine.dispose()


def write_report(path, report):
    path = Path(path)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    temporary = path.with_name(path.name + '.' + uuid.uuid4().hex)
    with temporary.open('x', encoding='utf-8') as stream:
        json.dump(report, stream, indent=2)
        stream.flush()
        os.fsync(stream.fileno())
    temporary.replace(path)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('operation', choices=['backup', 'drill'])
    parser.add_argument('--work-dir', type=Path, required=True)
    parser.add_argument('--report', type=Path, required=True)
    parser.add_argument('--snapshot')
    arguments = parser.parse_args(argv)
    started = datetime.now(timezone.utc)
    timer = time.monotonic()
    previous_mask = os.umask(0o077)
    try:
        validate_repository(os.environ.get('RESTIC_REPOSITORY', ''))
        directory = arguments.work_dir / ('bundle-' + uuid.uuid4().hex)
        if arguments.operation == 'backup':
            url = postgres_url(os.environ['RECOVERY_DATABASE_URL'])
            engine = create_engine(url)
            try:
                manifest = create_bundle(engine, directory, os.environ['RECOVERY_DATA_DIR'],
                                         os.environ['RECOVERY_APP_REVISION'])
            finally:
                engine.dispose()
            report = upload_bundle(directory, os.environ['RECOVERY_HOST_ID'],
                                   os.environ['RECOVERY_PROJECT_ID'])
            report.update(status='backup_verified', as_of=manifest['as_of'],
                          completed_at=datetime.now(timezone.utc).isoformat())
        else:
            control = restore_control_url(os.environ['RECOVERY_CONTROL_URL'])
            if not arguments.snapshot or not SNAPSHOT_ID.fullmatch(arguments.snapshot):
                raise ValueError('An explicit full snapshot ID is required')
            if arguments.report.exists():
                raise ValueError('A drill requires a new evidence report path')
            download_bundle(arguments.snapshot, directory)
            manifest = verify_bundle(directory)
            name = restore_bundle(directory, control)
            elapsed = time.monotonic() - timer
            report = {'status': 'database_verified', 'database': name,
                      'snapshot_id': arguments.snapshot, 'bundle': str(directory),
                      'application_revision': manifest['application_revision'],
                      'as_of': manifest['as_of'], 'incident_at': started.isoformat(),
                      'database_restore_seconds': elapsed, 'application_verified': False,
                      'gates': recovery_gates(manifest['as_of'], started, elapsed)}
        write_report(arguments.report, report)
        print(json.dumps(report))
        return 0 if all(report.get('gates', {}).values()) else 1
    except Exception:
        # Last-success evidence remains unchanged. Schedulers alert on nonzero exit.
        # Do not print exceptions: DB/client errors may include operator credentials.
        print(json.dumps({'status': 'failed', 'operation': arguments.operation,
                          'message': 'Recovery operation failed; check operator configuration and dependencies'}))
        return 1
    finally:
        os.umask(previous_mask)


if __name__ == '__main__':
    raise SystemExit(main())
