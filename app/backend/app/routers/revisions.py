"""平面图刷新流程 REST 面 (spec §2)。本任务：上传、查询、放弃。裁决/confirm/publish 见 Task 7–9。"""
from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Depends, File, HTTPException, Query, Response, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import adjudication, plan_publish, releases
from ..audit import write_audit
from ..collaboration import advance_project_resource, lock_project_resource, publish_event
from ..common import bump_version
from ..config import PAGE_SIZE_DEFAULT, PAGE_SIZE_MAX
from ..db import get_db
from ..models import FloorReleasePointer, PlanRevision, SpaceAdjudication
from ..revision_package import PackageError, load_package, peek_floor
from ..security import ROLE_ADMIN, current_user, require_roles
from .mapstate import bump

router = APIRouter(prefix="/api/revisions", tags=["revisions"])

# 实测单层包产物 ≈2.6 MB (base svg 870 KB + coded svg 872 KB + 核对页 870 KB), zip 后更小;
# 上限 16 MB 是给未来多层包留余量, 与解压侧的 MAX_TOTAL_BYTES 各自独立。
MAX_UPLOAD_BYTES = 16 * 1024 * 1024


class AbandonBody(BaseModel):
    reason: str | None = Field(default=None, max_length=256)


class AdjudicationRow(BaseModel):
    zone_serial: str = Field(min_length=1, max_length=32)
    outcome: str | None = Field(default=None, max_length=24)
    space_uid: str | None = Field(default=None, max_length=36)
    cad_code: str | None = Field(default=None, max_length=64)
    proposed_space_code: str | None = Field(default=None, max_length=32)
    proposed_leasing_code: str | None = Field(default=None, max_length=16)


class AdjudicationBody(BaseModel):
    adjudications: list[AdjudicationRow] = Field(min_length=1, max_length=400)
    expected_version: int | None = Field(default=None, ge=1)


class ConfirmBody(BaseModel):
    expected_version: int | None = Field(default=None, ge=1)


class PublishBody(BaseModel):
    expected_version: int | None = Field(default=None, ge=1)


def _owned(db: Session, project_id: str, revision_id: str) -> PlanRevision:
    rev = db.get(PlanRevision, revision_id)
    if rev is None or rev.project_id != project_id:
        raise HTTPException(404, detail={"code": "REVISION_NOT_FOUND", "message": "刷新包不存在"})
    return rev


def _dict(db: Session, rev: PlanRevision, *, refresh_version: int | None = None, **extra) -> dict:
    pointer = db.get(FloorReleasePointer, (rev.project_id, rev.floor))
    package = Path(rev.package_path)
    decided = db.scalar(select(func.count()).select_from(SpaceAdjudication).where(
        SpaceAdjudication.revision_id == rev.revision_id)) if rev.status != "uploaded" else None
    out = {"revision_id": rev.revision_id, "floor": rev.floor, "status": rev.status,
           "source_dxf": rev.source_dxf, "dxf_sha256": rev.dxf_sha256,
           "drawn_date": rev.drawn_date, "packaged_by": rev.packaged_by,
           "zone_count": rev.zone_count, "decided_count": decided,
           "package_path": package.as_posix(), "package_size_bytes": package.stat().st_size,
           "created_at": rev.created_at.isoformat(),
           "confirmed_at": rev.confirmed_at.isoformat() if rev.confirmed_at else None,
           "published_at": rev.published_at.isoformat() if rev.published_at else None,
           "is_current": bool(pointer and pointer.revision_id == rev.revision_id)}
    if refresh_version is not None:
        out["refresh_version"] = refresh_version
    return {**out, **extra}


@router.post("/packages")
def upload_package(file: UploadFile = File(...),
                   user=Depends(require_roles(ROLE_ADMIN)),
                   db: Session = Depends(get_db)):
    # multipart 已落临时盘, 这里仍按既有导入接口的方式限制单次读入内存的字节数。
    data = file.file.read(MAX_UPLOAD_BYTES + 1)
    if len(data) > MAX_UPLOAD_BYTES:
        raise HTTPException(413, detail={"code": "PACKAGE_TOO_LARGE",
                                         "message": f"刷新包超过 {MAX_UPLOAD_BYTES // 1048576}MB 上限"})
    try:
        floor = peek_floor(data)
    except PackageError as exc:
        raise HTTPException(422, detail={"code": exc.code, "message": exc.message})
    # 取该层刷新资源的行锁, 把"查在飞 → 建在飞"串行化: 没有这把锁, 两个并发上传会同时
    # 看到"无在飞"而各开一个 revision, 违背 spec §7.2 一层一在飞。锁随 commit/回滚释放。
    lock_project_resource(db, user.project_id, releases.refresh_resource(floor))
    open_rev = db.scalar(select(PlanRevision).where(
        PlanRevision.project_id == user.project_id, PlanRevision.floor == floor,
        PlanRevision.status.in_(releases.OPEN_STATES)))
    if open_rev is not None:
        # 在飞包优先于几何门: 先告诉管理员"那层还有一次没走完的刷新"才是可执行的信息。
        # 重传同一份字节不算第二包, 算重放 (下面 existing 分支)。
        stored = Path(open_rev.package_path)
        if stored.is_file():
            replay = stored.read_bytes() == data
        else:
            # revisions/ 被当缓存清掉时不能因读不到旧字节就把重放误判成"第二个在飞包":
            # 内容寻址 ⇒ 同字节必同 revision_id, 故改比内容 id (spec §7.3 实用红利)。
            try:
                replay = load_package(data).revision_id == open_rev.revision_id
            except PackageError:
                replay = False
        if not replay:
            raise HTTPException(409, detail={
                "code": "REFRESH_IN_PROGRESS",
                "message": f"{floor} 已有进行中的刷新包，请先完成或放弃它",
                "details": {"revision_id": open_rev.revision_id, "status": open_rev.status}})
    try:
        current = releases.published_geom_hashes(db, user.project_id, floor)
        pkg = load_package(data, current_geom_hashes=current)
    except PackageError as exc:
        raise HTTPException(422, detail={"code": exc.code, "message": exc.message})
    existing = db.get(PlanRevision, pkg.revision_id)
    if existing is not None and existing.project_id != user.project_id:
        raise HTTPException(409, detail={"code": "REVISION_CLASH",
                                         "message": "同内容包属于另一个项目",
                                         "details": {"revision_id": pkg.revision_id}})
    if existing is not None:
        if existing.status != "abandoned":
            # revisions/ 被运维当缓存清过也不该卡死在飞刷新: 字节相同 ⇒ 同 revision_id, 重写即恢复。
            if not Path(existing.package_path).is_file():
                releases.store_package(existing.floor, existing.revision_id, data)
            return _dict(db, existing, idempotent_replay=True)
        existing.status = "uploaded"        # 放弃后重传同一包 = 重新开启一次刷新
        bump_version(existing, user.username)
        write_audit(db, object_type="plan_revision", object_id=existing.revision_id,
                    action="reopen", operator=user.username, source="pipeline",
                    after={"status": "uploaded"})
        rev = existing
    else:
        path = releases.store_package(pkg.floor, pkg.revision_id, data)
        rev = PlanRevision(project_id=user.project_id, revision_id=pkg.revision_id, floor=pkg.floor,
                           status="uploaded", source_dxf=pkg.source_dxf[:256],
                           dxf_sha256=pkg.dxf_sha256, drawn_date=pkg.drawn_date,
                           packaged_by=pkg.packaged_by, zone_count=pkg.zone_count,
                           geom_hashes=sorted(pkg.geom_hashes), files=dict(pkg.files),
                           package_path=path.as_posix(), updated_by=user.username)
        db.add(rev)
        write_audit(db, object_type="plan_revision", object_id=rev.revision_id, action="upload",
                    operator=user.username, source="pipeline",
                    after={"floor": rev.floor, "status": rev.status, "source_dxf": rev.source_dxf,
                           "dxf_sha256": rev.dxf_sha256, "zone_count": rev.zone_count})
    version = advance_project_resource(db, user.project_id, releases.refresh_resource(rev.floor))
    publish_event(db, user.project_id, "plan_revision_uploaded",
                  payload={"revision_id": rev.revision_id, "floor": rev.floor}, data_changed=False)
    db.commit()
    return _dict(db, rev, refresh_version=version)


@router.get("")
def list_revisions(floor: str | None = None, status: str | None = None,
                   page: int = Query(1, ge=1),
                   page_size: int = Query(PAGE_SIZE_DEFAULT, ge=1, le=PAGE_SIZE_MAX),
                   user=Depends(current_user), db: Session = Depends(get_db)):
    query = select(PlanRevision).where(PlanRevision.project_id == user.project_id)
    if floor:
        query = query.where(PlanRevision.floor == floor)
    if status:
        query = query.where(PlanRevision.status == status)
    total = db.scalar(select(func.count()).select_from(query.subquery()))
    rows = db.scalars(query.order_by(PlanRevision.created_at.desc())
                      .offset((page - 1) * page_size).limit(page_size)).all()
    return {"total": total, "page": page, "page_size": page_size,
            "items": [_dict(db, r) for r in rows]}


@router.get("/{revision_id}")
def get_revision(revision_id: str, user=Depends(current_user), db: Session = Depends(get_db)):
    rev = _owned(db, user.project_id, revision_id)
    out = _dict(db, rev)
    out["files"] = dict(rev.files)
    return out


@router.get("/{revision_id}/zones")
def get_zones(revision_id: str, user=Depends(current_user), db: Session = Depends(get_db)):
    return adjudication.zone_view(db, user.project_id, _owned(db, user.project_id, revision_id))


@router.put("/{revision_id}/adjudications")
def put_adjudications(revision_id: str, body: AdjudicationBody,
                     user=Depends(require_roles(ROLE_ADMIN)), db: Session = Depends(get_db)):
    rev = _owned(db, user.project_id, revision_id)
    out = adjudication.apply_adjudications(db, user, rev, [r.model_dump() for r in body.adjudications],
                                           expected_version=body.expected_version)
    db.commit()
    return out


@router.post("/{revision_id}/confirm")
def confirm_revision(revision_id: str, body: ConfirmBody,
                     user=Depends(require_roles(ROLE_ADMIN)), db: Session = Depends(get_db)):
    rev = _owned(db, user.project_id, revision_id)
    out = adjudication.confirm_revision(db, user, rev, expected_version=body.expected_version)
    db.commit()
    bump()          # 与上传不同: confirm 真的改了主数据, 地图缓存必须失效
    return out


@router.post("/{revision_id}/publish")
def publish_revision(revision_id: str, body: PublishBody,
                     user=Depends(require_roles(ROLE_ADMIN)), db: Session = Depends(get_db)):
    rev = _owned(db, user.project_id, revision_id)
    out = plan_publish.publish_revision(db, user, rev, expected_version=body.expected_version)
    db.commit()
    bump()        # 线上底图换了文件: 地图缓存与 SSE 必须同刻跟上 (spec §7.2)
    return out


@router.post("/{revision_id}/abandon")
def abandon_revision(revision_id: str, body: AbandonBody,
                     user=Depends(require_roles(ROLE_ADMIN)), db: Session = Depends(get_db)):
    rev = _owned(db, user.project_id, revision_id)
    # 与上传同一把层锁: 让放弃与"开启新在飞"串行, 避免并发下该层刷新计数交错。
    lock_project_resource(db, user.project_id, releases.refresh_resource(rev.floor))
    if rev.status in ("published", "superseded"):
        raise HTTPException(409, detail={
            "code": "INVALID_TRANSITION", "message": "已发布版本请改用回滚，不能放弃",
            "details": {"status": rev.status}})
    if rev.status != "abandoned":
        rev.status = "abandoned"
        bump_version(rev, user.username)
        write_audit(db, object_type="plan_revision", object_id=rev.revision_id, action="abandon",
                    operator=user.username, source="pipeline", reason=body.reason,
                    after={"status": "abandoned"})
        advance_project_resource(db, user.project_id, releases.refresh_resource(rev.floor))
        publish_event(db, user.project_id, "plan_revision_abandoned",
                      payload={"revision_id": rev.revision_id, "floor": rev.floor},
                      data_changed=False)
        db.commit()
    return _dict(db, rev)


@router.get("/{revision_id}/base-svg")
def get_base_svg(revision_id: str, user=Depends(current_user), db: Session = Depends(get_db)):
    """候选底图: 从不可变包内读, 不依赖磁盘上是否已落过底图文件。

    底图在 publish 之前不会离开 zip (releases.write_base_svg 只被发布路径调用),
    而裁决页从 uploaded 那一刻起就要看图。`package_of` 已经复核过
    “同字节必同 revision_id”, 所以这里读到的图与 revision_id 是绑死的。
    分区 id 此刻仍是管线流水号 (如 L3-ZONE-07); 发布构建才把它换成
    space-{uid} —— 前端据此绑定点选, 不能复用工作台的 uid 选择器。
    鉴权取 `current_user` 与 `/zones` 同级: 裁决包是进行中的草稿、不是发布物,
    现场工程师也要能看图核对。
    """
    rev = _owned(db, user.project_id, revision_id)
    svg = adjudication.package_of(rev).text(f"{rev.floor}_base.svg")
    return Response(svg, media_type="image/svg+xml", headers={"Cache-Control": "no-cache"})
