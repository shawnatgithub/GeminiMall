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