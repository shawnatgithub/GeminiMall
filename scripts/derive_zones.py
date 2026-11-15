# -*- coding: utf-8 -*-
"""
负空间法推导前场/后勤区域
==========================
CAD 里没有"前场/后勤"分区图层, 但楼面轮廓 (A-GROUND) 是闭合面。
    环流空间 = 楼面轮廓 − 店铺(店铺分区) − 核心筒(楼梯/电梯/洞口)
再按邻接关系判定前场(面客) vs 后勤:
    贴店铺界面 / 连通中庭 → 前场;  贴货梯/消防楼梯/独立成块 → 后勤
输出 overlay.svg 可与手绘图叠加核对。

用法: python scripts/derive_zones.py <dxf> <hand.svg> <outdir>
"""
from __future__ import annotations

import json
import logging
import math
import sys
from collections import Counter
from pathlib import Path

import ezdxf
from ezdxf.disassemble import recursive_decompose
from ezdxf.path import make_path
from shapely.geometry import Point, Polygon, box
from shapely.ops import unary_union

logging.disable(logging.CRITICAL)
sys.path.insert(0, str(Path(__file__).parent))
from compare_hand_dxf import align_by_overlap, closed_faces, dedupe, load_hand  # noqa: E402

GAP_CLOSE_M = 0.30      # 闭合店铺与核心筒之间的细缝
MIN_SPACE_M2 = 8.0      # 小于此面积的面忽略
FRONT_MAX_DIST_M = 6.0  # 距店铺界面多近算"贴界面"→前场


def big_faces(doc, layer_key, min_m2):
    return closed_faces(doc, layer_key, min_m2)


def main():
    dxf_path = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("AX-QL-1F-area_t3-转T3.dxf")
    svg_path = Path(sys.argv[2]) if len(sys.argv) > 2 else Path("L1平面图_未完成.svg")
    out = Path(sys.argv[3]) if len(sys.argv) > 3 else Path("output/derive_zones")
    out.mkdir(parents=True, exist_ok=True)

    doc = ezdxf.readfile(str(dxf_path))
    shops = dedupe(big_faces(doc, "店铺分区", 1.0))
    stairs = [p for p in dedupe(big_faces(doc, "STAIR", 4.0) + big_faces(doc, "A-STAIR", 4.0))]
    shafts = dedupe(big_faces(doc, "A-HOLE", 0.5) + big_faces(doc, "A-DOWN", 4.0))
    lifts = dedupe(big_faces(doc, "A-EVTR", 3.0))

    # 楼面轮廓: 取包含全部店铺的最小闭合面
    su = unary_union(shops)
    cands = []
    for e in recursive_decompose(doc.modelspace()):
        if e.dxftype() != "LWPOLYLINE" or "A-GROUND" not in e.dxf.layer:
            continue
        try:
            if not e.closed:
                continue
            pts = [(p.x, p.y) for p in make_path(e).flattening(20)]
        except Exception:
            continue
        p = Polygon(pts).buffer(0)
        if p.area / 1e6 > 5000 and all(p.contains(s.centroid) for s in shops):
            cands.append(p)
    if not cands:
        raise SystemExit("未找到包含全部店铺的 A-GROUND 轮廓")
    env = min(cands, key=lambda p: p.area)
    print(f"楼面轮廓: {env.area/1e6:.0f} ㎡ (候选 {len(cands)} 个, 取最小)")

    in_env = lambda ps: [p for p in ps if env.contains(p.centroid)]
    stairs, shafts, lifts = in_env(stairs), in_env(shafts), in_env(lifts)
    print(f"核心筒面 (落在轮廓内): 楼梯 {len(stairs)} 洞口/井 {len(shafts)} 电梯 {len(lifts)}")

    cores = unary_union(stairs + shafts + lifts)
    obstacle = unary_union([su, cores]).buffer(GAP_CLOSE_M * 1000).buffer(-GAP_CLOSE_M * 1000)
    residual = env.difference(obstacle)
    parts = [g for g in (residual.geoms if residual.geom_type == "MultiPolygon" else [residual])
             if g.area / 1e6 >= MIN_SPACE_M2]
    parts.sort(key=lambda p: -p.area)
    print(f"\n环流/空白空间: {len(parts)} 块, 合计 {sum(p.area for p in parts)/1e6:.0f} ㎡")

    shop_boundary = su.buffer(0).boundary
    lift_cars = unary_union(lifts)
    stair_polys = unary_union(stairs)

    def classify(p):
        d_shop = p.distance(shop_boundary) / 1000
        near_shop = d_shop < FRONT_MAX_DIST_M
        touches_lift = p.intersects(lift_cars.buffer(6000))
        touches_stair = p.intersects(stair_polys.buffer(6000))
        elong = p.length / (p.area ** 0.5)
        return {"d_shop_m": round(d_shop, 1), "near_shop": near_shop,
                "touches_lift": touches_lift, "touches_stair": touches_stair,
                "elong": round(elong, 1), "area_m2": round(p.area / 1e6, 1)}

    rows = [(p, classify(p)) for p in parts]
    front = [p for p, c in rows if c["near_shop"]]
    back = [p for p, c in rows if not c["near_shop"]]
    print(f"  疑似前场 (贴店铺界面 <{FRONT_MAX_DIST_M}m): {len(front)} 块 / {sum(p.area for p in front)/1e6:.0f} ㎡")
    print(f"  疑似后勤 (不贴店铺界面):        {len(back)} 块 / {sum(p.area for p in back)/1e6:.0f} ㎡")

    # ---- 与手绘对比 ----
    hand = load_hand(svg_path)
    print("\n对齐 (以店铺面重叠最大化):")
    rot, flip, scale, ox, oy, ov_area = align_by_overlap([h for h in hand if h["cat"] == "SHOP"], shops)
    a = math.radians(rot)

    def to_cad(x, y):
        px, py = (x, -y) if flip else (x, y)
        return ((px * math.cos(a) - py * math.sin(a)) * scale + ox,
                (px * math.sin(a) + py * math.cos(a)) * scale + oy)

    print("\n=== 手绘分类多边形 与 推导结果的重叠度 ===")
    compare = {}
    for cat in ("ATRIUM", "P_LOBBY", "BOH_LOBBY", "BOH_CORRIDOR", "BOH_ROOM", "FIRE_STAIR", "SHAFT"):
        items = [h for h in hand if h["cat"] == cat]
        if not items:
            continue
        pool = unary_union(front) if cat in ("ATRIUM", "P_LOBBY") else \
               unary_union(back) if cat in ("BOH_CORRIDOR", "BOH_ROOM", "BOH_LOBBY") else \
               unary_union(stairs + shafts + lifts)
        hits = 0
        covs = []
        dists = []
        for it in items:
            ring = [to_cad(x, y) for x, y in it["poly"].exterior.coords]
            hp = Polygon(ring).buffer(0)
            if not hp.is_valid:
                hp = hp.buffer(0)
            cov = hp.intersection(pool).area / hp.area if pool.area else 0
            covs.append(cov)
            dists.append(hp.distance(pool) / 1000 if pool.area else float("inf"))
            if cov > 0.5:
                hits += 1
        covs.sort(); dists.sort()
        print(f"  {cat:14s} {len(items):2d} 个  覆盖率>50%: {hits:2d}  覆盖率中位 {covs[len(covs)//2]*100:5.1f}%  "
              f"距最近推导面 中位 {dists[len(dists)//2]:.1f} m")
        compare[cat] = {"n": len(items), "hit_gt50": hits, "median_coverage": round(covs[len(covs)//2], 3),
                        "median_gap_m": round(dists[len(dists)//2], 1)}

    # ---- overlay.svg ----
    bx0, by0, bx1, by1 = env.bounds
    W, H = (bx1 - bx0) / 1000, (by1 - by0) / 1000
    sx = lambda x: (x - bx0) / 1000
    sy = lambda y: (by1 - y) / 1000

    def dpath(poly):
        geoms = list(poly.geoms) if poly.geom_type in ("MultiPolygon", "GeometryCollection") else [poly]
        s = ""
        for g in geoms:
            if g.geom_type != "Polygon":
                continue
            s += "M" + " L".join(f"{sx(x):.2f} {sy(y):.2f}" for x, y in g.exterior.coords) + "Z"
            for h in g.interiors:
                s += "M" + " L".join(f"{sx(x):.2f} {sy(y):.2f}" for x, y in h.coords) + "Z"
        return s

    parts_out = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W:.1f} {H:.1f}" '
                 f'style="background:#0b1420">',
                 '<style>.env{fill:#12202f;stroke:#3d5a76;stroke-width:.1}'
                 '.front{fill:#4ec08a;fill-opacity:.30;stroke:#4ec08a;stroke-width:.08}'
                 '.back{fill:#e05555;fill-opacity:.30;stroke:#e05555;stroke-width:.08}'
                 '.shop{fill:#f0a63c;fill-opacity:.22;stroke:#f0a63c;stroke-width:.1}'
                 '.core{fill:none;stroke:#8fb3ff;stroke-width:.12}'
                 '.hand{fill:none;stroke:#fff;stroke-width:.22;stroke-dasharray:.9 .5}'
                 'text{font:1.8px sans-serif;fill:#fff;paint-order:stroke;stroke:#0b1420;stroke-width:.3}</style>']
    parts_out.append(f'<path class="env" d="{dpath(env)}"/>')
    parts_out.append('<g>' + "".join(f'<path class="front" d="{dpath(p)}"/>' for p in front) + '</g>')
    parts_out.append('<g>' + "".join(f'<path class="back" d="{dpath(p)}"/>' for p in back) + '</g>')
    parts_out.append('<g>' + "".join(f'<path class="shop" d="{dpath(p)}"/>' for p in shops) + '</g>')
    parts_out.append('<g>' + "".join(f'<path class="core" d="{dpath(p)}"/>' for p in stairs + shafts + lifts) + '</g>')
    for it in hand:
        if it["cat"] in ("SHOP", "ENVELOPE"):
            continue
        ring = [to_cad(x, y) for x, y in it["poly"].exterior.coords]
        parts_out.append(f'<path class="hand" d="{dpath(Polygon(ring).buffer(0))}"/>')
        cx, cy = to_cad(it["cx"], it["cy"])
        parts_out.append(f'<text x="{sx(cx):.1f}" y="{sy(cy):.1f}">{it["label"]}</text>')
    parts_out.append("</svg>")
    ov = out / "overlay.svg"
    ov.write_text("\n".join(parts_out), encoding="utf-8")
    print(f"\n叠加图: {ov} ({ov.stat().st_size/1024:.0f} KB)")
    print("  绿=疑似前场  红=疑似后勤  橙=店铺  蓝线=核心筒  白虚线=手绘")

    report = {"envelope_m2": round(env.area / 1e6, 1), "shop_m2": round(su.area / 1e6, 1),
              "residual_m2": round(sum(p.area for p in parts) / 1e6, 1),
              "front": {"n": len(front), "m2": round(sum(p.area for p in front) / 1e6, 1)},
              "back": {"n": len(back), "m2": round(sum(p.area for p in back) / 1e6, 1)},
              "semantic_faces": {"stairs": len(stairs), "shafts": len(shafts), "lifts": len(lifts)},
              "hand_counts": dict(Counter(h["cat"] for h in hand)),
              "compare": compare,
              "align": {"rot": rot, "flip": flip, "scale_mm_per_paper_mm": round(scale, 1)}}
    (out / "derive_zones_report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print("报告:", out / "derive_zones_report.json")


if __name__ == "__main__":
    main()
