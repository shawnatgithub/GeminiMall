"""发布版 SVG 构建（PRD §7.2，DOM-05）。

原始转换稿不得直接上前端。本脚本按序执行：
1 图层精简（保留 zones/labels/columns/voids）→ 2 属性注入（uid/code 以注册表为权威源）
→ 3 清理（内联 style/script/外链/编辑器元数据；title 仅留图形流水号）
→ 4 几何修复（buffer(0) + 面积重算回写）→ 5 校验闸（全过才发布）→ 6 版本化落盘。

用法：python scripts/build_release_svg.py [--floor L1 B1]
输入：output/shop_codes/{floor}/{floor}_base_coded.svg + backend data/space_registry.json
输出：svg/release/{floor}_release.svg + output/_release/{floor}_release_report.json
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path

from shapely.geometry import Polygon
from shapely.validation import explain_validity

ROOT = Path(__file__).resolve().parent.parent.parent.parent   # 仓库根
sys.path.insert(0, str(ROOT / "scripts"))
from display_text import display_text_ok  # noqa: E402  底图文字口径单一事实源
CODED_DIR = ROOT / "output" / "shop_codes"
REGISTRY = Path(os.environ.get('CHOUKAI_DATA_DIR', ROOT / 'app' / 'backend' / 'data')) / 'space_registry.json'
OUT_DIR = Path(os.environ.get('CHOUKAI_RELEASE_DIR', ROOT / 'svg' / 'release'))
REPORT_DIR = ROOT / "output" / "_release"

SVG_NS = "http://www.w3.org/2000/svg"
ET.register_namespace("", SVG_NS)

KEEP_LAYERS = {"layer-zones", "layer-labels", "layer-columns", "layer-voids"}
DROP_LAYERS = {"layer-walls", "layer-cores", "layer-facade", "layer-axes"}
# 与 app.code_contract 逐字同步; 由 test_release_script_pattern_matches_contract 对账
SPACE_CODE_RE = re.compile(r"^(B[1-3]|L[1-5])-SHOP-\d{3}[A-Za-z]?$")
LEASING_RE = re.compile(r"^[BL]\d{3}[A-Za-z]?$")
STRIP_ATTRS = {"style", "fill", "stroke", "stroke-width", "stroke-dasharray", "opacity",
               "fill-opacity", "stroke-opacity"}


def parse_path(d: str) -> list[tuple[float, float]]:
    """解析 m/l/h/v/c/z（绝对/相对），c 采样展平。返回环顶点。"""
    tokens = re.findall(r"([MmLlHhVvCcZz])|(-?\d*\.?\d+(?:e-?\d+)?)", d)
    seq = [t[0] or t[1] for t in tokens]
    pts, cur, start, cmd, i = [], (0.0, 0.0), (0.0, 0.0), None, 0
    while i < len(seq):
        t = seq[i]
        if t.isalpha():
            cmd = t
            i += 1
            if cmd in "Zz":
                pts.append(start)
                cur = start
            continue
        if cmd in ("M", "m", "L", "l"):
            x, y = float(seq[i]), float(seq[i + 1])
            i += 2
            cur = (cur[0] + x, cur[1] + y) if cmd.islower() else (x, y)
            if cmd in "Mm" and not pts:
                start = cur
            pts.append(cur)
        elif cmd in ("H", "h"):
            x = float(seq[i]); i += 1
            cur = (cur[0] + x if cmd.islower() else x, cur[1])
            pts.append(cur)
        elif cmd in ("V", "v"):
            y = float(seq[i]); i += 1
            cur = (cur[0], cur[1] + y if cmd.islower() else y)
            pts.append(cur)
        elif cmd in ("C", "c"):
            nums = [float(v) for v in seq[i:i + 6]]; i += 6
            if cmd.islower():
                nums = [nums[0] + cur[0], nums[1] + cur[1], nums[2] + cur[0],
                        nums[3] + cur[1], nums[4] + cur[0], nums[5] + cur[1]]
            p0 = cur
            for s in range(1, 13):
                t = s / 12.0
                mt = 1 - t
                x = mt**3 * p0[0] + 3 * mt**2 * t * nums[0] + 3 * mt * t**2 * nums[2] + t**3 * nums[4]
                y = mt**3 * p0[1] + 3 * mt**2 * t * nums[1] + 3 * mt * t**2 * nums[3] + t**3 * nums[5]
                pts.append((x, y))
            cur = (nums[4], nums[5])
        else:
            i += 1
    return pts


def poly_from_path(d: str) -> Polygon:
    pts = parse_path(d)
    if len(pts) >= 3 and pts[0] == pts[-1]:
        pts = pts[:-1]
    return Polygon(pts)


def path_from_poly(poly: Polygon) -> str:
    coords = list(poly.exterior.coords)
    parts = [f"M{coords[0][0]:.3f} {coords[0][1]:.3f}"]
    parts += [f"L{x:.3f} {y:.3f}" for x, y in coords[1:]]
    parts.append("Z")
    return " ".join(parts)


def clean_element(el: ET.Element) -> None:
    for a in list(el.attrib):
        if a in STRIP_ATTRS:
            del el.attrib[a]
    for child in list(el):
        tag = child.tag.split("}")[-1]
        if tag in ("script", "metadata", "image", "foreignObject", "style"):
            el.remove(child)
        else:
            clean_element(child)


def safe_parse(src: Path) -> ET.ElementTree:
    """加固：拒绝 DTD/实体声明（防实体膨胀/外部实体），再交 ElementTree。"""
    text = src.read_text(encoding="utf-8")
    if re.search(r"<!\s*(DOCTYPE|ENTITY)", text, re.I):
        raise ValueError(f"{src}: 含 DTD/ENTITY 声明，拒绝解析")
    return ET.ElementTree(ET.fromstring(text))


def build_floor(floor: str, registry: list[dict]) -> dict:
    src = CODED_DIR / floor / f"{floor}_base_coded.svg"
    tree = safe_parse(src)
    root = tree.getroot()
    report = {"floor": floor, "source": str(src), "gates": {}, "fixed": [], "errors": []}

    # 1 图层精简
    removed = []
    for g in list(root):
        gid = g.attrib.get("id", "")
        if gid in DROP_LAYERS or (gid.startswith("layer-") and gid not in KEEP_LAYERS):
            root.remove(g)
            removed.append(gid)
    report["removed_layers"] = removed

    # 1.5 底图显示文字白名单（PRD §7.2，2026-11-22）：发布构建作为第二道闸，
    # 拦住未重跑管线的旧转换稿把 CAD 业态/招商状态/工程条件标注直接带上前端。
    denied_text = [el.text or "" for el in root.iter()
                   if el.tag.split("}")[-1] == "text" and not display_text_ok(el.text or "")]
    report["denied_text"] = denied_text[:10]

    # 3 清理（含 <style> 块：前端 CSS 全权负责样式，FR-1 禁止内联 style）
    for el in list(root):
        if el.tag.split("}")[-1] == "style":
            root.remove(el)
    clean_element(root)
    root.set("data-release", "1")
    root.set("data-built-at", datetime.now(timezone.utc).isoformat(timespec="seconds"))

    # 2 属性注入 + 4 几何修复
    by_elem = {r["svg_element_id"]: r for r in registry if r["floor"] == floor}
    zones = root.find(f"{{%s}}g[@id='layer-zones']" % SVG_NS)
    seen_ids, seen_codes, seen_uids = set(), set(), set()
    space_n = 0
    for el in zones.iter():
        if "space" not in el.attrib.get("class", ""):
            continue
        space_n += 1
        eid = el.attrib.get("id", "")
        reg = by_elem.get(eid)
        if reg is None:
            report["errors"].append(f"{eid}: 注册表无此空间（对账失败）")
            continue
        el.set("data-space-uid", reg["space_uid"])
        el.set("data-space-code", reg["space_code"])
        el.set("data-leasing-code", reg["leasing_code"])
        el.set("data-category", "SHOP")
        # title 仅保留图形流水号（§7.2.3）
        for child in list(el):
            if child.tag.split("}")[-1] == "title":
                el.remove(child)
        title = ET.SubElement(el, f"{{%s}}title" % SVG_NS)
        title.text = eid
        # 几何修复 + 面积重算
        d = el.attrib.get("d", "")
        poly = poly_from_path(d)
        if not poly.is_valid:
            fixed = poly.buffer(0)
            if fixed.geom_type == "MultiPolygon":
                fixed = max(fixed.geoms, key=lambda p: p.area)
            report["fixed"].append({"id": eid, "reason": explain_validity(poly),
                                    "area_before": round(poly.area, 3), "area_after": round(fixed.area, 3)})
            poly = fixed
            el.set("d", path_from_poly(poly))
        area = round(poly.area, 2)
        el.set("data-area-m2", f"{area:.2f}")
        # 校验闸数据收集
        if eid in seen_ids:
            report["errors"].append(f"{eid}: id 重复")
        seen_ids.add(eid)
        code, uid = reg["space_code"], reg["space_uid"]
        if code in seen_codes:
            report["errors"].append(f"{code}: space_code 重复")
        if uid in seen_uids:
            report["errors"].append(f"{uid}: uid 重复")
        seen_codes.add(code)
        seen_uids.add(uid)
        if not SPACE_CODE_RE.match(code):
            report["errors"].append(f"{code}: space_code 不符合 §6.3 正则")
        if not LEASING_RE.match(reg["leasing_code"]):
            report["errors"].append(f"{reg['leasing_code']}: leasing_code 不符合 §6.3 正则")
        if not d.rstrip().endswith(("Z", "z")):
            report["errors"].append(f"{eid}: 多边形未闭合")
        if not poly.is_valid:
            report["errors"].append(f"{eid}: 几何仍无效 {explain_validity(poly)}")
        drawn_area = reg.get('area_drawn_m2', reg.get('area_m2'))
        if drawn_area:
            dev = abs(area - drawn_area) / drawn_area
            if dev > 0.05:
                report["errors"].append(f"{eid}: 面积对账偏差 {dev:.1%} > ±5%")

    # 5 校验闸
    elem_count = sum(1 for _ in root.iter())
    missing = set(by_elem) - seen_ids
    if missing:
        report["errors"].append(f"注册表空间未全部落图: {sorted(missing)}")
    gates = {
        "spaces_reconciled": space_n == len(by_elem) and not missing,
        "ids_unique": len(seen_ids) == space_n,
        "codes_unique": len(seen_codes) == space_n,
        "uids_injected": len(seen_uids) == space_n,
        "element_budget": elem_count <= 5000,
        "no_inline_style": b'style="' not in ET.tostring(root),
        "no_script": b"<script" not in ET.tostring(root),
        "text_whitelist": not denied_text,
    }
    out = OUT_DIR / f"{floor}_release.svg"
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    xml = ET.tostring(root, encoding="unicode")
    gates["size_budget"] = len(xml.encode("utf-8")) <= 2 * 1024 * 1024
    report["gates"] = gates
    report["element_count"] = elem_count
    report["size_bytes"] = len(xml.encode("utf-8"))
    report["space_count"] = space_n
    report["passed"] = all(gates.values()) and not report["errors"]
    if report["passed"]:
        out.write_text(xml, encoding="utf-8")
        report["output"] = str(out)
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    (REPORT_DIR / f"{floor}_release_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    return report


def main():
    global OUT_DIR, REPORT_DIR
    ap = argparse.ArgumentParser()
    ap.add_argument("--floor", nargs="+", choices=['L1', 'B1'], default=["L1", "B1"])
    ap.add_argument('--registry', type=Path, default=REGISTRY)
    ap.add_argument('--output-dir', type=Path, default=OUT_DIR)
    ap.add_argument('--report-dir', type=Path, default=REPORT_DIR)
    args = ap.parse_args()
    OUT_DIR, REPORT_DIR = args.output_dir, args.report_dir
    registry = json.loads(args.registry.read_text(encoding="utf-8"))
    ok = True
    for floor in args.floor:
        rep = build_floor(floor, registry)
        ok = ok and rep["passed"]
        print(json.dumps({k: rep[k] for k in ("floor", "passed", "space_count", "element_count",
                                              "size_bytes", "fixed", "errors")},
                         ensure_ascii=False))
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()