# -*- coding: utf-8 -*-
"""楼层产物验收自检: 逐条核对 PRD §7 与本任务的验收标准, 输出可复核的数字。
用法: python scripts/check_level_output.py --level L2 [-o output/_check_L2.txt]
  -o 直接由脚本以 UTF-8 写报告 (PowerShell 管道转码会把中文乱码)
"""
from __future__ import annotations

import argparse
import csv
import math
import re
import sys
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path

from shapely.geometry import Point, Polygon
from shapely.ops import unary_union

sys.path.insert(0, str(Path(__file__).resolve().parent))
import dxf_to_svg
import shop_codes
from level_config import config  # noqa: E402
from shop_codes import C_AREA, C_CAD, C_CHECK, C_EDIT, C_FINAL, C_HOW, C_ZONE, extract, norm_code, to_float  # noqa: E402


LOOSE_RX = re.compile(r"^\s*[A-Za-z]{0,4}\s*-?\s*\d{2,6}\s*[A-Za-z]{0,4}\s*$")


def scan_missed(dxf_path: Path, shops, texts):
    """独立复扫全部文字实体, 找出“像编号却被 CODE_RX/COMBO_RX 拒掉”的文字。
    L1 曾因过滤规则丢掉带小写后缀的编号, 故把这类漏网做成硬性检查。
    返回 (含编号关键字但被拒, 可疑漏号, 已拒但形似的噪声数, 因乱码不计的条数)。
    “可疑”的数据驱动判据 (不写死楼层也不写死编号前缀): 落在店铺分区里 +
    该分区一个已采纳编号都没有 + 位数与已采纳编号一致 + 首位数字与已采纳编号的
    首位集合相同 + 不在底图丢弃的图层上 —— 避开门窗表/尺寸标注那类干扰文字
    (L5 的 500 在 A-ANNO-DIMS, B1 的 HT-18 所在分区本就有编号, 都不是漏号)。"""
    key = shop_codes.RULE["key"]
    digits = shop_codes.code_digits
    lead = {digits(c)[:1] for t in texts for c in t["codes"] if digits(c)}
    widths = {len(digits(c)) for t in texts for c in t["codes"] if digits(c)}
    # 每个分区里已采纳的编号个数: 只有 0 编号的分区才值得怀疑文字是漏掉的铺号
    zone_ncodes = [sum(len(t["codes"]) for t in texts if pg.contains(t["pt"]))
                   for pg in shops]
    missed, suspect, noise, garbled, seen = [], [], 0, 0, set()
    for t in texts_of(dxf_path):
        s = t["raw"].strip()
        if not s or s in seen:
            continue
        seen.add(s)
        if shop_codes.CODE_RX.match(s) or shop_codes.COMBO_RX.match(s):
            continue
        parts = re.split(r"\s*[+/、,]\s*", s)
        # 真铺号必须全 ASCII 且前缀紧跟数字; 带中文(乱码)的 "B1-4区"、"B3-B1" 那类
        # 注释不是铺号, 归噪声, 否则硬检查会在非 NL 前缀的楼层上叫成一片而失去价值。
        # T3 导出丢字会把中文写成 ASCII 的 "?" (如 "B1-4??" = B1-4区), 同样不是铺号,
        # 单独计数打印, 不做静默吞掉。
        if key in s.upper() and "?" in s:
            garbled += 1
            continue
        if key in s.upper() and s.isascii() and shop_codes.PROBE_RX.match(s):
            missed.append(s)
            continue
        if not any(LOOSE_RX.match(p) for p in parts):
            continue
        digits_s = re.sub(r"\D", "", s)
        hit = [i for i, pg in enumerate(shops) if pg.contains(t["pt"])]
        if (hit and all(zone_ncodes[i] == 0 for i in hit) and not dxf_to_svg.DROP_LAYER(t["layer"])
                and len(digits_s) in widths and digits_s[:1] in lead):
            suspect.append((s, t["layer"]))
        else:
            noise += 1
    return missed, suspect, noise, garbled


def texts_of(dxf_path: Path):
    """展开模型空间, 产出全部文字实体的 (原文, 图层, 插入点) —— 与 extract 取文字方式一致。"""
    import ezdxf
    from ezdxf.disassemble import recursive_decompose
    from shapely.geometry import Point

    doc = ezdxf.readfile(str(dxf_path))
    out = []
    for e in recursive_decompose(doc.modelspace()):
        t = e.dxftype()
        if t in ("TEXT", "MTEXT", "ATTRIB"):
            s = (e.dxf.text if t != "MTEXT" else e.plain_text()).strip()
            p = e.dxf.insert
            out.append({"raw": s, "layer": e.dxf.layer, "pt": Point(p.x, p.y)})
    return out


def rings(d: str):
    nums = re.findall(r"[-+]?\d*\.?\d+", d)
    pts = [(float(nums[i]), float(nums[i + 1])) for i in range(0, len(nums) - 1, 2)]
    return [pts] if len(pts) >= 3 else []


def shops_only_errors(svg: str, level: str) -> list[str]:
    """Validate the converter's positive-content contract, including hidden content."""
    if "<!DOCTYPE" in svg.upper() or "<!ENTITY" in svg.upper():
        return ["DTD/entity declarations are not allowed"]
    try:
        root = ET.fromstring(svg)
    except ET.ParseError as exc:
        return [f"Invalid SVG XML: {exc}"]
    ns = "{http://www.w3.org/2000/svg}"
    errors = []
    if root.tag != ns + "svg" or root.get("data-units") != "m":
        errors.append("Expected an SVG root with meter units")
    groups = root.findall(ns + "g")
    if len(groups) != 1 or groups[0].get("id") != "layer-zones":
        errors.append("Expected exactly one layer-zones group")
    parents = {child: parent for parent in root.iter() for child in parent}
    for node, parent in parents.items():
        allowed = (
            (node.tag == ns + "style" and parent is root)
            or (node.tag == ns + "g" and parent is root and node.get("id") == "layer-zones")
            or (node.tag == ns + "path" and parent in groups and parent.get("id") == "layer-zones")
            or (node.tag == ns + "title" and parent.tag == ns + "path")
        )
        if not allowed:
            errors.append(f"Unexpected element: {node.tag.rsplit('}', 1)[-1]}")
    if any("transform" in node.attrib for node in root.iter()):
        errors.append("Shop coordinates must not be transformed")
    try:
        x, y, width, height = map(float, root.get("viewBox", "").split())
        if not all(math.isfinite(v) for v in (x, y, width, height)) or width <= 0 or height <= 0:
            raise ValueError
    except ValueError:
        return errors + ["Invalid viewBox"]
    paths = root.findall(f".//{ns}path")
    if not paths:
        errors.append("No shop polygons")
    ids = [p.get("id", "") for p in paths]
    if len(ids) != len(set(ids)):
        errors.append("Duplicate shop IDs")
    number = r"-?\d+(?:\.\d+)?"
    ring_pattern = rf"M{number} {number}(?: L{number} {number}){{2,}} Z"
    for path in paths:
        zid = path.get("id", "")
        if (not re.fullmatch(rf"{re.escape(level)}-ZONE-\d+", zid)
                or path.get("class") != "space" or path.get("data-category") != "SHOP"):
            errors.append(f"Unrecognized shop path: {zid or '(no ID)'}")
        d = path.get("d", "")
        if not re.fullmatch(ring_pattern, d):
            errors.append(f"Shop path is not a closed polygon: {zid}")
            continue
        pts = rings(d)[0]
        if any(not (x <= px <= x + width and y <= py <= y + height) for px, py in pts):
            errors.append(f"Shop outside viewBox: {zid}")
    return errors


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description="楼层产物验收自检")
    ap.add_argument("-l", "--level", default="L2")
    ap.add_argument("-o", "--out", type=Path, help="报告同时写入该文件 (UTF-8)")
    ap.add_argument("--dxf", type=Path, default=None, help="新版 DXF (图纸重导后自检新源头)")
    ap.add_argument("--conv-out", type=Path, default=None,
                    help="dxf_to_svg 的产物目录 (convert_report.json / 中间底图)")
    ap.add_argument("--base-svg", type=Path, default=None,
                    help="被校验的底图; 默认用项目根交付物 {楼层}_base.svg")
    ap.add_argument("--mapping", type=Path, default=None,
                    help="映射表副本; 指定后 coded_svg/spaces/核对页 按 shop_codes 的临时输出规则取同目录")
    ap.add_argument("--shops-only", action="store_true",
                    help="Reject all non-shop geometry and verify the tight canvas")
    ap.add_argument("--code-rule", default=None,
                    help="编号规则名 (NL/L/Lcad/B1); 试跑新口径时与 shop_codes 传同一个值")
    ns = ap.parse_args()
    report_fp = None
    if ns.out:
        ns.out.parent.mkdir(parents=True, exist_ok=True)
        report_fp = open(ns.out, "w", encoding="utf-8")
        sys.stdout = report_fp
    cfg = config(ns.level, dxf=ns.dxf, code_rule=ns.code_rule)
    level = cfg["level"]
    if ns.conv_out:
        cfg["out"] = Path(ns.conv_out)
        cfg["report"] = cfg["out"] / "convert_report.json"
        cfg["zones_csv"] = cfg["out"] / "zones_mapping.csv"
        cfg["base_svg"] = cfg["out"] / f"{level}_base.svg"
    shop_codes.SHOP_LAYER = cfg["shop_layer"]
    shop_codes.set_rule(cfg["code_rule"])
    rule = shop_codes.RULE
    fails = []

    def chk(ok, msg):
        print(f"  [{'OK ' if ok else 'FAIL'}] {msg}")
        if not ok:
            fails.append(msg)

    print(f"=== {level} 产物验收 ===  店铺图层 {cfg['shop_layer']!r}  编号规则 {cfg['code_rule']}")
    print(f"    源头 DXF: {cfg['dxf']}")
    paths = {"base_svg": Path(ns.base_svg) if ns.base_svg else cfg["root_svg"],
             "coded_svg": cfg["coded_svg"], "mapping": cfg["mapping_csv"],
             "spaces": cfg["spaces_csv"], "preview": cfg["coded_svg"].parent / "shop_codes_preview.html",
             "report": cfg["report"], "zones_csv": cfg["zones_csv"]}
    if ns.mapping:
        mp = Path(ns.mapping)
        paths["mapping"] = mp
        paths["spaces"] = mp.parent / f"{level}_spaces.csv"
        paths["coded_svg"] = mp.parent / f"{level}_base_coded.svg"
        paths["preview"] = mp.parent / "shop_codes_preview.html"
    for k, p in paths.items():
        chk(p.exists(), f"{k}: {p}")
    if fails:
        raise SystemExit("缺少产物, 后续检查中止")

    if ns.shops_only:
        svg_texts = [paths[name].read_text(encoding="utf-8") for name in ("base_svg", "coded_svg")]
        for label, text in zip(("base", "coded"), svg_texts):
            errors = shops_only_errors(text, level)
            chk(not errors, f"{label} shops-only structure: {'; '.join(errors) if errors else 'OK'}")
        if not fails:
            roots = [ET.fromstring(text) for text in svg_texts]
            geometry = [[(p.get("id"), p.get("d"), p.get("data-area-m2"))
                         for p in root.iter("{http://www.w3.org/2000/svg}path")] for root in roots]
            chk(geometry[0] == geometry[1], "Shop geometry matches between base and coded SVG")
            chk(roots[0].get("viewBox") == roots[1].get("viewBox"), "Base and coded canvas match")
        if fails:
            if report_fp:
                sys.stdout = sys.__stdout__
                report_fp.close()
            raise SystemExit(1)

    # ---- DXF 源头: 分区数 / 编号文字数 / 每个文字落位 ----
    print("\n--- DXF 源头核对 ---")
    shops, texts = extract(Path(cfg["dxf"]))
    inside = [[i for i, pg in enumerate(shops) if pg.contains(t["pt"])] for t in texts]
    n_codes = sum(len(t["codes"]) for t in texts)
    chk(len(shops) == len(texts), f"店铺分区 {len(shops)} 个 = 编号文字 {len(texts)} 个 (展开后编号 {n_codes} 个)")
    n1 = sum(1 for h in inside if len(h) == 1)
    chk(n1 == len(texts), f"每个编号文字正好落在 1 个分区: {n1}/{len(texts)}")
    for t, h in zip(texts, inside):
        if len(h) != 1:
            print(f"    [异常] 编号文字 {t['raw']!r} (图层 {t['layer']}) 落在 {len(h)} 个分区")
    zone_cnt = Counter(len(h) for h in inside)
    print(f"  [INFO] 分区内编号文字数分布: " + ", ".join(f"{k} 个文字→{v} 区"
                                  for k, v in sorted(zone_cnt.items())))
    print(f"  [INFO] 编号文字所在图层: " + ", ".join(f"{l} {c}" for l, c in
                                  Counter(t['layer'] for t in texts).most_common()))
    bad_fmt = [t["raw"] for t in texts for c in t["codes"] if not norm_code(c)]
    chk(not bad_fmt, f"编号文字均符合 {rule['hint']} (不规范: {bad_fmt or '无'})")
    missed, suspect, noise, garbled = scan_missed(Path(cfg["dxf"]), shops, texts)
    chk(not missed, f"含 {rule['key']} 但被编号过滤器漏掉的文字: {missed or '无'}")
    chk(not suspect, f"落在零编号分区内且位数/首位与编号一致的疑似漏号: {suspect or '无'}")
    print(f"  [INFO] 已拒且形似编号但不属店铺区的文字 (门窗表/尺寸等, 不计漏号): {noise} 条; "
          f"含 {rule['key']} 但中文丢成 '?' 的注释 (不计漏号): {garbled} 条")

    # ---- 底图 SVG ----
    base = paths["base_svg"].read_text(encoding="utf-8")
    zone_re = re.compile(rf'<path id="({re.escape(level)}-ZONE-\d+)" class="space"[^>]*?>')
    ids = [m.group(1) for m in zone_re.finditer(base)]
    chk(len(ids) == len(set(ids)), f"底图分区 {len(ids)} 个, id 唯一 {len(set(ids))}")
    chk(re.search(rf'id="{level}-base"', base) is not None, "底图根元素 id 带楼层标识")
    chk(f'data-source="{Path(cfg["dxf"]).name}"' in base, f'底图 data-source = {Path(cfg["dxf"]).name}')
    areas = {m.group(1): to_float(m.group(2)) or 0.0
             for m in re.finditer(rf'<path id="({re.escape(level)}-ZONE-\d+)" class="space"[^>]*?data-area-m2="([\d.]+)"', base)}
    chk(len(areas) == len(ids), f"底图每个分区都有 data-area-m2 ({len(areas)}/{len(ids)})")
    chk(base.count("data-category=\"SHOP\"") == len(ids), f"data-category=SHOP 数量 = 分区数 ({len(ids)})")

    # ---- 底图文字口径 (2026-11-13 业务确认, PRD §7.2): 仅店铺红线内文字 ----
    # 分区多边形转 SVG 坐标（与文字同坐标系）; 自交环 buffer(0) 修复
    zone_polys_svg = []
    for m in re.finditer(rf'<path id="{re.escape(level)}-ZONE-\d+" class="space" d="([^"]+)"', base):
        rg = rings(m.group(1))
        if rg:
            pg = Polygon(rg[0])
            zone_polys_svg.append(pg if pg.is_valid else pg.buffer(0))
    zu = unary_union(zone_polys_svg) if zone_polys_svg else None
    txt_pts = [(float(x), float(y)) for x, y in re.findall(r'<text x="([-\d.]+)" y="([-\d.]+)"', base)]
    if zu is not None:
        outside = [pt for pt in txt_pts if not zu.contains(Point(pt))]
        chk(not outside, f"底图文字 {len(txt_pts)} 个均落在店铺红线内 (红线外: {len(outside)})")
    else:
        chk(not txt_pts, f"底图文字 {len(txt_pts)} 个 (无分区, 应为 0)")

    # ---- 底图显示文字白名单口径 (2026-11-22 业务确认, PRD §7.2) ----
    # 位置判据拦不住业态标注 (CAD 本来就写在铺位框里), 故补内容终审:
    # 凡未列入 scripts/display_text.TEXT_DISPLAY_ALLOW 的文字一律不得进底图。
    shown = re.findall(r'<text[^>]*>([^<]*)</text>', base)
    denied = [s for s in shown if not dxf_to_svg.display_text_ok(s)]
    chk(not denied, f"底图显示文字 {len(shown)} 条均在白名单内 "
                    f"(越界: {denied[:5] or '无'}; 放行清单: {dxf_to_svg.TEXT_DISPLAY_ALLOW or '空'})")

    # ---- 带编码 SVG ----
    coded = paths["coded_svg"].read_text(encoding="utf-8")
    coded_ids = [m.group(1) for m in zone_re.finditer(coded)]
    chk(coded_ids == ids, "带编码 SVG 的分区 id/顺序与底图一致 (几何未被改动)")
    filled = re.findall(rf'<path id="{re.escape(level)}-ZONE-\d+" class="space"[^>]*data-space-code="({level}-SHOP-[^"]+)"', coded)
    empty = re.findall(rf'<path id="({re.escape(level)}-ZONE-\d+)" class="space"[^>]*data-space-code=""', coded)
    print(f"  [INFO] 带编码 SVG: data-space-code 已填 {len(filled)}, 空 {len(empty)} {empty}")
    if filled and empty:
        print(f"  [INFO] 空格子均为待人工指定编号的分区: {empty}")
    chk(len(filled) + len(empty) == len(ids), f"每个分区都有 data-space-code 属性 ({len(ids)})")
    chk(len(set(filled)) == len(filled), f"data-space-code 无重复 ({len(set(filled))})")
    geom_same = re.sub(r'<path id="%s[^>]*>.*?</path>' % re.escape(level), "", coded, flags=re.S) == \
        re.sub(r'<path id="%s[^>]*>.*?</path>' % re.escape(level), "", base, flags=re.S)
    chk(geom_same, "带编码 SVG 除分区属性/title 外与底图逐字节一致")

    # ---- 映射表 ----
    with paths["mapping"].open(encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    fields = list(rows[0]) if rows else []
    l1_ref = Path(__file__).resolve().parent.parent / "data" / "L1_shop_mapping.csv"
    if l1_ref.exists():
        with l1_ref.open(encoding="utf-8-sig", newline="") as f:
            ref_fields = next(csv.reader(f))
        chk(fields == ref_fields, f"映射表列结构与 L1 相同 ({len(fields)} 列)")
    chk(len(rows) == len(ids), f"映射表行数 {len(rows)} = 分区数 {len(ids)}")
    finals = [r[C_FINAL] for r in rows if r[C_FINAL]]
    dup = {c for c, n in Counter(finals).items() if n > 1}
    chk(not dup, f"无重复最终编号 (重复: {dup or '无'})")
    zids = [r[C_ZONE] for r in rows]
    chk(sorted(zids) == sorted(ids), "映射表 SVG分区ID 与底图分区一一对应")
    n_blank = sum(1 for r in rows if not r[C_FINAL])
    n_edit = sum(1 for r in rows if (r.get(C_EDIT) or "").strip())
    n_in = sum(1 for r in rows if r[C_HOW] == "编号文字在分区内")
    n_out = sum(1 for r in rows if "分区外" in r[C_HOW])
    n_multi = sum(1 for r in rows if "个编号文字" in r[C_HOW])
    n_none = sum(1 for r in rows if r[C_HOW] == "未找到编号文字")
    print(f"  [INFO] 匹配方式: 分区内 {n_in}, 分区外 {n_out}, 区内多编号 {n_multi}, 未找到 {n_none}")
    print(f"  [INFO] 有编号 {len(finals)}/{len(rows)}, 缺编号 {n_blank}, 人工修改 {n_edit}")
    for r in rows:
        if r[C_CHECK]:
            print(f"    [提示] {r[C_ZONE]} CAD={r[C_CAD]!r} 面积={r[C_AREA]} → {r[C_CHECK]}")

    # ---- spaces.csv ----
    with paths["spaces"].open(encoding="utf-8-sig", newline="") as f:
        sp = list(csv.DictReader(f))
    l1_sp = Path(__file__).resolve().parent.parent / "data" / "L1_spaces.csv"
    if l1_sp.exists():
        with l1_sp.open(encoding="utf-8-sig", newline="") as f:
            ref_header = next(csv.reader(f))
        # 本层无编号文字时 spaces.csv 只有表头无数据行 (L6 塔楼/屋顶层首次跑),
        # 直查 sp[0] 会 IndexError; 这里把“无数据行”做成显式 FAIL 而非崩溃。
        if sp:
            chk(list(sp[0]) == ref_header, "spaces.csv 列结构与 L1 相同")
        else:
            chk(False, "spaces.csv 无数据行 (本层无编号文字, 待设计方补号)")
    chk(all(r["level"] == level and r["category"] == "SHOP" for r in sp), "spaces.csv level/category 正确")
    # 后缀允许大小写: 管线输出已折叠为小写 (决策 9 / PRD §6.3), 但这里故意与平台契约
    # app/backend/app/code_contract.py::SPACE_CODE_RE 取同一 pattern, 不把历史大写值判死。
    chk(all(re.fullmatch(rf"{level}-SHOP-\d+[A-Za-z]?", r["space_code"]) for r in sp),
        f"spaces.csv 空间编码格式 {{楼层}}-SHOP-{{编号}} ({len(sp)} 行)")
    chk(len({r["space_code"] for r in sp}) == len(sp), "spaces.csv 空间编码唯一")
    # 小写口径下精确串查重已等价于大小写不敏感; 仍显式查一遍, 防历史大写值回流时同一铺位两个写法
    chk(len({r["space_code"].lower() for r in sp}) == len(sp), "spaces.csv 空间编码大小写不敏感唯一")
    chk(sorted(r["space_code"] for r in sp) == sorted(filled), "spaces.csv 与 SVG data-space-code 完全一致")

    # ---- 核对页 ----
    html = paths["preview"].read_text(encoding="utf-8")
    left = sorted(set(re.findall(r"@@[a-z]+@@", html)))
    chk(not left, f"核对页无残留占位符 (残留: {left or '无'})")
    color = {"ok": "#3ddc84", "edit": "#4aa3ff", "warn": "#ffb020", "err": "#ff4d4f"}
    n_shape = html.count('class="z" data-i=')
    chk(n_shape == len(ids), f"核对页色块 {n_shape} 个 = 分区数 {len(ids)}")
    # 每个色块写 fill+stroke 两次 → 除以 2 即为该状态店铺数
    tally = {k: html.count(f'fill="{v}" stroke="{v}"') for k, v in color.items()}
    print("  [INFO] 核对页状态统计: " + ", ".join(f"{k} {n}" for k, n in
                  (("自动匹配", tally['ok']), ("人工修改", tally['edit']),
                   ("需核对(黄)", tally['warn']), ("需处理(红)", tally['err']))))
    chk(sum(tally.values()) == len(ids), f"状态合计 {sum(tally.values())} = 分区数 {len(ids)}")
    chk('<script' in html and html.rstrip().endswith("</html>"), "核对页结构完整 (含缩放/点选交互脚本)")

    # ---- 面积异常 ----
    a = sorted(v for v in areas.values())
    med = a[len(a) // 2]
    big = {k: v for k, v in areas.items() if v > 5 * med}
    small = {k: v for k, v in areas.items() if v < med / 5}
    print(f"  [INFO] 底图分区面积: 中位 {med:.1f}㎡, min {a[0]:.2f}, max {a[-1]:.1f}, 合计 {sum(a):.1f}㎡")
    print(f"  [INFO] 面积 > 5×中位: {big or '无'} ; 面积 < 中位/5: {small or '无'}")

    # ---- 几何有效性 ----
    bad = []
    for m in re.finditer(rf'<path id="({re.escape(level)}-ZONE-\d+)" class="space" d="([^"]+)"', base):
        rg = rings(m.group(2))
        if not rg:
            continue
        try:
            pg = Polygon(rg[0])
            if not pg.is_valid:
                bad.append((m.group(1), "invalid", round(Polygon(rg[0]).buffer(0).area, 2)))
        except Exception as e:
            bad.append((m.group(1), type(e).__name__, str(e)[:40]))
    if bad:
        print(f"  [WARN] 自相交/无效多边形 {len(bad)} 个 (浏览器命中测试不可靠): {bad}")
    else:
        print("  [OK ] 所有分区多边形几何有效")

    print(f"\n=== {level} 结论: {'全部通过' if not fails else str(len(fails)) + ' 项未通过'} ===")
    for msg in fails:
        print("  FAIL:", msg)
    if report_fp:
        sys.stdout = sys.__stdout__
        report_fp.close()
        print(f"报告已写入 {ns.out}", flush=True)
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    main()
