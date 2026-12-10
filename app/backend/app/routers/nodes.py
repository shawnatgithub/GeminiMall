"""节点路由（§9）：双轨详情读取；巡场仅 status/actual_date/remark；管理员计划日期/增删。

纠错重开（FLOW-05 / AC-13）：completed → 未完成须填 reason，写审计，默认不级联回退后续节点。
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..audit import snapshot, write_audit
from ..common import bump_version, check_version, get_space_or_404, parse_date
from ..db import get_db
from ..collaboration import begin_ui_mutation, finish_shop_mutations
from ..models import Layer, NodeInstance, NodeTemplate
from ..security import (ROLE_ADMIN, ROLE_BIZ, ROLE_PATROL, assert_layer_write,
                        current_user)
from ..state import node_applicable, today
from .mapstate import bump

router = APIRouter(prefix="/api/spaces", tags=["nodes"])

NODE_FIELDS = [c.name for c in NodeInstance.__table__.columns if c.name not in {"created_at", "updated_at"}]
PATROL_FIELDS = {"status", "actual_date", "remark"}


class NodePatch(BaseModel):
    version: int
    planned_date: str | None = None
    actual_date: str | None = None
    status: str | None = None
    owner: str | None = None
    remark: str | None = None
    reason: str | None = None


class NodeCreate(BaseModel):
    layer_id: str
    node_key: str
    planned_date: str | None = None
    actual_date: str | None = None
    status: str = "not_started"
    owner: str | None = None
    remark: str | None = None


def _node_dict(i: NodeInstance, tpl: NodeTemplate | None) -> dict:
    return {"id": i.id, "exists": True, "node_key": i.node_key, "layer_id": i.layer_id,
            "node_name": tpl.node_name if tpl else i.node_key,
            "abbr": tpl.abbr if tpl else "", "seq": tpl.seq if tpl else 0,
            "is_checkpoint": bool(tpl.is_checkpoint) if tpl else False,
            "planned_date": str(i.planned_date) if i.planned_date else None,
            "actual_date": str(i.actual_date) if i.actual_date else None,
            "status": i.status, "owner": i.owner, "remark": i.remark,
            "version": i.version, "template_version": i.template_version}


@router.get("/{space_uid}/nodes")
def list_nodes(space_uid: str, layer: str, user=Depends(current_user), db: Session = Depends(get_db)):
    sp = get_space_or_404(db, space_uid)
    tpls = db.scalars(select(NodeTemplate).where(NodeTemplate.layer_id == layer)
                      .order_by(NodeTemplate.seq)).all()
    insts = {i.node_key: i for i in db.scalars(select(NodeInstance).where(
        NodeInstance.space_uid == space_uid, NodeInstance.layer_id == layer)).all()}
    out = []
    for t in tpls:
        applicable = node_applicable(t, sp.business_format)
        i = insts.get(t.node_key)
        d = _node_dict(i, t) if i else {"node_key": t.node_key, "node_name": t.node_name,
                                        "abbr": t.abbr, "seq": t.seq,
                                        "is_checkpoint": t.is_checkpoint, "status": "not_started",
                                        "planned_date": None, "actual_date": None,
                                        "owner": None, "remark": None, "version": None}
        if i is None:
            d.update({"id": None, "exists": False, "layer_id": layer})
        d["is_applicable"] = applicable
        out.append(d)
    return {"layer": layer, "nodes": out}


@router.patch("/{space_uid}/nodes/{node_key}")
def patch_node(space_uid: str, node_key: str, body: NodePatch, request: Request,
               user=Depends(current_user), db: Session = Depends(get_db)):
    result = mutate_node(space_uid, node_key, body, request, user, db)
    finish_shop_mutations(db, user, [space_uid])
    db.commit()
    bump()
    return result


def mutate_node(space_uid, node_key, body, request, user, db):
    sp = get_space_or_404(db, space_uid)
    inst = db.scalar(select(NodeInstance).where(NodeInstance.space_uid == space_uid,
                                                NodeInstance.node_key == node_key))
    if inst is None:
        raise HTTPException(404, detail={"code": "NODE_NOT_FOUND", "message": "节点实例不存在"})
    assert_layer_write(user, inst.layer_id)
    check_version(inst, body.version, NODE_FIELDS)

    changes = body.model_dump(exclude_unset=True, exclude={"version", "reason"})
    if user.role == ROLE_PATROL:
        forbidden = set(changes) - PATROL_FIELDS
        if forbidden:
            raise HTTPException(403, detail={"code": "FIELD_FORBIDDEN",
                                             "message": f"巡场仅可更新 {sorted(PATROL_FIELDS)}",
                                             "details": sorted(forbidden)})
    if "status" in changes and changes["status"] not in ("not_started", "in_progress", "completed"):
        raise HTTPException(422, detail={"code": "BAD_STATUS", "message": "status 枚举非法"})
    # 纠错重开：completed → 未完成须 reason
    if inst.status == "completed" and changes.get("status") in ("not_started", "in_progress") \
            and not body.reason:
        raise HTTPException(422, detail={"code": "REASON_REQUIRED", "message": "重开节点必须填写原因"})

    begin_ui_mutation(db, user, space_uid, request)
    before = snapshot(inst, NODE_FIELDS)
    if "planned_date" in changes:
        inst.planned_date = parse_date(changes["planned_date"], "planned_date")
    if "actual_date" in changes:
        inst.actual_date = parse_date(changes["actual_date"], "actual_date")
    if "status" in changes:
        inst.status = changes["status"]
        if inst.status == "completed" and inst.actual_date is None:
            inst.actual_date = today()
        if inst.status == "not_started":
            inst.actual_date = None
    if "owner" in changes:
        inst.owner = changes["owner"]
    if "remark" in changes:
        inst.remark = changes["remark"]
    bump_version(inst, user.username)
    write_audit(db, object_type="node", object_id=inst.id, action="update",
                operator=user.username, before=before, after=snapshot(inst, NODE_FIELDS),
                reason=body.reason)
    return _node_dict(inst, db.scalar(select(NodeTemplate).where(
        NodeTemplate.layer_id == inst.layer_id, NodeTemplate.node_key == node_key)))


@router.post("/{space_uid}/nodes")
def create_node(space_uid: str, body: NodeCreate, request: Request, user=Depends(current_user),
                db: Session = Depends(get_db)):
    result = insert_node(space_uid, body, request, user, db)
    finish_shop_mutations(db, user, [space_uid])
    db.commit()
    bump()
    return result


def insert_node(space_uid, body, request, user, db):
    if user.role not in (ROLE_ADMIN, ROLE_BIZ):
        raise HTTPException(403, detail={"code": "FORBIDDEN", "message": "仅管理员可增删节点"})
    get_space_or_404(db, space_uid)
    assert_layer_write(user, body.layer_id)
    tpl = db.scalar(select(NodeTemplate).where(NodeTemplate.layer_id == body.layer_id,
                                               NodeTemplate.node_key == body.node_key))
    if tpl is None:
        raise HTTPException(422, detail={"code": "BAD_NODE_KEY", "message": "节点不在模板内"})
    begin_ui_mutation(db, user, space_uid, request)
    exists = db.scalar(select(NodeInstance).where(NodeInstance.space_uid == space_uid,
                                                  NodeInstance.layer_id == body.layer_id,
                                                  NodeInstance.node_key == body.node_key))
    if exists:
        raise HTTPException(409, detail={"code": "NODE_EXISTS", "message": "节点实例已存在"})
    if body.status not in ("not_started", "in_progress", "completed"):
        raise HTTPException(422, detail={"code": "BAD_STATUS", "message": "Invalid node status"})
    actual_date = parse_date(body.actual_date, "actual_date")
    if body.status == "completed" and actual_date is None:
        actual_date = today()
    if body.status == "not_started":
        actual_date = None
    inst = NodeInstance(space_uid=space_uid, layer_id=body.layer_id, node_key=body.node_key,
                        template_version=tpl.template_version,
                        planned_date=parse_date(body.planned_date, "planned_date"),
                        actual_date=actual_date, status=body.status,
                        owner=body.owner, remark=body.remark, updated_by=user.username)
    db.add(inst)
    db.flush()
    write_audit(db, object_type="node", object_id=inst.id, action="create",
                operator=user.username, after=snapshot(inst, NODE_FIELDS))
    return _node_dict(inst, tpl)


@router.delete("/{space_uid}/nodes/{node_key}")
def delete_node(space_uid: str, node_key: str, version: int, layer: str, request: Request,
                user=Depends(current_user), db: Session = Depends(get_db)):
    result = remove_node(space_uid, node_key, version, layer, request, user, db)
    finish_shop_mutations(db, user, [space_uid])
    db.commit()
    bump()
    return result


def remove_node(space_uid, node_key, version, layer, request, user, db):
    if user.role not in (ROLE_ADMIN, ROLE_BIZ):
        raise HTTPException(403, detail={"code": "FORBIDDEN", "message": "仅管理员可增删节点"})
    assert_layer_write(user, layer)
    inst = db.scalar(select(NodeInstance).where(NodeInstance.space_uid == space_uid,
                                                NodeInstance.layer_id == layer,
                                                NodeInstance.node_key == node_key))
    if inst is None:
        raise HTTPException(404, detail={"code": "NODE_NOT_FOUND", "message": "节点实例不存在"})
    check_version(inst, version, NODE_FIELDS)
    begin_ui_mutation(db, user, space_uid, request)
    write_audit(db, object_type="node", object_id=inst.id, action="delete",
                operator=user.username, before=snapshot(inst, NODE_FIELDS))
    db.delete(inst)
    return {"ok": True}