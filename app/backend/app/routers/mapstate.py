"""地图状态（FR-3/FR-6 / §5.9）：今日实时计算 + 缓存 + 日切重算；发布版 SVG 分发。"""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import state as st
from ..common import space_dict
from ..config import BUSINESS_TZ, RELEASE_SVG_DIR
from ..db import SessionLocal, get_db
from ..models import (CheckpointRule, Layer, NodeInstance, NodeTemplate,
                      ProjectConfig, RectificationIssue, Space, SpaceCondition)
from ..security import current_user, visibility_map

router = APIRouter(prefix="/api", tags=["map"])

# 状态缓存：key=(layer, floor, date, epoch)；任何写入 bump() 失效（§5.9 写触发）
_cache: dict[tuple, dict] = {}
_epoch = 0


def bump() -> None:
    global _epoch
    _epoch += 1
    _cache.clear()


def _opening(db: Session):
    cfg = db.get(ProjectConfig, ("choukai-mvp", "opening_date"))
    if not cfg or not cfg.value:
        return None
    from datetime import date
    return date.fromisoformat(str(cfg.value))


def compute_map(db: Session, layer_id: str, floor: str | None, role: str) -> dict:
    layer = db.get(Layer, layer_id)
    if layer is None:
        raise HTTPException(404, detail={"code": "LAYER_NOT_FOUND", "message": "图层不存在"})
    D = st.today()
    vmap = visibility_map(db)
    key = (layer_id, floor or "*", str(D), _epoch)
    if key in _cache:
        payload = _cache[key]
    else:
        opening = _opening(db)
        spaces = db.scalars(select(Space).where(Space.status == "active",
                                                *([Space.floor == floor] if floor else []))).all()
        tpls = db.scalars(select(NodeTemplate).where(NodeTemplate.layer_id == layer_id)).all()
        rules = db.scalars(select(CheckpointRule).where(CheckpointRule.layer_id == layer_id)).all()
        uids = [s.space_uid for s in spaces]
        nodes = db.scalars(select(NodeInstance).where(NodeInstance.space_uid.in_(uids),
                                                      NodeInstance.layer_id == layer_id)).all() if uids else []
        conds = db.scalars(select(SpaceCondition).where(SpaceCondition.space_uid.in_(uids))).all() if uids else []
        issues = db.scalars(select(RectificationIssue).where(RectificationIssue.space_uid.in_(uids))).all() if uids else []
        nodes_by, conds_by, issues_by = {}, {}, {}
        for i in nodes:
            nodes_by.setdefault(i.space_uid, []).append(i)
        for c in conds:
            conds_by.setdefault(c.space_uid, []).append(c)
        for i in issues:
            issues_by.setdefault(i.space_uid, []).append(i)
        items = []
        for sp in spaces:
            result = st.compute_space_state(sp, layer, tpls, nodes_by.get(sp.space_uid, []),
                                            conds_by.get(sp.space_uid, []),
                                            issues_by.get(sp.space_uid, []), rules, opening, D)
            item = space_dict(db, sp, "admin", vmap)   # 缓存存全量，响应层按角色过滤
            item.update(result)
            items.append(item)
        items.sort(key=st.sort_key)
        payload = {"layer": layer_id, "floor": floor, "as_of": str(D),
                   "opening_date": str(opening) if opening else None,
                   "days_to_opening": (opening - D).days if opening else None,
                   "items": items, "summary": st.summarize(items)}
        _cache[key] = payload
    # 字段可见性按请求角色过滤（FR-9 / NFR-04：响应层强制）
    from ..security import filter_fields
    return {**payload, "items": [filter_fields(db, i, role, vmap) for i in payload["items"]]}


@router.get("/map/state")
def map_state(layer: str = Query(...), floor: str | None = Query(None),
              user=Depends(current_user), db: Session = Depends(get_db)):
    return compute_map(db, layer, floor, user.role)


@router.get("/map/svg/{floor}")
def map_svg(floor: str, user=Depends(current_user)):
    path = RELEASE_SVG_DIR / f"{floor}_release.svg"
    if floor not in ("L1", "B1") or not path.exists():
        raise HTTPException(404, detail={"code": "SVG_NOT_FOUND",
                                         "message": "发布版 SVG 不存在，请先执行发布构建"})
    return Response(path.read_text(encoding="utf-8"), media_type="image/svg+xml",
                    headers={"Cache-Control": "no-cache"})


async def daily_recalc_loop():
    """日切触发（§5.9）：每日 00:05 Asia/Shanghai 全量重算（清缓存即重算）。"""
    tz = ZoneInfo(BUSINESS_TZ)
    while True:
        now = datetime.now(tz)
        nxt = (now + timedelta(days=1)).replace(hour=0, minute=5, second=0, microsecond=0)
        if now.hour == 0 and now.minute < 5:
            nxt = now.replace(hour=0, minute=5, second=0, microsecond=0)
        await asyncio.sleep(max(1.0, (nxt - now).total_seconds()))
        bump()