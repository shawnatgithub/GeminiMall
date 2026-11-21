"""认证路由（§9 / §10.3）：登录签发 JWT、登出失效、首登强制改密。"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..audit import write_audit
from ..db import get_db
from ..models import User
from ..security import (current_user, hash_password, issue_token, revoke_token,
                        verify_password)

router = APIRouter(prefix="/api/auth", tags=["auth"])


class LoginIn(BaseModel):
    username: str
    password: str


class ChangePwdIn(BaseModel):
    old_password: str
    new_password: str = Field(min_length=8)


@router.post("/login")
def login(body: LoginIn, db: Session = Depends(get_db)):
    user = db.scalar(select(User).where(User.username == body.username))
    if user is None or not verify_password(body.password, user.password_hash):
        raise HTTPException(401, detail={"code": "BAD_CREDENTIALS", "message": "账号或密码错误"})
    if user.status != "active":
        raise HTTPException(403, detail={"code": "ACCOUNT_DISABLED", "message": "账号已停用"})
    token = issue_token(user)
    write_audit(db, object_type="user", object_id=user.id, action="login", operator=user.username)
    db.commit()
    return {"token": token, "token_type": "bearer", "expires_in": 8 * 3600,
            "must_change_password": bool(user.must_change_password),
            "user": {"id": user.id, "username": user.username, "name": user.name,
                     "role": user.role, "managed_layers": user.managed_layers,
                     "default_layer": user.default_layer, "default_floor": user.default_floor}}


@router.post("/logout")
def logout(request: Request, user: User = Depends(current_user), db: Session = Depends(get_db)):
    payload = getattr(request.state, "token_payload", {})
    if payload.get("jti"):
        revoke_token(payload["jti"], payload.get("exp", 0))
    write_audit(db, object_type="user", object_id=user.id, action="logout", operator=user.username)
    db.commit()
    return {"ok": True}


@router.post("/change-password")
def change_password(body: ChangePwdIn, request: Request,
                    user: User = Depends(current_user), db: Session = Depends(get_db)):
    user = db.get(User, user.id)
    if not verify_password(body.old_password, user.password_hash):
        raise HTTPException(422, detail={"code": "BAD_OLD_PASSWORD", "message": "原密码错误"})
    if len(body.new_password) < 8:
        raise HTTPException(422, detail={"code": "PASSWORD_TOO_SHORT", "message": "密码至少 8 位"})
    user.password_hash = hash_password(body.new_password)
    user.must_change_password = False
    write_audit(db, object_type="user", object_id=user.id, action="change_password",
                operator=user.username)
    db.commit()
    # 改密后重新签发（去除 pwd_change 标记）
    return {"ok": True, "token": issue_token(user)}