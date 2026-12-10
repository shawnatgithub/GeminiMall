"""工程条件路由（FR-11 / §9）：清单、追加特定条件（planned_date 必填 422）、实测更新。

巡场仅 actual_value/ready_at/remark；status 由算子自动联动；推荐值未签徽标随 value_source。
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..audit import snapshot, write_audit
from ..common import bump_version, check_version, get_space_or_404, parse_date
from ..conditions import evaluate, generate_conditions, refresh_condition_status
from ..db import get_db
from ..collaboration import begin_ui_mutation, finish_shop_mutations
from ..models import ConditionCatalog, SpaceCondition
from ..security import ROLE_ADMIN, ROLE_BIZ, ROLE_PATROL, assert_layer_write, current_user
from .mapstate import bump

router = APIRouter(prefix="/api/spaces", tags=["conditions"])

COND_FIELDS = [c.name for c in SpaceCondition.__table__.columns if c.name not in {"created_at", "updated_at"}]
PATROL_COND_FIELDS = {"actual_value", "ready_at", "remark"}


class CondPatch(BaseModel):
    version: int
    actual_value: str | None = None
    ready_at: str | None = None
    remark: str | None = None
    planned_date: str | None = None
    required: bool | None = None
    standard_value: str | None = None


class CondCreate(BaseModel):
    condition_key: str
    planned_date: str | None = None
    required: bool = True
    standard_value: str | None = None
    remark: str | None = None


def _cond_dict(c: SpaceCondition, cat: ConditionCatalog | None) -> dict:
    return {"id": c.id, "condition_key": c.condition_key,
            "condition_name": cat.condition_name if cat else c.condition_key,
            "unit": cat.unit if cat else None, "operator": cat.operator if cat else None,
            "value_type": cat.value_type if cat else None,
            "options": cat.options if cat else None,
            "source": c.source, "required": c.required,
            "standard_value": c.standard_value, "actual_value": c.actual_value,
            "planned_date": str(c.planned_date) if c.planned_date else None,
            "ready_at": str(c.ready_at) if c.ready_at else None,
            "status": c.status, "is_applicable": c.is_applicable,
            "value_source": c.value_source, "remark": c.remark, "version": c.version}


@router.get("/{space_uid}/conditions")
def list_conditions(space_uid: str, user=Depends(current_user), db: Session = Depends(get_db)):
    sp = get_space_or_404(db, space_uid)
    conds = db.scalars(select(SpaceCondition).where(SpaceCondition.space_uid == space_uid)).all()
    cats = {c.condition_key: c for c in db.scalars(select(ConditionCatalog)).all()}
    order = {k: i for i, k in enumerate(list(cats))}
    conds.sort(key=lambda c: (order.get(c.condition_key, 99), c.condition_key))
    return {"business_format": sp.business_format, "area_m2": float(sp.area_m2) if sp.area_m2 else None,
            "conditions": [_cond_dict(c, cats.get(c.condition_key)) for c in conds]}


@router.post("/{space_uid}/conditions")
def create_condition(space_uid: str, body: CondCreate, request: Request, user=Depends(current_user),
                     db: Session = Depends(get_db)):
    result = insert_condition(space_uid, body, request, user, db)
    finish_shop_mutations(db, user, [space_uid])
    db.commit()
    bump()
    return result


def insert_condition(space_uid, body, request, user, db):
    # §9：追加特定条件 = 管理员（Admin / 管辖 conditions 的业务管理员）
    if user.role not in (ROLE_ADMIN, ROLE_BIZ):
        raise HTTPException(403, detail={"code": "FORBIDDEN", "message": "仅管理员可追加特定条件"})
    assert_layer_write(user, "conditions")
    get_space_or_404(db, space_uid)
    if not body.planned_date:
        raise HTTPException(422, detail={"code": "PLANNED_DATE_REQUIRED",
                                         "message": "特定条件 planned_date 必填"})
    cat = db.get(ConditionCatalog, body.condition_key)
    if cat is None:
        raise HTTPException(422, detail={"code": "BAD_CONDITION_KEY", "message": "条件不在目录内"})
    begin_ui_mutation(db, user, space_uid, request)
    exists = db.scalar(select(SpaceCondition).where(SpaceCondition.space_uid == space_uid,
                                                    SpaceCondition.condition_key == body.condition_key))
    if exists:
        raise HTTPException(409, detail={"code": "CONDITION_EXISTS", "message": "该条件已存在"})
    c = SpaceCondition(space_uid=space_uid, condition_key=body.condition_key, source="custom",
                       required=body.required, standard_value=body.standard_value,
                       planned_date=parse_date(body.planned_date, "planned_date"),
                       value_source="business", added_by=user.username, remark=body.remark,
                       updated_by=user.username)
    db.add(c)
    db.flush()
    write_audit(db, object_type="condition", object_id=c.id, action="create",
                operator=user.username, after=snapshot(c, COND_FIELDS))
    return _cond_dict(c, cat)


@router.patch("/{space_uid}/conditions/{condition_key}")
def patch_condition(space_uid: str, condition_key: str, body: CondPatch, request: Request,
                    user=Depends(current_user), db: Session = Depends(get_db)):
    result = mutate_condition(space_uid, condition_key, body, request, user, db)
    finish_shop_mutations(db, user, [space_uid])
    db.commit()
    bump()
    return result


def mutate_condition(space_uid, condition_key, body, request, user, db):
    get_space_or_404(db, space_uid)
    assert_layer_write(user, "conditions")
    c = db.scalar(select(SpaceCondition).where(SpaceCondition.space_uid == space_uid,
                                               SpaceCondition.condition_key == condition_key))
    if c is None:
        raise HTTPException(404, detail={"code": "CONDITION_NOT_FOUND", "message": "条件不存在"})
    check_version(c, body.version, COND_FIELDS)
    changes = body.model_dump(exclude_unset=True, exclude={"version"})
    if user.role == ROLE_PATROL:
        forbidden = set(changes) - PATROL_COND_FIELDS
        if forbidden:
            raise HTTPException(403, detail={"code": "FIELD_FORBIDDEN",
                                             "message": "巡场仅可更新实测值/就绪日/备注",
                                             "details": sorted(forbidden)})
    begin_ui_mutation(db, user, space_uid, request)
    before = snapshot(c, COND_FIELDS)
    if "actual_value" in changes:
        c.actual_value = changes["actual_value"]
    if "ready_at" in changes:
        c.ready_at = parse_date(changes["ready_at"], "ready_at")
    if "remark" in changes:
        c.remark = changes["remark"]
    if "planned_date" in changes:
        c.planned_date = parse_date(changes["planned_date"], "planned_date")
    if "required" in changes and changes["required"] is not None:
        c.required = changes["required"]
    if "standard_value" in changes:
        c.standard_value = changes["standard_value"]
    refresh_condition_status(db, c)          # status 由算子自动联动
    bump_version(c, user.username)
    write_audit(db, object_type="condition", object_id=c.id, action="update",
                operator=user.username, before=before, after=snapshot(c, COND_FIELDS))
    return _cond_dict(c, db.get(ConditionCatalog, c.condition_key))