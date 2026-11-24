"""Database, schema, business configuration and immutable SVG identity gates."""
import logging
from pathlib import Path

from alembic.runtime.migration import MigrationContext
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from . import config
from .business_config import validate_business_config
from .config import PROJECT_ID
from .db import engine
from .migrate import HEAD
from .models import (FloorReleasePointer, PlanRevision, ProjectConfig, Space,  # noqa: F401
                     SpaceAdjudication)
from .svg_primitives import safe_parse

log = logging.getLogger('choukai.readiness')

MAX_ARTIFACT_BYTES = 2 * 1024 * 1024


def _artifact_matches(db, revision, artifact: Path) -> bool:
    """一个指针所指的产物, 必须与它自己那一版的裁决行完全自洽。"""
    if not artifact.is_file() or artifact.stat().st_size > MAX_ARTIFACT_BYTES:
        return False
    root = safe_parse(artifact).getroot()
    if root.get('data-release') != '1' or root.get('data-revision') != revision.revision_id:
        return False
    rows = db.scalars(select(SpaceAdjudication)
                      .where(SpaceAdjudication.revision_id == revision.revision_id)).all()
    if not rows:                                   # 没有裁决行的"发布版"不是证据
        return False
    serials = {r.zone_serial for r in rows}
    claimed = {r.zone_serial: r.space_uid for r in rows if r.space_uid}
    drawn, uids = set(), set()
    for element in root.iter():
        if 'space' not in (element.get('class') or '').split():
            continue
        serial = element.get('data-zone-serial') or ''
        uid = element.get('data-space-uid')
        if serial not in serials or serial in drawn:
            return False                            # 画了裁决表没有的分区 / 画了两遍
        if element.get('id') != (f'space-{uid}' if uid else serial):
            return False                            # id 必须由 uid 派生 (决策 3)
        if uid and claimed.get(serial) != uid:
            return False                            # 等数换号就在这一步被抓住
        drawn.add(serial)
        if uid:
            uids.add(uid)
    if drawn != serials or uids != set(claimed.values()):
        return False
    for uid in uids:
        shop = db.get(Space, uid)
        if shop is None or shop.project_id != PROJECT_ID or shop.floor != revision.floor:
            return False                            # 被认领的铺位不能凭空消失或换层
    return True


def release_matches(db) -> bool:
    """按生效指针对账, 不写死铺位数也不写死楼层集合 (spec §5 表第 1 行)。

    旧实现把"active 空间 == 97"和"楼层 == {L1, B1}"当契约, 于是多一层楼或少一个
    铺位都会拒绝起服务 —— 而那两条正是本计划要解锁的事。现在对账的是一条链:
    指针 → published revision → 磁盘产物 → 该 revision 的裁决行。
    "每个 active 铺位都在图上"不在这里判: 那是 Task 8 confirm 闸的职责, §3.2 允许
    未落图队列存在, readiness 重复该判据会把一个待处理铺位升级成停机事故。
    """
    pointers = db.scalars(select(FloorReleasePointer)
                          .where(FloorReleasePointer.project_id == PROJECT_ID)).all()
    if not pointers:
        # 生产: 一块生效版都没有 ⇒ 数据卷被截断 (新卷 / 卷名改动 / 演练后没挂回来)。
        # 开发: 合法空库, L2–L5 首次建库前本来就没有生效版。
        return not config.PRODUCTION
    for pointer in pointers:
        revision = db.get(PlanRevision, pointer.revision_id)
        if revision is None or revision.status != 'published' or revision.floor != pointer.floor:
            return False
        if not _artifact_matches(db, revision, Path(pointer.artifact_path)):
            return False
    return True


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
                except (OSError, ValueError, SyntaxError):
                    pass
    except Exception:
        # Unauthenticated health responses must never disclose connection strings,
        # business values, paths or stack traces.
        log.warning('Readiness dependency check failed')
    return {'status': 'ready' if all(checks.values()) else 'not_ready', 'checks': checks}
