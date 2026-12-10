"""Durable import workflow against the isolated test database."""
from datetime import timedelta
import uuid

import pytest
from sqlalchemy import select, update

from app.db import SessionLocal
from app.models import AuditLog, ImportBatch, NodeInstance, OutboxEvent, Space, SpaceCondition, User
from app.security import issue_token
from test_api import _editing, _new_space
from test_import import _precheck, _wb


def submit(client, headers, shops):
    return _precheck(client, headers, _wb({
        "空间业务属性": [[s["space_code"], "", "Imported", "", "", ""] for s in shops],
        "节点数据": [[s["space_code"], "leasing", "ls_intent", "2026-06-01", "", "in_progress", "", ""] for s in shops],
    }), uuid.uuid4().hex).json()


def confirm(client, headers, batch):
    return client.post('/api/import/excel/confirm', params={'batch_id': batch['batch_id']}, headers=headers)


def release(client, uid, proof):
    response = client.post(f'/api/spaces/{uid}/lease/release', headers=proof, json={
        'edit_session_id': proof['X-Edit-Session'], 'token': proof['X-Lease-Token'],
        'generation': int(proof['X-Lease-Generation'])})
    assert response.status_code == 200, response.text


def dispatch(batch):
    from app.import_jobs import claim_next, execute_claim
    claim = claim_next('test-worker', batch['batch_id'])
    assert claim is not None
    execute_claim(claim)
    with SessionLocal() as db:
        return db.get(ImportBatch, batch['batch_id']).status


@pytest.fixture
def submitter():
    with SessionLocal() as db:
        user = User(username='import-' + uuid.uuid4().hex, name='Submitter', role='business_admin',
                    managed_layers=['leasing'], password_hash='unused', must_change_password=False)
        db.add(user); db.commit()
        return user.id, {'Authorization': 'Bearer ' + issue_token(user)}


def test_confirmation_is_durable_and_duplicate_confirmation_does_not_execute_twice(client, admin):
    shop = _new_space(client, admin)
    batch = submit(client, admin, [shop])
    first = confirm(client, admin, batch)
    assert first.status_code == 200, first.text
    assert first.json()['status'] == 'queued'
    assert client.get(f"/api/spaces/{shop['space_uid']}", headers=admin).json()['name'] == shop['name']
    assert confirm(client, admin, batch).status_code == 200
    assert dispatch(batch) == 'done'
    with SessionLocal() as db:
        version = db.get(Space, shop['space_uid']).version
        assert db.scalar(select(OutboxEvent).where(OutboxEvent.space_uid == shop['space_uid'],
                                                  OutboxEvent.kind == 'shop_changed')) is not None
        assert db.get(ImportBatch, batch['batch_id']).rollback_manifest
    assert confirm(client, admin, batch).status_code == 200
    from app.import_jobs import claim_next
    assert claim_next('duplicate', batch['batch_id']) is None
    assert client.get(f"/api/spaces/{shop['space_uid']}", headers=admin).json()['version'] == version


@pytest.mark.parametrize('stage', ['confirmation', 'execution'])
@pytest.mark.parametrize('revocation', ['role', 'layers', 'disabled', 'password'])
def test_admin_cannot_elevate_revoked_submitter(client, admin, submitter, stage, revocation):
    uid, headers = submitter
    shop = _new_space(client, admin)
    batch = submit(client, headers, [shop])
    if stage == 'execution':
        assert confirm(client, admin, batch).status_code == 200
    with SessionLocal() as db:
        user = db.get(User, uid)
        if revocation == 'role': user.role = 'viewer'
        if revocation == 'layers': user.managed_layers = ['tc']
        if revocation == 'disabled': user.status = 'disabled'
        if revocation == 'password': user.must_change_password = True
        user.version += 1; db.commit()
    if stage == 'confirmation':
        response = confirm(client, admin, batch)
        assert response.status_code == 403, response.text
    else:
        assert dispatch(batch) == 'failed'
    assert client.get(f"/api/spaces/{shop['space_uid']}", headers=admin).json()['name'] == shop['name']
    with SessionLocal() as db:
        assert not db.scalars(select(NodeInstance).where(NodeInstance.space_uid == shop['space_uid'])).all()


def test_busy_shop_is_excluded_as_a_group_while_another_shop_commits(client, admin):
    busy, free = _new_space(client, admin), _new_space(client, admin)
    batch = submit(client, admin, [busy, free])
    proof = _editing(client, admin, busy['space_uid'])
    try:
        assert confirm(client, admin, batch).status_code == 200
        assert dispatch(batch) == 'done'
        assert client.get(f"/api/spaces/{busy['space_uid']}", headers=admin).json()['name'] == busy['name']
        assert client.get(f"/api/spaces/{free['space_uid']}", headers=admin).json()['name'] == 'Imported'
        errors = client.get(f"/api/import/tasks/{batch['batch_id']}/errors", headers=admin).json()['items']
        assert len(errors) == 2 and all('LEASE_BUSY' in e['reason'] for e in errors)
        with SessionLocal() as db:
            assert not db.scalars(select(NodeInstance).where(NodeInstance.space_uid == busy['space_uid'])).all()
    finally:
        release(client, busy['space_uid'], proof)


def test_later_shop_change_excludes_dependent_node_creation(client, admin):
    shop = _new_space(client, admin)
    batch = submit(client, admin, [shop])
    response = client.patch(f"/api/spaces/{shop['space_uid']}", headers=_editing(client, admin, shop['space_uid']),
                            json={'version': shop['version'], 'name': 'Later work'})
    assert response.status_code == 200
    assert confirm(client, admin, batch).status_code == 200
    assert dispatch(batch) == 'done'
    with SessionLocal() as db:
        assert db.get(Space, shop['space_uid']).name == 'Later work'
        assert not db.scalars(select(NodeInstance).where(NodeInstance.space_uid == shop['space_uid'])).all()


def test_failure_rolls_back_business_audits_and_events(client, admin, monkeypatch):
    from app import import_jobs
    shop = _new_space(client, admin)
    batch = submit(client, admin, [shop])
    with SessionLocal() as db:
        before_events = set(db.scalars(select(OutboxEvent.cursor).where(OutboxEvent.space_uid == shop['space_uid'])))
    original = import_jobs.finish_shop_mutations
    def fail_after_writes(*args, **kwargs):
        original(*args, **kwargs)
        raise RuntimeError('injected failure')
    monkeypatch.setattr(import_jobs, 'finish_shop_mutations', fail_after_writes)
    assert confirm(client, admin, batch).status_code == 200
    assert dispatch(batch) == 'failed'
    with SessionLocal() as db:
        assert db.get(Space, shop['space_uid']).name == shop['name']
        assert not db.scalars(select(AuditLog).where(AuditLog.batch_id == batch['batch_id'],
                                                     AuditLog.object_type != 'import_batch')).all()
        assert set(db.scalars(select(OutboxEvent.cursor).where(
            OutboxEvent.space_uid == shop['space_uid']))) == before_events


def test_format_cascade_and_explicit_condition_row_commit_as_one_group(client, admin):
    from app.models import SpaceCondition
    shop = _new_space(client, admin)
    batch = _precheck(client, admin, _wb({
        '空间业务属性': [[shop['space_code'], '超市', '', '', '', '']],
        '交付条件': [[shop['space_code'], 'power_density', 'standard', '', '', '', '', '9000', 'Measured']],
    })).json()
    assert confirm(client, admin, batch).status_code == 200
    assert dispatch(batch) == 'done'
    with SessionLocal() as db:
        condition = db.scalar(select(SpaceCondition).where(SpaceCondition.space_uid == shop['space_uid'],
                                                          SpaceCondition.condition_key == 'power_density'))
        assert condition.actual_value == '9000' and condition.remark == 'Measured'
        records = db.get(ImportBatch, batch['batch_id']).rollback_manifest['records']
        logs = db.scalars(select(AuditLog).where(AuditLog.batch_id == batch['batch_id'],
                                                AuditLog.object_type != 'import_batch')).all()
        for key, record in records.items():
            kind, identity = key.split(':', 1)
            assert any(log.object_id == identity and log.after == record['after'] for log in logs), kind


def test_matrix_import_updates_only_requested_band_and_audits_cascades(client, admin):
    from app.import_state import record_state
    from app.models import FormatSpecMatrix, SpaceCondition
    shop = _new_space(client, admin)
    with SessionLocal() as db:
        row = db.scalar(select(FormatSpecMatrix).where(FormatSpecMatrix.business_format == shop['business_format'],
            FormatSpecMatrix.condition_key == 'power_density', FormatSpecMatrix.area_min == 100))
        matrix_id = row.id
        original = record_state(row)
        unrelated = {m.id: record_state(m) for m in db.scalars(select(FormatSpecMatrix).where(FormatSpecMatrix.id != row.id))}
    batch = _precheck(client, admin, _wb({'规格矩阵': [[original['business_format'], original['area_min'],
        original['area_max'], 'power_density', '777', original['unit'], True, 'business']]})).json()
    assert confirm(client, admin, batch).status_code == 200
    assert dispatch(batch) == 'done'
    with SessionLocal() as db:
        cond = db.scalar(select(SpaceCondition).where(SpaceCondition.space_uid == shop['space_uid'],
                                                     SpaceCondition.condition_key == 'power_density'))
        assert cond.standard_value == '777'
        assert {m.id: record_state(m) for m in db.scalars(select(FormatSpecMatrix).where(
            FormatSpecMatrix.id != matrix_id))} == unrelated
        manifest = db.get(ImportBatch, batch['batch_id']).rollback_manifest['records']
        logs = db.scalars(select(AuditLog).where(AuditLog.batch_id == batch['batch_id'])).all()
        for key, record in manifest.items():
            assert any(log.object_id == key.split(':', 1)[1] and log.after == record['after'] for log in logs)


@pytest.mark.parametrize('upper,expected', [('140', 140), ('', 150), ('<清空>', None)])
def test_matrix_upper_bound_is_previewed_applied_and_rollback_safe(client, admin, upper, expected):
    from app.models import FormatSpecMatrix, SpaceCondition
    shop = _new_space(client, admin)
    with SessionLocal() as db:
        row = db.scalar(select(FormatSpecMatrix).where(FormatSpecMatrix.business_format == shop['business_format'],
            FormatSpecMatrix.condition_key == 'power_density', FormatSpecMatrix.area_min == 100))
        identity = row.id
        assert float(row.area_max) == 150
        original_version = row.version
        condition = db.scalar(select(SpaceCondition).where(SpaceCondition.space_uid == shop['space_uid'],
            SpaceCondition.condition_key == 'power_density'))
        condition_id = condition.id
    batch = _precheck(client, admin, _wb({'规格矩阵': [[shop['business_format'], 100, upper,
        'power_density', '', '', '', '']]}), uuid.uuid4().hex).json()
    assert batch['stats']['errors'] == 0
    if upper:
        assert any(change['field'] == 'area_max' for diff in batch['diffs'] for change in diff['changes'])
    assert confirm(client, admin, batch).status_code == 200
    assert dispatch(batch) == 'done'
    with SessionLocal() as db:
        row = db.get(FormatSpecMatrix, identity)
        assert row.area_max == expected
        assert db.get(SpaceCondition, condition_id).id == condition_id
        imported_version = row.version
        assert imported_version > original_version
    response = client.post(f"/api/import/batches/{batch['batch_id']}/rollback", headers=admin)
    assert response.status_code == 200, response.text
    with SessionLocal() as db:
        row = db.get(FormatSpecMatrix, identity)
        assert row.area_max == 150 and row.version > imported_version


def test_issue_default_identity_uses_business_day_and_reimport_does_not_duplicate(client, admin, monkeypatch):
    from datetime import date
    from app import state
    from app.models import RectificationIssue
    monkeypatch.setattr(state, 'today', lambda: date(2030, 5, 2))
    shop = _new_space(client, admin)
    workbook = _wb({'整改事项': [[shop['space_code'], 'Fix door', '高', '', '', '2030-05-03', '已销项', '']]})
    for _ in range(2):
        batch = _precheck(client, admin, workbook, uuid.uuid4().hex).json()
        assert batch['stats']['errors'] == 0
        assert confirm(client, admin, batch).status_code == 200
        assert dispatch(batch) == 'done'
    with SessionLocal() as db:
        issues = db.scalars(select(RectificationIssue).where(RectificationIssue.space_uid == shop['space_uid'])).all()
        assert len(issues) == 1
        assert issues[0].raised_at == date(2030, 5, 2)
        assert issues[0].closed_at == date(2030, 5, 2)
        assert issues[0].closed_by == 'admin'
    reopened = _precheck(client, admin, _wb({'整改事项': [[shop['space_code'], 'Fix door', '', '', '', '', '未整改', '']]}), uuid.uuid4().hex).json()
    assert reopened['stats']['rows'] == 0
    errors = client.get(f"/api/import/tasks/{reopened['batch_id']}/errors", headers=admin).json()['items']
    assert any(e['field'] == 'status' and 'reason' in e['reason'] for e in errors)


def test_rollback_restores_typed_facts_and_advances_versions(client, admin):
    from datetime import date
    shop = _new_space(client, admin)
    node = client.post(f"/api/spaces/{shop['space_uid']}/nodes", headers=_editing(client, admin, shop['space_uid']),
        json={'layer_id': 'leasing', 'node_key': 'ls_intent', 'planned_date': '2026-04-01', 'status': 'not_started'}).json()
    batch = submit(client, admin, [shop])
    assert confirm(client, admin, batch).status_code == 200
    assert dispatch(batch) == 'done'
    with SessionLocal() as db:
        version = db.get(NodeInstance, node['id']).version
    result = client.post(f"/api/import/batches/{batch['batch_id']}/rollback", headers=admin)
    assert result.status_code == 200, result.text
    with SessionLocal() as db:
        restored = db.get(NodeInstance, node['id'])
        assert restored.planned_date == date(2026, 4, 1)
        assert restored.status == 'not_started' and restored.version > version
        assert db.get(Space, shop['space_uid']).name == shop['name']
        assert db.get(ImportBatch, batch['batch_id']).status == 'rolled_back'
    assert client.post(f"/api/import/batches/{batch['batch_id']}/rollback", headers=admin).status_code == 409


def test_rollback_removes_only_unchanged_import_creations(client, admin, biz_leasing):
    shop = _new_space(client, admin)
    batch = submit(client, admin, [shop])
    assert confirm(client, admin, batch).status_code == 200
    assert dispatch(batch) == 'done'
    url = f"/api/import/batches/{batch['batch_id']}/rollback"
    assert client.post(url, headers=biz_leasing).status_code == 403
    response = client.post(url, headers=admin)
    assert response.status_code == 200, response.text
    with SessionLocal() as db:
        assert not db.scalars(select(NodeInstance).where(NodeInstance.space_uid == shop['space_uid'])).all()
        assert db.get(Space, shop['space_uid']).name == shop['name']


@pytest.mark.parametrize('later', ['edit', 'new', 'delete', 'busy'])
def test_rollback_rejects_entire_batch_after_later_work_or_ownership(client, admin, later):
    from app.models import SpaceCondition
    a, b = _new_space(client, admin), _new_space(client, admin)
    batch = submit(client, admin, [a, b])
    assert confirm(client, admin, batch).status_code == 200
    assert dispatch(batch) == 'done'
    proof = None
    with SessionLocal() as db:
        node = db.scalar(select(NodeInstance).where(NodeInstance.space_uid == a['space_uid']))
        if later == 'edit':
            node.remark = 'Later work'; node.version += 1
        elif later == 'delete':
            db.delete(node)
        elif later == 'new':
            db.add(SpaceCondition(space_uid=a['space_uid'], condition_key='later-custom', source='custom'))
        db.commit()
    if later == 'busy':
        proof = _editing(client, admin, a['space_uid'])
    try:
        response = client.post(f"/api/import/batches/{batch['batch_id']}/rollback", headers=admin)
        assert response.status_code == 409
        assert response.json()['code'] == ('LEASE_BUSY' if later == 'busy' else 'ROLLBACK_CONFLICT')
        with SessionLocal() as db:
            assert db.get(Space, b['space_uid']).name == 'Imported'
            assert db.get(ImportBatch, batch['batch_id']).status == 'done'
    finally:
        if proof:
            release(client, a['space_uid'], proof)


def test_application_restart_dispatches_persisted_queue(client, admin, monkeypatch):
    import time
    from fastapi.testclient import TestClient
    from app import main
    shop = _new_space(client, admin)
    batch = submit(client, admin, [shop])
    assert confirm(client, admin, batch).status_code == 200
    monkeypatch.setattr(main, 'IMPORT_DISPATCHER', True, raising=False)
    with TestClient(main.app) as restarted:
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            result = restarted.get(f"/api/import/tasks/{batch['batch_id']}", headers=admin).json()
            if result['status'] in ('done', 'failed'):
                break
            time.sleep(0.02)
        assert result['status'] == 'done', result
        assert restarted.get(f"/api/spaces/{shop['space_uid']}", headers=admin).json()['name'] == 'Imported'


def test_legacy_running_batch_without_claim_is_interrupted(client, admin):
    from app.import_jobs import recover_expired
    shop = _new_space(client, admin)
    batch = submit(client, admin, [shop])
    with SessionLocal.begin() as db:
        job = db.get(ImportBatch, batch['batch_id'])
        job.status = 'running'
        job.claim_expires_at = None
        job.worker_id = None
    recover_expired()
    response = client.get(f"/api/import/tasks/{batch['batch_id']}", headers=admin).json()
    assert response['status'] == 'interrupted'
    assert response['failure_code'] == 'WORKER_INTERRUPTED'
    assert confirm(client, admin, batch).status_code == 409
    assert client.get(f"/api/spaces/{shop['space_uid']}", headers=admin).json()['name'] == shop['name']


def test_process_loss_rolls_back_business_writes_and_recovery_does_not_replay(client, admin):
    import os
    import subprocess
    import sys
    from pathlib import Path
    from app.collaboration import database_now
    from app.import_jobs import claim_next, recover_expired
    shop = _new_space(client, admin)
    batch = submit(client, admin, [shop])
    assert confirm(client, admin, batch).status_code == 200
    claim = claim_next('terminated-test-worker', batch['batch_id'])
    code = '''
import os, sys
from app import import_jobs
original = import_jobs.finish_shop_mutations
def terminate(*args, **kwargs):
    original(*args, **kwargs)
    os._exit(73)
import_jobs.finish_shop_mutations = terminate
import_jobs.execute_claim(import_jobs.Claim(sys.argv[1], sys.argv[2], int(sys.argv[3])))
'''
    result = subprocess.run([sys.executable, '-B', '-c', code, claim.batch_id,
        claim.worker_id, str(claim.generation)], cwd=Path(__file__).resolve().parents[1],
        env=os.environ.copy(), timeout=30, capture_output=True, text=True)
    assert result.returncode == 73, result.stderr
    with SessionLocal.begin() as db:
        assert db.get(Space, shop['space_uid']).name == shop['name']
        assert not db.scalars(select(AuditLog).where(AuditLog.batch_id == batch['batch_id'],
            AuditLog.object_type != 'import_batch')).all()
        job = db.get(ImportBatch, batch['batch_id'])
        assert job.status == 'running'
        job.claim_expires_at = database_now(db) - timedelta(seconds=1)
    recover_expired()
    assert claim_next('replacement', batch['batch_id']) is None
    response = client.get(f"/api/import/tasks/{batch['batch_id']}", headers=admin).json()
    assert response['status'] == 'interrupted'


@pytest.mark.parametrize('later', [None, 'matrix', 'dependent_shop'])
def test_matrix_rollback_validates_global_dependencies(client, admin, later):
    from app.models import FormatSpecMatrix, SpaceCondition
    shop = _new_space(client, admin)
    with SessionLocal() as db:
        row = db.scalar(select(FormatSpecMatrix).where(FormatSpecMatrix.business_format == shop['business_format'],
            FormatSpecMatrix.condition_key == 'power_density', FormatSpecMatrix.area_min == 100))
        identity, original = row.id, row.standard_value
        cond = db.scalar(select(SpaceCondition).where(SpaceCondition.space_uid == shop['space_uid'],
            SpaceCondition.condition_key == 'power_density'))
        condition_id, standard = cond.id, cond.standard_value
        workbook = _wb({'规格矩阵': [[row.business_format, row.area_min, row.area_max,
            row.condition_key, '882', row.unit, True, 'business']]})
    batch = _precheck(client, admin, workbook, uuid.uuid4().hex).json()
    assert confirm(client, admin, batch).status_code == 200
    assert dispatch(batch) == 'done'
    if later == 'matrix':
        with SessionLocal.begin() as db:
            row = db.get(FormatSpecMatrix, identity)
            row.standard_value = 'Later'; row.version += 1
    elif later == 'dependent_shop':
        _new_space(client, admin)
    with SessionLocal() as db:
        imported_version = db.get(FormatSpecMatrix, identity).version
    response = client.post(f"/api/import/batches/{batch['batch_id']}/rollback", headers=admin)
    if later:
        assert response.status_code == 409, response.text
        assert response.json()['code'] == 'ROLLBACK_CONFLICT'
    else:
        assert response.status_code == 200, response.text
        with SessionLocal() as db:
            assert db.get(FormatSpecMatrix, identity).standard_value == original
            assert db.get(FormatSpecMatrix, identity).version > imported_version
            assert db.get(SpaceCondition, condition_id).standard_value == standard


def test_rollback_of_created_shop_deletes_space_and_child_records(client, admin):
    """A batch that created an entire shop must roll back by deleting the Space
    row and every child record (conditions/nodes). Deleting in record-dict order
    puts the Space DELETE ahead of its children; with autoflush disabled and no
    ORM relationship to order the unit of work, that violates the children's FK
    constraints on PostgreSQL (SQLite never enforced them, so it stayed silent)."""
    from app.import_state import shop_states
    shop = _new_space(client, admin)
    uid = shop['space_uid']
    with SessionLocal.begin() as db:
        project_id = db.get(Space, uid).project_id
        db.add(SpaceCondition(space_uid=uid, condition_key='rollback-created', source='custom'))
        db.add(NodeInstance(space_uid=uid, layer_id='leasing', node_key='ls_intent',
                            status='in_progress'))
        db.flush()
        states = shop_states(db, project_id, [uid])
        records = {key: {'before': None, 'after': state}
                   for key, state in states[uid].items()}
        batch = ImportBatch(template_version='1', file_hash=uuid.uuid4().hex,
                            idempotency_key=uuid.uuid4().hex, status='done',
                            operator='test', rollback_manifest={
                                'records': records, 'shops': states,
                                'matrix': None, 'matrix_after': None})
        db.add(batch)
        db.flush()
        batch_id = batch.batch_id
    response = client.post(f"/api/import/batches/{batch_id}/rollback", headers=admin)
    assert response.status_code == 200, response.text
    with SessionLocal() as db:
        assert db.get(Space, uid) is None
        assert not db.scalars(select(SpaceCondition).where(SpaceCondition.space_uid == uid)).all()
        assert not db.scalars(select(NodeInstance).where(NodeInstance.space_uid == uid)).all()
        assert db.get(ImportBatch, batch_id).status == 'rolled_back'
    assert client.post(f"/api/import/batches/{batch_id}/rollback", headers=admin).status_code == 409


def test_expired_claim_is_fenced_and_requires_fresh_precheck(client, admin):
    from app.collaboration import database_now
    from app.import_jobs import claim_next, execute_claim, heartbeat, recover_expired
    shop = _new_space(client, admin)
    batch = submit(client, admin, [shop])
    assert confirm(client, admin, batch).status_code == 200
    claim = claim_next('lost-worker', batch['batch_id'])
    assert heartbeat(claim)
    with SessionLocal() as db:
        db.execute(update(ImportBatch).where(ImportBatch.batch_id == batch['batch_id']).values(
            claim_expires_at=database_now(db) - timedelta(seconds=1)))
        db.commit()
    recover_expired()
    assert not heartbeat(claim)
    execute_claim(claim)
    status = client.get(f"/api/import/tasks/{batch['batch_id']}", headers=admin).json()
    assert status['status'] == 'interrupted'
    assert confirm(client, admin, batch).status_code == 409
    assert claim_next('new-worker', batch['batch_id']) is None
    assert client.get(f"/api/spaces/{shop['space_uid']}", headers=admin).json()['name'] == shop['name']
