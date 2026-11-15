"""Excel 两阶段导入（§8.2/8.3，API-04/05）：预检 → 确认（异步）→ 任务/错误/回滚。"""
from __future__ import annotations

import uuid

from fastapi import APIRouter, BackgroundTasks, Depends, File, HTTPException, Query, UploadFile
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..audit import write_audit
from ..db import SessionLocal, get_db
from ..excelio import StructuralError, apply_batch, file_hash, parse_workbook, precheck
from ..models import ImportBatch, ImportRowError
from ..security import ROLE_ADMIN, ROLE_BIZ, current_user, require_roles
from .mapstate import bump

router = APIRouter(prefix="/api/import", tags=["import"])

MAX_UPLOAD_BYTES = 10 * 1024 * 1024  # 10MB 上限


@router.post("/excel/precheck")
async def precheck_excel(file: UploadFile = File(...),
                         idempotency_key: str | None = None,
                         user=Depends(require_roles(ROLE_ADMIN, ROLE_BIZ)),
                         db: Session = Depends(get_db)):
    data = await file.read()
    if len(data) > MAX_UPLOAD_BYTES:
        raise HTTPException(413, detail={"code": "FILE_TOO_LARGE", "message": "文件超过 10MB 上限"})
    fhash = file_hash(data)
    idem = idempotency_key or fhash[:32]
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
                        payload=result["payload"], operator=user.username)
    db.add(batch)
    db.flush()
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


def _run_batch(batch_id: str, operator: str) -> None:
    """BackgroundTasks 执行体：独立 Session，异常落 failed。"""
    db = SessionLocal()
    try:
        batch = db.get(ImportBatch, batch_id)
        if batch is None or batch.status != "running":
            return
        try:
            apply_batch(db, batch, operator)
            write_audit(db, object_type="import_batch", object_id=batch_id, action="apply",
                        operator=operator, after=batch.stats, source="import", batch_id=batch_id)
            db.commit()
        except Exception as e:  # 整批失败：回滚业务写入，保留批次与错误日志
            db.rollback()
            batch = db.get(ImportBatch, batch_id)
            batch.status = "failed"
            batch.stats = {"error": str(e)}
            db.add(ImportRowError(batch_id=batch_id, sheet="*", row_no=0, field="*",
                                  reason=f"批次执行失败：{e}"))
            db.commit()
        bump()
    finally:
        db.close()


@router.post("/excel/confirm")
def confirm_excel(batch_id: str, background: BackgroundTasks,
                  user=Depends(require_roles(ROLE_ADMIN, ROLE_BIZ)),
                  db: Session = Depends(get_db)):
    batch = db.get(ImportBatch, batch_id)
    if batch is None:
        raise HTTPException(404, detail={"code": "BATCH_NOT_FOUND", "message": "批次不存在"})
    if batch.operator != user.username and user.role != ROLE_ADMIN:
        raise HTTPException(403, detail={"code": "FORBIDDEN", "message": "仅批次发起人或 Admin 可确认"})
    if batch.status != "prechecked":
        raise HTTPException(409, detail={"code": "BATCH_STATE_INVALID",
                                         "message": f"批次状态 {batch.status} 不可确认"})
    batch.status = "running"
    db.commit()
    background.add_task(_run_batch, batch_id, user.username)
    return _batch_dict(batch, db)


def _batch_dict(batch: ImportBatch, db: Session, idempotent: bool = False) -> dict:
    errors = db.scalars(select(ImportRowError).where(ImportRowError.batch_id == batch.batch_id)).all()
    out = {"batch_id": batch.batch_id, "status": batch.status, "stats": batch.stats,
           "operator": batch.operator, "template_version": batch.template_version,
           "file_hash": batch.file_hash,
           "created_at": batch.created_at.isoformat(),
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
    from ..audit import snapshot
    from ..models import (AuditLog, FormatSpecMatrix, NodeInstance, RectificationIssue,
                          Space, SpaceCondition)
    batch = db.get(ImportBatch, batch_id)
    if batch is None:
        raise HTTPException(404, detail={"code": "BATCH_NOT_FOUND", "message": "批次不存在"})
    if batch.status not in ("done", "failed"):
        raise HTTPException(409, detail={"code": "BATCH_STATE_INVALID",
                                         "message": "仅已完成/失败批次可回滚"})
    models = {"space": Space, "node": NodeInstance, "issue": RectificationIssue,
              "condition": SpaceCondition, "matrix": FormatSpecMatrix}
    logs = db.scalars(select(AuditLog).where(AuditLog.batch_id == batch_id,
                                             AuditLog.source == "import",
                                             AuditLog.action.like("import_%"))
                      .order_by(AuditLog.created_at.desc())).all()
    restored = 0
    for log in logs:
        model = models.get(log.object_type)
        if model is None:
            continue
        obj = db.get(model, log.object_id)
        if obj is None:
            continue
        if log.action == "import_create":
            db.delete(obj)
        elif log.before:
            for f, v in log.before.items():
                if hasattr(obj, f):
                    setattr(obj, f, v)
            obj.version += 1
            obj.updated_by = user.username
        restored += 1
    batch.status = "rolled_back"
    write_audit(db, object_type="import_batch", object_id=batch_id, action="rollback",
                operator=user.username, after={"restored": restored}, reason=reason,
                source="import", batch_id=batch_id)
    db.commit()
    bump()
    return {"ok": True, "restored": restored}