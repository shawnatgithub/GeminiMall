"""Database, schema, business configuration and immutable SVG identity gates."""
import logging

from alembic.runtime.migration import MigrationContext
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from . import config
from .business_config import validate_business_config
from .config import PROJECT_ID, RELEASE_SVG_DIR
from .db import engine
from .migrate import HEAD
from .models import ProjectConfig, Space
from scripts.build_release_svg import safe_parse

log = logging.getLogger('choukai.readiness')


def release_matches(db):
    shops = db.scalars(select(Space).where(Space.project_id == PROJECT_ID,
                                           Space.status == 'active')).all()
    if len(shops) != 97 or {s.floor for s in shops} != {'L1', 'B1'}:
        return False
    expected = {(s.floor, s.svg_element_id, s.space_uid) for s in shops}
    observed = []
    for floor in ('L1', 'B1'):
        path = RELEASE_SVG_DIR / f'{floor}_release.svg'
        if not path.is_file() or path.stat().st_size > 2 * 1024 * 1024:
            return False
        root = safe_parse(path).getroot()
        if root.get('data-release') != '1':
            return False
        for element in root.iter():
            if 'space' in element.get('class', '').split():
                observed.append((floor, element.get('id'), element.get('data-space-uid')))
    return (len(observed) == len(expected) == len(shops)
            and len({uid for _, _, uid in observed}) == len(observed)
            and len({(floor, eid) for floor, eid, _ in observed}) == len(observed)
            and set(observed) == expected)


def check_readiness():
    checks = {'database': False, 'migrations': False, 'business_config': False, 'release': False}
    if config.PRODUCTION:
        checks['production_settings'] = (
            len(config.JWT_SECRET) >= 32 and 'change-me' not in config.JWT_SECRET
            and config.JWT_SECRET != 'dev-only-secret-change-me' and not config.AUTO_SEED
            and config.IMPORT_DISPATCHER)
        checks['postgresql'] = False
    try:
        with Session(engine) as db:
            db.execute(text('SELECT 1'))
            checks['database'] = True
            if config.PRODUCTION:
                checks['postgresql'] = (engine.dialect.name == 'postgresql'
                    and engine.dialect.server_version_info >= (15,))
            checks['migrations'] = MigrationContext.configure(db.connection()).get_current_heads() == (HEAD,)
            if checks['migrations']:
                values = {row.key: row.value for row in db.scalars(
                    select(ProjectConfig).where(ProjectConfig.project_id == PROJECT_ID))}
                try:
                    validate_business_config(values)
                    checks['business_config'] = not (config.PRODUCTION and values.get('demo_seeded') is not False)
                except ValueError:
                    pass
                try:
                    checks['release'] = release_matches(db)
                except (OSError, ValueError):
                    pass
    except Exception:
        # Unauthenticated health responses must never disclose connection strings,
        # business values, paths or stack traces.
        log.warning('Readiness dependency check failed')
    return {'status': 'ready' if all(checks.values()) else 'not_ready', 'checks': checks}
