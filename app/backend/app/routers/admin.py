"""管理路由（§9，Admin）：用户、审计检索、字段可见性、条件目录、规格矩阵（含转签）、检查点规则。

配置（检查点/条件目录/规格矩阵/模板）按 PRD §1.4 经种子脚本 + Excel 维护；
本路由仅暴露治理必需的最小写入：账号、可见性、推荐值转签（DEC-SHOP-05）。
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..audit import snapshot, write_audit
from ..common import check_version, parse_date
from ..conditions import affected_matrix_shops, sign_off_recommended
from ..collaboration import (advance_project_resource, finish_shop_mutations, lock_project_resource,
                             publish_event, reserve_shops, resource_version)
from ..db import get_db
from ..models import (AuditLog, CheckpointRule, ConditionCatalog, FieldVisibility,
                      FormatSpecMatrix, User)
from ..security import (ROLE_ADMIN, ROLE_BIZ, ROLE_PATROL, ROLE_VIEWER, current_user,
                        hash_password, require_roles)
from .mapstate import bump

router = APIRouter(prefix="/api", tags=["admin"])

ROLES = (ROLE_ADMIN, ROLE_BIZ, ROLE_PATROL, ROLE_VIEWER)
LAYERS = ("leasing", "tc", "conditions", "punchlist")
USER_AUDIT_FIELDS = ["id", "username", "name", "role", "managed_layers", "status",
                     "default_layer", "default_floor", "must_change_password", "version", "updated_by"]


# ---------------------------------------------------------------- 用户管理

class UserCreate(BaseModel):
    username: str
    name: str
    role: str
    managed_layers: list[str] = []
    password: str
    default_layer: str | None = None
    default_floor: str | None = None


class UserPatch(BaseModel):
    version: int
    name: str | None = None
    role: str | None = None
    managed_layers: list[str] | None = None
    status: str | None = None
    reset_password: str | None = None


def _user_dict(u: User) -> dict:
    return {"id": u.id, "username": u.username, "name": u.name, "role": u.role,
            "managed_layers": u.managed_layers, "status": u.status,
            "default_layer": u.default_layer, "default_floor": u.default_floor,
            "must_change_password": u.must_change_password, "version": u.version}


@router.get("/users")
def list_users(user=Depends(require_roles(ROLE_ADMIN)), db: Session = Depends(get_db)):
    return {"users": [_user_dict(u) for u in db.scalars(select(User)).all()]}


@router.post("/users")
def create_user(body: UserCreate, user=Depends(require_roles(ROLE_ADMIN)),
                db: Session = Depends(get_db)):
    if body.role not in ROLES:
        raise HTTPException(422, detail={"code": "BAD_ROLE", "message": "角色枚举非法"})
    if len(body.password) < 8:
        raise HTTPException(422, detail={"code": "PASSWORD_TOO_SHORT", "message": "密码至少 8 位"})
    if any(l not in LAYERS for l in body.managed_layers):
        raise HTTPException(422, detail={"code": "BAD_LAYER", "message": "managed_layers 限 4 图层"})
    lock_project_resource(db, user.project_id, "user_directory")
    if db.scalar(select(User).where(User.username == body.username)):
        raise HTTPException(409, detail={"code": "USER_EXISTS", "message": "账号已存在"})
    u = User(username=body.username, name=body.name, role=body.role,
             managed_layers=body.managed_layers, password_hash=hash_password(body.password),
             must_change_password=True, default_layer=body.default_layer,
             default_floor=body.default_floor, updated_by=user.username)
    db.add(u)
    db.flush()
    write_audit(db, object_type="user", object_id=u.id, action="create", operator=user.username,
                after=snapshot(u, USER_AUDIT_FIELDS))
    publish_event(db, user.project_id, "permissions_changed", data_changed=True)
    db.commit()
    return _user_dict(u)


@router.patch("/users/{user_id}")
def patch_user(user_id: str, body: UserPatch, user=Depends(require_roles(ROLE_ADMIN)),
               db: Session = Depends(get_db)):
    u = db.get(User, user_id)
    if u is None:
        raise HTTPException(404, detail={"code": "USER_NOT_FOUND", "message": "账号不存在"})
    check_version(u, body.version, USER_AUDIT_FIELDS)
    before = snapshot(u, USER_AUDIT_FIELDS)
    if body.role is not None:
        if body.role not in ROLES:
            raise HTTPException(422, detail={"code": "BAD_ROLE", "message": "角色枚举非法"})
        u.role = body.role
    if body.managed_layers is not None:
        if any(l not in LAYERS for l in body.managed_layers):
            raise HTTPException(422, detail={"code": "BAD_LAYER", "message": "managed_layers 限 4 图层"})
        u.managed_layers = body.managed_layers
    if body.name is not None:
        u.name = body.name
    if body.status is not None:
        if body.status not in ("active", "disabled"):
            raise HTTPException(422, detail={"code": "BAD_STATUS", "message": "status 枚举非法"})
        u.status = body.status
    if body.reset_password:
        if len(body.reset_password) < 8:
            raise HTTPException(422, detail={"code": "PASSWORD_TOO_SHORT", "message": "密码至少 8 位"})
        u.password_hash = hash_password(body.reset_password)
        u.must_change_password = True
    u.version += 1
    u.updated_by = user.username
    write_audit(db, object_type="user", object_id=u.id, action="update", operator=user.username,
                before=before, after=snapshot(u, USER_AUDIT_FIELDS))
    db.flush()
    publish_event(db, user.project_id, "permissions_changed", data_changed=True)
    db.commit()
    return _user_dict(u)


# ---------------------------------------------------------------- 审计检索

@router.get("/audit-logs")
def audit_logs(object_type: str | None = None, object_id: str | None = None,
               operator: str | None = None, batch_id: str | None = None,
               page: int = Query(1, ge=1), page_size: int = Query(50, ge=1, le=200),
               user=Depends(require_roles(ROLE_ADMIN)), db: Session = Depends(get_db)):
    q = select(AuditLog).order_by(AuditLog.created_at.desc())
    if object_type:
        q = q.where(AuditLog.object_type == object_type)
    if object_id:
        q = q.where(AuditLog.object_id == object_id)
    if operator:
        q = q.where(AuditLog.operator == operator)
    if batch_id:
        q = q.where(AuditLog.batch_id == batch_id)
    from sqlalchemy import func
    total = db.scalar(select(func.count()).select_from(q.subquery()))
    rows = db.scalars(q.offset((page - 1) * page_size).limit(page_size)).all()
    return {"total": total, "page": page, "page_size": page_size,
            "items": [{"id": a.id, "object_type": a.object_type, "object_id": a.object_id,
                       "action": a.action, "before": a.before, "after": a.after,
                       "reason": a.reason, "source": a.source, "batch_id": a.batch_id,
                       "operator": a.operator, "created_at": a.created_at.isoformat()} for a in rows]}


# ---------------------------------------------------------------- 字段可见性

@router.get("/field-visibility")
def get_visibility(user=Depends(require_roles(ROLE_ADMIN)), db: Session = Depends(get_db)):
    # Read the fence first: a concurrent update may make this snapshot stale,
    # but old rules must never be paired with a newly committed version.
    version = resource_version(db, user.project_id, "field_visibility")
    rows = db.scalars(select(FieldVisibility)).all()
    return {"version": version,
            "rules": [{"field_name": r.field_name, "role": r.role, "visible": r.visible} for r in rows]}


class VisibilityIn(BaseModel):
    version: int
    rules: list[dict]


@router.put("/field-visibility")
def put_visibility(body: VisibilityIn, user=Depends(require_roles(ROLE_ADMIN)),
                   db: Session = Depends(get_db)):
    lock_project_resource(db, user.project_id, "field_visibility", body.version)
    before = [{"field_name": r.field_name, "role": r.role, "visible": r.visible}
              for r in db.scalars(select(FieldVisibility)).all()]
    for r in body.rules:
        field, role, visible = r.get("field_name"), r.get("role"), r.get("visible")
        if role not in ROLES or not isinstance(visible, bool):
            raise HTTPException(422, detail={"code": "BAD_RULE", "message": "可见性规则格式非法"})
        row = db.get(FieldVisibility, (field, role))
        if row is None:
            row = FieldVisibility(field_name=field, role=role, visible=visible)
            db.add(row)
        else:
            row.visible = visible
    version = advance_project_resource(db, user.project_id, "field_visibility")
    write_audit(db, object_type="field_visibility", object_id="*", action="update",
                operator=user.username, before={"rules": before, "version": body.version},
                after={"rules": body.rules, "version": version})
    publish_event(db, user.project_id, "permissions_changed", data_changed=True)
    db.commit()
    return {"ok": True, "version": version}


# ---------------------------------------------------------------- 条件目录 / 规格矩阵 / 检查点（只读 + 转签）

@router.get("/condition-catalog")
def get_catalog(user=Depends(current_user), db: Session = Depends(get_db)):
    rows = db.scalars(select(ConditionCatalog)).all()
    return {"catalog": [{"condition_key": c.condition_key, "condition_name": c.condition_name,
                         "value_type": c.value_type, "operator": c.operator, "unit": c.unit,
                         "options": c.options, "formula_key": c.formula_key,
                         "required_default": c.required_default,
                         "manual_review_required": c.manual_review_required} for c in rows]}


@router.get("/format-spec-matrix")
def get_matrix(business_format: str | None = None, user=Depends(current_user),
               db: Session = Depends(get_db)):
    q = select(FormatSpecMatrix).order_by(FormatSpecMatrix.business_format,
                                          FormatSpecMatrix.area_min)
    if business_format:
        q = q.where(FormatSpecMatrix.business_format == business_format)
    rows = db.scalars(q).all()
    return {"matrix": [{"id": r.id, "business_format": r.business_format,
                        "area_min": float(r.area_min), "area_max": float(r.area_max) if r.area_max else None,
                        "condition_key": r.condition_key, "standard_value": r.standard_value,
                        "unit": r.unit, "is_applicable": r.is_applicable,
                        "value_source": r.value_source, "version": r.version} for r in rows]}


class SignOffIn(BaseModel):
    versions: dict[str, int]
    condition_keys: list[str] | None = None
    signed_by: str
    reason: str | None = None


@router.put("/format-spec-matrix")
def sign_off_matrix(body: SignOffIn, user=Depends(require_roles(ROLE_ADMIN)),
                    db: Session = Depends(get_db)):
    """推荐值转签（DEC-SHOP-05）：recommended→business，存量实例 required 恢复，触发重算。"""
    if not body.signed_by:
        raise HTTPException(422, detail={"code": "SIGNER_REQUIRED", "message": "须记录签字责任人"})
    lock_project_resource(db, user.project_id, "shop_structure")
    query = select(FormatSpecMatrix).where(FormatSpecMatrix.project_id == user.project_id,
                                           FormatSpecMatrix.value_source == "recommended")
    if body.condition_keys is not None:
        query = query.where(FormatSpecMatrix.condition_key.in_(body.condition_keys))
    rows = db.scalars(query).all()
    versions = {row.id: row.version for row in rows}
    if not versions or body.versions != versions:
        raise HTTPException(409, detail={"code": "VERSION_CONFLICT",
            "message": "Matrix changed; reload and reconfirm sign-off", "details": {"versions": versions}})
    uids = reserve_shops(db, user, [s.space_uid for s in affected_matrix_shops(db, rows, user.project_id)])
    n = sign_off_recommended(db, body.condition_keys, user.username, project_id=user.project_id, rows=rows)
    write_audit(db, object_type="format_spec_matrix", object_id="*", action="sign_off",
                operator=user.username, after={"condition_keys": body.condition_keys,
                                               "signed_by": body.signed_by, "instances": n},
                reason=body.reason)
    finish_shop_mutations(db, user, uids)
    publish_event(db, user.project_id, "configuration_changed", data_changed=True)
    db.commit()
    bump()
    return {"ok": True, "instances_updated": n}


@router.get("/checkpoint-rules")
def get_rules(user=Depends(current_user), db: Session = Depends(get_db)):
    rows = db.scalars(select(CheckpointRule)).all()
    return {"rules": [{"rule_id": r.rule_id, "layer_id": r.layer_id, "target_type": r.target_type,
                       "target_key": r.target_key, "trigger_offset_days": r.trigger_offset_days,
                       "applicable_filter": r.applicable_filter} for r in rows]}