"""Disposable local browser qualification server, never the configured business DB.

Each invocation allocates a new directory and preserves it for failure diagnosis.
Synthetic credentials/dates below apply only to this isolated test fixture.
"""
import argparse
from contextlib import ExitStack
import json
import os
from pathlib import Path
import secrets
import sys
import tempfile


BACKEND = Path(__file__).resolve().parents[1]


def isolated_environment(artifacts):
    artifacts = Path(artifacts).resolve()
    artifacts.mkdir(parents=True, exist_ok=True)
    directory = Path(tempfile.mkdtemp(prefix='browser-', dir=artifacts))
    business = directory / 'business.json'
    business.write_text(json.dumps({'project_name': 'Isolated browser qualification',
        'opening_date': '2030-12-01', 'milestones': {'Qualification milestone': '2030-11-01'}}), encoding='utf-8')
    return {**os.environ, 'DATABASE_URL': f"sqlite:///{(directory / 'qualification.db').as_posix()}",
            'CHOUKAI_DATA_DIR': str(directory), 'CHOUKAI_RELEASE_DIR': str(directory / 'release'),
            'BUSINESS_CONFIG_FILE': str(business), 'PROJECT_ID': 'choukai-qualification',
            'APP_ENV': 'development', 'JWT_SECRET': secrets.token_urlsafe(48),
            'AUTO_SEED': '0', 'SEED_DEMO': '0', 'IMPORT_DISPATCHER': '1',
            'PYTHONDONTWRITEBYTECODE': '1'}


def double_shops(registry, directory):
    """Duplicate geometry only in this fixture; production stays at 97 shops."""
    from copy import deepcopy
    import uuid
    from shapely.affinity import translate
    from sqlalchemy import select
    from app.db import SessionLocal
    from app.models import ShopLease, ShopRevision, Space
    from scripts import build_release_svg as svg

    source = directory / 'coded'
    trees, offsets = {}, {}
    for floor in ('L1', 'B1'):
        trees[floor] = svg.safe_parse(svg.CODED_DIR / floor / f'{floor}_base_coded.svg')
        root = trees[floor].getroot()
        x, y, width, height = map(float, root.get('viewBox').split())
        offsets[floor] = width + 20
        root.set('viewBox', f'{x} {y} {width * 2 + 20} {height}')
    by_uid = {row['space_uid']: row for row in registry}
    with SessionLocal.begin() as db:
        originals = db.scalars(select(Space).order_by(Space.space_code)).all()
        if len(originals) != 97:
            raise ValueError('A double-size fixture requires a fresh 97-shop seed')
        for index, shop in enumerate(originals):
            values = {column.key: getattr(shop, column.key) for column in Space.__table__.columns}
            values.update(space_uid=str(uuid.uuid4()), space_code=f'{shop.floor}-SHOP-{800 + index}',
                          leasing_code=f'{shop.floor[0]}{800 + index}',
                          svg_element_id=shop.svg_element_id + '-Q2',
                          cx_m=float(shop.cx_m) + offsets[shop.floor])
            db.add(Space(**values))
            db.flush()
            db.add(ShopLease(project_id=shop.project_id, space_uid=values['space_uid']))
            db.add(ShopRevision(project_id=shop.project_id, space_uid=values['space_uid']))
            root = trees[shop.floor].getroot()
            zones = root.find(f'{{{svg.SVG_NS}}}g[@id="layer-zones"]')
            original = next(el for el in zones.iter() if el.get('id') == shop.svg_element_id)
            clone = deepcopy(original)
            clone.set('id', values['svg_element_id'])
            polygon = svg.poly_from_path(clone.get('d')).buffer(0)
            clone.set('d', svg.path_from_poly(translate(polygon, xoff=offsets[shop.floor])))
            zones.append(clone)
            registry.append({**by_uid[shop.space_uid], **{key: values[key] for key in
                ('space_uid', 'space_code', 'leasing_code', 'svg_element_id')}})
    for floor, tree in trees.items():
        target = source / floor / f'{floor}_base_coded.svg'
        target.parent.mkdir(parents=True, exist_ok=True)
        tree.write(target, encoding='utf-8')
    svg.CODED_DIR = source


def populate_workload():
    """Deterministic synthetic facts in all four layers, never operational data."""
    from datetime import date
    from sqlalchemy import select
    from app.conditions import generate_conditions
    from app.db import SessionLocal
    from app.models import FormatSpecMatrix, NodeInstance, NodeTemplate, RectificationIssue, Space
    from app.state import node_applicable

    with SessionLocal.begin() as db:
        matrix = db.scalars(select(FormatSpecMatrix)).all()
        templates = db.scalars(select(NodeTemplate).order_by(NodeTemplate.layer_id, NodeTemplate.seq)).all()
        for index, shop in enumerate(db.scalars(select(Space).order_by(Space.space_code)).all()):
            formats = sorted({row.business_format for row in matrix if row.is_applicable
                              and row.area_min < shop.area_m2
                              and (row.area_max is None or shop.area_m2 <= row.area_max)})
            shop.business_format = formats[index % len(formats)]
            shop.name = f'Qualification shop {index + 1}'
            for template in templates:
                if not node_applicable(template, shop.business_format):
                    continue
                completed = (index + template.seq) % 3 == 0
                db.add(NodeInstance(project_id=shop.project_id, space_uid=shop.space_uid,
                    layer_id=template.layer_id, node_key=template.node_key,
                    planned_date=date(2030, 11, 1), actual_date=date(2030, 10, 1) if completed else None,
                    status='completed' if completed else 'not_started', updated_by='qualification'))
            db.flush()
            generate_conditions(db, shop, operator='qualification')
            for risk in ('高', '低'):
                db.add(RectificationIssue(project_id=shop.project_id, space_uid=shop.space_uid,
                    issue_desc='Synthetic qualification issue', risk_level=risk,
                    raised_by='qualification', raised_at=date(2030, 10, 1),
                    target_close_date=date(2030, 11, 1), updated_by='qualification'))


def prepare(shops=97, load_data=False):
    # Called only in this fresh process after every database/asset setting is overridden.
    from seed.seed import seed
    from app.db import SessionLocal, engine
    from app.models import User
    from app.security import hash_password
    from scripts import build_release_svg
    seed(demo=False)
    directory = Path(os.environ['CHOUKAI_DATA_DIR'])
    with SessionLocal.begin() as db:
        password = hash_password('Qualification-only-2026!')
        for number in range(1, 61):
            role = {51: 'business_admin', 52: 'patrol', 53: 'viewer'}.get(number, 'admin')
            layers = [] if role == 'viewer' else ['leasing', 'tc', 'conditions', 'punchlist']
            db.add(User(username=f'qa{number:02}', name=f'Qualification {number:02}', role=role,
                        managed_layers=layers, password_hash=password, must_change_password=True,
                        project_id=os.environ['PROJECT_ID'], default_layer='leasing', default_floor='L1'))
    registry = json.loads((directory / 'space_registry.json').read_text(encoding='utf-8'))
    if shops == 194:
        double_shops(registry, directory)
        (directory / 'space_registry.json').write_text(json.dumps(registry), encoding='utf-8')
    if load_data:
        populate_workload()
    build_release_svg.OUT_DIR = Path(os.environ['CHOUKAI_RELEASE_DIR'])
    build_release_svg.REPORT_DIR = directory / 'svg-reports'
    for floor in ('L1', 'B1'):
        if not build_release_svg.build_floor(floor, registry)['passed']:
            raise RuntimeError('Isolated SVG release gate failed')
    return {'database': engine.dialect.name, 'shops': len(registry), 'data_dir': str(directory),
            'release_dir': os.environ['CHOUKAI_RELEASE_DIR'],
            'workload': 'populated' if load_data else 'empty'}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--artifacts', type=Path, default=BACKEND / '.qualification')
    parser.add_argument('--port', type=int, default=8021)
    parser.add_argument('--prepare-only', action='store_true')
    parser.add_argument('--database', choices=['sqlite', 'postgresql'], default='sqlite')
    parser.add_argument('--shops', type=int, choices=[97, 194], default=97)
    parser.add_argument('--load-data', action='store_true')
    args = parser.parse_args(argv)
    if not 1024 <= args.port <= 65535:
        parser.error('Choose an unprivileged port')
    control = os.environ.get('QUALIFICATION_POSTGRES_CONTROL_URL', '')
    if args.database == 'postgresql':
        from postgres_database import control_url, disposable_postgres
        try:
            control_url(control)
        except Exception:
            parser.error('PostgreSQL qualification requires an explicit choukai_test_control URL')
    environment = isolated_environment(args.artifacts)
    with ExitStack() as resources:
        if args.database == 'postgresql':
            isolated = resources.enter_context(disposable_postgres(control))
            environment['DATABASE_URL'] = isolated.url.render_as_string(hide_password=False)
        os.environ.update(environment)
        sys.path.insert(0, str(BACKEND))
        try:
            report = prepare(args.shops, args.load_data)
            print(json.dumps(report), flush=True)
            if not args.prepare_only:
                import uvicorn
                uvicorn.run('app.main:app', host='127.0.0.1', port=args.port, workers=1)
        finally:
            if 'app.db' in sys.modules:
                sys.modules['app.db'].engine.dispose()
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
