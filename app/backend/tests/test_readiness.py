"""Fail-closed deployment checks using disposable data and release assets."""
from importlib import import_module
import json
from pathlib import Path
import xml.etree.ElementTree as ET

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import Session, sessionmaker

from app import config, main
from app.models import FloorReleasePointer, NodeInstance, PlanRevision, ProjectConfig, Space
from app.svg_primitives import SVG_NS

ET.register_namespace('', SVG_NS)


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
    """真跑一次上线转录得到指针 + 真产物: 夹具不再手捏"看着像"的 SVG。

    返回的第三个值是 {floor: 产物绝对路径}, 故障用例要改写的就是这些文件;
    readiness 只读指针里记录的路径, 所以夹具不需要再 patch 任何目录常量。
    """
    from app import readiness, releases
    from app.bootstrap_release import bootstrap_floor
    seed, engine, directory = seed_target
    seed.seed(demo=False)
    with Session(engine) as db:
        for key, value in {'opening_date': '2028-05-01', 'milestones': {'inspection': '2028-04-01'},
                           'project_name': 'Test Project'}.items():
            db.get(ProjectConfig, (config.PROJECT_ID, key)).value = value
        db.commit()
    monkeypatch.setattr(releases, 'STORAGE_ROOT', directory / 'revisions')
    with Session(engine) as db:
        for floor in ('L1', 'B1'):
            out = bootstrap_floor(db, floor)
            # 上线输入必须零悬挂: 图上每个分区都有铺位, 每个铺位都在图上 (§3.2)
            assert out['claimed'] == out['zone_count'] > 0, out
            assert out['not_on_plan'] == 0 and out['unplaced_spaces'] == 0, out
        db.commit()
        paths = {p.floor: Path(p.artifact_path)
                 for p in db.scalars(select(FloorReleasePointer))}
    monkeypatch.setattr(readiness, 'engine', engine)
    assert set(paths) == {'L1', 'B1'}
    return readiness, engine, paths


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


@pytest.mark.parametrize('fault', ['uid', 'duplicate', 'deleted_zone', 'missing_file',
                                   'revision_attr', 'status', 'migration', 'business', 'database'])
def test_readiness_rejects_corruption_without_leaking_details(ready_release, fault):
    readiness, engine, paths = ready_release
    if fault in ('uid', 'duplicate', 'deleted_zone', 'revision_attr'):
        path = paths['L1']
        root = ET.parse(path).getroot()
        zones = root.find(f'{{{SVG_NS}}}g[@id="layer-zones"]')
        if fault == 'uid':                      # 等数换号: uid 挂到了别的分区上
            zones[0].set('data-space-uid', 'mismatched-secret-uid')
        elif fault == 'duplicate':              # 同一个分区被画了两遍
            zones.append(ET.fromstring(ET.tostring(zones[0])))
        elif fault == 'deleted_zone':           # 图上少一个分区, 裁决行还挂着
            zones.remove(zones[0])
        else:                                   # 产物自称是另一个 revision
            root.set('data-revision', 'f' * 16)
        ET.ElementTree(root).write(path, encoding='utf-8')
    elif fault == 'missing_file':
        paths['L1'].rename(paths['L1'].with_name('withheld.svg'))
    elif fault == 'status':                     # 指针回滚到一个非 published 的版本
        with Session(engine) as db:
            rid = db.get(FloorReleasePointer, (config.PROJECT_ID, 'L1')).revision_id
            db.get(PlanRevision, rid).status = 'confirmed'
            db.commit()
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
        assert 'secret' not in response.text and 'withheld' not in response.text
        expected = {'uid': 'release', 'duplicate': 'release', 'deleted_zone': 'release',
                    'missing_file': 'release', 'revision_attr': 'release', 'status': 'release',
                    'migration': 'migrations', 'business': 'business_config',
                    'database': 'database'}[fault]
        assert response.json()['checks'][expected] is False


def test_bootstrap_command_publishes_the_shipped_inputs(seed_target):
    """入口脚本第 2 步的真产物: 仓库里的 CSV + coded SVG 必须过闸, 且让 readiness 变绿。"""
    import os
    import subprocess
    import sys
    from pathlib import Path
    from app import readiness
    seed, engine, directory = seed_target
    seed.seed(demo=False)
    environment = {**os.environ, 'DATABASE_URL': f"sqlite:///{(directory / 'readiness.db').as_posix()}",
                   'CHOUKAI_DATA_DIR': str(directory), 'AUTO_SEED': '0', 'SEED_DEMO': '0',
                   'APP_ENV': 'development', 'PYTHONDONTWRITEBYTECODE': '1'}
    argv = [sys.executable, '-B', '-m', 'app.bootstrap_release', '--floor', 'L1', '--floor', 'B1']

    def run_bootstrap():
        return subprocess.run(argv, cwd=str(Path(__file__).resolve().parents[1]),
                              env=environment, capture_output=True, text=True, timeout=180)

    first = run_bootstrap()
    assert first.returncode == 0, first.stdout + first.stderr
    rows = [json.loads(line) for line in first.stdout.splitlines() if line.startswith('{')]
    assert [row['floor'] for row in rows] == ['L1', 'B1']
    assert all(row['already'] is False and row['not_on_plan'] == 0
               and row['unplaced_spaces'] == 0 and row['claimed'] == row['zone_count'] > 0
               for row in rows), rows
    with Session(engine) as db:
        assert readiness.release_matches(db) is True
    second = run_bootstrap()
    assert second.returncode == 0, second.stdout + second.stderr
    assert all(json.loads(line)['already'] for line in second.stdout.splitlines()
               if line.startswith('{'))
    with Session(engine) as db:
        assert len(db.scalars(select(PlanRevision)).all()) == 2   # 内容寻址 ⇒ 重跑不增行


def test_production_does_not_start_with_unqualified_database(ready_release, monkeypatch):
    monkeypatch.setattr(config, 'PRODUCTION', True, raising=False)
    with pytest.raises(RuntimeError, match='readiness'):
        with TestClient(main.app):
            pass


def test_seed_space_count_is_not_baked_into_the_code(seed_target, monkeypatch, tmp_path):
    """seed 的空间装载不该记住"97"：楼层集合由 SEED_SPACE_FLOORS 决定，数量只判存在与唯一。"""
    seed, engine, _ = seed_target
    csv_dir = tmp_path / 'spaces'
    csv_dir.mkdir()
    (csv_dir / 'L1_spaces.csv').write_text(
        'space_code,leasing_code,level,category,area_m2,cx_m,cy_m,svg_zone_id,code_source\n'
        'L1-SHOP-101,NL-101,L1,SHOP,362.10,842.49,233.46,L1-ZONE-01,CAD设计编号\n'
        'L1-SHOP-102,NL-102A,L1,SHOP,120.50,800.00,240.00,L1-ZONE-02,CAD设计编号\n',
        encoding='utf-8')
    (csv_dir / 'B1_spaces.csv').write_text(
        'space_code,leasing_code,level,category,area_m2,cx_m,cy_m,svg_zone_id,code_source\n'
        'B1-SHOP-01,B1-01,B1,SHOP,1222.22,846.68,235.53,B1-ZONE-01,CAD设计编号\n',
        encoding='utf-8')
    for floor in seed.SEED_SPACE_FLOORS:
        (csv_dir / f'{floor}_shop_mapping.csv').write_text('空间编码,CAD设计编号\n', encoding='utf-8')
    monkeypatch.setattr(seed, 'SPACES_CSV_DIR', csv_dir)

    seed.seed()

    with Session(engine) as db:
        rows = db.scalars(select(Space).order_by(Space.space_code)).all()
    assert [s.space_code for s in rows] == ['B1-SHOP-101', 'L1-SHOP-101', 'L1-SHOP-102']
    # fixture 的输入保留大写 NL-102A（CAD 就是大小写混写），这样能同时验证归一方向:
    # 2026-12-05 口径把拆铺后缀一律折叠到小写 (PRD §6.3 / 决策 9)。
    assert [s.leasing_code for s in rows] == ['B101', 'L101', 'L102a']
    assert {s.floor for s in rows} == set(seed.SEED_SPACE_FLOORS)
    # svg_element_id 是 bootstrap 唯一会抄走的东西：CSV 的分区序列号原样进库。
    assert {s.svg_element_id for s in rows} == {'B1-ZONE-01', 'L1-ZONE-01', 'L1-ZONE-02'}
