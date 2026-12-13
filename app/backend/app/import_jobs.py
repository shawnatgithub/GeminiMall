"""Database-backed, fenced import dispatcher. No request-lifetime background jobs."""
from __future__ import annotations

import asyncio
import logging
import uuid
from dataclasses import dataclass
from datetime import timedelta

from fastapi import HTTPException
from sqlalchemy import or_, select, update

from .audit import write_audit
from .collaboration import (_clock, database_now, finish_shop_mutations, lock_project_resource,
                            publish_event, reserve_shops)
from .db import SessionLocal
from .excelio import apply_batch
from .import_state import changes, matrix_state, shop_states
from .models import ImportBatch, ImportRowError, Space, User
from .security import ROLE_ADMIN, ROLE_BIZ, assert_master_data_write

log = logging.getLogger('choukai.imports')
CLAIM_SECONDS = 60


@dataclass(frozen=True)
class Claim:
    batch_id: str
    worker_id: str
    generation: int


def error(code, message, status=409):
    return HTTPException(status, detail={'code': code, 'message': message})


def submitter(db, batch):
    # Serialize role/account revocation with the actual write transaction.
    user_id = db.scalar(update(User).where(User.id == batch.submitted_by_id).values(
        version=User.version).returning(User.id))
    user = db.get(User, user_id, populate_existing=True) if user_id else None
    if (not user or user.project_id != batch.project_id or user.status != 'active'
            or user.must_change_password or user.role not in (ROLE_ADMIN, ROLE_BIZ)):
        raise error('SUBMITTER_FORBIDDEN', 'Submitter no longer has import permission; precheck again', 403)
    payload = batch.payload or {}
    for row in payload.get('空间业务属性', []):
        assert_master_data_write(user, {'business_format'} if row.get('business_format') else set())
    if user.role != ROLE_ADMIN:
        layers = set(user.managed_layers or [])
        wanted = {row['layer_id'] for row in payload.get('节点数据', [])}
        if payload.get('交付条件'): wanted.add('conditions')
        if payload.get('整改事项'): wanted.add('punchlist')
        if not layers or not wanted.issubset(layers) or payload.get('规格矩阵'):
            raise error('SUBMITTER_FORBIDDEN', 'Submitter permissions changed; precheck again', 403)
    return user


def confirm_batch(db, batch_id, user):
    # Batch lock precedes submitter, project, shop and event locks everywhere.
    found = db.scalar(update(ImportBatch).where(ImportBatch.batch_id == batch_id,
        ImportBatch.project_id == user.project_id).values(status=ImportBatch.status).returning(ImportBatch.batch_id))
    if not found:
        raise error('BATCH_NOT_FOUND', 'Batch not found', 404)
    batch = db.get(ImportBatch, batch_id, populate_existing=True)
    if batch.submitted_by_id != user.id and user.role != ROLE_ADMIN:
        raise error('FORBIDDEN', 'Only the submitter or administrator can confirm', 403)
    submitter(db, batch)
    if batch.status in ('queued', 'running', 'done'):
        return batch
    if batch.status != 'prechecked' or '__shops' not in (batch.snapshot or {}):
        raise error('BATCH_STATE_INVALID', 'Fresh precheck and confirmation are required')
    batch.status = 'queued'
    batch.confirmed_at = database_now(db)
    write_audit(db, object_type='import_batch', object_id=batch_id, action='confirm',
                operator=user.username, after={'status': 'queued'}, source='import', batch_id=batch_id)
    db.flush()
    return batch


def claim_next(worker_id, batch_id=None):
    with SessionLocal.begin() as db:
        query = select(ImportBatch.batch_id).where(ImportBatch.status == 'queued')
        if batch_id:
            query = query.where(ImportBatch.batch_id == batch_id)
        candidate = db.scalar(query.order_by(ImportBatch.confirmed_at, ImportBatch.batch_id)
                              .with_for_update(skip_locked=True).limit(1))
        if candidate is None:
            return None
        now = database_now(db)
        generation = db.scalar(update(ImportBatch).where(ImportBatch.batch_id == candidate,
            ImportBatch.status == 'queued').values(status='running', worker_id=worker_id,
            claim_generation=ImportBatch.claim_generation + 1, heartbeat_at=now,
            claim_expires_at=now + timedelta(seconds=CLAIM_SECONDS)).returning(ImportBatch.claim_generation))
        return Claim(candidate, worker_id, generation) if generation is not None else None


def fence(claim):
    return (ImportBatch.batch_id == claim.batch_id, ImportBatch.status == 'running',
            ImportBatch.worker_id == claim.worker_id, ImportBatch.claim_generation == claim.generation)


def heartbeat(claim):
    with SessionLocal.begin() as db:
        now = database_now(db)
        return db.execute(update(ImportBatch).where(*fence(claim),
            ImportBatch.claim_expires_at > _clock(db)).values(heartbeat_at=now,
            claim_expires_at=now + timedelta(seconds=CLAIM_SECONDS))).rowcount == 1


def recover_expired():
    with SessionLocal.begin() as db:
        abandoned = or_(ImportBatch.claim_expires_at.is_(None),
                        ImportBatch.claim_expires_at <= _clock(db))
        candidates = db.scalars(select(ImportBatch.batch_id).where(ImportBatch.status == 'running',
            abandoned).with_for_update(skip_locked=True)).all()
        for batch_id in candidates:
            result = db.execute(update(ImportBatch).where(ImportBatch.batch_id == batch_id,
                ImportBatch.status == 'running', abandoned).values(
                status='interrupted', claim_generation=ImportBatch.claim_generation + 1,
                failure_code='WORKER_INTERRUPTED', completed_at=database_now(db)))
            if result.rowcount:
                db.add(ImportRowError(batch_id=batch_id, sheet='*', row_no=0, field='*',
                    reason='Worker lost or timed out. Upload again with a new idempotency key and reconfirm.'))


def execute_claim(claim):
    try:
        with SessionLocal.begin() as db:
            # The row stays locked through commit. Recovery cannot fence a live
            # transaction; the expiry check before commit bounds its execution.
            owned = db.execute(update(ImportBatch).where(*fence(claim),
                ImportBatch.claim_expires_at > _clock(db)).values(heartbeat_at=database_now(db)))
            if owned.rowcount != 1:
                return
            batch = db.get(ImportBatch, claim.batch_id)
            user = submitter(db, batch)
            execute_batch(db, batch, user)
            valid = db.scalar(select(ImportBatch.batch_id).where(ImportBatch.batch_id == claim.batch_id,
                ImportBatch.worker_id == claim.worker_id, ImportBatch.claim_generation == claim.generation,
                ImportBatch.claim_expires_at > _clock(db)))
            if not valid:
                raise error('WORKER_INTERRUPTED', 'Import exceeded its execution deadline; precheck again')
            batch.completed_at = database_now(db)
            batch.heartbeat_at = batch.completed_at
            write_audit(db, object_type='import_batch', object_id=batch.batch_id, action='apply',
                        operator=user.username, after=batch.stats, source='import', batch_id=batch.batch_id)
    except Exception as exc:
        code = exc.detail.get('code') if isinstance(exc, HTTPException) and isinstance(exc.detail, dict) else 'IMPORT_FAILED'
        log.exception('Import execution rolled back: %s', claim.batch_id)
        with SessionLocal.begin() as db:
            result = db.execute(update(ImportBatch).where(*fence(claim)).values(
                status='interrupted' if code == 'WORKER_INTERRUPTED' else 'failed', failure_code=code,
                completed_at=database_now(db)))
            if result.rowcount:
                message = exc.detail['message'] if isinstance(exc, HTTPException) else 'Unexpected execution failure; no business changes committed'
                db.add(ImportRowError(batch_id=claim.batch_id, sheet='*', row_no=0, field='*', reason=message))


def execute_batch(db, batch, user):
    original = batch.payload or {}
    baseline = batch.snapshot or {}
    if '__shops' not in baseline:
        raise error('PRECHECK_REQUIRED', 'Legacy batch requires a fresh precheck')
    matrix = bool(original.get('规格矩阵'))
    # Shop structure coordinates renumbering/allocation and matrix dependencies.
    lock_project_resource(db, user.project_id, 'shop_structure')
    groups = {}
    for sheet, rows in original.items():
        if sheet == '规格矩阵': continue
        for row in rows:
            groups.setdefault(row['_space_uid'], []).append((sheet, row))
    affected = set(groups)
    if matrix:
        formats = {r['business_format'] for r in original['规格矩阵']}
        affected.update(db.scalars(select(Space.space_uid).where(Space.project_id == user.project_id,
            Space.status == 'active', Space.business_format.in_(formats))).all())
        if baseline.get('__matrix') != matrix_state(db, user.project_id):
            raise error('VERSION_CONFLICT', 'Matrix changed after precheck')
    accepted, before = [], {}
    rejected = 0
    for uid in sorted(affected):
        try:
            with db.begin_nested():
                reserve_shops(db, user, [uid])
                state = shop_states(db, user.project_id, [uid])[uid]
                if state != baseline['__shops'].get(uid):
                    raise error('VERSION_CONFLICT', '版本冲突: shop changed after precheck; entire shop group skipped')
            accepted.append(uid); before[uid] = state
        except HTTPException as exc:
            db.info.get('shop_mutations', {}).pop((user.project_id, uid), None)
            if matrix:
                raise
            for sheet, row in groups.get(uid, []):
                rejected += 1
                db.add(ImportRowError(batch_id=batch.batch_id, sheet=sheet, row_no=row['_row'],
                    field='version' if exc.detail['code'] == 'VERSION_CONFLICT' else '*',
                    reason=f"{exc.detail['code']}: {exc.detail['message']}", raw=row))
    matrix_before = matrix_state(db, user.project_id) if matrix else {}
    batch.payload = {sheet: [r for r in rows if sheet == '规格矩阵' or r['_space_uid'] in accepted]
                     for sheet, rows in original.items()}
    apply_batch(db, batch, user.username)
    batch.payload = original
    db.flush()
    after = shop_states(db, user.project_id, accepted)
    manifest = {}
    for uid in accepted:
        manifest.update(changes(before[uid], after[uid]))
    if matrix:
        manifest.update(changes(matrix_before, matrix_state(db, user.project_id)))
    batch.rollback_manifest = {'records': manifest, 'shops': after, 'matrix': matrix,
                               'matrix_formats': sorted(formats) if matrix else [],
                               'matrix_after': matrix_state(db, user.project_id) if matrix else None}
    batch.stats = {**batch.stats, 'errors': rejected + batch.stats.get('errors', 0),
                   'rows': sum(len(rows) for rows in original.values())}
    finish_shop_mutations(db, user, accepted)
    if matrix:
        publish_event(db, user.project_id, 'configuration_changed', data_changed=True)


def dispatch_once(worker_id):
    recover_expired()
    claim = claim_next(worker_id)
    if claim:
        execute_claim(claim)
    return claim is not None


async def dispatcher_loop():
    worker_id = 'api-' + uuid.uuid4().hex
    while True:
        task = asyncio.create_task(asyncio.to_thread(dispatch_once, worker_id))
        try:
            busy = await asyncio.shield(task)
        except asyncio.CancelledError:
            # Graceful shutdown waits for the bounded transaction. Process loss
            # rolls it back; the next dispatcher marks its durable claim interrupted.
            await task
            raise
        except Exception:
            log.exception('Import dispatcher poll failed')
            busy = False
        await asyncio.sleep(0 if busy else 1)
