"""Fail-closed deployment checks using disposable data and release assets."""
from importlib import import_module
import json
import xml.etree.ElementTree as ET

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import Session, sessionmaker

from app import config, main
from app.models import NodeInstance, ProjectConfig, Space


@pytest.fixture
def seed_target(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{(tmp_path / 'readiness.db').as_posix()}",
                           connect_args={'check_same_thread': False})
    module = import_module('seed.seed')
    monkeypatch.setattr(module, 'engine', engine)
    monkeypatch.setattr(module, 'SessionLocal', sessionmaker(bind=engine))
    monkeypatch.setattr(module, 'DATA_DIR', tmp_path)
    monkeypatch.delenv('BUSINESS_CONFIG_FILE', raising=False)
    monkeypatch.setattr(config, 'PRODUCTION', False, raising=False)
    yield module, engine, tmp_path
    engine.dispose()


def test_default_seed_has_no_demo_progress_or_fabricated_dates(seed_target):
    seed, engine, _ = seed_target
    seed.seed()
    with Session(engine) as db:
        assert not db.scalars(select(NodeInstance)).all()
        assert db.get(ProjectConfig, (config.PROJECT_ID, 'opening_date')).value is None
        assert db.get(ProjectConfig, (config.PROJECT_ID, 'milestones')).value == {}
        assert db.get(ProjectConfig, (config.PROJECT_ID, 'demo_seeded')).value is False


def test_valid_business_configuration_is_seeded_once_without_overwriting_later_data(seed_target, monkeypatch):
    seed, engine, directory = seed_target
    business = directory / 'business.json'
    business.write_text(json.dumps({'project_name': 'Approved Test Project',
        'opening_date': '2028-05-01', 'milestones': {'inspection': '2028-04-01'}}))
    monkeypatch.setenv('BUSINESS_CONFIG_FILE', str(business))
    seed.seed(demo=False)
    with Session(engine) as db:
        opening = db.get(ProjectConfig, (config.PROJECT_ID, 'opening_date'))
        assert opening.value == '2028-05-01'
        opening.value = '2028-06-01'; db.commit()
    seed.seed(demo=False)
    with Session(engine) as db:
        assert db.get(ProjectConfig, (config.PROJECT_ID, 'opening_date')).value == '2028-06-01'


@pytest.mark.parametrize('value', [None, {}, {'project_name': 'Test', 'opening_date': '2028-02-30',
                                            'milestones': {'inspection': '2028-04-01'}}])
def test_production_seed_rejects_missing_or_invalid_business_configuration(seed_target, monkeypatch, value):
    seed, _, directory = seed_target
    monkeypatch.setattr(config, 'PRODUCTION', True, raising=False)
    if value is not None:
        path = directory / 'invalid.json'; path.write_text(json.dumps(value))
        monkeypatch.setenv('BUSINESS_CONFIG_FILE', str(path))
    with pytest.raises(ValueError, match='[Bb]usiness configuration'):
        seed.seed(demo=False)


def test_production_seed_rejects_demo(seed_target, monkeypatch):
    seed, _, _ = seed_target
    monkeypatch.setattr(config, 'PRODUCTION', True, raising=False)
    with pytest.raises(ValueError, match='[Dd]emo'):
        seed.seed(demo=True)


def test_production_bootstrap_requires_private_password_and_creates_only_admin(seed_target, monkeypatch):
    from app.models import User
    from app.security import verify_password
    seed, engine, directory = seed_target
    path = directory / 'business.json'
    path.write_text(json.dumps({'project_name': 'Test', 'opening_date': '2028-05-01',
                               'milestones': {'inspection': '2028-04-01'}}))
    monkeypatch.setenv('BUSINESS_CONFIG_FILE', str(path))
    monkeypatch.setattr(config, 'PRODUCTION', True)
    monkeypatch.delenv('BOOTSTRAP_ADMIN_PASSWORD', raising=False)
    with pytest.raises(ValueError, match='BOOTSTRAP_ADMIN_PASSWORD'):
        seed.seed()
    with Session(engine) as db:
        assert not db.scalars(select(Space)).all()
    monkeypatch.setenv('BOOTSTRAP_ADMIN_PASSWORD', 'Isolated-bootstrap-982!')
    seed.seed()
    with Session(engine) as db:
        users = db.scalars(select(User)).all()
        assert len(users) == 1 and users[0].username == 'admin'
        assert users[0].must_change_password
        assert verify_password('Isolated-bootstrap-982!', users[0].password_hash)
    monkeypatch.delenv('BOOTSTRAP_ADMIN_PASSWORD')
    seed.seed()


def test_explicit_demo_seed_cannot_keep_a_false_production_marker(seed_target):
    seed, engine, _ = seed_target
    seed.seed()
    seed.seed(demo=True)
    with Session(engine) as db:
        assert db.get(ProjectConfig, (config.PROJECT_ID, 'demo_seeded')).value is True


def test_auto_seed_failure_prevents_application_startup(monkeypatch):
    seed = import_module('seed.seed')
    monkeypatch.setattr(main, 'AUTO_SEED', True)
    def unavailable():
        raise RuntimeError('seed unavailable')
    monkeypatch.setattr(seed, 'seed', unavailable)
    with pytest.raises(RuntimeError, match='seed unavailable'):
        with TestClient(main.app):
            pass


@pytest.fixture
def ready_release(seed_target, monkeypatch):
    from app import readiness
    seed, engine, directory = seed_target
    seed.seed(demo=False)
    with Session(engine) as db:
        for key, value in {'opening_date': '2028-05-01', 'milestones': {'inspection': '2028-04-01'},
                           'project_name': 'Test Project'}.items():
            db.get(ProjectConfig, (config.PROJECT_ID, key)).value = value
        db.commit()
        for floor in ('L1', 'B1'):
            root = ET.Element('svg', {'data-release': '1'})
            zones = ET.SubElement(root, 'g', {'id': 'layer-zones'})
            for shop in db.scalars(select(Space).where(Space.floor == floor)):
                ET.SubElement(zones, 'path', {'class': 'space', 'id': shop.svg_element_id,
                                            'data-space-uid': shop.space_uid})
            ET.ElementTree(root).write(directory / f'{floor}_release.svg', encoding='utf-8')
    monkeypatch.setattr(readiness, 'engine', engine)
    monkeypatch.setattr(readiness, 'RELEASE_SVG_DIR', directory)
    return readiness, engine, directory


def test_readiness_accepts_consistent_release_and_keeps_liveness_separate(ready_release):
    readiness, _, _ = ready_release
    assert readiness.check_readiness()['status'] == 'ready'
    with TestClient(main.app) as client:
        assert client.get('/api/health/live').status_code == 200
        response = client.get('/api/health/ready')
        assert response.status_code == 200, response.text
    with TestClient(main.app) as client:
        main.app.state.started = False
        assert client.get('/api/health/live').status_code == 200
        assert client.get('/api/health/ready').status_code == 503


@pytest.mark.parametrize('fault', ['uid', 'duplicate', 'missing', 'migration', 'business', 'database'])
def test_readiness_rejects_corruption_without_leaking_details(ready_release, fault):
    readiness, engine, directory = ready_release
    if fault in ('uid', 'duplicate', 'missing'):
        path = directory / 'L1_release.svg'
        if fault == 'missing':
            path.rename(directory / 'withheld.svg')
        else:
            tree = ET.parse(path)
            zones = tree.getroot().find('g')
            if fault == 'uid':
                zones[0].set('data-space-uid', 'mismatched-secret-uid')
            else:
                zones.append(ET.fromstring(ET.tostring(zones[0])))
            tree.write(path, encoding='utf-8')
    elif fault == 'migration':
        with engine.begin() as conn:
            conn.execute(text("UPDATE alembic_version SET version_num='0001'"))
    elif fault == 'business':
        with Session(engine) as db:
            db.get(ProjectConfig, (config.PROJECT_ID, 'opening_date')).value = 'bad-secret-date'
            db.commit()
    else:
        from sqlalchemy import event
        def unavailable(*args):
            raise RuntimeError('secret database connection string')
        event.listen(engine, 'before_cursor_execute', unavailable)
    with TestClient(main.app) as client:
        assert client.get('/api/health/live').status_code == 200
        response = client.get('/api/health/ready')
        assert response.status_code == 503, response.text
        assert 'secret' not in response.text
        expected = {'uid': 'release', 'duplicate': 'release', 'missing': 'release',
                    'migration': 'migrations', 'business': 'business_config', 'database': 'database'}[fault]
        assert response.json()['checks'][expected] is False


def test_release_build_uses_isolated_registry_and_drawn_area(seed_target):
    import os
    import subprocess
    import sys
    from pathlib import Path
    seed, engine, directory = seed_target
    seed.seed()
    with Session(engine) as db:
        shop = db.scalar(select(Space))
        shop.area_m2 = 90000
        db.commit()
    seed.seed()
    environment = {**os.environ, 'CHOUKAI_DATA_DIR': str(directory),
                   'CHOUKAI_RELEASE_DIR': str(directory / 'release')}
    script = Path(__file__).resolve().parents[1] / 'scripts' / 'build_release_svg.py'
    result = subprocess.run([sys.executable, '-B', str(script), '--report-dir', str(directory / 'reports')],
                            env=environment, capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stdout + result.stderr
    with Session(engine) as db:
        expected = {s.space_uid for s in db.scalars(select(Space))}
    found = set()
    for floor in ('L1', 'B1'):
        root = ET.parse(directory / 'release' / f'{floor}_release.svg').getroot()
        found.update(el.get('data-space-uid') for el in root.iter() if el.get('data-space-uid'))
        assert json.loads((directory / 'reports' / f'{floor}_release_report.json').read_text())['passed']
    assert found == expected and len(found) == 97


def test_production_does_not_start_with_unqualified_database(ready_release, monkeypatch):
    monkeypatch.setattr(config, 'PRODUCTION', True, raising=False)
    with pytest.raises(RuntimeError, match='readiness'):
        with TestClient(main.app):
            pass
