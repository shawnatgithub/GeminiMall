"""All-or-nothing import rollback with exact post-state validation."""
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import Date, DateTime, Numeric, select, update

from .audit import write_audit
from .collaboration import finish_shop_mutations, lock_project_resource, publish_event, reserve_shops
from .import_jobs import error
from .import_state import MODELS, matrix_state, record_state, shop_states
from .models import ImportBatch, Space
from .security import ROLE_ADMIN


def typed_value(column, value):
    if value is None:
        return None
    if isinstance(column.type, DateTime):
        return datetime.fromisoformat(value)
    if isinstance(column.type, Date):
        return date.fromisoformat(value)
    if isinstance(column.type, Numeric):
        return Decimal(str(value))
    return value


def restore_batch(db, batch_id, user, reason=None):
    if user.role != ROLE_ADMIN:
        raise error('FORBIDDEN', 'Administrator permission required', 403)
    found = db.scalar(update(ImportBatch).where(ImportBatch.batch_id == batch_id,
        ImportBatch.project_id == user.project_id).values(status=ImportBatch.status).returning(ImportBatch.batch_id))
    if not found:
        raise error('BATCH_NOT_FOUND', 'Batch not found', 404)
    batch = db.get(ImportBatch, batch_id, populate_existing=True)
    manifest = batch.rollback_manifest
    if batch.status != 'done' or not manifest:
        raise error('ROLLBACK_UNAVAILABLE', 'Only a completed batch with a recovery manifest can be rolled back')
    lock_project_resource(db, user.project_id, 'shop_structure')
    expected = manifest['shops']
    if manifest['matrix']:
        if matrix_state(db, user.project_id) != manifest['matrix_after']:
            raise error('ROLLBACK_CONFLICT', 'Matrix changed after import; rollback rejected')
        current_uids = set(db.scalars(select(Space.space_uid).where(Space.project_id == user.project_id,
            Space.status == 'active', Space.business_format.in_(manifest['matrix_formats']))))
        if not current_uids.issubset(expected):
            raise error('ROLLBACK_CONFLICT', 'New matrix-dependent shops exist; rollback rejected')
    uids = reserve_shops(db, user, expected)
    if shop_states(db, user.project_id, uids) != expected:
        raise error('ROLLBACK_CONFLICT', 'Later shop edits, creations or deletions prevent this rollback')
    records = manifest['records']
    # Validate all records before the first mutation, including expected creations.
    for key, entry in records.items():
        kind, identity = key.split(':', 1)
        obj = db.get(MODELS[kind], identity, populate_existing=True)
        if obj is None or record_state(obj) != entry['after']:
            raise error('ROLLBACK_CONFLICT', 'A touched record changed or disappeared')
    for key, entry in records.items():
        kind, identity = key.split(':', 1)
        obj = db.get(MODELS[kind], identity)
        before = record_state(obj)
        original = entry['before']
        if original is None:
            db.delete(obj)
            after = None
        else:
            for column in obj.__table__.columns:
                if column.primary_key or column.name in {'version', 'created_at', 'updated_at', 'updated_by'}:
                    continue
                setattr(obj, column.name, typed_value(column, original[column.name]))
            obj.version = before['version'] + 1
            obj.updated_by = user.username
            db.flush()
            db.refresh(obj)
            after = record_state(obj)
        write_audit(db, object_type=kind, object_id=identity, action='rollback', operator=user.username,
                    before=before, after=after, reason=reason, source='import', batch_id=batch_id)
    batch.status = 'rolled_back'
    finish_shop_mutations(db, user, uids)
    if manifest['matrix']:
        publish_event(db, user.project_id, 'configuration_changed', data_changed=True)
    write_audit(db, object_type='import_batch', object_id=batch_id, action='rollback',
                operator=user.username, after={'restored': len(records)}, reason=reason,
                source='import', batch_id=batch_id)
    db.flush()
    return {'ok': True, 'restored': len(records)}
