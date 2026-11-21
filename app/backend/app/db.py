from __future__ import annotations

from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, sessionmaker
from sqlalchemy.orm.exc import StaleDataError

from .config import DATABASE_URL

connect_args = {"check_same_thread": False} if DATABASE_URL.startswith("sqlite") else {}
engine = create_engine(DATABASE_URL, connect_args=connect_args, pool_pre_ping=True)
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


class Base(DeclarativeBase):
    pass


def get_db():
    db = SessionLocal()
    try:
        yield db
    except StaleDataError as exc:
        context = db.info.get("version_check")
        db.rollback()
        details = None
        if context:
            from .audit import snapshot
            model, identity, fields = context
            latest = db.get(model, identity)
            details = {"current_version": latest.version if latest is not None else None,
                       "latest": snapshot(latest, fields) if latest is not None else None}
        raise HTTPException(409, detail={
            "code": "VERSION_CONFLICT", "message": "Data changed; reload before saving",
            "details": details,
        }) from exc
    finally:
        db.close()