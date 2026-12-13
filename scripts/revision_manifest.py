# -*- coding: utf-8 -*-
"""刷新包清单 (revision.json) 与打包。

管线侧唯一的新增职责: 把 run_level.py --dry-run 的沙箱变成一份可核验、可幂等
上传的包。本模块不做任何平台判断, 不读写数据库 —— 身份与编号的确权在平台侧
(spec 决策 1: 几何身份 100% 人工裁决)。

用法:
    python scripts/revision_manifest.py --level L4 --sandbox output/_drift/L4 \
        --dxf CADFiles/.../AX-QL-4F-area_t3.dxf --drawn-date 2026-07-13

清单里 files 的键用 "/" 分隔的包内相对路径 —— 后端 Task 4 按同一套键重算 hash
并据此派生内容寻址 revision_id, 所以这里的写法就是双端的契约。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import zipfile
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from level_config import ROOT, config  # noqa: E402

PACKAGE_SCHEMA = "choukai-refresh-package/1"
# 沙箱里必须进包的件 (缺失即拒绝出包, 宁可不上传也不要传半个包)
REQUIRED = ("convert_report.json", "zones_mapping.csv")
LOGS = ("1_probe.txt", "2_convert.log", "3_codes.log", "4_check.txt", "5_drift.txt")
MANIFEST = "revision.json"
ZONE_ID_RX = re.compile(r'id="([A-Z]\d-ZONE-\d+)"')


def package_files(level: str) -> tuple[str, ...]:
    """包内固定成员清单: 底图 + 证据 + mapping 四件。

    清单自身 (revision.json) 不在内 —— 它若进 files, 内容寻址就会自指。
    """
    return ((f"{level}_base.svg", "convert_report.json", "zones_mapping.csv")
            + ("mapping/" + f"{level}_shop_mapping.csv",
               f"mapping/{level}_spaces.csv", f"mapping/{level}_base_coded.svg",
               "mapping/shop_codes_preview.html")
            + LOGS)


PACKAGE_FILES = package_files("L4")   # 供测试与文档引用; 实际按楼层取


def should_package(*, dry_run: bool, probe_only: bool, sandbox_ok: bool) -> bool:
    """出包判据。放在本模块而不是 run_level 里: run_level 链着 ezdxf, 后端环境不装它
    (spec 决策 2), 只有这里的判据能被回归测试直接覆盖。

    硬失败或只探查时沙箱还是上一轮旧几何, 顶着新 DXF 的 sha256 出包就是静默错配。
    """
    return bool(dry_run and not probe_only and sandbox_ok)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def zone_count(svg_path: Path) -> int:
    """分区数取自底图本体 —— convert_report 的计数在不同版本里字段名不稳定。"""
    return len(set(ZONE_ID_RX.findall(svg_path.read_text(encoding="utf-8", errors="replace"))))


def build_manifest(level: str, sandbox: Path, *, dxf: Path, drawn_date: str = "",
                   packaged_by: str = "", code_rule: str = "") -> dict:
    sandbox = Path(sandbox)
    missing = [n for n in REQUIRED if not (sandbox / n).is_file()]
    if not (sandbox / f"{level}_base.svg").is_file():
        missing.append(f"{level}_base.svg")
    if missing:
        raise ValueError(f"刷新包缺少必需文件: {', '.join(missing)} (沙箱 {sandbox})")
    files = {name: sha256_file(sandbox / name)
             for name in package_files(level) if (sandbox / name).is_file()}
    report = json.loads((sandbox / "convert_report.json").read_text(encoding="utf-8"))
    return {
        "schema": PACKAGE_SCHEMA,
        "floor": level,
        "source_dxf": Path(dxf).name,
        "dxf_sha256": sha256_file(Path(dxf)) if Path(dxf).is_file() else "",
        "drawn_date": drawn_date or date.today().isoformat(),
        "packaged_by": packaged_by,
        # --code-rule 只作本次运行, level_config 里的登记值不知道这件事; 空值才回退到登记值
        "code_rule": code_rule or config(level)["code_rule"],
        # 转换报告里的路径在 Windows 上是反斜杠; 后端按 posix 取 basename 对账, 这里先归一
        "report_source": str(report.get("source", "")).replace("\\", "/"),
        "zone_count": zone_count(sandbox / f"{level}_base.svg"),
        "files": files,
    }


def write_package(level: str, sandbox: Path, manifest: dict, out: Path) -> Path:
    """zip 内不含 zip 自己, 也不含清单以外的多余件 —— 避免 revision_id 随目录残留漂移。"""
    sandbox = Path(sandbox)
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED) as z:
        z.writestr(MANIFEST, json.dumps(manifest, ensure_ascii=False, sort_keys=True, indent=1))
        for name in sorted(manifest["files"]):
            src = sandbox / name
            if src.is_file():
                z.write(src, name)
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="把 --dry-run 沙箱打成可上传的刷新包")
    ap.add_argument("-l", "--level", required=True)
    ap.add_argument("--sandbox", type=Path, required=True)
    ap.add_argument("--dxf", type=Path, required=True)
    ap.add_argument("--drawn-date", default="")
    ap.add_argument("--packaged-by", default="")
    ap.add_argument("-o", "--out", type=Path, default=None,
                    help="zip 输出路径, 默认 output/_drift/{楼层}_refresh.zip")
    ns = ap.parse_args(argv)
    man = build_manifest(ns.level, ns.sandbox, dxf=ns.dxf, drawn_date=ns.drawn_date,
                         packaged_by=ns.packaged_by)
    out = (Path(ns.out).resolve() if ns.out else ROOT / "output" / "_drift" / f"{ns.level}_refresh.zip")
    path = write_package(ns.level, ns.sandbox, man, out)
    shown = path.relative_to(ROOT) if path.is_relative_to(ROOT) else path
    print(json.dumps({"package": str(shown), "revision_files": len(man["files"]),
                      "zone_count": man["zone_count"]}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
