"""FastAPI 应用入口（§10.1）。

启动：cd app/backend && python -m uvicorn app.main:app --host 0.0.0.0 --port 8000
首次启动 AUTO_SEED=1 时自动建库种子；日切 00:05 Asia/Shanghai 触发状态重算（§5.9）。
"""
from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException

from . import config, readiness
from .config import AUTO_SEED, IMPORT_DISPATCHER
from .events import retention_loop
from .import_jobs import dispatcher_loop
from .observability import RequestTelemetry, configure_request_logging, stop_request_logging
from .routers import (admin, auth, collaboration, conditions, exports, imports, issues,
                      mapstate, meta, nodes, revisions, spaces)

log = logging.getLogger("choukai")


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.started = False
    if AUTO_SEED:
        from seed.seed import seed
        report = seed()
        log.info("auto seed: %s", report)
    if config.PRODUCTION:
        result = await asyncio.to_thread(readiness.check_readiness)
        if result['status'] != 'ready':
            raise RuntimeError(f"Startup readiness failed: {result['checks']}")
    request_log = configure_request_logging(config.DATA_DIR / 'operations')
    tasks = [asyncio.create_task(mapstate.daily_recalc_loop()), asyncio.create_task(retention_loop())]
    if IMPORT_DISPATCHER:
        tasks.append(asyncio.create_task(dispatcher_loop()))
    app.state.started = True
    app.state.background_tasks = tasks
    try:
        yield
    finally:
        app.state.started = False
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        stop_request_logging(request_log)


app = FastAPI(title="筹开空间数字化平台 · 店铺区域 MVP", version="1.0.0",
              lifespan=lifespan, docs_url="/api/docs", openapi_url="/api/openapi.json")

app.add_middleware(RequestTelemetry)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173",
                   "http://localhost:8080", "http://127.0.0.1:8080"],
    allow_credentials=True, allow_methods=["*"], allow_headers=["*"],
)

for r in (auth.router, mapstate.router, nodes.router, conditions.router, issues.router,
          spaces.router, revisions.router, meta.router, admin.router, imports.router, exports.router,
          collaboration.router, collaboration.stream_router):
    app.include_router(r)


@app.exception_handler(HTTPException)
async def http_exception_handler(request: Request, exc: HTTPException):
    detail = exc.detail
    payload = detail if isinstance(detail, dict) else {"message": str(detail)}
    return JSONResponse(status_code=exc.status_code, headers=exc.headers, content={
        "code": payload.get("code", f"HTTP_{exc.status_code}"),
        "message": payload.get("message", "Request failed"),
        "details": payload.get("details"),
    })


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(request: Request, exc: RequestValidationError):
    errors = [{"loc": list(error["loc"]), "msg": error["msg"], "type": error["type"]}
              for error in exc.errors()]
    return JSONResponse(status_code=422, content={
        "code": "VALIDATION_ERROR", "message": "Request validation failed", "details": errors,
    })


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception):
    """统一错误信封 {code,message,details}（API-02）；未预期异常不外泄堆栈。"""
    log.exception("unhandled error on %s", request.url.path)
    return JSONResponse(status_code=500, content={
        "code": "INTERNAL_ERROR", "message": "服务内部错误，请联系管理员", "details": None})