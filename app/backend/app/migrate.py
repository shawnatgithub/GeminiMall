"""Validated, additive upgrades. Run with ``python -m app.migrate`` before seeding."""
from functools import lru_cache
from pathlib import Path

from alembic import command
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from sqlalchemy import MetaData, create_engine, inspect, text

BASELINE = "0001"
HEAD = "0004"
BACKEND = Path(__file__).resolve().parents[1]


def migration_config(connection):
    config = Config(str(BACKEND / "alembic.ini"))
    config.attributes["connection"] = connection
    return config


@lru_cache(maxsize=1)
def baseline_metadata():
    # Reflect the immutable migration, never today's mutable ORM model.
    reference = create_engine("sqlite://")
    try:
        with reference.begin() as conn:
            command.upgrade(migration_config(conn), BASELINE)
            metadata = MetaData()
            metadata.reflect(conn)
            metadata.remove(metadata.tables["alembic_version"])
            return metadata
    finally:
        reference.dispose()


def validate_legacy_schema(connection):
    expected = baseline_metadata()
    actual = MetaData()
    actual.reflect(connection)
    actual_names = set(actual.tables) - {"alembic_version"}
    if actual_names != set(expected.tables):
        raise RuntimeError("Schema validation failed: legacy table set differs from baseline")
    for name, wanted in expected.tables.items():
        found = actual.tables[name]
        if set(found.c.keys()) != set(wanted.c.keys()):
            raise RuntimeError(f"Schema validation failed: {name} columns differ")
        for column in wanted.c:
            other = found.c[column.name]
            same = (column.type._type_affinity is other.type._type_affinity
                    and column.nullable == other.nullable)
            for attribute in ("length", "precision", "scale"):
                same = same and getattr(column.type, attribute, None) == getattr(other.type, attribute, None)
            if not same:
                raise RuntimeError(f"Schema validation failed: {name}.{column.name} type/nullability differs")
        if tuple(wanted.primary_key.columns.keys()) != tuple(found.primary_key.columns.keys()):
            raise RuntimeError(f"Schema validation failed: {name} primary key differs")
        inspector = inspect(connection)
        uniques = {tuple(c["column_names"]) for c in inspector.get_unique_constraints(name)}
        uniques |= {tuple(i["column_names"]) for i in inspector.get_indexes(name) if i["unique"]}
        from sqlalchemy import UniqueConstraint
        for constraint in wanted.constraints:
            if isinstance(constraint, UniqueConstraint) and tuple(constraint.columns.keys()) not in uniques:
                raise RuntimeError(f"Schema validation failed: {name} unique constraint missing")
        expected_fks = {(fk.parent.name, fk.target_fullname) for fk in wanted.foreign_keys}
        actual_fks = {(fk.parent.name, fk.target_fullname) for fk in found.foreign_keys}
        if expected_fks != actual_fks:
            raise RuntimeError(f"Schema validation failed: {name} foreign keys differ")


def upgrade_database(engine):
    with engine.begin() as connection:
        # Serialize deployment starts; this is not a long-lived editing transaction.
        if connection.dialect.name == "postgresql":
            connection.execute(text("SELECT pg_advisory_xact_lock(186937381)"))
        elif connection.dialect.name == "sqlite":
            connection.exec_driver_sql("BEGIN IMMEDIATE")
        config = migration_config(connection)
        heads = MigrationContext.configure(connection).get_current_heads()
        tables = set(inspect(connection).get_table_names()) - {"alembic_version"}
        if not heads and tables:
            validate_legacy_schema(connection)
            command.stamp(config, BASELINE)
        command.upgrade(config, "head")


if __name__ == "__main__":
    from .db import engine
    upgrade_database(engine)
    print(f"Database migration complete: {HEAD}")
