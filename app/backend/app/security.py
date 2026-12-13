"""认证与权限（PRD §2 / §9 / §10.3）。

- JWT Bearer，8h；登出失效（jti 黑名单，单实例内存）；停用账号存量会话立即失效。
- 功能权限 + managed_layers 数据范围双层控制；服务端强制执行（NFR-04）。
- 字段可见性响应层过滤（§2）：前端隐藏不算控制。
"""
from __future__ import annotations

import hashlib
import hmac
import os
import time
import uuid
from datetime import datetime, timezone

import jwt
from fastapi import Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.orm import Session

from .config import JWT_ALGORITHM, JWT_SECRET, JWT_TTL_HOURS
from .db import SessionLocal
from .models import FieldVisibility, User

bearer = HTTPBearer(auto_error=False)

# 登出/停用会话黑名单：jti -> 过期时间戳（单实例 MVP；多实例部署换共享存储）
_revoked: dict[str, float] = {}

ROLE_ADMIN = "admin"
ROLE_BIZ = "business_admin"
ROLE_PATROL = "patrol"
ROLE_VIEWER = "viewer"
WRITE_ROLES = (ROLE_ADMIN, ROLE_BIZ, ROLE_PATROL)
SHOP_MASTER_FIELDS = frozenset({"space_code", "leasing_code", "area_m2", "business_format"})


def assert_master_data_write(user: User, fields) -> None:
    protected = SHOP_MASTER_FIELDS.intersection(fields)
    if protected and user.role != ROLE_ADMIN:
        raise HTTPException(403, detail={
            "code": "MASTER_DATA_FORBIDDEN",
            "message": "Permission denied: only system administrators may change shop master data",
            "details": {"fields": sorted(protected)},
        })


def hash_password(password: str) -> str:
    salt = os.urandom(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 200_000)
    return f"pbkdf2_sha256$200000${salt.hex()}${dk.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        _, iters, salt_hex, dk_hex = stored.split("$")
        dk = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt_hex), int(iters))
        return hmac.compare_digest(dk.hex(), dk_hex)
    except (ValueError, AttributeError):
        return False


def issue_token(user: User) -> str:
    now = int(time.time())
    payload = {
        "sub": user.id, "username": user.username, "role": user.role,
        "jti": uuid.uuid4().hex, "iat": now, "exp": now + JWT_TTL_HOURS * 3600,
        "pwd_change": bool(user.must_change_password),
    }
    return jwt.encode(payload, JWT_SECRET, algorithm=JWT_ALGORITHM)


def revoke_token(jti: str, exp: float) -> None:
    _revoked[jti] = exp
    now = time.time()
    for k in [k for k, v in _revoked.items() if v < now]:
        _revoked.pop(k, None)


def decode_token(token: str) -> dict:
    try:
        payload = jwt.decode(token, JWT_SECRET, algorithms=[JWT_ALGORITHM])
    except jwt.ExpiredSignatureError:
        raise HTTPException(401, detail={"code": "TOKEN_EXPIRED", "message": "会话已过期，请重新登录"})
    except jwt.InvalidTokenError:
        raise HTTPException(401, detail={"code": "TOKEN_INVALID", "message": "无效凭证"})
    if payload.get("jti") in _revoked:
        raise HTTPException(401, detail={"code": "TOKEN_REVOKED", "message": "会话已失效"})
    return payload


def authenticated_user(request: Request, creds: HTTPAuthorizationCredentials | None, db: Session) -> User:
    if creds is None:
        raise HTTPException(401, detail={"code": "UNAUTHENTICATED", "message": "未认证"})
    payload = decode_token(creds.credentials)
    user = db.get(User, payload["sub"])
    if user is None or user.status != "active":
        raise HTTPException(401, detail={"code": "ACCOUNT_DISABLED", "message": "账号已停用"})
    request.state.token_payload = payload
    # 首登强制改密：仅放行改密/登出/查看自己
    if user.must_change_password:
        allowed = ("/api/auth/change-password", "/api/auth/logout", "/api/users/me")
        if not any(request.url.path.startswith(p) for p in allowed):
            raise HTTPException(403, detail={"code": "PASSWORD_CHANGE_REQUIRED",
                                             "message": "首次登录须修改初始密码"})
    return user


def current_user(request: Request, creds: HTTPAuthorizationCredentials | None = Depends(bearer)) -> User:
    # Release the auth connection in the same worker invocation that acquired it.
    # Holding it until the endpoint runs can exhaust both the connection pool and
    # the worker pool under a burst of authenticated requests. The principal is
    # detached; routes changing the account must load it in their write session.
    with SessionLocal() as db:
        return authenticated_user(request, creds, db)


def require_roles(*roles: str):
    def dep(user: User = Depends(current_user)) -> User:
        if user.role not in roles:
            raise HTTPException(403, detail={"code": "FORBIDDEN", "message": "无权限执行此操作"})
        return user
    return dep


def can_write_layer(user: User, layer_id: str) -> bool:
    if user.role == ROLE_ADMIN:
        return True
    if user.role in (ROLE_BIZ, ROLE_PATROL):
        return layer_id in (user.managed_layers or [])
    return False


def assert_layer_write(user: User, layer_id: str) -> None:
    if not can_write_layer(user, layer_id):
        raise HTTPException(403, detail={"code": "LAYER_FORBIDDEN",
                                         "message": f"无权写入图层 {layer_id}（managed_layers 限制）"})


# ---------------------------------------------------------------- 字段可见性

DEFAULT_VISIBILITY = {
    # field: 默认可见角色（§2：编号全员；品牌/面积默认 Admin+业务管理员+巡场）
    "brand_name": (ROLE_ADMIN, ROLE_BIZ, ROLE_PATROL),
    "tenant_name": (ROLE_ADMIN, ROLE_BIZ, ROLE_PATROL),
    "area_m2": (ROLE_ADMIN, ROLE_BIZ, ROLE_PATROL),
    "area_drawn_m2": (ROLE_ADMIN, ROLE_BIZ, ROLE_PATROL),
    "primary_owner": (ROLE_ADMIN, ROLE_BIZ, ROLE_PATROL, ROLE_VIEWER),
    "name": (ROLE_ADMIN, ROLE_BIZ, ROLE_PATROL, ROLE_VIEWER),
}


def visibility_map(db: Session) -> dict[tuple[str, str], bool]:
    rows = db.scalars(select(FieldVisibility)).all()
    return {(r.field_name, r.role): r.visible for r in rows}


def field_visible(db: Session, field: str, role: str, vmap=None) -> bool:
    vmap = vmap if vmap is not None else visibility_map(db)
    if (field, role) in vmap:
        return vmap[(field, role)]
    return role in DEFAULT_VISIBILITY.get(field, (ROLE_ADMIN, ROLE_BIZ, ROLE_PATROL, ROLE_VIEWER))


def filter_fields(db: Session, data: dict, role: str, vmap=None) -> dict:
    """响应层过滤：不可见字段直接移除（不是置空）。"""
    vmap = vmap if vmap is not None else visibility_map(db)
    return {k: v for k, v in data.items() if k not in DEFAULT_VISIBILITY or field_visible(db, k, role, vmap)}