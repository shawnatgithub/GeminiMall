"""Recovery contracts use real files/SQL; only external executables are substituted."""
import hashlib
from importlib import import_module
import json
from contextlib import contextmanager
from pathlib import Path
import subprocess

import pytest
from sqlalchemy import create_engine, text


def recovery():
    return import_module('scripts.recovery')


def test_fingerprint_detects_overwritten_facts_even_when_counts_and_ids_match():
    engine = create_engine('sqlite://')
    with engine.begin() as db:
        db.execute(text('CREATE TABLE facts (id INTEGER PRIMARY KEY, note TEXT)'))
        db.execute(text("INSERT INTO facts VALUES (1, 'original')"))
        before = recovery().database_fingerprint(db)
        db.execute(text("UPDATE facts SET note='later work' WHERE id=1"))
        after = recovery().database_fingerprint(db)
        assert before['facts']['rows'] == after['facts']['rows'] == 1
        assert before['facts']['sha256'] != after['facts']['sha256']
        db.execute(text('CREATE TABLE extra (id INTEGER PRIMARY KEY)'))
        assert 'extra' in recovery().database_fingerprint(db)
    engine.dispose()


def test_fingerprint_is_independent_of_insertion_order():
    engine = create_engine('sqlite://')
    with engine.begin() as db:
        db.execute(text('CREATE TABLE facts (id INTEGER PRIMARY KEY, note TEXT)'))
        db.execute(text("INSERT INTO facts VALUES (2, 'b'), (1, 'a')"))
        before = recovery().database_fingerprint(db)
        db.execute(text('DELETE FROM facts'))
        db.execute(text("INSERT INTO facts VALUES (1, 'a'), (2, 'b')"))
        assert recovery().database_fingerprint(db) == before
    engine.dispose()


@pytest.mark.parametrize('url', ['sqlite:///business.db',
    'postgresql://operator:private@host/business', 'postgresql://host/postgres'])
def test_restore_refuses_any_noncontrol_database_before_connecting(url):
    with pytest.raises(ValueError, match='choukai_restore_control'):
        recovery().restore_control_url(url)


def test_restore_accepts_only_explicit_control_database():
    url = recovery().restore_control_url('postgresql://host/choukai_restore_control')
    assert url.database == 'choukai_restore_control'
    assert url.drivername == 'postgresql+psycopg'


@pytest.mark.parametrize('repository', ['', '/local/backups', 's3:http://localhost/bucket',
    'rest:http://remote/repo', 'sftp:localhost:/backup', 's3:https://127.0.0.1/bucket'])
def test_backup_refuses_local_or_unencrypted_destinations(repository):
    with pytest.raises(ValueError, match='remote'):
        recovery().validate_repository(repository)


@pytest.mark.parametrize('repository', ['sftp:backup@backup.company.test:/repository',
    's3:https://backup.company.test/bucket', 'rest:https://backup.company.test/repository'])
def test_encrypted_remote_repository_is_accepted(repository):
    recovery().validate_repository(repository)


def test_postgres_subprocess_credentials_never_enter_command_arguments():
    env = recovery().postgres_environment('postgresql://operator:private@db:5433/live?sslmode=require')
    assert env['PGPASSWORD'] == 'private'
    assert env['PGDATABASE'] == 'live'
    assert env['PGPORT'] == '5433'
    assert env['PGSSLMODE'] == 'require'


def bundle(tmp_path):
    data = b'custom PostgreSQL archive'
    (tmp_path / 'database.dump').write_bytes(data)
    manifest = {'format': 1, 'as_of': '2030-05-01T00:00:00+00:00',
        'application_revision': 'approved-release', 'database': {'facts': {'rows': 1, 'sha256': 'abc'}},
        'files': {'database.dump': hashlib.sha256(data).hexdigest()}}
    (tmp_path / 'manifest.json').write_text(json.dumps(manifest))
    return manifest


def test_corrupt_or_path_escaping_bundle_is_rejected_before_restore(tmp_path):
    module = recovery()
    manifest = bundle(tmp_path)
    assert module.verify_bundle(tmp_path) == manifest
    (tmp_path / 'database.dump').write_bytes(b'corrupted')
    with pytest.raises(ValueError, match='checksum'):
        module.verify_bundle(tmp_path)
    manifest['files'] = {'../outside.dump': 'abc'}
    (tmp_path / 'manifest.json').write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match='path'):
        module.verify_bundle(tmp_path)
    # verify_bundle 现在允许 revisions/… 子路径, 但仍逐段拒绝 ".."
    manifest['files'] = {'revisions/L1/a/../../outside.svg': 'abc'}
    (tmp_path / 'manifest.json').write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match='path'):
        module.verify_bundle(tmp_path)


def _make_dir_link(link, target):
    """建一个目录链接: resolve() 会跳出 bundle, 但叶子文件本身不是 symlink。
    posix 用 symlink, windows 用无需管理员权限的 junction, 都不行则 skip。"""
    import os
    try:
        os.symlink(str(target), str(link), target_is_directory=True)
        return
    except (OSError, NotImplementedError):
        pass
    if os.name == 'nt':
        made = subprocess.run(['cmd', '/c', 'mklink', '/J', str(link), str(target)],
                              capture_output=True)
        if made.returncode == 0:
            return
    pytest.skip('platform cannot create an unprivileged directory link')


def test_verify_bundle_rejects_directory_link_escaping_the_bundle(tmp_path):
    # 扁平名改嵌套后新引入的缝: 祖先目录被链接到卷外, 叶子是合法文件,
    # 旧代码只判叶子 is_symlink → 会把 bundle 外的字节当成已校验的产物。
    module = recovery()
    outside = tmp_path / 'outside'
    (outside / 'L1').mkdir(parents=True)
    payload = b'<svg data-release="1"/>'
    (outside / 'L1' / 'L1_release.svg').write_bytes(payload)
    bundle = tmp_path / 'bundle'
    bundle.mkdir()
    (bundle / 'database.dump').write_bytes(b'dump')
    _make_dir_link(bundle / 'revisions', outside)
    manifest = {'format': 1, 'as_of': '2030-05-01T00:00:00+00:00',
        'application_revision': 'release-123', 'database': {'facts': {'rows': 1, 'sha256': 'abc'}},
        'files': {'database.dump': hashlib.sha256(b'dump').hexdigest(),
                  'revisions/L1/L1_release.svg': hashlib.sha256(payload).hexdigest()}}
    (bundle / 'manifest.json').write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match='path'):
        module.verify_bundle(bundle)


def test_failed_external_command_does_not_leak_secrets(monkeypatch):
    module = recovery()
    def failed(*args, **kwargs):
        return subprocess.CompletedProcess(args[0], 3, stdout='private', stderr='credential=private')
    monkeypatch.setattr(module.subprocess, 'run', failed)
    with pytest.raises(RuntimeError, match='exit 3') as failure:
        module.run(['restic', 'backup', '/private'])
    assert 'private' not in str(failure.value)


def test_offhost_backup_is_checked_before_retention_and_keeps_thirty_sets(tmp_path, monkeypatch):
    module = recovery()
    bundle(tmp_path)
    commands = []
    snapshot = 'a' * 64
    def execute(args, **kwargs):
        commands.append(args)
        if args[1] == 'backup':
            assert str(tmp_path.resolve()) in args
            return json.dumps({'message_type': 'summary', 'snapshot_id': snapshot})
        if args[1] == 'snapshots':
            return json.dumps([{'id': snapshot}])
        return ''
    monkeypatch.setattr(module, 'run', execute)
    result = module.upload_bundle(tmp_path, 'primary', 'choukai-mvp')
    assert result['snapshot_id'] == snapshot
    assert result['retained_sets'] == 1
    assert result['retention_qualified'] is False
    assert [args[1] for args in commands] == ['backup', 'check', 'forget', 'snapshots']
    retention = commands[2]
    assert retention[retention.index('--keep-last') + 1] == '30'
    assert retention[retention.index('--group-by') + 1] == 'host,tags'
    assert retention[retention.index('--tag') + 1] == 'choukai,choukai-mvp'


def test_failed_repository_check_cannot_remove_any_snapshot(tmp_path, monkeypatch):
    module = recovery()
    bundle(tmp_path)
    commands = []
    def execute(args, **kwargs):
        commands.append(args[1])
        if args[1] == 'backup':
            return json.dumps({'message_type': 'summary', 'snapshot_id': 'a' * 64})
        raise RuntimeError('repository check failed')
    monkeypatch.setattr(module, 'run', execute)
    with pytest.raises(RuntimeError, match='repository check'):
        module.upload_bundle(tmp_path, 'primary', 'choukai-mvp')
    assert commands == ['backup', 'check']


@pytest.mark.parametrize('age,elapsed,expected', [(86400, 14400, True), (86401, 1, False),
    (1, 14401, False), (-1, 1, False)])
def test_recovery_gate_enforces_rpo_and_rto(age, elapsed, expected):
    from datetime import datetime, timedelta, timezone
    start = datetime(2030, 5, 1, tzinfo=timezone.utc)
    result = recovery().recovery_gates(start.isoformat(), start + timedelta(seconds=age), elapsed)
    assert all(result.values()) is expected


def test_backup_archives_pointer_addressed_artifacts(tmp_path, monkeypatch):
    module = recovery()
    rid = 'a' * 16
    key = f'revisions/L1/{rid}/L1_release.svg'
    volume = tmp_path / 'volume'
    artifact = volume / Path(key)                      # 备份工具看到的是卷根
    artifact.parent.mkdir(parents=True)
    artifact.write_text(
        f'<svg data-release="1" data-revision="{rid}"><g id="layer-zones">'
        '<path class="space" id="space-uid-1" data-zone-serial="L1-ZONE-01"'
        ' data-space-uid="uid-1"/>'
        '<path class="space" id="L1-ZONE-02" data-zone-serial="L1-ZONE-02"/></g></svg>',
        encoding='utf-8')
    engine = create_engine('sqlite://')
    with engine.begin() as db:
        for ddl in ("CREATE TABLE spaces (space_uid TEXT PRIMARY KEY, floor TEXT, status TEXT)",
                    "CREATE TABLE plan_revisions (revision_id TEXT PRIMARY KEY, floor TEXT, status TEXT)",
                    "CREATE TABLE space_adjudications (revision_id TEXT, zone_serial TEXT, space_uid TEXT)",
                    "CREATE TABLE floor_release_pointers (floor TEXT, revision_id TEXT, artifact_path TEXT)"):
            db.execute(text(ddl))
        db.execute(text(f"INSERT INTO plan_revisions VALUES ('{rid}', 'L1', 'published')"))
        db.execute(text("INSERT INTO spaces VALUES ('uid-1', 'L1', 'active')"))
        db.execute(text(f"INSERT INTO space_adjudications VALUES ('{rid}', 'L1-ZONE-01', 'uid-1'), "
                        f"('{rid}', 'L1-ZONE-02', NULL)"))
        db.execute(text("INSERT INTO floor_release_pointers VALUES "
                        f"('L1', '{rid}', '/srv/app/backend/data/{key}')"))

    @contextmanager
    def snapshot(_engine):
        with engine.connect() as db:
            yield db, 'exported-snapshot', '2030-05-01T00:00:00+00:00'
    monkeypatch.setattr(module, 'read_snapshot', snapshot)
    def dump(args, **kwargs):
        assert args[0] == 'pg_dump' and '--snapshot=exported-snapshot' in args
        Path(args[args.index('--file') + 1]).write_bytes(b'archive')
        return ''
    monkeypatch.setattr(module, 'run', dump)
    monkeypatch.setattr(module, 'postgres_environment', lambda url: {})
    directory = tmp_path / 'backup'
    manifest = module.create_bundle(engine, directory, volume, 'release-123')
    assert module.verify_bundle(directory) == manifest
    assert set(manifest['files']) == {'database.dump', key}
    assert (directory / key).is_file()                 # 卷内相对布局在包里保持不变
    with pytest.raises(FileExistsError):
        module.create_bundle(engine, directory, volume, 'release-123')
    # 等数换号: uid 挂到别的分区上, 产物与裁决行不再同源
    artifact.write_text(artifact.read_text().replace('data-space-uid="uid-1"',
                                                     'data-space-uid="uid-9"'), encoding='utf-8')
    with pytest.raises(ValueError, match='identity'):
        module.create_bundle(engine, tmp_path / 'mismatched', volume, 'release-123')
    engine.dispose()


@pytest.mark.parametrize('corrupt_restore', [False, True])
def test_restore_verifies_all_facts_on_fresh_database(tmp_path, monkeypatch, corrupt_restore):
    module = recovery()
    engine = create_engine('sqlite://')
    with engine.begin() as db:
        db.execute(text('CREATE TABLE facts (id INTEGER PRIMARY KEY, note TEXT)'))
        db.execute(text("INSERT INTO facts VALUES (1, 'original')"))
        expected = module.database_fingerprint(db)
        db.execute(text('DROP TABLE facts'))
    manifest = bundle(tmp_path)
    manifest['database'] = expected
    (tmp_path / 'manifest.json').write_text(json.dumps(manifest))
    url = module.restore_control_url('postgresql://operator:private@isolated/choukai_restore_control')
    target = url.set(database='choukai_restore_0123456789abcdef')
    monkeypatch.setattr(module, 'allocate_restore_database', lambda control: (target, engine))
    def restore(args, **kwargs):
        assert args[0] == 'pg_restore'
        assert '--single-transaction' in args and '--exit-on-error' in args
        assert '--clean' not in args and '--create' not in args
        assert kwargs['env']['PGDATABASE'] == 'choukai_restore_0123456789abcdef'
        with engine.begin() as db:
            db.execute(text('CREATE TABLE facts (id INTEGER PRIMARY KEY, note TEXT)'))
            db.execute(text('INSERT INTO facts VALUES (1, :note)'),
                       {'note': 'changed' if corrupt_restore else 'original'})
        return ''
    monkeypatch.setattr(module, 'run', restore)
    if corrupt_restore:
        with pytest.raises(ValueError, match='fingerprint'):
            module.restore_bundle(tmp_path, url)
    else:
        assert module.restore_bundle(tmp_path, url) == 'choukai_restore_0123456789abcdef'


def test_corrupt_bundle_never_allocates_a_database(tmp_path, monkeypatch):
    module = recovery()
    bundle(tmp_path)
    (tmp_path / 'database.dump').write_bytes(b'corrupt')
    def forbidden(*args):
        pytest.fail('A corrupt backup must not allocate a database')
    monkeypatch.setattr(module, 'allocate_restore_database', forbidden)
    with pytest.raises(ValueError, match='checksum'):
        module.restore_bundle(tmp_path, 'postgresql://host/choukai_restore_control')


def test_restore_download_requires_full_id_and_fresh_directory(tmp_path, monkeypatch):
    module = recovery()
    with pytest.raises(ValueError, match='snapshot'):
        module.download_bundle('latest', tmp_path / 'fresh')
    with pytest.raises(FileExistsError):
        module.download_bundle('a' * 64, tmp_path)
    commands = []
    def execute(args, **kwargs):
        commands.append(args)
        if args[1] == 'snapshots':
            return json.dumps([{'id': 'a' * 64, 'paths': ['/work/backup-123']}])
        return ''
    monkeypatch.setattr(module, 'run', execute)
    module.download_bundle('a' * 64, tmp_path / 'fresh')
    assert [args[1] for args in commands] == ['snapshots', 'check', 'restore']
    assert commands[2][2] == 'a' * 64 + ':/work/backup-123'
    assert '--read-data' in commands[1]


def test_backup_cli_publishes_only_verified_success(tmp_path, monkeypatch, capsys):
    module = recovery()
    monkeypatch.setenv('RESTIC_REPOSITORY', 's3:https://backup.company.test/bucket')
    monkeypatch.setenv('RECOVERY_DATABASE_URL', 'postgresql://operator:private@db/live')
    monkeypatch.setenv('RECOVERY_DATA_DIR', str(tmp_path))
    monkeypatch.setenv('RECOVERY_APP_REVISION', 'release-123')
    monkeypatch.setenv('RECOVERY_HOST_ID', 'primary')
    monkeypatch.setenv('RECOVERY_PROJECT_ID', 'choukai-mvp')
    monkeypatch.setattr(module, 'create_engine', lambda *args, **kwargs: create_engine('sqlite://'))
    monkeypatch.setattr(module, 'create_bundle', lambda *args: {'as_of': '2030-05-01T00:00:00+00:00'})
    def failure(*args):
        raise RuntimeError('repository URL contains private credential')
    monkeypatch.setattr(module, 'upload_bundle', failure)
    report = tmp_path / 'latest-backup.json'
    arguments = ['backup', '--work-dir', str(tmp_path / 'work'), '--report', str(report)]
    assert module.main(arguments) == 1
    assert not report.exists()
    assert 'private' not in capsys.readouterr().out
    monkeypatch.setattr(module, 'upload_bundle', lambda *args: {
        'snapshot_id': 'a' * 64, 'retained_sets': 1, 'retention_qualified': False})
    assert module.main(arguments) == 0
    result = json.loads(report.read_text())
    assert result['status'] == 'backup_verified'
    assert result['as_of'] == '2030-05-01T00:00:00+00:00'
    assert result['retention_qualified'] is False
    assert 'private' not in report.read_text()


def test_real_postgres_archive_and_restic_round_trip(tmp_path, monkeypatch):
    import os
    import shutil
    import xml.etree.ElementTree as ET
    from app.db import engine
    if not os.environ.get('CHOUKAI_TEST_POSTGRES_URL'):
        pytest.skip('Requires the isolated PostgreSQL qualification server')
    if os.name != 'posix' or not all(shutil.which(name) for name in ('pg_dump', 'pg_restore', 'restic')):
        pytest.skip('Requires Linux PostgreSQL clients and restic')
    from postgres_database import disposable_postgres
    module = recovery()
    from sqlalchemy import select
    from app import releases
    from app.bootstrap_release import bootstrap_floor
    from app.db import SessionLocal
    from app.models import FloorReleasePointer
    monkeypatch.setattr(releases, 'STORAGE_ROOT', tmp_path / 'revisions')
    try:
        with SessionLocal.begin() as db:
            for floor in ('L1', 'B1'):
                assert not bootstrap_floor(db, floor)['report'].get('errors')
        # Local repository is for the integration test only; the CLI rejects it.
        monkeypatch.setenv('RESTIC_REPOSITORY', str(tmp_path / 'repository'))
        monkeypatch.setenv('RESTIC_PASSWORD', 'isolated-test-repository-only')
        module.run(['restic', 'init'])
        directory = tmp_path / 'bundle'
        manifest = module.create_bundle(engine, directory, tmp_path, 'qualification-fixture')
        with SessionLocal() as s:
            pointers = s.scalars(select(FloorReleasePointer)).all()
        assert pointers and all(
            module.bundle_key(p.artifact_path) in manifest['files'] for p in pointers)
        first = None
        result = None
        for _ in range(31):
            result = module.upload_bundle(directory, 'qualification', 'fixture')
            first = first or result['snapshot_id']
        assert result['retained_sets'] == 30 and result['retention_qualified'] is True
        assert result['snapshot_id'] != first
    finally:
        # 转录写进的是全套测试共用的那个库, 只清本用例自己的三类行 (L1/B1 平时没有指针)。
        with engine.begin() as db:
            ids = [row[0] for row in db.execute(text(
                "SELECT revision_id FROM plan_revisions WHERE floor IN ('L1','B1')"))]
            for rid in ids:
                db.execute(text("DELETE FROM space_adjudications WHERE revision_id=:r"), {'r': rid})
            db.execute(text("DELETE FROM floor_release_pointers WHERE floor IN ('L1','B1')"))
            db.execute(text("DELETE FROM plan_revisions WHERE floor IN ('L1','B1')"))
    with engine.begin() as db:
        uid, original = db.execute(text(
            "SELECT space_uid, name FROM spaces WHERE status='active' ORDER BY space_code LIMIT 1")).one()
        db.execute(text("UPDATE spaces SET name='later production write' WHERE space_uid=:uid"), {'uid': uid})
    try:
        restored = tmp_path / 'downloaded'
        module.download_bundle(result['snapshot_id'], restored)
        assert module.verify_bundle(restored) == manifest
        with disposable_postgres(os.environ['CHOUKAI_TEST_POSTGRES_URL']) as target:
            monkeypatch.setattr(module, 'allocate_restore_database', lambda control: (target.url, target))
            name = module.restore_bundle(restored, 'postgresql://isolated/choukai_restore_control')
            assert name == target.url.database
            with target.connect() as db:
                assert module.database_fingerprint(db) == manifest['database']
                assert db.scalar(text("SELECT name FROM spaces WHERE space_uid=:uid"), {'uid': uid}) != 'later production write'
            from alembic import command
            from alembic.config import Config
            from pathlib import Path
            with pytest.raises(Exception, match='Destructive downgrade'):
                with target.begin() as conn:
                    config = Config(str(Path(__file__).resolve().parents[1] / 'alembic.ini'))
                    config.attributes['connection'] = conn
                    command.downgrade(config, '-1')
            with target.connect() as db:
                assert module.database_fingerprint(db) == manifest['database']
        with engine.connect() as db:
            assert db.scalar(text("SELECT name FROM spaces WHERE space_uid=:uid"), {'uid': uid}) == 'later production write'
    finally:
        with engine.begin() as db:
            db.execute(text("UPDATE spaces SET name=:name WHERE space_uid=:uid"),
                       {'name': original, 'uid': uid})


def test_drill_report_does_not_claim_application_recovery(tmp_path, monkeypatch):
    module = recovery()
    monkeypatch.setenv('RESTIC_REPOSITORY', 's3:https://backup.company.test/bucket')
    monkeypatch.setenv('RECOVERY_CONTROL_URL', 'postgresql://operator:private@isolated/choukai_restore_control')
    def download(snapshot, directory):
        directory.mkdir(parents=True)
        manifest = bundle(directory)
        manifest['as_of'] = '2020-01-01T00:00:00+00:00'
        (directory / 'manifest.json').write_text(json.dumps(manifest))
    monkeypatch.setattr(module, 'download_bundle', download)
    monkeypatch.setattr(module, 'restore_bundle', lambda *args: 'choukai_restore_0123456789abcdef')
    report = tmp_path / 'drill.json'
    assert module.main(['drill', '--snapshot', 'a' * 64, '--work-dir', str(tmp_path / 'work'),
                        '--report', str(report)]) == 1
    result = json.loads(report.read_text())
    assert result['status'] == 'database_verified'
    assert result['database'] == 'choukai_restore_0123456789abcdef'
    assert result['application_verified'] is False
    assert result['gates']['rpo_within_24_hours'] is False
    assert result['gates']['rto_within_4_hours'] is True
    assert 'private' not in report.read_text()


def test_operator_alert_is_routed_without_sending_environment_secrets(monkeypatch, capsys):
    module = import_module('scripts.notify_operator')
    monkeypatch.setenv('ALERT_WEBHOOK_URL', 'https://alerts.company.test/private')
    monkeypatch.setenv('ALERT_RECIPIENT', 'operations-oncall')
    monkeypatch.setenv('DATABASE_URL', 'postgresql://private:private@db/business')
    requests = []
    class Response:
        status = 204
        def __enter__(self): return self
        def __exit__(self, *args): pass
    def send(request, timeout):
        requests.append(request)
        return Response()
    monkeypatch.setattr(module, 'urlopen', send)
    assert module.main(['choukai-backup.service']) == 0
    data = json.loads(requests[0].data)
    assert data['recipient'] == 'operations-oncall'
    assert data['service'] == 'choukai-backup.service'
    assert data['severity'] == 'critical'
    assert 'private' not in requests[0].data.decode()
    monkeypatch.setenv('ALERT_WEBHOOK_URL', 'http://alerts.company.test/private')
    assert module.main(['choukai-backup.service']) == 1
    assert len(requests) == 1
    assert 'private' not in capsys.readouterr().out
