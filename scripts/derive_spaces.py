# -*- coding: utf-8 -*-
"""
从 DXF 墙体/核心筒拓扑推导空间面, 并与手绘分类图叠加对比
=========================================================
思路: 前场通道/后勤通道/后勤用房在 CAD 里没有专门的分区图层, 但它们是
      "墙体围合出来的空白面"。把墙+柱+核心筒线段 union 后 polygonize,
      得到的面就是候选空间; 再用已有语义面 (店铺/楼梯/洞口/电梯) 做交集分类。

用法: python scripts/derive_spaces.py <dxf> <hand.svg> <outdir>
输出: overlay.svg (叠加对比图) + derive_report.json
"""
from __future__ import annotations

import json
import logging
import sys
from collections import Counter, defaultdict
from pathlib import Path

import ezdxf
from ezdxf.disassemble import recursive_decompose
from ezdxf.path import make_path
from shapely.geometry import LineString, MultiLineString, Point, Polygon, box
from shapely.ops import polygonize, unary_union

logging.disable(logging.CRITICAL)
sys.path.insert(0, str(Path(__file__).parent))
from compare_hand_dxf import align, category, closed_faces, dedupe, load_hand  # noqa: E402

MIN_FACE_M2 = 6.0
CROP_MARGIN_M = 20.0


def segments_in_crop(doc, crop, keys):
    segs = []
    for e in recursive_decompose(doc.modelspace()):
        L = e.dxf.layer
        if not any(k in L for k in keys):
            continue
        t = e.dxftype()
        try:
            if t == "LINE":
                pts = [(e.dxf.start.x, e.dxf.start.y), (e.dxf.end.x, e.dxf.end.y)]
            elif t in ("LWPOLYLINE", "POLYLINE", "ARC", "CIRCLE"):
                pts = [(p.x, p.y) for p in make_path(e).flattening(30)]
            else:
                continue
        except Exception:
            continue
        for a, b in zip(pts, pts[1:]):
            if crop.contains(Point(*a)) or crop.contains(Point(*b)):
                segs.append([(a[0], a[1]), (b[0], b[1])])
    return segs


def main():
    dxf_path = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("AX-QL-1F-area_t3-转T3.dxf")
    svg_path = Path(sys.argv[2]) if len(sys.argv) > 2 else Path("L1平面图_未完成.svg")
    out = Path(sys.argv[3]) if len(sys.argv) > 3 else Path("output/derive_spaces")
    out.mkdir(parents=True, exist_ok=True)

    doc = ezdxf.readfile(str(dxf_path))
    shops = dedupe(closed_faces(doc, "店铺分区", 1.0))
    xs = [c for p in shops for c in (p.bounds[0], p.bounds[2])]
    ys = [c for p in shops for c in (p.bounds[1], p.bounds[3])]
    crop = box(min(xs) - CROP_MARGIN_M * 1000, min(ys) - CROP_MARGIN_M * 1000,
               max(xs) + CROP_MARGIN_M * 1000, max(ys) + CROP_MARGIN_M * 1000)
    print(f"L1 裁剪框 {(crop.bounds[2]-crop.bounds[0])/1000:.1f} × {(crop.bounds[3]-crop.bounds[1])/1000:.1f} m")

    semantic = {
        "FIRE_STAIR": [p for p in dedupe(closed_faces(doc, "STAIR", 4.0) + closed_faces(doc, "A-STAIR", 4.0)) if crop.contains(p.centroid)],
        "SHAFT":      [p for p in dedupe(closed_faces(doc, "A-HOLE", 0.5) + closed_faces(doc, "A-DOWN", 4.0)) if crop.contains(p.centroid)],
        "LIFT":       [p for p in dedupe(closed_faces(doc, "A-EVTR", 3.0)) if crop.contains(p.centroid)],
    }
    print("语义面:", {k: len(v) for k, v in semantic.items()})

    WALL_KEYS = ["A-WALL", "A-STAIR", "A-EVTR", "A-HOLE", "S-0-COLS", "S-1-COLS", "梯柱", "COLS-HATCH", "A-DOWN"]
    segs = segments_in_crop(doc, crop, WALL_KEYS)
    print(f"围合线段: {len(segs)}")
    merged = unary_union([LineString(s) for s in segs])
    faces = [f for f in polygonize(merged) if f.area / 1e6 >= MIN_FACE_M2 and crop.contains(f.centroid)]
    print(f"拓扑切分出面: {len(faces)}  (≥{MIN_FACE_M2}㎡)")
    areas = sorted((f.area / 1e6 for f in faces), reverse=True)
    print("面积分布: 最大 %.0f ㎡, 中位 %.0f ㎡, 最小 %.1f ㎡" % (areas[0], areas[len(areas)//2], areas[-1]))

    # 给每个面贴标签: 与语义面重叠最多者胜出, 否则按是否贴店铺判定
    shop_union = unary_union(shops)
    labels = []
    for f in faces:
        best, best_ratio = None, 0.0
        for cat, polys in semantic.items():
            for p in polys:
                if p.intersects(f):
                    r = f.intersection(p).area / f.area
                    if r > best_ratio:
                        best, best_ratio = cat, r
        if best and best_ratio > 0.5:
            labels.append((best, f, best_ratio))
        elif f.intersects(shop_union) and f.intersection(shop_union).area / f.area < 0.5:
            labels.append(("RESIDUAL_ADJ_SHOP", f, 0.0))
        else:
            labels.append(("RESIDUAL", f, 0.0))
    cnt = Counter(c for c, _, _ in labels)
    print("\n面分类统计:", dict(cnt))
    resid = [f for c, f, _ in labels if c.startswith("RESIDUAL")]
    print(f"残差面 (候选通道/用房): {len(resid)} 个, 合计 {sum(f.area for f in resid)/1e6:.0f} ㎡")
    big = sorted(resid, key=lambda f: -f.area)[:25]
    for f in big:
        print(f"   {f.area/1e6:8.1f} ㎡  @({f.centroid.x/1000:.1f},{f.centroid.y/1000:.1f})  "
              f"周长/面积比 {f.length/(f.area**0.5):.2f}  {'狭长→疑似通道' if f.length/(f.area**0.5)>6 else '方正→疑似房间'}")

    # ---- 叠加 SVG ----
    bx0, by0, bx1, by1 = crop.bounds
    W, H = (bx1 - bx0) / 1000, (by1 - by0) / 1000
    sx = lambda x: (x - bx0) / 1000
    sy = lambda y: (by1 - y) / 1000

    def d(poly, close=True):
        pts = list(poly.exterior.coords)
        return "M" + " L".join(f"{sx(x):.2f} {sy(y):.2f}" for x, y in pts) + (" Z" if close else "")

    hand = load_hand(svg_path)
    rot, flip, scale, ox, oy, _ = align([h for h in hand if h["cat"] == "SHOP"], shops)
    import math
    a = math.radians(rot)

    def to_cad(x, y):
        px, py = (x, -y) if flip else (x, y)
        return ((px * math.cos(a) - py * math.sin(a)) * scale + ox,
                (px * math.sin(a) + py * math.cos(a)) * scale + oy)

    colors = {"FIRE_STAIR": "#e05555", "SHAFT": "#5580e0", "LIFT": "#4ec08a",
              "RESIDUAL": "#c8a2ff", "RESIDUAL_ADJ_SHOP": "#ffd166"}
    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W:.1f} {H:.1f}" '
             f'style="background:#0b1420">',
             '<style>.face{stroke-width:.08;fill-opacity:.35}.hand{fill:none;stroke:#fff;stroke-width:.18;'
             'stroke-dasharray:.7 .4}.shop{fill:#f0a63c;fill-opacity:.25;stroke:#f0a63c;stroke-width:.1}'
             'text{font:1.6px sans-serif;fill:#fff}</style>']
    parts.append('<g class="faces">')
    for c, f, _ in labels:
        parts.append(f'<path class="face" d="{d(f)}" fill="{colors.get(c,"#888")}" stroke="{colors.get(c,"#888")}"/>')
    parts.append('</g><g>')
    for p in shops:
        parts.append(f'<path class="shop" d="{d(p)}"/>')
    parts.append('</g><g class="hand">')
    for it in hand:
        if it["cat"] in ("SHOP", "ENVELOPE"):
            continue
        ring = [(to_cad(x, y)) for x, y in it["poly"].exterior.coords]
        dd = "M" + " L".join(f"{sx(x):.2f} {sy(y):.2f}" for x, y in ring) + "Z"
        parts.append(f'<path d="{dd}"/>')
        parts.append(f'<text x="{sx(to_cad(it["cx"], it["cy"])[0]):.1f}" y="{sy(to_cad(it["cx"], it["cy"])[1]):.1f}">{it["label"]}</text>')
    parts.append("</g></svg>")
    ov = out / "overlay.svg"
    ov.write_text("\n".join(parts), encoding="utf-8")
    print(f"\n叠加图: {ov} ({ov.stat().st_size/1024:.0f} KB)  白色虚线=手绘, 彩色=DXF 推导")

    report = {"crop_m": [round(W, 1), round(H, 1)], "wall_segments": len(segs),
              "topo_faces": len(faces), "face_counts": dict(cnt),
              "residual_area_m2": round(sum(f.area for f in resid) / 1e6, 1),
              "align": {"rot": rot, "flip": flip, "scale_mm_per_mm": round(scale, 1)},
              "hand_counts": dict(Counter(h["cat"] for h in hand)),
              "semantic_faces": {k: len(v) for k, v in semantic.items()}}
    (out / "derive_report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print("报告:", out / "derive_report.json")


if __name__ == "__main__":
    main()
