"""地图状态（FR-3/FR-6 / §5.9）：今日实时计算 + 缓存 + 日切重算；发布版 SVG 分发。"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from .. import releases, state as st
from ..common import space_dict
from ..collaboration import lock_project_resource, publish_event
from ..config import BUSINESS_TZ, PROJECT_ID
from ..db import SessionLocal, get_db
from ..models import (CheckpointRule, EventCursor, Layer, NodeInstance, NodeTemplate,
                      ProjectConfig, ProjectResource, RectificationIssue, Space, SpaceCondition)
from ..security import current_user, visibility_map

router = APIRouter(prefix="/api", tags=["map"])

# 状态缓存：key=(layer, floor, date, epoch)；任何写入 bump() 失效（§5.9 写触发）
_cache: dict[tuple, dict] = {}
_epoch = 0


def bump() -> None:
    global _epoch
    _epoch += 1
    _cache.clear()


def _opening(db: Session, project_id):
    cfg = db.get(ProjectConfig, (project_id, "opening_date"))
    if not cfg or not cfg.value:
        return None
    from datetime import date
    return date.fromisoformat(str(cfg.value))


def compute_map(db: Session, layer_id: str, floor: str | None, role: str,
                project_id: str = "choukai-mvp") -> dict:
    # Capture the database fence before data: a racing commit can only make this
    # response conservatively stale, never label old data with a newer revision.
    revision = db.scalar(select(EventCursor.data_revision).where(EventCursor.project_id == project_id)) or 0
    layer = db.get(Layer, layer_id)
    if layer is None:
        raise HTTPException(404, detail={"code": "LAYER_NOT_FOUND", "message": "图层不存在"})
    D = st.today()
    vmap = visibility_map(db)
    key = (project_id, layer_id, floor or "*", str(D), revision, _epoch)
    if key in _cache:
        payload = _cache[key]
    else:
        opening = _opening(db, project_id)
        spaces = db.scalars(select(Space).where(Space.project_id == project_id, Space.status == "active",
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
        payload = {"layer": layer_id, "floor": floor, "as_of": str(D), "data_revision": revision,
                   "opening_date": str(opening) if opening else None,
                   "days_to_opening": (opening - D).days if opening else None,
                   "items": items, "summary": st.summarize(items)}
        if len(_cache) >= 64:
            _cache.clear()
        _cache[key] = payload
    # 字段可见性按请求角色过滤（FR-9 / NFR-04：响应层强制）
    from ..security import filter_fields
    return {**payload, "items": [filter_fields(db, i, role, vmap) for i in payload["items"]]}


@router.get("/map/state")
def map_state(layer: str = Query(...), floor: str | None = Query(None),
              user=Depends(current_user), db: Session = Depends(get_db)):
    return compute_map(db, layer, floor, user.role, user.project_id)


@router.get("/map/svg/{floor}")
def map_svg(floor: str, user=Depends(current_user), db: Session = Depends(get_db)):
    """按当前生效指针分发 (spec §2): 没有生效版 ⇒ 404 SVG_NOT_FOUND。

    路径不是拼出来的: `floor` 只用来查指针行, 真正读的是指针里记录的那个绝对路径,
    所以这里不需要旧的 `floor not in ("L1","B1")` 白名单, 用户输入也进不了文件系统。
    """
    path = releases.current_artifact(db, user.project_id, floor)
    if path is None:
        raise HTTPException(404, detail={"code": "SVG_NOT_FOUND",
                                         "message": "该楼层尚无生效发布版，请先完成刷新确认与发布"})
    return Response(path.read_text(encoding="utf-8"), media_type="image/svg+xml",
                    headers={"Cache-Control": "no-cache"})


def publish_day_change(db, project_id):
    day = st.today().toordinal()
    previous = lock_project_resource(db, project_id, 'business_day')
    if previous == day:
        return
    db.execute(update(ProjectResource).where(
        ProjectResource.project_id == project_id, ProjectResource.resource == 'business_day',
    ).values(version=day))
    publish_event(db, project_id, 'business_day_changed', data_changed=True)


def recalc_day():
    with SessionLocal.begin() as db:
        publish_day_change(db, PROJECT_ID)
    bump()


async def daily_recalc_loop():
    """日切触发（§5.9）：每日 00:05 Asia/Shanghai 全量重算（清缓存即重算）。"""
    tz = ZoneInfo(BUSINESS_TZ)
    while True:
        try:
            await asyncio.to_thread(recalc_day)
        except Exception:
            logging.getLogger('choukai').exception('Business-day refresh failed')
            await asyncio.sleep(60)
            continue
        now = datetime.now(tz)
        nxt = (now + timedelta(days=1)).replace(hour=0, minute=5, second=0, microsecond=0)
        if now.hour == 0 and now.minute < 5:
            nxt = now.replace(hour=0, minute=5, second=0, microsecond=0)
        await asyncio.sleep(max(1.0, (nxt - now).total_seconds()))