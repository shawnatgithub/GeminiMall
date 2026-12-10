"""Test database selection must never accept a business database as a test target."""
import pytest


@pytest.mark.parametrize('url', [
    'sqlite:///business.db', 'postgresql+psycopg://localhost/choukai',
    'postgresql+psycopg://localhost/postgres', 'postgresql+psycopg://localhost/choukai_test_existing',
])
def test_postgres_fixture_rejects_non_control_databases(url):
    from postgres_database import control_url
    with pytest.raises(ValueError, match='choukai_test_control'):
        control_url(url)


def test_postgres_fixture_accepts_only_explicit_control_database():
    from postgres_database import control_url
    result = control_url('postgresql+psycopg://localhost/choukai_test_control')
    assert result.database == 'choukai_test_control'
    assert result.get_backend_name() == 'postgresql'


def test_browser_environment_never_inherits_business_database_or_assets(tmp_path, monkeypatch):
    from qualification_server import isolated_environment
    monkeypatch.setenv('DATABASE_URL', 'postgresql://private/business')
    monkeypatch.setenv('CHOUKAI_DATA_DIR', '/private/business')
    monkeypatch.setenv('APP_ENV', 'production')
    monkeypatch.setenv('BUSINESS_CONFIG_FILE', '/private/business.json')
    first = isolated_environment(tmp_path)
    second = isolated_environment(tmp_path)
    assert first['DATABASE_URL'] != second['DATABASE_URL']
    assert first['DATABASE_URL'].startswith('sqlite:///')
    assert first['APP_ENV'] == 'development'
    assert first['AUTO_SEED'] == '0'
    assert first['IMPORT_DISPATCHER'] == '1'
    assert first['PROJECT_ID'] == 'choukai-qualification'
    for key in ('CHOUKAI_DATA_DIR', 'BUSINESS_CONFIG_FILE'):
        from pathlib import Path
        assert Path(first[key]).is_relative_to(tmp_path)
    assert 'CHOUKAI_RELEASE_DIR' not in first          # 变量已退役, 继承到就是 bug
    assert 'private' not in first['DATABASE_URL']


def test_browser_fixture_prepares_real_isolated_shops_assets_and_login_gating(tmp_path):
    import json
    import os
    from pathlib import Path
    import subprocess
    import sys
    from sqlalchemy import create_engine, text
    script = Path(__file__).with_name('qualification_server.py')
    result = subprocess.run([sys.executable, '-B', str(script), '--prepare-only',
                             '--artifacts', str(tmp_path)], capture_output=True, text=True,
                            encoding='utf-8', timeout=90, env=os.environ.copy())
    assert result.returncode == 0, result.stderr
    report = json.loads(result.stdout.strip().splitlines()[-1])
    assert report['database'] == 'sqlite' and report['shops'] == 97
    directory = Path(report['data_dir'])
    assert directory.is_relative_to(tmp_path)
    assert set(report['revisions']) == {'L1', 'B1'}
    assert all(Path(path).is_file() for path in report['revisions'].values())
    engine = create_engine(f"sqlite:///{(directory / 'qualification.db').as_posix()}")
    try:
        with engine.connect() as db:
            assert db.scalar(text('SELECT count(*) FROM spaces')) == 97
            assert db.scalar(text("SELECT must_change_password FROM users WHERE username='qa01'")) == 1
            assert db.scalar(text("SELECT role FROM users WHERE username='qa53'")) == 'viewer'
    finally:
        engine.dispose()


@pytest.mark.parametrize('control', ['', 'sqlite:///business.db',
                                  'postgresql://localhost/business'])
def test_browser_postgres_mode_rejects_missing_or_business_target(tmp_path, control):
    import os
    from pathlib import Path
    import subprocess
    import sys
    result = subprocess.run([sys.executable, '-B', str(Path(__file__).with_name('qualification_server.py')),
                             '--prepare-only', '--database', 'postgresql', '--artifacts', str(tmp_path)],
                            capture_output=True, text=True, encoding='utf-8', timeout=20,
                            env={**os.environ, 'QUALIFICATION_POSTGRES_CONTROL_URL': control})
    assert result.returncode != 0
    assert 'choukai_test_control' in result.stderr
    assert not list(tmp_path.rglob('qualification.db'))


@pytest.mark.parametrize('shops', [97, 194])
def test_load_fixture_has_four_layers_and_unique_matching_svg_identity(tmp_path, shops):
    import json
    import os
    from pathlib import Path
    import subprocess
    import sys
    import xml.etree.ElementTree as ET
    from sqlalchemy import create_engine, text
    result = subprocess.run([sys.executable, '-B', str(Path(__file__).with_name('qualification_server.py')),
                             '--prepare-only', '--load-data', '--shops', str(shops), '--artifacts', str(tmp_path)],
                            capture_output=True, text=True, encoding='utf-8', timeout=90, env=os.environ.copy())
    assert result.returncode == 0, result.stderr
    report = json.loads(result.stdout.strip().splitlines()[-1])
    assert report['shops'] == shops and report['workload'] == 'populated'
    directory = Path(report['data_dir'])
    engine = create_engine(f"sqlite:///{(directory / 'qualification.db').as_posix()}")
    try:
        with engine.connect() as db:
            rows = db.execute(text('SELECT space_uid, svg_element_id, floor FROM spaces')).all()
            assert len(rows) == shops
            assert {row.floor for row in rows} == {'L1', 'B1'}
            assert db.scalar(text('SELECT count(*) FROM node_instances')) >= shops * 15
            assert db.scalar(text('SELECT count(DISTINCT space_uid) FROM space_conditions')) == shops
            assert db.scalar(text('SELECT count(DISTINCT space_uid) FROM rectification_issues')) == shops
            assert db.scalar(text('SELECT count(*) FROM shop_leases')) == shops
            assert db.scalar(text('SELECT count(*) FROM shop_revisions')) == shops
            for floor in ('L1', 'B1'):
                svg = ET.parse(report['revisions'][floor])
                paths = [el for el in svg.iter() if 'space' in el.get('class', '').split()]
                expected = {row.space_uid for row in rows if row.floor == floor}
                drawn = {el.get('data-space-uid') for el in paths if el.get('data-space-uid')}
                assert drawn == expected               # 转录零悬挂 (§3.2 未落图队列为空)
                assert all(el.get('id') == f"space-{el.get('data-space-uid')}"
                           for el in paths if el.get('data-space-uid'))
                serials = [el.get('data-zone-serial') for el in paths]
                assert all(serials) and len(set(serials)) == len(serials)
                assert all(el.get('d', '').endswith(('Z', 'z')) for el in paths)
    finally:
        engine.dispose()


@pytest.mark.skipif(not __import__('os').environ.get('CHOUKAI_TEST_POSTGRES_URL'),
                    reason='Requires isolated PostgreSQL control server')
def test_browser_postgres_fixture_runs_migrations_seed_and_release_gate(tmp_path):
    import json
    import os
    from pathlib import Path
    import subprocess
    import sys
    result = subprocess.run([sys.executable, '-B', str(Path(__file__).with_name('qualification_server.py')),
                             '--prepare-only', '--database', 'postgresql', '--artifacts', str(tmp_path)],
                            capture_output=True, text=True, encoding='utf-8', timeout=90,
                            env={**os.environ, 'QUALIFICATION_POSTGRES_CONTROL_URL': os.environ['CHOUKAI_TEST_POSTGRES_URL']})
    assert result.returncode == 0, result.stderr
    report = json.loads(result.stdout.strip().splitlines()[-1])
    assert report['database'] == 'postgresql' and report['shops'] == 97
    assert set(report['revisions']) == {'L1', 'B1'}
    assert all(Path(path).is_file() for path in report['revisions'].values())
    assert not list(tmp_path.rglob('qualification.db'))
