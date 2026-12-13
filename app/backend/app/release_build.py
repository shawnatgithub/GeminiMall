"""发布版 SVG 构建（PRD §7.2 / spec 决策 3、§5 闸 3）。

与旧 build_release_svg.build_floor 的唯一但决定性区别: 身份不再来自
svg_element_id 的字符串 join, 而是由调用方按裁决表传入 ZoneIdentity。
等数换号导致的静默错配因此不可表达 —— 多边形跟着 serial 走, 编号与 uid
跟着裁决走, 两者在同一行元素上会合。

本模块不读写数据库, 不读空间注册表: 它是纯函数, 输入 (源 SVG, 身份表)。
"""
from __future__ import annotations

import json
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Sequence
import xml.etree.ElementTree as ET

from shapely.validation import explain_validity

from .code_contract import valid_leasing_code, valid_space_code
from .svg_primitives import (DROP_LAYERS, KEEP_LAYERS, SVG_NS, clean_element, path_from_poly,
                             poly_from_path, safe_parse)

BACKEND_ROOT = Path(__file__).resolve().parent.parent      # app/backend
sys.path.insert(0, str(BACKEND_ROOT.parent.parent / "scripts"))   # 仓库根 scripts/display_text
from display_text import display_text_ok             # noqa: E402  底图文字口径单一事实源

MAX_ELEMENTS = 5000
MAX_BYTES = 2 * 1024 * 1024
AREA_TOLERANCE = 0.05


@dataclass(frozen=True)
class ZoneIdentity:
    zone_serial: str          # 管线流水号, 只作为标签 (data-zone-serial) 与 <title>
    space_uid: str = ""       # 空 = 该分区 not_on_plan: 图纸上有, 业务上不存在
    space_code: str = ""
    leasing_code: str = ""
    area_m2: float | None = None      # 台账面积; None = 主数据未供, 不做 ±5% 对账


def _space_elements(root: ET.Element) -> list[ET.Element]:
    zones = root.find(f"{{%s}}g[@id='layer-zones']" % SVG_NS)
    if zones is None:
        return []
    return [el for el in zones.iter() if "space" in (el.get("class") or "").split()]


def build_release(source_svg: Path, out_dir: Path, *, floor: str, revision_id: str,
                  identity: Sequence[ZoneIdentity], report_dir: Path | None = None) -> dict:
    source_svg, out_dir = Path(source_svg), Path(out_dir)
    report: dict = {"floor": floor, "revision_id": revision_id, "source": str(source_svg),
                    "gates": {}, "fixed": [], "errors": [], "area_unverified": 0}
    root = safe_parse(source_svg).getroot()

    for g in list(root):                                   # 1 图层精简
        gid = g.attrib.get("id", "")
        if gid in DROP_LAYERS or (gid.startswith("layer-") and gid not in KEEP_LAYERS):
            root.remove(g)

    denied = [el.text or "" for el in root.iter()          # 1.5 显示文字白名单
              if el.tag.split("}")[-1] == "text" and not display_text_ok(el.text or "")]
    report["denied_text"] = denied[:10]

    for el in list(root):                                  # 3 清理
        if el.tag.split("}")[-1] == "style":
            root.remove(el)
    clean_element(root)
    root.set("data-release", "1")
    root.set("data-revision", revision_id)
    root.set("data-built-at", datetime.now(timezone.utc).isoformat(timespec="seconds"))

    by_serial = {i.zone_serial: i for i in identity}
    if len(by_serial) != len(identity):                    # 同一 serial 被裁决两次
        report["errors"].append("身份表内 zone_serial 重复")
    elements = _space_elements(root)
    seen_ids, seen_serials, seen_uids, seen_codes = set(), set(), set(), set()
    for el in elements:                                    # 2 身份注入 + 4 几何修复
        serial = el.get("id", "")
        ident = by_serial.get(serial)
        if ident is None:
            report["errors"].append(f"{serial}: 无裁决记录 (待标记队列未清零)")
            continue
        owned = bool(ident.space_uid)             # 有 uid 才是业务空间, 才注入身份
        el.set("data-zone-serial", serial)
        if owned:
            el.set("id", f"space-{ident.space_uid}")
            el.set("data-space-uid", ident.space_uid)
            el.set("data-space-code", ident.space_code)
            el.set("data-leasing-code", ident.leasing_code)
            el.set("data-category", "SHOP")
        else:
            for attr in ("data-space-uid", "data-space-code", "data-leasing-code", "data-category"):
                el.attrib.pop(attr, None)         # 源图上的空占位属性一并清掉
        for child in list(el):
            if child.tag.split("}")[-1] == "title":
                el.remove(child)
        ET.SubElement(el, f"{{%s}}title" % SVG_NS).text = serial     # §7.2.3 标签只用流水号
        if el.get("id") in seen_ids:
            report["errors"].append(f"{el.get('id')}: id 重复")
        seen_ids.add(el.get("id"))
        seen_serials.add(serial)
        if owned:
            seen_uids.add(ident.space_uid)
            lowered = ident.space_code.lower()
            if lowered in seen_codes:
                report["errors"].append(f"{ident.space_code}: space_code 重复 (大小写不敏感)")
            seen_codes.add(lowered)
            if not valid_space_code(ident.space_code) or not valid_leasing_code(ident.leasing_code):
                report["errors"].append(f"{serial}: 编码不符合 §6.3 格式契约")
        d = el.attrib.get("d", "")
        poly = poly_from_path(d)
        if not poly.is_valid:
            fixed = poly.buffer(0)
            if fixed.geom_type == "MultiPolygon":
                fixed = max(fixed.geoms, key=lambda p: p.area)
            report["fixed"].append({"serial": serial, "reason": explain_validity(poly),
                                    "area_before": round(poly.area, 3), "area_after": round(fixed.area, 3)})
            poly, el.text = fixed, None
            el.set("d", path_from_poly(poly))
        area = round(poly.area, 2)
        el.set("data-area-m2", f"{area:.2f}")
        if not d.rstrip().endswith(("Z", "z")):
            report["errors"].append(f"{serial}: 多边形未闭合")
        if not poly.is_valid:
            report["errors"].append(f"{serial}: 几何仍无效 {explain_validity(poly)}")
        if owned:
            if ident.area_m2:
                dev = abs(area - float(ident.area_m2)) / float(ident.area_m2)
                if dev > AREA_TOLERANCE:
                    report["errors"].append(f"{serial}: 图纸面积 {area} 与台账 {ident.area_m2} 偏差 {dev:.1%} > ±5%")
            else:
                report["area_unverified"] += 1

    xml = ET.tostring(root, encoding="unicode")
    report["space_count"] = len(elements)
    report["element_count"] = sum(1 for _ in root.iter())
    report["size_bytes"] = len(xml.encode("utf-8"))
    rows = [i for i in identity if i.space_uid]                    # 只有业务空间行参与身份闸
    claimed = {i.space_uid for i in rows}
    report["gates"] = {
        "zones_covered": len(elements) == len(identity),
        "ids_derived_from_uid": all(el.get("id") == f"space-{el.get('data-space-uid')}"
                                    for el in elements if el.get("data-space-uid")),
        "serials_unique": len(seen_serials) == len(identity),
        "uids_injected": len(seen_uids) == len(rows) and seen_uids == claimed,
        "codes_unique_ci": len(seen_codes) == len(rows),
        "code_contract": not any("格式契约" in e for e in report["errors"]),
        "element_budget": report["element_count"] <= MAX_ELEMENTS,
        "no_inline_style": b'style="' not in xml.encode("utf-8"),
        "no_script": b"<script" not in xml.encode("utf-8"),
        "text_whitelist": not denied,
        "size_budget": report["size_bytes"] <= MAX_BYTES,
        "area_reconciled": not any("偏差" in e for e in report["errors"]),
    }
    report["passed"] = all(report["gates"].values()) and not report["errors"]
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / f"{floor}_release.svg").write_text(xml, encoding="utf-8")
    rep_dir = Path(report_dir) if report_dir is not None else out_dir
    rep_dir.mkdir(parents=True, exist_ok=True)
    (rep_dir / f"{floor}_release_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    return report
