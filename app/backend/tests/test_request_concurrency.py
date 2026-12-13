"""Authenticated requests must not hold DB connections between worker stages."""
import asyncio

import anyio
import httpx
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker


def test_authenticated_burst_does_not_starve_the_worker_pool(admin, monkeypatch):
    from app import db, security
    from app.main import app

    options = {'check_same_thread': False} if db.engine.dialect.name == 'sqlite' else {}
    engine = create_engine(db.engine.url, connect_args=options, pool_size=1,
                           max_overflow=0, pool_timeout=0.5)
    sessions = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    monkeypatch.setattr(db, 'SessionLocal', sessions)
    monkeypatch.setattr(security, 'SessionLocal', sessions, raising=False)

    async def burst():
        limiter = anyio.to_thread.current_default_thread_limiter()
        previous = limiter.total_tokens
        limiter.total_tokens = 2
        try:
            transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
            async with httpx.AsyncClient(transport=transport, base_url='http://test') as client:
                responses = await asyncio.gather(*[
                    client.get('/api/layers', headers=admin) for _ in range(12)])
            assert [response.status_code for response in responses] == [200] * 12
            assert all(len(response.json()['layers']) == 4 for response in responses)
        finally:
            limiter.total_tokens = previous

    try:
        asyncio.run(burst())
        assert engine.pool.checkedout() == 0
    finally:
        engine.dispose()
