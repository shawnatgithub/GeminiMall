"""Excel 两阶段导入（§8.2/8.3，API-04/05）：预检 → 确认（异步）→ 任务/错误/回滚。"""
from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..audit import write_audit
from ..db import get_db
from ..excelio import StructuralError, file_hash, parse_workbook, precheck
from ..import_jobs import confirm_batch
from ..models import ImportBatch, ImportRowError
from ..security import ROLE_ADMIN, ROLE_BIZ, current_user, require_roles

router = APIRouter(prefix="/api/import", tags=["import"])

MAX_UPLOAD_BYTES = 10 * 1024 * 1024  # 10MB 上限


@router.post("/excel/precheck")
def precheck_excel(file: UploadFile = File(...),
                         idempotency_key: str | None = None,
                         user=Depends(require_roles(ROLE_ADMIN, ROLE_BIZ)),
                         db: Session = Depends(get_db)):
    # Parsing and synchronous database work run in FastAPI's worker pool.
    # Bound the in-memory read even when multipart spooling accepted a larger file.
    data = file.file.read(MAX_UPLOAD_BYTES + 1)
    if len(data) > MAX_UPLOAD_BYTES:
        raise HTTPException(413, detail={"code": "FILE_TOO_LARGE", "message": "文件超过 10MB 上限"})
    fhash = file_hash(data)
    idem = file_hash(f'{user.project_id}:{user.id}:{idempotency_key or fhash}'.encode())
    # 幂等：同 file_hash+idempotency_key 已有批次则直接返回（不重复解析）
    existing = db.scalar(select(ImportBatch).where(ImportBatch.file_hash == fhash,
                                                   ImportBatch.idempotency_key == idem))
    if existing is not None:
        return _batch_dict(existing, db, idempotent=True)
    try:
        sheets = parse_workbook(data)
    except StructuralError as e:
        raise HTTPException(422, detail={"code": "STRUCTURAL_REJECT", "message": str(e)})
    except Exception:
        raise HTTPException(422, detail={"code": "FILE_UNREADABLE", "message": "文件无法解析为 xlsx"})
    result = precheck(db, sheets, user)
    batch = ImportBatch(batch_id=str(uuid.uuid4()), template_version="shop-mvp-1.0",
                        file_hash=fhash, idempotency_key=idem, status="prechecked",
                        stats=result["stats"], snapshot=result["snapshot"],
                        payload=result["payload"], operator=user.username,
                        project_id=user.project_id, submitted_by_id=user.id)
    db.add(batch)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        existing = db.scalar(select(ImportBatch).where(ImportBatch.file_hash == fhash,
                                                       ImportBatch.idempotency_key == idem))
        if existing is None:
            raise
        return _batch_dict(existing, db, idempotent=True)
    for e in result["errors"]:
        db.add(ImportRowError(batch_id=batch.batch_id, sheet=e["sheet"], row_no=e["row_no"],
                              field=e.get("field"), reason=e["reason"], raw=e.get("raw")))
    write_audit(db, object_type="import_batch", object_id=batch.batch_id, action="precheck",
                operator=user.username, after={"stats": result["stats"]}, source="import",
                batch_id=batch.batch_id)
    db.commit()
    out = _batch_dict(batch, db)
    out["diffs"] = result["diffs"]
    return out


@router.post("/excel/confirm")
def confirm_excel(batch_id: str,
                  user=Depends(require_roles(ROLE_ADMIN, ROLE_BIZ)),
                  db: Session = Depends(get_db)):
    batch = confirm_batch(db, batch_id, user)
    db.commit()
    return _batch_dict(batch, db)


def _batch_dict(batch: ImportBatch, db: Session, idempotent: bool = False) -> dict:
    errors = db.scalars(select(ImportRowError).where(ImportRowError.batch_id == batch.batch_id)).all()
    out = {"batch_id": batch.batch_id, "status": batch.status, "stats": batch.stats,
           "operator": batch.operator, "template_version": batch.template_version,
           "file_hash": batch.file_hash,
           "created_at": batch.created_at.isoformat(),
           "failure_code": batch.failure_code,
           "rollback_available": batch.status == 'done' and bool(batch.rollback_manifest),
           "error_count": len(errors)}
    if idempotent:
        out["idempotent_replay"] = True
    return out


@router.get("/tasks/{batch_id}")
def task_status(batch_id: str, user=Depends(current_user), db: Session = Depends(get_db)):
    batch = db.get(ImportBatch, batch_id)
    if batch is None:
        raise HTTPException(404, detail={"code": "BATCH_NOT_FOUND", "message": "批次不存在"})
    return _batch_dict(batch, db)


@router.get("/tasks/{batch_id}/errors")
def task_errors(batch_id: str, page: int = Query(1, ge=1),
                page_size: int = Query(50, ge=1, le=200),
                user=Depends(current_user), db: Session = Depends(get_db)):
    q = select(ImportRowError).where(ImportRowError.batch_id == batch_id)
    from sqlalchemy import func
    total = db.scalar(select(func.count()).select_from(q.subquery()))
    rows = db.scalars(q.offset((page - 1) * page_size).limit(page_size)).all()
    return {"total": total, "page": page, "page_size": page_size,
            "items": [{"sheet": e.sheet, "row_no": e.row_no, "field": e.field,
                       "reason": e.reason, "raw": e.raw} for e in rows]}


@router.get("/batches")
def list_batches(page: int = Query(1, ge=1), page_size: int = Query(50, ge=1, le=200),
                 user=Depends(require_roles(ROLE_ADMIN, ROLE_BIZ)), db: Session = Depends(get_db)):
    q = select(ImportBatch).order_by(ImportBatch.created_at.desc())
    if user.role == ROLE_BIZ:
        q = q.where(ImportBatch.operator == user.username)
    from sqlalchemy import func
    total = db.scalar(select(func.count()).select_from(q.subquery()))
    rows = db.scalars(q.offset((page - 1) * page_size).limit(page_size)).all()
    return {"total": total, "page": page, "page_size": page_size,
            "items": [_batch_dict(b, db) for b in rows]}


@router.post("/batches/{batch_id}/rollback")
def rollback_batch(batch_id: str, reason: str | None = None,
                   user=Depends(require_roles(ROLE_ADMIN)), db: Session = Depends(get_db)):
    """批次回滚（DATA-02）：按审计 before 值逆序还原；无审计的创建行删除。"""
    from ..import_restore import restore_batch
    result = restore_batch(db, batch_id, user, reason)
    db.commit()
    return result