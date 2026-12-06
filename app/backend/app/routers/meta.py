"""元数据与个人设置（§9）：图层、节点模板、项目参数、默认图层/楼层、健康检查。"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import readiness
from ..code_contract import LEASING_RE, SPACE_CODE_RE
from ..db import get_db
from ..models import Layer, NodeTemplate, ProjectConfig, User
from ..security import current_user

router = APIRouter(prefix="/api", tags=["meta"])


class PrefsIn(BaseModel):
    default_layer: str | None = None
    default_floor: str | None = None


@router.get("/health")
@router.get("/health/live")
def health():
    return {"status": "ok"}


@router.get("/health/ready")
def ready(request: Request):
    result = readiness.check_readiness()
    result['checks']['startup'] = bool(getattr(request.app.state, 'started', False))
    tasks = getattr(request.app.state, 'background_tasks', [])
    result['checks']['background_tasks'] = bool(tasks) and all(not task.done() for task in tasks)
    healthy = all(result['checks'].values())
    result['status'] = 'ready' if healthy else 'not_ready'
    return JSONResponse(result, status_code=200 if healthy else 503)


@router.get("/code-contract")
def code_contract_view(user=Depends(current_user)):
    """§6.3 编号格式契约的唯一真源转发 (Plan 3 Task 1)。

    裁决页要在浏览器里即时判合法, 但正则字面量绝不能再在这里抄一份:
    code_contract 的 docstring 记着三条各抄一份时静默拦合法号的事故。
    `suffix_case` 是给前端写提示文案用的, 免得把"小写"二字硬编码进组件。
    """
    return {"space_code": SPACE_CODE_RE.pattern, "leasing_code": LEASING_RE.pattern,
            "suffix_case": "lower"}


@router.get("/layers")
def layers(user=Depends(current_user), db: Session = Depends(get_db)):
    rows = db.scalars(select(Layer).order_by(Layer.seq)).all()
    return {"layers": [{"layer_id": l.layer_id, "name": l.name, "display_mode": l.display_mode,
                        "applicable_regions": l.applicable_regions} for l in rows]}


@router.get("/node-templates")
def node_templates(layer: str | None = None, user=Depends(current_user),
                   db: Session = Depends(get_db)):
    q = select(NodeTemplate).order_by(NodeTemplate.layer_id, NodeTemplate.seq)
    if layer:
        q = q.where(NodeTemplate.layer_id == layer)
    rows = db.scalars(q).all()
    return {"templates": [{"layer_id": t.layer_id, "node_key": t.node_key, "node_name": t.node_name,
                           "abbr": t.abbr, "seq": t.seq, "is_checkpoint": t.is_checkpoint,
                           "applicable_condition": t.applicable_condition,
                           "template_version": t.template_version} for t in rows]}


@router.get("/project-config")
def project_config(user=Depends(current_user), db: Session = Depends(get_db)):
    rows = db.scalars(select(ProjectConfig)).all()
    return {r.key: r.value for r in rows}


@router.get("/users/me/preferences")
def get_prefs(user: User = Depends(current_user)):
    return {"default_layer": user.default_layer, "default_floor": user.default_floor}


@router.put("/users/me/preferences")
def put_prefs(body: PrefsIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    user = db.get(User, user.id)
    if body.default_layer is not None:
        if body.default_layer and not db.get(Layer, body.default_layer):
            from fastapi import HTTPException
            raise HTTPException(422, detail={"code": "BAD_LAYER", "message": "图层不存在"})
        user.default_layer = body.default_layer or None
    if body.default_floor is not None:
        user.default_floor = body.default_floor or None
    db.commit()
    return {"default_layer": user.default_layer, "default_floor": user.default_floor}


@router.get("/users/me")
def me(user: User = Depends(current_user)):
    return {"id": user.id, "username": user.username, "name": user.name, "role": user.role,
            "managed_layers": user.managed_layers, "default_layer": user.default_layer,
            "default_floor": user.default_floor, "must_change_password": user.must_change_password}