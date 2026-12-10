"""上线转录: 把某层“当前 DB 空间 + 上线前已发过的图”转成一个已发布 revision。

存在的理由 (spec §5 / 决策 3): 读路径与 readiness 从“固定发布目录 + serial 字符串 join”
改成“按指针 + id 由 uid 派生”之后, 上线那一刻必须有一个生效版可指, 否则 L1/B1 直接从
有图变成没图。本模块不引入任何新判定 —— 它只把上线前**已由人确认**的那份 serial↔uid
关系转录成裁决行, 让切换当场是 no-op。L2–L5 首次建库不走这里, 走刷新流程本身
(spec §6: 首次把 L2–L5 建库与后续刷新是同一条路径)。
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import sys
import zipfile
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import config, releases
from .adjudication import _err, publish_identity, serials, suggestion_index
from .audit import write_audit
from .models import PlanRevision, Space, SpaceAdjudication
from .release_build import build_release
from .revision_package import load_package, zone_serials

FLOORS = ("L1", "B1")          # 上线时唯一已有生效版的两层 (写死是故意的, 见取舍 1)
MANIFEST = "revision.json"
MAX_CAD_CODE = 64              # 与 SpaceAdjudication.cad_code 长度一致


def default_mapping(floor: str) -> Path:
    return config.SPACES_CSV_DIR / f"{floor}_shop_mapping.csv"


def default_coded_svg(floor: str) -> Path:
    return config.CODED_SVG_DIR / floor / f"{floor}_base_coded.svg"


def build_bootstrap_package(floor: str, *, mapping_csv: Path, coded_svg: Path) -> bytes:
    """拼一个只含真东西的合规包 (取舍 2): 底图 + mapping 表。

    上线前那一轮的沙箱不入库, 能拿到的就是这两件。件数少不违规: `load_package` 只强制
    底图存在与清单 hash 逐字对上, 而 `suggestion_index` 只按后缀找 `*_shop_mapping.csv`。
    `source_dxf` 不是一个真文件名, 但 `dxf_sha256` 与 `report_source` 一律置空而不是编
    一个看着像的值 —— 核验里掺一件假的就全盘假。
    """
    for name, path in (("底图", coded_svg), ("mapping 表", mapping_csv)):
        if not Path(path).is_file():
            _err(409, "SOURCE_MISSING", f"上线前{name}不可得: {path}", floor=floor)
    base_bytes = Path(coded_svg).read_bytes()
    entries = {f"{floor}_base.svg": base_bytes,
               f"mapping/{floor}_shop_mapping.csv": Path(mapping_csv).read_bytes()}
    files = {k: hashlib.sha256(v).hexdigest() for k, v in entries.items()}
    manifest = {"schema": "choukai-refresh-package/1", "floor": floor,
                "source_dxf": f"bootstrap-{floor}", "dxf_sha256": "", "drawn_date": "",
                "packaged_by": "bootstrap", "code_rule": "", "report_source": "",
                "zone_count": len(set(zone_serials(base_bytes.decode("utf-8", errors="replace")))),
                "files": files}
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(MANIFEST, json.dumps(manifest, ensure_ascii=False, sort_keys=True))
        for k, v in entries.items():
            z.writestr(k, v)
    return buf.getvalue()


def bootstrap_floor(db: Session, floor: str, *, data: bytes | None = None,
                    mapping_csv: Path | None = None, coded_svg: Path | None = None,
                    project_id: str = config.PROJECT_ID,
                    operator: str = "bootstrap") -> dict:
    """转录一个已发布 revision + 指针。**不 commit** (与裁决/发布同一约定)。

    一次性迁移的幂等性以"该层是否已有生效版"为准, 而不只是内容寻址: 入口脚本每次启动都跑,
    而指针一旦被之后的刷新发布推进到更新的 revision, 单靠 revision_id 比对会漏判 —— 再 db.add
    同一个基线主键会撞 IntegrityError, `set -e` 就把启动挡死。指针存在即转录已完成。
    """
    if data is None:
        data = build_bootstrap_package(floor, mapping_csv=mapping_csv or default_mapping(floor),
                                       coded_svg=coded_svg or default_coded_svg(floor))
    pkg = load_package(data)
    # 指针存在即本层已有生效版 (无论仍指向本次转录, 还是已被之后的刷新推进到更新的 revision):
    # 转录是一次性迁移, 绝不重插基线主键, 更绝不把线上生效版回滚回上线前基线。
    pointer = releases.pointer_of(db, project_id, floor)
    if pointer is not None:
        return {"floor": floor, "revision_id": pointer.revision_id, "already": True,
                "zone_count": pkg.zone_count, "claimed": None, "not_on_plan": None,
                "unplaced_spaces": None, "artifact_path": pointer.artifact_path,
                "report": {"passed": True, "gates": {}, "errors": [], "area_unverified": 0}}

    # 权威源是 Space.svg_element_id —— 上线前已由人确认并发在图上的那个事实 (取舍 1)。
    zones = set(serials(pkg))
    by_serial: dict[str, Space] = {}
    unplaced: list[str] = []
    for sp in db.scalars(select(Space).where(Space.project_id == project_id,
                                             Space.floor == floor,
                                             Space.status == "active")):
        serial = sp.svg_element_id or ""
        if serial not in zones:
            unplaced.append(sp.space_uid)          # §3.2 未落图队列, 不自动归档也不臆造绑定
            continue
        holder = by_serial.get(serial)
        if holder is not None:
            _err(409, "DUPLICATE_CLAIM", f"{floor} 上两个铺位登记了同一个分区流水号，请先分流",
                 zone_serial=serial, space_uids=sorted([holder.space_uid, sp.space_uid]))
        by_serial[serial] = sp

    now = datetime.now(timezone.utc)
    path = releases.store_package(floor, pkg.revision_id, data)
    rev = PlanRevision(project_id=project_id, revision_id=pkg.revision_id, floor=floor,
                       status="published", source_dxf=pkg.source_dxf[:256],
                       dxf_sha256=pkg.dxf_sha256, drawn_date=pkg.drawn_date,
                       packaged_by=pkg.packaged_by, zone_count=pkg.zone_count,
                       geom_hashes=sorted(pkg.geom_hashes), files=dict(pkg.files),
                       package_path=path.as_posix(), confirmed_at=now, published_at=now,
                       updated_by=operator)
    db.add(rev)
    suggested = suggestion_index(pkg)
    for serial in sorted(zones):
        sp = by_serial.get(serial)
        raw = (suggested.get(serial) or {}).get("cad_text") or ""
        db.add(SpaceAdjudication(project_id=project_id, revision_id=pkg.revision_id,
                                 zone_serial=serial, space_uid=sp.space_uid if sp else None,
                                 cad_code=raw[:MAX_CAD_CODE] or None,
                                 outcome="manual_code" if sp else "not_on_plan",
                                 adjudicated_by=operator, adjudicated_at=now,
                                 updated_by=operator))
    db.flush()

    # 身份表走 API 发布同一个函数 (取舍 3): 转录与刷新同质, 闸不会有两套口径。
    identity = publish_identity(db, project_id, rev)
    out_dir = releases.revision_dir(floor, pkg.revision_id)
    base = releases.write_base_svg(floor, pkg.revision_id, pkg.text(f"{floor}_base.svg"))
    report = build_release(base, out_dir, floor=floor, revision_id=pkg.revision_id,
                           identity=identity, report_dir=out_dir)
    if not report["passed"]:
        _err(409, "RELEASE_GATE_FAILED", f"{floor} 上线转录未过发布闸，本次未写入任何内容",
             report={k: report[k] for k in ("gates", "errors", "area_unverified", "denied_text")})

    artifact = releases.artifact_file(floor, pkg.revision_id)
    releases.set_pointer(db, project_id, floor, pkg.revision_id, artifact)
    write_audit(db, object_type="plan_revision", object_id=pkg.revision_id, action="bootstrap",
                operator=operator, source="pipeline",
                after={"floor": floor, "status": "published", "claimed": len(by_serial),
                       "not_on_plan": len(zones) - len(by_serial),
                       "unplaced_spaces": len(unplaced), "artifact_path": str(artifact)})
    return {"floor": floor, "revision_id": pkg.revision_id, "already": False,
            "zone_count": len(zones), "claimed": len(by_serial),
            "not_on_plan": len(zones) - len(by_serial), "unplaced_spaces": len(unplaced),
            "artifact_path": artifact.as_posix(),
            "report": {k: report[k] for k in ("passed", "gates", "errors", "area_unverified")}}


def main(argv: list[str] | None = None) -> int:
    """每层一个事务。闸不过 ⇒ 不 commit 且返回 1 —— 入口脚本 `set -e` 会因此挡住启动,
    与今天 `build_release_svg` 闸不过就 exit 1 完全同构 (取舍 4)。"""
    ap = argparse.ArgumentParser(description="把上线前既有发布版转录为 revision + 指针 (幂等)")
    # 重复 `--floor L1 --floor B1` 必须逐次累积: nargs="+" 配默认 store 动作会让后一个
    # --floor 覆盖前一个, 只转录最后一层。action="extend" + default=None 两种写法都吃:
    # `--floor A B` 与 `--floor A --floor B`; 都不给时回退 FLOORS。
    ap.add_argument("--floor", nargs="+", action="extend", default=None)
    ap.add_argument("--operator", default="bootstrap")
    args = ap.parse_args(argv)
    from .db import SessionLocal
    ok = True
    for floor in (args.floor or list(FLOORS)):
        with SessionLocal() as db:
            try:
                out = bootstrap_floor(db, floor, operator=args.operator)
                db.commit()
            except Exception as exc:                # 包含 HTTPException: 转录失败必须可读不可栈
                db.rollback()
                detail = getattr(exc, "detail", None)
                print(f"{floor}: " + (f"{detail['code']} {detail['message']}" if isinstance(detail, dict)
                                      else f"{type(exc).__name__}: {exc}"), file=sys.stderr)
                ok = False
                continue
            print(json.dumps({k: out[k] for k in ("floor", "revision_id", "already", "zone_count",
                                                 "claimed", "not_on_plan", "unplaced_spaces")},
                             ensure_ascii=False))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
