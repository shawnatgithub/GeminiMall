"""pytest 夹具：独立临时 SQLite 库 + TestClient + 各角色令牌。

在导入 app 前设置环境变量，使 engine 指向临时库；会话级种子一次（无演示数据）。
"""
from __future__ import annotations

import atexit
from contextlib import ExitStack
import os
import sys
import tempfile
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))

_tmp = tempfile.mkdtemp(prefix="choukai_test_")
os.environ["CHOUKAI_DATA_DIR"] = _tmp
_databases = ExitStack()
atexit.register(_databases.close)
_postgres = os.environ.get('CHOUKAI_TEST_POSTGRES_URL')
if _postgres:
    from postgres_database import disposable_postgres
    isolated = _databases.enter_context(disposable_postgres(_postgres))
    os.environ['DATABASE_URL'] = isolated.url.render_as_string(hide_password=False)
else:
    os.environ["DATABASE_URL"] = f"sqlite:///{Path(_tmp, 'test.db').as_posix()}"
os.environ['APP_ENV'] = 'development'
os.environ.pop('BUSINESS_CONFIG_FILE', None)
os.environ["AUTO_SEED"] = "0"
os.environ["IMPORT_DISPATCHER"] = "0"
os.environ["JWT_SECRET"] = "test-secret-0123456789abcdef0123456789abcdef"

from app.db import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402


@pytest.fixture(scope="session", autouse=True)
def _seeded():
    from seed.seed import seed
    try:
        seed(demo=False)
        yield
    finally:
        if not _postgres:
            Base.metadata.drop_all(engine)
        engine.dispose()
        _databases.close()


@pytest.fixture()
def db():
    s = SessionLocal()
    try:
        yield s
    finally:
        s.close()


@pytest.fixture()
def client():
    from fastapi.testclient import TestClient
    with TestClient(app) as c:
        try:
            yield c
        finally:
            # Independent request tests must not leave ownership in the shared
            # isolated database for later global matrix commands to encounter.
            from sqlalchemy import update
            from app.models import ShopLease
            with SessionLocal.begin() as cleanup:
                cleanup.execute(update(ShopLease).values(owner_user_id=None,
                    edit_session_id=None, token_hash=None, expires_at=None))


def _login(client, username, password):
    # 密码在首个用例后已改为 <原密码>+x；后续用例直接用新密码登录
    r = client.post("/api/auth/login", json={"username": username, "password": password})
    if r.status_code == 401:
        r = client.post("/api/auth/login", json={"username": username, "password": password + "x"})
    assert r.status_code == 200, r.text
    data = r.json()
    tok = data["token"]
    if data["must_change_password"]:
        r = client.post("/api/auth/change-password",
                        json={"old_password": password, "new_password": password + "x"},
                        headers={"Authorization": f"Bearer {tok}"})
        assert r.status_code == 200, r.text
        return r.json()["token"]
    return tok


@pytest.fixture()
def admin(client):
    return {"Authorization": f"Bearer {_login(client, 'admin', 'Admin@2026')}"}


@pytest.fixture()
def viewer(client):
    return {"Authorization": f"Bearer {_login(client, 'viewer', 'View@2026')}"}


@pytest.fixture()
def patrol(client):
    return {"Authorization": f"Bearer {_login(client, 'patrol', 'Patrol@2026')}"}


@pytest.fixture()
def biz_leasing(client):
    return {"Authorization": f"Bearer {_login(client, 'biz_leasing', 'Biz@2026')}"}


class _RefreshEnv:
    """`rev_env` 的实现。每个方法自开自关一个短会话, 不与 TestClient 的请求会话交错;
    `mark_published` 返回 revision_id 字符串而不是 ORM 对象, 避免 commit 后对象过期。"""
    FLOORS = ("L3", "L4")

    def __init__(self, project_id):
        self.project_id = project_id

    def session(self):
        from app.db import SessionLocal
        return SessionLocal()

    def mark_published(self, *, floor, data, geom_hashes, revision_id=None, artifact_text="<svg/>"):
        from app import releases
        from app.db import SessionLocal
        from app.revision_package import load_package
        pkg = load_package(data)
        rid = revision_id or pkg.revision_id
        path = releases.store_package(floor, rid, data)
        artifact = releases.artifact_file(floor, rid)
        artifact.parent.mkdir(parents=True, exist_ok=True)
        artifact.write_text(artifact_text, encoding="utf-8")
        with SessionLocal() as s:
            releases.mark_published(s, self.project_id, floor=floor, revision_id=rid,
                                    geom_hashes=geom_hashes, package_path=path,
                                    artifact_path=artifact, source_dxf=pkg.source_dxf,
                                    zone_count=pkg.zone_count)
            s.commit()
        return rid

    def cleanup(self):
        import shutil
        from sqlalchemy import delete, select
        from app import releases
        from app.db import SessionLocal
        from app.models import (FloorBaseline, FloorReleasePointer, PlanRevision, ProjectResource,
                                ShopLease, ShopRevision, Space, SpaceAdjudication)
        floors = self.FLOORS
        with SessionLocal() as s:
            open_revisions = select(PlanRevision.revision_id).where(PlanRevision.floor.in_(floors))
            s.execute(delete(SpaceAdjudication).where(
                SpaceAdjudication.revision_id.in_(open_revisions)))
            s.execute(delete(FloorReleasePointer).where(FloorReleasePointer.floor.in_(floors)))
            # Task 8 起 confirm 会写 floor_baselines (revision_id → plan_revisions 外键),
            # 必须先于删 revision, 否则 FK 强制模式下删 PlanRevision 会被悬挂引用拦住。
            s.execute(delete(FloorBaseline).where(FloorBaseline.floor.in_(floors)))
            s.execute(delete(PlanRevision).where(PlanRevision.floor.in_(floors)))
            # 上传现在会为改层开 ProjectResource 行锁, 一并清掉, 守住"只用 L3/L4 且收尾清干净"
            # 的隔离契约, 不把 refresh 资源行留给别的用例。
            resources = [releases.refresh_resource(f) for f in floors]
            s.execute(delete(ProjectResource).where(
                ProjectResource.project_id == self.project_id,
                ProjectResource.resource.in_(resources)))
            uids = list(s.scalars(select(Space.space_uid).where(Space.floor.in_(floors))))
            if uids:
                s.execute(delete(ShopLease).where(ShopLease.space_uid.in_(uids)))
                s.execute(delete(ShopRevision).where(ShopRevision.space_uid.in_(uids)))
                s.execute(delete(Space).where(Space.space_uid.in_(uids)))
            s.commit()
        for floor in floors:
            shutil.rmtree(releases.STORAGE_ROOT / floor, ignore_errors=True)


@pytest.fixture()
def rev_env():
    """刷新流程用例的隔离层: 只用 L3/L4 这两层 (296 个既有测试没有一个碰它们)。

    两头都清: 上一次用例留下的东西不该成为本次的前提。删除顺序按外键来:
    裁决 → 指针 → revision, 空间先删 shop_leases / shop_revisions 再删 spaces,
    否则 PostgreSQL 会报 FK 违反。L1/B1 的 97 个种子空间绝不触碰。
    """
    from app.config import PROJECT_ID
    env = _RefreshEnv(PROJECT_ID)
    env.cleanup()
    try:
        yield env
    finally:
        env.cleanup()