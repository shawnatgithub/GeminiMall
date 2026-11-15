"""查验整改路由（§9 / §4.11）：新增、销项、重开（须 reason）。

target_close_date 必填（事实深红依据）；巡场可销项/重开，计划类字段管理员。
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..audit import snapshot, write_audit
from ..common import bump_version, check_version, get_space_or_404, parse_date
from ..db import get_db
from ..models import RectificationIssue
from ..security import ROLE_ADMIN, ROLE_BIZ, ROLE_PATROL, assert_layer_write, current_user
from ..state import today
from .mapstate import bump

router = APIRouter(prefix="/api/spaces", tags=["issues"])

ISSUE_FIELDS = ["issue_desc", "risk_level", "target_close_date", "status", "closed_at", "closed_by"]


class IssueCreate(BaseModel):
    issue_desc: str
    risk_level: str
    target_close_date: str | None = None
    raised_at: str | None = None


class IssuePatch(BaseModel):
    version: int
    status: str | None = None
    issue_desc: str | None = None
    risk_level: str | None = None
    target_close_date: str | None = None
    reason: str | None = None


def _issue_dict(i: RectificationIssue) -> dict:
    return {"id": i.id, "space_uid": i.space_uid, "issue_desc": i.issue_desc,
            "risk_level": i.risk_level, "raised_by": i.raised_by,
            "raised_at": str(i.raised_at) if i.raised_at else None,
            "target_close_date": str(i.target_close_date) if i.target_close_date else None,
            "closed_at": str(i.closed_at) if i.closed_at else None, "closed_by": i.closed_by,
            "status": i.status, "version": i.version}


@router.get("/{space_uid}/issues")
def list_issues(space_uid: str, user=Depends(current_user), db: Session = Depends(get_db)):
    get_space_or_404(db, space_uid)
    issues = db.scalars(select(RectificationIssue).where(
        RectificationIssue.space_uid == space_uid).order_by(RectificationIssue.created_at.desc())).all()
    return {"issues": [_issue_dict(i) for i in issues]}


@router.post("/{space_uid}/issues")
def create_issue(space_uid: str, body: IssueCreate, user=Depends(current_user),
                 db: Session = Depends(get_db)):
    if user.role not in (ROLE_ADMIN, ROLE_BIZ, ROLE_PATROL):
        raise HTTPException(403, detail={"code": "FORBIDDEN", "message": "只读账号不可新增整改事项"})
    assert_layer_write(user, "punchlist")
    get_space_or_404(db, space_uid)
    if body.risk_level not in ("高", "中", "低"):
        raise HTTPException(422, detail={"code": "BAD_RISK", "message": "risk_level 须为 高/中/低"})
    if not body.target_close_date:
        raise HTTPException(422, detail={"code": "TARGET_DATE_REQUIRED",
                                         "message": "target_close_date 必填（事实深红依据）"})
    i = RectificationIssue(space_uid=space_uid, issue_desc=body.issue_desc,
                           risk_level=body.risk_level, raised_by=user.username,
                           raised_at=parse_date(body.raised_at, "raised_at") or today(),
                           target_close_date=parse_date(body.target_close_date, "target_close_date"),
                           updated_by=user.username)
    db.add(i)
    db.flush()
    write_audit(db, object_type="issue", object_id=i.id, action="create",
                operator=user.username, after=snapshot(i, ISSUE_FIELDS))
    db.commit()
    bump()
    return _issue_dict(i)


@router.patch("/{space_uid}/issues/{issue_id}")
def patch_issue(space_uid: str, issue_id: str, body: IssuePatch,
                user=Depends(current_user), db: Session = Depends(get_db)):
    assert_layer_write(user, "punchlist")
    i = db.get(RectificationIssue, issue_id)
    if i is None or i.space_uid != space_uid:
        raise HTTPException(404, detail={"code": "ISSUE_NOT_FOUND", "message": "整改事项不存在"})
    check_version(i, body.version, ISSUE_FIELDS)
    changes = body.model_dump(exclude_unset=True, exclude={"version", "reason"})
    if user.role == ROLE_PATROL and set(changes) - {"status"}:
        raise HTTPException(403, detail={"code": "FIELD_FORBIDDEN",
                                         "message": "巡场仅可销项/重开（status）"})
    if "status" in changes and changes["status"] not in ("未整改", "整改中", "已销项"):
        raise HTTPException(422, detail={"code": "BAD_STATUS", "message": "status 枚举非法"})
    # 重开须 reason（FLOW-05 / AC-13）
    if i.status == "已销项" and changes.get("status") in ("未整改", "整改中") and not body.reason:
        raise HTTPException(422, detail={"code": "REASON_REQUIRED", "message": "重开必须填写原因"})
    before = snapshot(i, ISSUE_FIELDS)
    if "status" in changes:
        i.status = changes["status"]
        if i.status == "已销项":
            i.closed_at = today()
            i.closed_by = user.username
        else:
            i.closed_at = None
            i.closed_by = None
    if "issue_desc" in changes:
        i.issue_desc = changes["issue_desc"]
    if "risk_level" in changes:
        if changes["risk_level"] not in ("高", "中", "低"):
            raise HTTPException(422, detail={"code": "BAD_RISK", "message": "risk_level 须为 高/中/低"})
        i.risk_level = changes["risk_level"]
    if "target_close_date" in changes:
        i.target_close_date = parse_date(changes["target_close_date"], "target_close_date")
    bump_version(i, user.username)
    write_audit(db, object_type="issue", object_id=i.id,
                action="reopen" if before["status"] == "已销项" and i.status != "已销项" else "update",
                operator=user.username, before=before, after=snapshot(i, ISSUE_FIELDS),
                reason=body.reason)
    db.commit()
    bump()
    return _issue_dict(i)