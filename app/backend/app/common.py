"""路由公共件：404/409/422 语义、乐观锁、空间序列化（字段可见性响应层过滤）。"""
from __future__ import annotations

from fastapi import HTTPException
from sqlalchemy import inspect, select
from sqlalchemy.orm import Session, object_session

from .models import Space
from .security import filter_fields


def get_space_or_404(db: Session, space_uid: str) -> Space:
    sp = db.get(Space, space_uid)
    if sp is None or sp.status != "active":
        raise HTTPException(404, detail={"code": "SPACE_NOT_FOUND", "message": "空间不存在或已归档"})
    return sp


def check_version(obj, version: int | None, fields: list[str]) -> None:
    """乐观锁（API-03）：写接口必带 version；不一致 409 并携带最新值供前端展示差异。"""
    if version is None:
        raise HTTPException(400, detail={"code": "VERSION_REQUIRED", "message": "写操作必须携带 version"})
    db = object_session(obj)
    if db is not None:
        db.info["version_check"] = (type(obj), inspect(obj).identity, tuple(fields))
    if obj.version != version:
        latest = {f: (str(getattr(obj, f)) if getattr(obj, f) is not None else None) for f in fields}
        raise HTTPException(409, detail={"code": "VERSION_CONFLICT", "message": "数据已被他人更新",
                                         "details": {"current_version": obj.version, "latest": latest}})


def bump_version(obj, operator: str) -> None:
    obj.version += 1
    obj.updated_by = operator


def space_dict(db: Session, sp: Space, role: str, vmap=None) -> dict:
    data = {
        "space_uid": sp.space_uid, "space_code": sp.space_code, "leasing_code": sp.leasing_code,
        "cad_code": sp.cad_code, "floor": sp.floor, "zone": sp.zone, "region": sp.region,
        "category": sp.category, "template_code": sp.template_code,
        "business_format": sp.business_format, "name": sp.name,
        "area_m2": float(sp.area_m2) if sp.area_m2 is not None else None,
        "area_drawn_m2": float(sp.area_drawn_m2) if sp.area_drawn_m2 is not None else None,
        "brand_name": sp.brand_name, "tenant_name": sp.tenant_name, "primary_owner": sp.primary_owner,
        "status": sp.status, "svg_file": sp.svg_file, "svg_element_id": sp.svg_element_id,
        "cx_m": float(sp.cx_m) if sp.cx_m is not None else None,
        "cy_m": float(sp.cy_m) if sp.cy_m is not None else None,
        "version": sp.version,
    }
    return filter_fields(db, data, role, vmap)


def parse_date(v, field: str):
    from datetime import date
    if v is None or v == "":
        return None
    try:
        return date.fromisoformat(str(v).strip())
    except ValueError:
        raise HTTPException(422, detail={"code": "BAD_DATE", "message": f"{field} 日期格式须为 YYYY-MM-DD"})


def parse_bool(v, field: str) -> bool:
    s = str(v).strip().lower()
    if s in ("true", "1", "是", "yes", "y"):
        return True
    if s in ("false", "0", "否", "no", "n"):
        return False
    raise HTTPException(422, detail={"code": "BAD_BOOL", "message": f"{field} 须为布尔值"})