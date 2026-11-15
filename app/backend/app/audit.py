"""审计（DATA-04）：关键变更不可物理删除；before/after JSON；批次关联。"""
from __future__ import annotations

from sqlalchemy.orm import Session

from .models import AuditLog


def write_audit(db: Session, *, object_type: str, object_id: str, action: str,
                operator: str, before: dict | None = None, after: dict | None = None,
                reason: str | None = None, source: str = "ui", batch_id: str | None = None) -> AuditLog:
    entry = AuditLog(object_type=object_type, object_id=str(object_id), action=action,
                     before=before, after=after, reason=reason, source=source,
                     batch_id=batch_id, operator=operator)
    db.add(entry)
    return entry


def snapshot(obj, fields: list[str]) -> dict:
    out = {}
    for f in fields:
        v = getattr(obj, f, None)
        out[f] = str(v) if v is not None and not isinstance(v, (int, float, bool, str, list, dict)) else v
    return out