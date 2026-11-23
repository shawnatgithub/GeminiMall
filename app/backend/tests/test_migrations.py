"""Upgrade disposable databases without resetting identities or accepting schema drift."""
from datetime import date
import os
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import MetaData, Table, UniqueConstraint, create_engine, inspect, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import AuditLog, NodeInstance, Space

BACKEND = Path(__file__).resolve().parents[1]


@pytest.fixture
def migration_engine(tmp_path):
    if os.environ.get('CHOUKAI_TEST_POSTGRES_URL'):
        from postgres_database import disposable_postgres
        with disposable_postgres(os.environ['CHOUKAI_TEST_POSTGRES_URL']) as engine:
            yield engine
    else:
        engine = create_engine(f"sqlite:///{(tmp_path / 'migration.db').as_posix()}")
        yield engine
        engine.dispose()


def legacy_database(engine):
    config = Config(str(BACKEND / "alembic.ini"))
    with engine.begin() as conn:
        config.attributes["connection"] = conn
        command.upgrade(config, "0001")
        Table("alembic_version", MetaData(), autoload_with=conn).drop(conn)
    with Session(engine) as db:
        db.add(Space(space_uid="stable-uid", space_code="L1-SHOP-001", leasing_code="L101",
                     svg_element_id="L1-ZONE-001", floor="L1", name="Real shop", version=7))
        db.flush()
        db.add(NodeInstance(id="stable-node", space_uid="stable-uid", layer_id="leasing",
                            node_key="ls_intent", actual_date=date(2026, 4, 2),
                            status="completed", remark="Do not replace", version=4))
        db.add(AuditLog(id="stable-audit", object_type="node", object_id="stable-node",
                       action="update", operator="admin", after={"version": 4}))
        db.commit()


def test_empty_database_upgrade_is_repeatable(migration_engine):
    from app.migrate import upgrade_database
    upgrade_database(migration_engine)
    upgrade_database(migration_engine)
    tables = set(inspect(migration_engine).get_table_names())
    assert {"shop_leases", "shop_revisions", "event_cursors", "outbox_events", "project_resources"} <= tables
    assert {"plan_revisions", "space_adjudications", "floor_release_pointers",
            "floor_baselines"} <= tables
    with migration_engine.connect() as conn:
        assert conn.scalar(text("SELECT version_num FROM alembic_version")) == "0004"
    columns = {c["name"] for c in inspect(migration_engine).get_columns("import_batches")}
    assert {"claim_generation", "claim_expires_at", "heartbeat_at", "submitted_by_id"} <= columns


def test_validated_legacy_upgrade_preserves_facts_and_seeds_revisions(migration_engine):
    from app.migrate import upgrade_database
    legacy_database(migration_engine)
    upgrade_database(migration_engine)
    upgrade_database(migration_engine)
    with Session(migration_engine) as db:
        shop = db.get(Space, "stable-uid")
        node = db.get(NodeInstance, "stable-node")
        assert (shop.name, shop.version, shop.svg_element_id) == ("Real shop", 7, "L1-ZONE-001")
        assert (node.actual_date, node.remark, node.version) == (date(2026, 4, 2), "Do not replace", 4)
        assert db.get(AuditLog, "stable-audit").after == {"version": 4}
        assert db.scalar(text("SELECT revision FROM shop_revisions WHERE space_uid='stable-uid'")) == 0
        assert db.scalar(text("SELECT generation FROM shop_leases WHERE space_uid='stable-uid'")) == 0


@pytest.mark.parametrize("drift", ["column", "type", "unique", "partial"])
def test_unknown_legacy_schema_is_rejected_before_stamping(migration_engine, drift):
    from app.migrate import upgrade_database
    legacy_database(migration_engine)
    with migration_engine.begin() as conn:
        if drift == "column":
            conn.execute(text("ALTER TABLE spaces RENAME COLUMN name TO unexpected_name"))
        elif drift == "type":
            conn.execute(text("ALTER TABLE spaces RENAME COLUMN name TO old_name"))
            conn.execute(text("ALTER TABLE spaces ADD COLUMN name INTEGER"))
        elif drift == "unique":
            metadata = MetaData()
            metadata.reflect(conn)
            table = metadata.tables["node_instances"]
            table.drop(conn)
            for constraint in list(table.constraints):
                if isinstance(constraint, UniqueConstraint):
                    table.constraints.remove(constraint)
            table.create(conn)
        else:
            conn.execute(text("DROP TABLE node_instances"))
    with pytest.raises(RuntimeError, match="[Ss]chema"):
        upgrade_database(migration_engine)
    assert "alembic_version" not in inspect(migration_engine).get_table_names()
    with migration_engine.connect() as conn:
        assert conn.scalar(text("SELECT version FROM spaces WHERE space_uid='stable-uid'")) == 7


def test_seeding_runs_migrations_before_creating_business_records(migration_engine, tmp_path, monkeypatch):
    from importlib import import_module
    from sqlalchemy.orm import sessionmaker
    seed_module = import_module("seed.seed")
    monkeypatch.setattr(seed_module, "engine", migration_engine)
    monkeypatch.setattr(seed_module, "SessionLocal", sessionmaker(bind=migration_engine))
    monkeypatch.setattr(seed_module, "DATA_DIR", tmp_path)
    seed_module.seed(demo=False)
    assert "alembic_version" in inspect(migration_engine).get_table_names()
    with migration_engine.connect() as conn:
        assert conn.scalar(text("SELECT COUNT(*) FROM spaces")) == 97
        assert conn.scalar(text("SELECT COUNT(*) FROM shop_leases")) == 97
        assert conn.scalar(text("SELECT COUNT(*) FROM shop_revisions")) == 97


def test_restored_copy_keeps_earlier_facts_and_rejects_schema_downgrade(migration_engine, tmp_path):
    from alembic import command
    from alembic.config import Config
    from app.migrate import HEAD, upgrade_database

    legacy_database(migration_engine)
    upgrade_database(migration_engine)
    restored, closer = _restored_copy(migration_engine, tmp_path)
    try:
        with migration_engine.begin() as conn:
            conn.execute(text("UPDATE spaces SET name='later production write' WHERE space_uid='stable-uid'"))
        with restored.connect() as conn:
            assert conn.scalar(text("SELECT name FROM spaces WHERE space_uid='stable-uid'")) == "Real shop"
            assert conn.scalar(text("SELECT version_num FROM alembic_version")) == HEAD
        with pytest.raises(Exception, match="Destructive downgrade"):
            with restored.begin() as conn:
                config = Config(str(BACKEND / "alembic.ini"))
                config.attributes["connection"] = conn
                command.downgrade(config, "-1")
        with restored.connect() as conn:
            assert conn.scalar(text("SELECT version_num FROM alembic_version")) == HEAD
            assert conn.scalar(text("SELECT name FROM spaces WHERE space_uid='stable-uid'")) == "Real shop"
        with migration_engine.connect() as conn:
            assert conn.scalar(text("SELECT name FROM spaces WHERE space_uid='stable-uid'")) == "later production write"
    finally:
        restored.dispose()
        if closer is not None:
            closer()


def _restored_copy(engine, tmp_path):
    if engine.dialect.name == "sqlite":
        import sqlite3
        path = tmp_path / "restored.db"
        with engine.connect() as conn:
            raw = conn.connection.dbapi_connection
            dest = sqlite3.connect(path)
            try:
                raw.backup(dest)
            finally:
                dest.close()
        return create_engine(f"sqlite:///{path.as_posix()}"), None
    import os
    import shutil
    if not os.environ.get("CHOUKAI_TEST_POSTGRES_URL") or not shutil.which("pg_dump"):
        pytest.skip("PostgreSQL restore rehearsal requires pg_dump and an isolated control server")
    from postgres_database import disposable_postgres
    from scripts.recovery import postgres_environment, run
    dump = tmp_path / "rehearsal.dump"
    run(["pg_dump", "--format=custom", "--no-owner", "--no-privileges", "--no-password",
         "--file", str(dump)], env=postgres_environment(engine.url))
    context = disposable_postgres(os.environ["CHOUKAI_TEST_POSTGRES_URL"])
    target = context.__enter__()

    def close():
        context.__exit__(None, None, None)

    try:
        run(["pg_restore", "--no-password", "--single-transaction", "--exit-on-error",
             "--no-owner", "--no-privileges", "--dbname", target.url.database, str(dump)],
            env=postgres_environment(target.url))
    except Exception:
        close()
        raise
    return target, close


def test_additive_schema_matches_current_models(migration_engine):
    from alembic.autogenerate import compare_metadata
    from alembic.runtime.migration import MigrationContext
    from app.db import Base
    from app.migrate import upgrade_database
    upgrade_database(migration_engine)
    with migration_engine.connect() as conn:
        differences = compare_metadata(MigrationContext.configure(conn), Base.metadata)
    assert differences == []


def test_adjudication_rejects_duplicate_claims_per_revision(migration_engine):
    """一个 uid 在同一 revision 内至多被一个 serial 认领 (spec §5 闸 2, 代替坐标匹配)。"""
    from app.migrate import upgrade_database
    from app.models import PlanRevision, Space, SpaceAdjudication
    upgrade_database(migration_engine)
    with Session(migration_engine) as db:
        db.add(Space(space_uid="uid-claim", space_code="L3-SHOP-101",
                     leasing_code="L101", floor="L3", svg_element_id="L3-ZONE-01"))
        db.add(PlanRevision(revision_id="abc123abc123abc1", floor="L3", status="adjudicating",
                            source_dxf="x.dxf", dxf_sha256="0" * 64, package_path="/tmp/p.zip"))
        db.add(SpaceAdjudication(revision_id="abc123abc123abc1", zone_serial="L3-ZONE-01",
                                 space_uid="uid-claim", outcome="adopted_suggestion"))
        db.commit()
        db.add(SpaceAdjudication(revision_id="abc123abc123abc1", zone_serial="L3-ZONE-02",
                                 space_uid="uid-claim", outcome="manual_code"))
        with pytest.raises(IntegrityError):
            db.commit()


def test_not_on_plan_rows_allow_many_null_uids(migration_engine):
    """serial 不是租区时不认领任何 uid, 多行 NULL 不得互相冲突。"""
    from sqlalchemy import select
    from app.migrate import upgrade_database
    from app.models import PlanRevision, SpaceAdjudication
    upgrade_database(migration_engine)
    with Session(migration_engine) as db:
        db.add(PlanRevision(revision_id="def456def456def4", floor="L3", status="uploaded",
                            source_dxf="x.dxf", dxf_sha256="0" * 64, package_path="/tmp/p.zip"))
        for serial in ("L3-ZONE-01", "L3-ZONE-02"):
            db.add(SpaceAdjudication(revision_id="def456def456def4", zone_serial=serial,
                                     space_uid=None, outcome="not_on_plan"))
        db.commit()
        rows = db.scalars(select(SpaceAdjudication).order_by(SpaceAdjudication.zone_serial)).all()
        assert [r.zone_serial for r in rows] == ["L3-ZONE-01", "L3-ZONE-02"]
        assert all(r.space_uid is None for r in rows)
