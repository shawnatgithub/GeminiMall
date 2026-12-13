"""Alembic environment; accepts a caller-owned transaction."""
from alembic import context
from sqlalchemy import create_engine, pool

from app.config import DATABASE_URL
from app.db import Base
from app import models  # noqa: F401

config = context.config


def run(connection):
    context.configure(connection=connection, target_metadata=Base.metadata, compare_type=True)
    with context.begin_transaction():
        context.run_migrations()


if context.is_offline_mode():
    context.configure(url=DATABASE_URL, target_metadata=Base.metadata, literal_binds=True)
    with context.begin_transaction():
        context.run_migrations()
else:
    shared = config.attributes.get("connection")
    if shared is not None:
        run(shared)
    else:
        engine = create_engine(DATABASE_URL, poolclass=pool.NullPool)
        with engine.begin() as connection:
            run(connection)
        engine.dispose()
