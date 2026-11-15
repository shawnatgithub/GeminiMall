"""pytest 夹具：独立临时 SQLite 库 + TestClient + 各角色令牌。

在导入 app 前设置环境变量，使 engine 指向临时库；会话级种子一次（无演示数据）。
"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))

_tmp = tempfile.mkdtemp(prefix="choukai_test_")
os.environ["CHOUKAI_DATA_DIR"] = _tmp
os.environ["DATABASE_URL"] = f"sqlite:///{Path(_tmp, 'test.db').as_posix()}"
os.environ["AUTO_SEED"] = "0"
os.environ["JWT_SECRET"] = "test-secret-0123456789abcdef0123456789abcdef"

from app.db import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402


@pytest.fixture(scope="session", autouse=True)
def _seeded():
    from seed.seed import seed
    seed(reset=True, demo=False)
    yield
    Base.metadata.drop_all(engine)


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
        yield c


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