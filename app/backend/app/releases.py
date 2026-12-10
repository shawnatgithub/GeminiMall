"""刷新包/发布产物的落盘布局, 与"当前生效版"指针的唯一读写处 (spec §2)。"""
from __future__ import annotations

import os
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy.orm import Session

from . import config
from .models import FloorReleasePointer, PlanRevision

STORAGE_ROOT = config.DATA_DIR / "revisions"
OPEN_STATES = ("uploaded", "adjudicating", "confirmed")


def refresh_resource(floor: str) -> str:
    return f"plan_refresh:{floor}"


def revision_dir(floor: str, revision_id: str) -> Path:
    return STORAGE_ROOT / floor / revision_id


def package_file(floor: str, revision_id: str) -> Path:
    return revision_dir(floor, revision_id) / "package.zip"


def artifact_file(floor: str, revision_id: str) -> Path:
    return revision_dir(floor, revision_id) / f"{floor}_release.svg"


def base_svg_file(floor: str, revision_id: str) -> Path:
    return revision_dir(floor, revision_id) / f"{floor}_base.svg"


def write_base_svg(floor: str, revision_id: str, text: str) -> Path:
    """把已通过清单核验的底图落成文件, 交给纯函数构建器 (它收 Path, 不收字符串)。

    几何唯一来源是包: 既不读仓库里 `svg/{floor}_base.svg` 那种可被人随手改的散装文件,
    也不信上一次发布留下的残件。每次发布都重写而不是"存在即跳过" —— 内容寻址让重写
    幂等, 而跳过会把半截拷贝或换盘带来的脏输入直接喂给发布闸。
    """
    target = base_svg_file(floor, revision_id)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(f".tmp-{os.getpid()}-base.svg")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(target)
    return target


def report_file(floor: str, revision_id: str) -> Path:
    # 文件名与 release_build 写出的 {floor}_release_report.json 逐字一致 (Task 9 读它当证据)
    return revision_dir(floor, revision_id) / f"{floor}_release_report.json"


def store_package(floor: str, revision_id: str, data: bytes) -> Path:
    """内容寻址 ⇒ 同字节必同路径, 写临时文件再改名, 不给并发留半截包。"""
    target = package_file(floor, revision_id)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(f".tmp-{os.getpid()}")
    tmp.write_bytes(data)
    tmp.replace(target)
    return target


def pointer_of(db: Session, project_id: str, floor: str) -> FloorReleasePointer | None:
    return db.get(FloorReleasePointer, (project_id, floor))


def published_revision(db: Session, project_id: str, floor: str) -> PlanRevision | None:
    pointer = pointer_of(db, project_id, floor)
    return db.get(PlanRevision, pointer.revision_id) if pointer else None


def published_geom_hashes(db: Session, project_id: str, floor: str) -> set[str]:
    revision = published_revision(db, project_id, floor)
    return set(revision.geom_hashes) if revision else set()


def current_artifact(db: Session, project_id: str, floor: str) -> Path | None:
    """读路径唯一入口 (Task 11): 无指针或文件已不在 ⇒ None, 绝不回退到某个固定目录。"""
    pointer = pointer_of(db, project_id, floor)
    if pointer is None:
        return None
    path = Path(pointer.artifact_path)
    return path if path.is_file() else None


def set_pointer(db: Session, project_id: str, floor: str, revision_id: str,
                artifact_path: Path | str) -> FloorReleasePointer:
    pointer = pointer_of(db, project_id, floor)
    if pointer is None:
        pointer = FloorReleasePointer(project_id=project_id, floor=floor)
        db.add(pointer)
    pointer.revision_id = revision_id
    pointer.artifact_path = str(artifact_path)
    pointer.published_at = datetime.now(timezone.utc)
    db.flush()
    return pointer


def mark_published(db: Session, project_id: str, *, floor: str, revision_id: str,
                   geom_hashes: list[str], package_path: Path | str,
                   artifact_path: Path | str, source_dxf: str = "x.dxf",
                   zone_count: int = 0) -> PlanRevision:
    """**测试后门**: 直接把某层置成"已有生效版", 不跑发布闸。

    存在的理由: Task 6/8 的前置状态是"该层有一个已发布 revision", 而真正发布要等 Task 9。
    Task 9 的用例仍然覆盖真实发布路径, 并专门断言新发布会替换本函数留下的指针。
    """
    revision = PlanRevision(project_id=project_id, revision_id=revision_id, floor=floor,
                            status="published", source_dxf=source_dxf, dxf_sha256="0" * 64,
                            zone_count=zone_count, geom_hashes=list(geom_hashes), files={},
                            package_path=str(package_path), published_at=datetime.now(timezone.utc),
                            updated_by="test")
    db.add(revision)
    db.flush()
    set_pointer(db, project_id, floor, revision_id, artifact_path)
    return revision
