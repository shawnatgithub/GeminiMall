# -*- coding: utf-8 -*-
"""
DXF → SVG 转换器（楼层参数化版）
================================
递归展开 INSERT 块 → 世界坐标实体流 → 按图层语义分组 → 裁剪主平面 → 输出:
  1. {楼层}_base.svg     分组矢量底图 (店铺分区带 data-* 属性, 图层可开关)
  2. zones_mapping.csv  分区↔编码对账表 (area/centroid/bbox, space_code 由 shop_codes.py 回填)
  3. convert_report.json 转换体检报告 (含 §7 四项校验中的闭合/ID/体积项)

楼层相关的输入路径 / 输出目录 / 分区 ID 前缀 / 店铺图层名 全部由 scripts/level_config.py 提供。

用法: python scripts/dxf_to_svg.py --level L2
      python scripts/dxf_to_svg.py -l L1 --dxf AX-QL-1F-area_t3-转T3.dxf --out output/AX-QL-1F-t3
旧的位置参数仍可用: python scripts/dxf_to_svg.py <dxf> <outdir>
"""
from __future__ import annotations

import argparse
import csv
import json
import logging
import math
import re
import sys
from collections import Counter
from pathlib import Path

import ezdxf
from ezdxf.disassemble import recursive_decompose
from ezdxf.path import make_path
from shapely.geometry import Point, Polygon

sys.path.insert(0, str(Path(__file__).resolve().parent))
from display_text import TEXT_DISPLAY_ALLOW, display_text_ok  # noqa: E402
from level_config import SHOP_LAYER, add_level_args, config, rel  # noqa: E402

logging.getLogger("ezdxf").setLevel(logging.ERROR)

FLATTEN_MM = 10.0        # 曲线离散化最大弦高 (mm)
ZONE_FLATTEN_MM = 5.0    # 分区边界更精细
CROP_MARGIN_M = 15.0     # 以店铺分区 bbox 外扩
SHOPS_VIEW_MARGIN_M = 2.0  # Display padding only; never change the coordinate origin.
DEDUPE_TOL_MM = 1500.0   # 重合分区副本判据: 重心偏移小于该值视为同一间店铺画了两遍

LEVEL = "L1"             # 由 main() 按 --level 覆盖
SHOP_LAYER = SHOP_LAYER  # 由 main() 按 --shop-layer 覆盖

# 图层语义规则: (分组, 匹配函数)。顺序优先, 先命中先归类。
def _has(*keys):
    return lambda s: any(k in s for k in keys)

LAYER_RULES = [
    ("zones",   lambda s: s == SHOP_LAYER),
    ("voids",   _has("A-HOLE")),
    ("cores",   _has("A-EVTR", "A-STAIR", "A-LATRINE", "A-FIRE-DOOR", "A-DOWN")),
    ("columns", _has("S-0-COLS", "S-1-COLS", "COLS-DASH", "梯柱", "s-0-tz")),
    ("facade",  _has("WLK", "Alum", "mullion", "WINDOW", "A-DETL-METAL")),
    ("walls",   _has("A-WALL", "Internal Wall", "A-HDRL", "S-0-WALL")),
    ("axes",    _has("AXIS", "grid")),
    ("labels",  _has("A-ANNO-TEXT", "PUB_TEXT", "STAIR", "stair-text")),
]
DROP_LAYER = _has("BEAM", "DIM", "S-1-", "S-0-BEAM", "REBAR", "Defpoints", "ZNQ", "阻尼器",
                  "G-Rvcd", "S-1-TEXT", "LA-Dimension", "A-DETL-THIN", "A-ANNO-LEAD",
                  "A-ANNO-DIMS", "A-ANNO-SYMB", "A-ANNO-TITLE", "HATCH", "A-BEAM", "ROAD-CENT")

TEXT_DROP = re.compile(r"(%%|^\d+([xX×]\d+)?(\(.*\))?$|^[HhMmNn]?\d+[xX×]|^\(H[+-]|^t=\d|^-\d|\d{4}年|强度等级|标高|配筋|未注明|^[A-Z]{1,4}\d{3,4}$|^[甲乙丙]$|^FHJ\d)")
TEXT_KEEP = re.compile(r"([一-鿿]|^[A-Z]{2,}\d|^\d+-\d+[a-zA-Z]?$|^[A-Z]\d?-?[A-Z]?\d+$)")
TEXT_GROUPS = {"labels", "cores", "axes"}  # 只收语义图层上的文字, 未归类图层(门窗编号等)一律不收
# 上面三道只筛"这条文字像不像噪声"; 能否显示到底图上由 display_text_ok 白名单终审
# (口径与理由见 scripts/display_text.py, PRD §7.2)。默认空清单 → 底图不显示任何 CAD 文字。


def classify(layer: str) -> str | None:
    if DROP_LAYER(layer):
        return None
    for group, match in LAYER_RULES:
        if match(layer):
            return group
    return None


def path_points(e, tol: float) -> list[tuple[float, float]] | None:
    """任意曲线实体 → 离散折线顶点 (世界坐标 mm)。"""
    t = e.dxftype()
    try:
        if t == "LINE":
            return [(e.dxf.start.x, e.dxf.start.y), (e.dxf.end.x, e.dxf.end.y)]
        if t in ("LWPOLYLINE", "POLYLINE", "ARC", "CIRCLE", "ELLIPSE", "SPLINE"):
            return [(p.x, p.y) for p in make_path(e).flattening(tol)]
    except Exception:
        return None
    return None


def is_closed(e) -> bool:
    t = e.dxftype()
    if t in ("CIRCLE", "ELLIPSE"):
        return True
    if t == "LWPOLYLINE":
        return bool(e.closed)
    if t == "POLYLINE":
        return bool(e.is_closed)
    return False


def main() -> None:
    global LEVEL, SHOP_LAYER
    ap = argparse.ArgumentParser(description="DXF → 仅店铺区域 SVG 底图", add_help=True)
    add_level_args(ap)
    ap.add_argument("dxf_pos", nargs="?", type=Path, help=argparse.SUPPRESS)
    ap.add_argument("out_pos", nargs="?", type=Path, help=argparse.SUPPRESS)
    publish = ap.add_mutually_exclusive_group()
    publish.add_argument("--force-root", action="store_true",
                    help="允许用新结果覆盖项目根的 {楼层}_base.svg (默认不覆盖已有成果)")
    publish.add_argument("--no-root", action="store_true",
                         help="Write conversion outputs only; never create or overwrite the root SVG")
    ap.add_argument("--shops-only", action="store_true",
                    help="Emit recognized shop polygons only, with a tight canvas and no CAD background")
    ns = ap.parse_args()
    # 旧调用风格 (位置参数) 仍可用, --dxf/--out 优先
    cli_dxf = ns.dxf or ns.dxf_pos
    cli_out = ns.out or ns.out_pos
    cfg = config(ns.level, dxf=cli_dxf, out=cli_out, shop_layer=ns.shop_layer)
    LEVEL, SHOP_LAYER = cfg["level"], cfg["shop_layer"]
    src, out = cfg["dxf"], cfg["out"]
    zone_prefix, level = cfg["zone_prefix"], cfg["level"]
    if ns.no_root and (out / f"{level}_base.svg").resolve() == cfg["root_svg"].resolve():
        ap.error("--no-root requires an output directory separate from the project root")
    out.mkdir(parents=True, exist_ok=True)

    doc = ezdxf.readfile(str(src))
    msp = doc.modelspace()

    entities = []   # (group, entity)
    zones = []      # (entity, pts, area, centroid)
    dropped = Counter()
    proxy_layers = Counter()
    for e in msp:
        if e.dxftype() == "ACAD_PROXY_ENTITY":
            proxy_layers[e.dxf.layer] += 1
    for e in recursive_decompose(msp):
        t = e.dxftype()
        layer = e.dxf.layer
        if t == "HATCH" or t == "POINT" or t == "DIMENSION" or t == "SOLID":
            dropped[t] += 1
            continue
        group = classify(layer)
        if t in ("TEXT", "MTEXT", "ATTRIB"):
            txt = (e.dxf.text if t != "MTEXT" else e.plain_text()).strip()
            if not txt or TEXT_DROP.search(txt) or not TEXT_KEEP.search(txt) or group not in TEXT_GROUPS:
                dropped["text_noise"] += 1
                continue
            if not display_text_ok(txt):
                dropped["text_display_denied"] += 1
                continue
            group = "labels"
            entities.append((group, e, txt))
            continue
        if group is None:
            dropped[layer] += 1
            continue
        if t == "LWPOLYLINE" and layer == SHOP_LAYER and e.closed:
            pts = path_points(e, ZONE_FLATTEN_MM)
            if pts and len(pts) >= 3:
                poly = Polygon(pts)
                if poly.area > 1e6:  # >1㎡ 才视为空间
                    zones.append((e, pts, poly.area / 1e6, (poly.centroid.x, poly.centroid.y)))
                    entities.append(("zones", e, None))
                    continue
        entities.append((group, e, None))

    # 重合分区副本: T3 导出的 4F/5F 把同一间店铺画了两遍 (面积相同 + 重心重合),
    # 不去重会得到双份分区和重复编号。判据与 shop_codes 用的 compare_hand_dxf.dedupe
    # 一致 (重心容差 DEDUPE_TOL_MM, 面积大者胜出), 保证两侧分区个数对得上。
    # L1/L2/L3 实测 0 组重合 (output/_zone_L{1,2,3}.txt), 因此现有成果不受影响。
    n_dup = 0
    if len(zones) > 1:
        keep, anchors = set(), []
        for i in sorted(range(len(zones)), key=lambda k: -zones[k][2]):
            cx, cy = zones[i][3]
            if any(abs(cx - ax) < DEDUPE_TOL_MM and abs(cy - ay) < DEDUPE_TOL_MM
                   for ax, ay in anchors):
                continue
            anchors.append((cx, cy))
            keep.add(i)
        n_dup = len(zones) - len(keep)
        if n_dup:
            keep_ent = {id(zones[i][0]) for i in keep}
            zones = [z for i, z in enumerate(zones) if i in keep]
            entities = [x for x in entities
                        if x[0] != "zones" or id(x[1]) in keep_ent]

    if not zones:
        raise SystemExit(f"No recognized shop polygons on layer {SHOP_LAYER!r} in {src}")
    if ns.shops_only:
        shop_entities = {id(e) for e, *_ in zones}
        entities = [item for item in entities if id(item[1]) in shop_entities]

    # 裁剪范围: 分区 bbox 外扩
    zx = [p[0] for _, pts, _, _ in zones for p in pts]
    zy = [p[1] for _, pts, _, _ in zones for p in pts]
    m = CROP_MARGIN_M * 1000
    bx0, bx1 = min(zx) - m, max(zx) + m
    by0, by1 = min(zy) - m, max(zy) + m
    crop0 = (bx0, by0, bx1, by1)
    zone_polys = [Polygon(pts) for _, pts, _, _ in zones]

    def in_crop(pts) -> bool:
        return any(crop0[0] <= x <= crop0[2] and crop0[1] <= y <= crop0[3] for x, y in pts)

    # 分区确定性编号: 北(y 大)→南, 同排西→东
    zones.sort(key=lambda z: (-round(z[3][1] / 10000), z[3][0]))
    zone_meta = []
    zone_by_obj = {}
    for i, (e, pts, area, (cx, cy)) in enumerate(zones, 1):
        zid = f"{zone_prefix}{i:02d}"
        meta = {"id": zid, "area_m2": round(area, 2), "cx_m": round(cx / 1000, 2),
                "cy_m": round(cy / 1000, 2), "source_layer": e.dxf.layer}
        zone_meta.append(meta)
        zone_by_obj[id(e)] = meta

    # 几何预展平(一次): 按裁剪框过滤
    geo_items, text_items = [], []
    out_of_crop = 0
    for group, e, txt in entities:
        if txt is not None:
            text_items.append((group, e, txt))
            continue
        tol = ZONE_FLATTEN_MM if group == "zones" else FLATTEN_MM
        pts = path_points(e, tol)
        if not pts or len(pts) < 2:
            continue
        if not in_crop(pts):
            out_of_crop += 1
            continue
        close = is_closed(e)
        geo_items.append((group, e, pts, close))

    W = (bx1 - bx0) / 1000
    H = (by1 - by0) / 1000

    def sx(x): return (x - bx0) / 1000
    def sy(y): return (by1 - y) / 1000   # CAD y 向上 → SVG y 向下

    def fmt(v): return f"{v:.3f}".rstrip("0").rstrip(".")

    def path_d(pts, close):
        d = "M" + " L".join(f"{fmt(sx(x))} {fmt(sy(y))}" for x, y in pts)
        return d + (" Z" if close else "")

    groups: dict[str, list[str]] = {}
    kept = Counter()
    for group, e, pts, close in geo_items:
        # 店铺图层上不足 1㎡ 的闭合线/开放线会被归入 zones 组但未登记为分区,
        # 这里按普通路径渲染, 避免 zone_by_obj 直查 KeyError (L6 塔楼/屋顶层首次跑暴露)。
        meta = zone_by_obj.get(id(e)) if group == "zones" else None
        if meta is not None:
            el = (f'<path id="{meta["id"]}" class="space" d="{path_d(pts, True)}" '
                  f'data-space-code="" data-category="SHOP" data-area-m2="{meta["area_m2"]}">'
                  f'<title>{meta["id"]} · {meta["area_m2"]}㎡</title></path>')
        else:
            el = f'<path d="{path_d(pts, close)}"{" class=\"closed\"" if close else ""}/>'
        groups.setdefault(group, []).append(el)
        kept[group] += 1

    # 底图文字: 能走到这里的已经过 display_text_ok 白名单放行, 再按业务口径要求
    # 插入点落在店铺分区(红线)内（PRD §7.2）; 红线外的管井/楼梯/轴网标注不显示。
    # 编号采集由 shop_codes 独立负责, 不受底图文字过滤影响 (RULE-CODE-01)。
    text_outside = 0
    for group, e, txt in text_items:
        t = e.dxftype()
        p = e.dxf.insert
        if not (crop0[0] <= p.x <= crop0[2] and crop0[1] <= p.y <= crop0[3]):
            out_of_crop += 1
            continue
        if not any(zp.contains(Point(p.x, p.y)) for zp in zone_polys):
            text_outside += 1
            continue
        size = (e.dxf.height if t != "MTEXT" else e.dxf.char_height) / 1000
        rot = -(e.dxf.rotation if t != "MTEXT" else e.dxf.rotation)
        anchor = "middle" if t == "MTEXT" else "start"
        el = (f'<text x="{fmt(sx(p.x))}" y="{fmt(sy(p.y))}" font-size="{fmt(max(size, 0.25))}" '
              f'text-anchor="{anchor}" transform="rotate({fmt(rot)} {fmt(sx(p.x))} {fmt(sy(p.y))})">'
              f'{txt.replace("&", "&amp;").replace("<", "&lt;")}</text>')
        groups.setdefault(group, []).append(el)
        kept[group] += 1

    style = """
    text{font-family:'Microsoft YaHei',sans-serif;fill:#8fd3e8;stroke:none}
    #layer-walls path{fill:none;stroke:#5b7a94;stroke-width:0.06}
    #layer-columns path{fill:#31465c;stroke:#7fa3c0;stroke-width:0.04}
    #layer-cores path{fill:none;stroke:#6f8296;stroke-width:0.05}
    #layer-cores path.closed{fill:#22303f}
    #layer-voids path{fill:#101c2c;stroke:#3d5a76;stroke-width:0.08;stroke-dasharray:0.3 0.15}
    #layer-facade path{fill:none;stroke:#41607a;stroke-width:0.03}
    #layer-axes path{fill:none;stroke:#2c4356;stroke-width:0.04;stroke-dasharray:0.6 0.3}
    #layer-zones path.space{fill:rgba(240,166,60,0.16);stroke:#f0a63c;stroke-width:0.12;cursor:pointer}
    #layer-zones path.space:hover{fill:rgba(240,166,60,0.38)}
    #layer-zones path.space.selected{fill:rgba(240,166,60,0.5);stroke:#ffd28a;stroke-width:0.25}
    """
    vx = vy = 0.0
    if ns.shops_only:
        # Keep path coordinates and crop_bbox_mm stable for code matching and identity.
        vx = vy = CROP_MARGIN_M - SHOPS_VIEW_MARGIN_M
        W -= 2 * vx
        H -= 2 * vy
        style = f"""
    #{level}-base{{background:#fff}}
    #layer-zones path.space{{fill:#e8eef6;stroke:#334155;stroke-width:0.16;stroke-linejoin:round;cursor:pointer}}
    #layer-zones path.space:hover{{fill:#cbdcf0}}
    #layer-zones path.space.selected{{fill:#b8d3f0;stroke:#1d4ed8;stroke-width:0.25}}
    """
    order = ["axes", "facade", "walls", "columns", "cores", "voids", "zones", "labels"]
    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="{fmt(vx)} {fmt(vy)} {fmt(W)} {fmt(H)}" '
             f'id="{level}-base" data-source="{src.name}" data-units="m">',
             f"<style>{style}</style>"]
    for g in order:
        if g not in groups:
            continue
        hidden = ' style="display:none"' if g in ("facade", "axes") else ""
        # Presentation attributes also work in SVG viewers without CSS selectors.
        paint = (' fill="#e8eef6" stroke="#334155" stroke-width="0.16" stroke-linejoin="round"'
                 if ns.shops_only and g == "zones" else "")
        parts.append(f'<g id="layer-{g}" data-entity-count="{kept[g]}"{hidden}{paint}>{"".join(groups[g])}</g>')
    parts.append("</svg>")
    svg = "\n".join(parts)
    svg_path = out / f"{level}_base.svg"
    svg_path.write_text(svg, encoding="utf-8")

    # 交付物 {楼层}_base.svg 位于项目根: 只在“还没有”时发布, 内容不同时默认不覆盖已有成果
    root_svg = cfg["root_svg"]
    if ns.no_root:
        pass
    elif not root_svg.exists():
        root_svg.write_text(svg, encoding="utf-8")
        print(f"已发布交付物底图: {rel(root_svg)}")
    elif root_svg.read_text(encoding="utf-8") != svg:
        if ns.force_root:
            root_svg.write_text(svg, encoding="utf-8")
            print(f"已按 --force-root 覆盖: {rel(root_svg)}")
        else:
            print(f"[注意] {rel(root_svg)} 已存在且内容不同, 未覆盖 (确需覆盖请加 --force-root)")

    csv_path = out / "zones_mapping.csv"
    with csv_path.open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["svg_element_id", "space_code(待填)", "area_m2", "cx_m", "cy_m", "source_layer"])
        for z in zone_meta:
            w.writerow([z["id"], "", z["area_m2"], z["cx_m"], z["cy_m"], z["source_layer"]])

    report = {
        "source": rel(src), "dxf_version": doc.dxfversion, "units": "mm(INSUNITS=4) → SVG m",
        "crop_bbox_mm": [bx0, by0, bx1, by1], "svg_size_m": [round(W, 1), round(H, 1)],
        **({"render_mode": "shops-only",
            "svg_viewbox_m": [float(fmt(v)) for v in (vx, vy, W, H)],
            "view_margin_m": SHOPS_VIEW_MARGIN_M} if ns.shops_only else {}),
        "svg_bytes": svg_path.stat().st_size,
        "labels_outside_shops_dropped": text_outside,
        "labels_display_allowed": len(re.findall(r"<text", svg)),
        "kept_entities": dict(kept), "out_of_crop": out_of_crop,
        "dropped_top": dropped.most_common(15),
        "unrecoverable_proxy_entities": sum(proxy_layers.values()),
        "proxy_layers_top": proxy_layers.most_common(8),
        "zones": zone_meta,
        **({"zone_coincident_dupes_dropped": n_dup} if n_dup else {}),
        "zone_total_area_m2": round(sum(z["area_m2"] for z in zone_meta), 2),
        "checks": {
            "zones_closed": all(is_closed(e) for e, *_ in zones),
            "zone_ids_unique": len({z["id"] for z in zone_meta}) == len(zone_meta),
            "svg_zone_ids_match": sorted(re.findall(rf'id="({re.escape(zone_prefix)}\d+)"', svg)) == sorted(z["id"] for z in zone_meta),
            "no_script_external_refs": "<script" not in svg and "xlink:href" not in svg,
            "space_codes_pending": len(zone_meta),
        },
        "warnings": (
            ([f"{sum(proxy_layers.values())} 个天正代理实体无图形数据, 建筑墙体(A-WALL)不可恢复; 需天正图形导出(t3)或炸开后天正实体"] if proxy_layers else [])
            + [f"{SHOP_LAYER}无编码文字, {len(zone_meta)} 个分区需人工对照招商图填写 space_code (见 zones_mapping.csv)"]
        ),
    }
    report_path = cfg["report"]          # 统一由 level_config 提供, 不在脚本里写死路径
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"SVG: {svg_path} ({svg_path.stat().st_size/1024:.0f} KB), 画布 {W:.1f}×{H:.1f} m")
    print(f"保留实体: {dict(kept)}")
    print(f"分区: {len(zone_meta)} 个, 总面积 {report['zone_total_area_m2']} ㎡"
          + (f" (已合并 {n_dup} 个重合副本分区)" if n_dup else ""))
    print(f"对账表: {csv_path}")
    print(f"报告: {report_path}")


if __name__ == "__main__":
    main()