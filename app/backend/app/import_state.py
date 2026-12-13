"""Complete versioned record sets for import preconditions and recovery manifests."""
from sqlalchemy import select

from .audit import snapshot
from .models import FormatSpecMatrix, NodeInstance, RectificationIssue, Space, SpaceCondition

MODELS = {'space': Space, 'node': NodeInstance, 'issue': RectificationIssue,
          'condition': SpaceCondition, 'matrix': FormatSpecMatrix}


def record_state(obj):
    return snapshot(obj, [c.name for c in obj.__table__.columns
                          if c.name not in {'created_at', 'updated_at'}])


def shop_states(db, project_id, uids):
    states = {uid: {} for uid in uids}
    for kind, model in MODELS.items():
        if kind == 'matrix':
            continue
        rows = db.scalars(select(model).where(model.project_id == project_id,
                                              model.space_uid.in_(uids)).execution_options(populate_existing=True))
        for obj in rows:
            identity = obj.space_uid if kind == 'space' else obj.id
            states[obj.space_uid][f'{kind}:{identity}'] = record_state(obj)
    return states


def matrix_state(db, project_id):
    return {f'matrix:{row.id}': record_state(row) for row in db.scalars(
        select(FormatSpecMatrix).where(FormatSpecMatrix.project_id == project_id)
        .execution_options(populate_existing=True))}


def changes(before, after):
    return {key: {'before': before.get(key), 'after': after.get(key)}
            for key in before.keys() | after.keys() if before.get(key) != after.get(key)}
