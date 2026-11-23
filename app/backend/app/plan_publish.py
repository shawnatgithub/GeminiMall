"""发布编排 (spec §2 状态机 / §5 闸 3~5)。

全计划里唯一能改变线上状态的动作: 把已确认的 revision 构建成发布版 SVG、换掉该层生效指针。
构建本身是 Task 5 的纯函数, 本模块只负责两件事 —— 喂给它什么 (包内底图 + 裁决身份表),
以及闸不过怎么办 (什么都不动, 把报告原样奉还)。
"""
from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy.orm import Session

from . import releases
from .adjudication import _err, package_of, publish_identity
from .audit import write_audit
from .collaboration import advance_project_resource, lock_project_resource, publish_event
from .common import bump_version
from .models import PlanRevision
from .release_build import build_release

PUBLISHABLE_STATES = ("confirmed", "superseded")   # superseded = 回滚通道 (取舍 2)
REPORT_KEYS = ("passed", "gates", "errors", "area_unverified", "denied_text", "fixed",
               "space_count")


def _report_slice(report: dict) -> dict:
    return {k: report[k] for k in REPORT_KEYS}


def publish_revision(db: Session, user, rev: PlanRevision, *,
                     expected_version: int | None = None) -> dict:
    if rev.status not in PUBLISHABLE_STATES:
        _err(409, "INVALID_TRANSITION", "只有已确认的刷新包才能发布",
             status=rev.status, allowed=list(PUBLISHABLE_STATES))
    pkg = package_of(rev)
    identity = publish_identity(db, user.project_id, rev)
    # 锁序: 项目资源位 → 事件计数器。构建放在锁内是有意的 —— 两个管理员同时发布同一层时
    # 指针只能被写一次; 代价是锁里多占 ≈1 秒构建, 而发布是低频人工动作, 这笔划得来。
    lock_project_resource(db, user.project_id, releases.refresh_resource(rev.floor),
                          expected_version)
    previous = releases.published_revision(db, user.project_id, rev.floor)
    if previous is not None and previous.revision_id == rev.revision_id:
        _err(409, "INVALID_TRANSITION", "该版本已是当前生效版", revision_id=rev.revision_id)

    out_dir = releases.revision_dir(rev.floor, rev.revision_id)
    base = releases.write_base_svg(rev.floor, rev.revision_id, pkg.text(f"{rev.floor}_base.svg"))
    report = build_release(base, out_dir, floor=rev.floor, revision_id=rev.revision_id,
                           identity=identity, report_dir=out_dir)
    if not report["passed"]:
        # 闸不过: 状态、指针、主数据一律不动, 提前返回。构建器已经把产物与报告写进了 revision
        # 目录, 但指针不指它, 线上就还是上一版 (取舍 1); 留着失败产物是因为管理员要看的是
        # 哪个闸红了, 而不是"发布失败"四个字, 且重发同包必然覆盖不会积垃圾。
        _err(409, "RELEASE_GATE_FAILED",
             f"发布闸未通过 ({rev.floor} / {rev.revision_id})，线上仍用当前生效版",
             report=_report_slice(report))

    from_status, now = rev.status, datetime.now(timezone.utc)
    superseded = None
    if previous is not None:
        previous.status = "superseded"
        bump_version(previous, user.username)
        superseded = previous.revision_id
    rev.status = "published"
    rev.published_at = now
    bump_version(rev, user.username)
    db.flush()
    artifact = releases.artifact_file(rev.floor, rev.revision_id)
    releases.set_pointer(db, user.project_id, rev.floor, rev.revision_id, artifact)
    version = advance_project_resource(db, user.project_id, releases.refresh_resource(rev.floor))
    write_audit(db, object_type="plan_revision", object_id=rev.revision_id, action="publish",
                operator=user.username, source="pipeline",          # spec §5 闸 5
                before={"status": from_status, "current_revision_id": superseded},
                after={"status": "published", "revision_id": rev.revision_id, "floor": rev.floor,
                       "artifact_path": str(artifact), "gates": report["gates"]})
    publish_event(db, user.project_id, "plan_revision_published",
                  payload={"revision_id": rev.revision_id, "floor": rev.floor,
                           "previous_revision_id": superseded}, data_changed=True)
    return {"revision_id": rev.revision_id, "floor": rev.floor, "status": "published",
            "published_at": now.isoformat(), "refresh_version": version,
            "superseded_revision_id": superseded, "artifact_path": artifact.as_posix(),
            "report": _report_slice(report)}
