"""Real PostgreSQL lock behavior; SQLite cannot qualify these acceptance gates."""
from concurrent.futures import ThreadPoolExecutor
from queue import Queue
import time
import uuid

import pytest
from sqlalchemy import select, text

from app.collaboration import acquire_lease, begin_shop_mutation, publish_event
from app.db import SessionLocal, engine
from app.events import event_batch
from app.models import User
from test_api import _new_space
from test_import_recovery import submit
from test_leases import acquire, proof

pytestmark = pytest.mark.skipif(engine.dialect.name != 'postgresql', reason='Requires isolated PostgreSQL 15+')


def user(db):
    return db.scalar(select(User).where(User.username == 'admin'))


def test_another_shop_transaction_progresses_while_first_shop_is_locked(client, admin):
    first, second = _new_space(client, admin), _new_space(client, admin)
    lease = acquire(client, admin, first['space_uid']).json()
    with SessionLocal() as held:
        begin_shop_mutation(held, user(held), first['space_uid'], proof(lease))
        def independent():
            with SessionLocal.begin() as db:
                return acquire_lease(db, user(db), second['space_uid'], 'independent-tab')['generation']
        with ThreadPoolExecutor(max_workers=1) as pool:
            try:
                assert pool.submit(independent).result(timeout=5) == 1
            finally:
                held.rollback()


def test_event_cursor_cannot_publish_a_later_commit_before_earlier_writer(client, admin):
    project = 'commit-order-' + uuid.uuid4().hex
    pids = Queue()
    with SessionLocal() as first:
        cursor = publish_event(first, project, 'configuration_changed', data_changed=True)
        first.flush()
        def later_writer():
            with SessionLocal.begin() as db:
                db.execute(text("SET LOCAL statement_timeout = '5s'"))
                pids.put(db.scalar(text('SELECT pg_backend_pid()')))
                return publish_event(db, project, 'configuration_changed', data_changed=True)
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(later_writer)
            try:
                pid = pids.get(timeout=5)
                deadline = time.monotonic() + 3
                blocked = False
                while time.monotonic() < deadline:
                    with SessionLocal() as observer:
                        blocked = bool(observer.scalar(text('SELECT cardinality(pg_blocking_pids(:pid))'), {'pid': pid}))
                        assert event_batch(observer, project, 0)['events'] == []
                    if blocked:
                        break
                    time.sleep(0.01)
                assert blocked, 'Second publisher never reached the commit-order lock'
                first.commit()
                assert future.result(timeout=5) == cursor + 1
            finally:
                first.rollback()
    with SessionLocal() as observer:
        assert [item['cursor'] for item in event_batch(observer, project, 0)['events']] == [cursor, cursor + 1]


def test_concurrent_confirmation_enqueues_one_batch_and_one_audit(client, admin):
    from threading import Barrier
    from app.import_jobs import confirm_batch
    from app.models import AuditLog, ImportBatch
    batch = submit(client, admin, [_new_space(client, admin)])
    barrier = Barrier(2)
    def confirm():
        with SessionLocal.begin() as db:
            actor = user(db)
            barrier.wait(timeout=5)
            return confirm_batch(db, batch['batch_id'], actor).status
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert list(pool.map(lambda _: confirm(), range(2))) == ['queued', 'queued']
    with SessionLocal() as db:
        assert db.get(ImportBatch, batch['batch_id']).status == 'queued'
        assert len(db.scalars(select(AuditLog).where(AuditLog.batch_id == batch['batch_id'],
                                                   AuditLog.action == 'confirm')).all()) == 1
    # Do not leave this queued batch for the restart-dispatch test to consume.
    with SessionLocal.begin() as db:
        db.get(ImportBatch, batch['batch_id']).status = 'interrupted'
