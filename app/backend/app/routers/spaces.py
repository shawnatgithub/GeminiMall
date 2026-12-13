"""空间路由（§9 / DOM-01）：列表/详情/维护/编号变更（审批+审计）/拆分合铺血缘。"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..audit import snapshot, write_audit
from ..code_contract import norm_code, valid_leasing_code, valid_space_code
from ..common import bump_version, check_version, get_space_or_404, space_dict
from ..conditions import generate_conditions
from ..collaboration import (begin_ui_mutation, finish_shop_mutations, initialize_shop,
                             lock_project_resource, publish_shop_change, reserve_shops)
from ..config import PAGE_SIZE_DEFAULT, PAGE_SIZE_MAX
from ..db import get_db
from ..models import Space, SpaceLineage
from ..security import (ROLE_ADMIN, assert_master_data_write, current_user,
                        require_roles, visibility_map)
from .mapstate import bump

router = APIRouter(prefix="/api/spaces", tags=["spaces"])

SPACE_FIELDS = [c.name for c in Space.__table__.columns if c.name not in {"created_at", "updated_at"}]


class SpaceCreate(BaseModel):
    space_code: str
    leasing_code: str
    floor: str
    svg_element_id: str
    area_m2: float | None = None
    business_format: str | None = None
    name: str | None = None
    parent_space_uids: list[str] = []


class SpacePatch(BaseModel):
    version: int
    business_format: str | None = None
    name: str | None = None
    brand_name: str | None = None
    tenant_name: str | None = None
    primary_owner: str | None = None
    area_m2: float | None = None
    status: str | None = None


class CodeChange(BaseModel):
    version: int
    space_code: str
    leasing_code: str
    reason: str


@router.get("")
def list_spaces(floor: str | None = None, business_format: str | None = None,
                state: str | None = None, q: str | None = None,
                page: int = Query(1, ge=1), page_size: int = Query(PAGE_SIZE_DEFAULT, ge=1, le=PAGE_SIZE_MAX),
                user=Depends(current_user), db: Session = Depends(get_db)):
    query = select(Space).where(Space.status == "active")
    if floor:
        query = query.where(Space.floor == floor)
    if business_format:
        query = query.where(Space.business_format == business_format)
    if q:
        like = f"%{q}%"
        query = query.where(Space.space_code.ilike(like) | Space.leasing_code.ilike(like)
                            | Space.brand_name.ilike(like) | Space.name.ilike(like))
    total = db.scalar(select(func.count()).select_from(query.subquery()))
    rows = db.scalars(query.order_by(Space.space_code)
                      .offset((page - 1) * page_size).limit(page_size)).all()
    vmap = visibility_map(db)
    items = [space_dict(db, s, user.role, vmap) for s in rows]
    if state:
        from .mapstate import compute_map
        stmap = {i["space_uid"]: i["state"] for i in compute_map(db, "leasing", floor, user.role)["items"]}
        items = [i for i in items if stmap.get(i["space_uid"]) == state]
    return {"total": total, "page": page, "page_size": page_size, "items": items}


@router.get("/{space_uid}")
def get_space(space_uid: str, user=Depends(current_user), db: Session = Depends(get_db)):
    sp = get_space_or_404(db, space_uid)
    lineage = db.scalars(select(SpaceLineage).where(SpaceLineage.child_space_uid == space_uid)).all()
    data = space_dict(db, sp, user.role)
    data["parents"] = [{"space_uid": l.parent_space_uid, "relation": l.relation} for l in lineage]
    return data


@router.post("")
def create_space(body: SpaceCreate, user=Depends(require_roles(ROLE_ADMIN)),
                 db: Session = Depends(get_db)):
    # 入库前把拆铺字母折叠为小写 (2026-12-06 口径): 输入大小写都收, 存储只留一种写法。
    space_code = norm_code(body.space_code)
    leasing_code = norm_code(body.leasing_code)
    if not valid_space_code(space_code) or not valid_leasing_code(leasing_code):
        raise HTTPException(422, detail={"code": "BAD_CODE", "message": "编码不符合 §6.3 格式契约"})
    if body.floor not in ("L1", "B1", "L2", "L3", "L4", "L5", "B2", "B3"):
        raise HTTPException(422, detail={"code": "BAD_FLOOR", "message": "楼层枚举非法"})
    lock_project_resource(db, user.project_id, "shop_structure")
    # 大小写不敏感查重必须留着: 新写入虽然恒为小写, 但库里可能有折叠口径之前
    # 存入的历史大写值, 只按精确串会让 L140a 与历史 L140A 成为同一铺位的双份 active。
    # 注意左侧 func.lower 不能省: 已折叠的 L1-SHOP-140a 仍有大写的 L 前缀。
    dup = db.scalar(select(Space).where(Space.project_id == user.project_id,
                                        func.lower(Space.space_code) == space_code.lower(),
                                        Space.status == "active"))
    if dup:
        raise HTTPException(409, detail={"code": "CODE_EXISTS", "message": "空间编码已存在"})
    parents = reserve_shops(db, user, body.parent_space_uids)
    sp = Space(project_id=user.project_id, space_code=space_code, leasing_code=leasing_code, floor=body.floor,
               svg_element_id=body.svg_element_id, svg_file=f"{body.floor}_release.svg",
               area_m2=body.area_m2, area_drawn_m2=body.area_m2,
               business_format=body.business_format, name=body.name or leasing_code,
               updated_by=user.username)
    db.add(sp)
    db.flush()
    for parent in parents:
        lineage = SpaceLineage(child_space_uid=sp.space_uid, parent_space_uid=parent, relation="split")
        db.add(lineage)
        db.flush()
        write_audit(db, object_type="space_lineage", object_id=lineage.id, action="create",
                    operator=user.username, after=snapshot(lineage, ["id", "child_space_uid", "parent_space_uid", "relation"]))
    if body.business_format:
        generate_conditions(db, sp, operator=user.username, source="ui")
    write_audit(db, object_type="space", object_id=sp.space_uid, action="create",
                operator=user.username, after=snapshot(sp, SPACE_FIELDS),
                reason="拆分/合铺新建（默认不继承节点，§4.1【补】）" if body.parent_space_uids else None)
    initialize_shop(db, sp)
    finish_shop_mutations(db, user, parents)
    publish_shop_change(db, user.project_id, sp.space_uid)
    db.commit()
    bump()
    return space_dict(db, sp, user.role)


@router.patch("/{space_uid}")
def patch_space(space_uid: str, body: SpacePatch, request: Request, user=Depends(require_roles(ROLE_ADMIN)),
                db: Session = Depends(get_db)):
    if body.model_fields_set.intersection({"area_m2", "business_format", "status"}):
        lock_project_resource(db, user.project_id, "shop_structure")
    sp = get_space_or_404(db, space_uid)
    check_version(sp, body.version, SPACE_FIELDS)
    before = snapshot(sp, SPACE_FIELDS)
    changes = body.model_dump(exclude_unset=True, exclude={"version"})
    assert_master_data_write(user, changes)
    begin_ui_mutation(db, user, space_uid, request)
    regenerate = ("business_format" in changes and changes["business_format"] != sp.business_format)
    for f in ("business_format", "name", "brand_name", "tenant_name", "primary_owner"):
        if f in changes:
            setattr(sp, f, changes[f])
    if "area_m2" in changes:
        regenerate = regenerate or changes["area_m2"] != (float(sp.area_m2) if sp.area_m2 is not None else None)
        sp.area_m2 = changes["area_m2"]
    if "status" in changes and changes["status"] in ("active", "archived"):
        sp.status = changes["status"]
    if regenerate:
        # 跨业态/跨面积段：标准条件重算（§7.3），特定条件保留
        generate_conditions(db, sp, operator=user.username, source="ui")
    bump_version(sp, user.username)
    write_audit(db, object_type="space", object_id=sp.space_uid, action="update",
                operator=user.username, before=before, after=snapshot(sp, SPACE_FIELDS))
    finish_shop_mutations(db, user, [space_uid])
    db.commit()
    bump()
    return space_dict(db, sp, user.role)


@router.post("/{space_uid}/code-change")
def code_change(space_uid: str, body: CodeChange, request: Request, user=Depends(require_roles(ROLE_ADMIN)),
                db: Session = Depends(get_db)):
    """单纯改号（DOM-01）：编号可变，身份不变 —— space_uid 才是身份，
    svg_element_id 只是当前生效版的管线流水号留痕，不参与任何 join（spec §1）。"""
    lock_project_resource(db, user.project_id, "shop_structure")
    sp = get_space_or_404(db, space_uid)
    check_version(sp, body.version, SPACE_FIELDS)
    if not body.reason:
        raise HTTPException(422, detail={"code": "REASON_REQUIRED", "message": "编号变更必须填写原因"})
    # 同 create_space: 先折叠再校验, 使查重、入库、审计看到的都是同一份写法。
    space_code = norm_code(body.space_code)
    leasing_code = norm_code(body.leasing_code)
    if not valid_space_code(space_code) or not valid_leasing_code(leasing_code):
        raise HTTPException(422, detail={"code": "BAD_CODE", "message": "编码不符合 §6.3 格式契约"})
    dup = db.scalar(select(Space).where(Space.project_id == user.project_id,
                                        func.lower(Space.space_code) == space_code.lower(),
                                        Space.status == "active", Space.space_uid != space_uid))
    if dup:
        raise HTTPException(409, detail={"code": "CODE_EXISTS", "message": "空间编码已存在"})
    before = snapshot(sp, SPACE_FIELDS)
    assert_master_data_write(user, {"space_code", "leasing_code"})
    begin_ui_mutation(db, user, space_uid, request)
    sp.space_code = space_code
    sp.leasing_code = leasing_code
    bump_version(sp, user.username)
    write_audit(db, object_type="space", object_id=sp.space_uid, action="code_change",
                operator=user.username, before=before, after=snapshot(sp, SPACE_FIELDS),
                reason=body.reason)
    finish_shop_mutations(db, user, [space_uid])
    db.commit()
    bump()
    return space_dict(db, sp, user.role)