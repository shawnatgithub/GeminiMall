"""FastAPI 应用入口（§10.1）。

启动：cd app/backend && python -m uvicorn app.main:app --host 0.0.0.0 --port 8000
首次启动 AUTO_SEED=1 时自动建库种子；日切 00:05 Asia/Shanghai 触发状态重算（§5.9）。
"""
from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from .config import AUTO_SEED
from .routers import (admin, auth, conditions, exports, imports, issues,
                      mapstate, meta, nodes, spaces)

log = logging.getLogger("choukai")


@asynccontextmanager
async def lifespan(app: FastAPI):
    if AUTO_SEED:
        try:
            from seed.seed import seed
            report = seed()
            log.info("auto seed: %s", report)
        except Exception as e:  # 种子失败不阻断启动，但记录告警
            log.warning("auto seed failed: %s", e)
    task = asyncio.create_task(mapstate.daily_recalc_loop())
    yield
    task.cancel()


app = FastAPI(title="筹开空间数字化平台 · 店铺区域 MVP", version="1.0.0",
              lifespan=lifespan, docs_url="/api/docs", openapi_url="/api/openapi.json")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173",
                   "http://localhost:8080", "http://127.0.0.1:8080"],
    allow_credentials=True, allow_methods=["*"], allow_headers=["*"],
)

for r in (auth.router, mapstate.router, nodes.router, conditions.router, issues.router,
          spaces.router, meta.router, admin.router, imports.router, exports.router):
    app.include_router(r)


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception):
    """统一错误信封 {code,message,details}（API-02）；未预期异常不外泄堆栈。"""
    log.exception("unhandled error on %s", request.url.path)
    return JSONResponse(status_code=500, content={
        "code": "INTERNAL_ERROR", "message": "服务内部错误，请联系管理员", "details": None})