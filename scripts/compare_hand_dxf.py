# -*- coding: utf-8 -*-
"""
手绘 SVG ↔ DXF 几何对比 / 前场后勤分类可行性验证
================================================
1. 解析手绘 SVG 的分类多边形 (按 inkscape:label 前缀归类)
2. 与 DXF 店铺分区做 bbox 归一化 + 匈牙利匹配, 求出纸面→实地的相似变换
3. 用该变换把手绘多边形投到 CAD 坐标系, 与 DXF 派生面 (楼梯/洞口/电梯/墙体拓扑面)
   逐一比对, 输出各类别的可复用程度

用法: python scripts/compare_hand_dxf.py <dxf> <hand.svg> <out.json>
"""
from __future__ import annotations

import json
import logging
import re
import sys
from collections import defaultdict
from pathlib import Path

import ezdxf
from ezdxf.disassemble import recursive_decompose
from ezdxf.path import make_path
from shapely.geometry import Point, Polygon

logging.disable(logging.CRITICAL)
INK = "{http://www.inkscape.org/namespaces/inkscape}label"

CATEGORIES = [
    ("SHOP", re.compile(r"^NL\d")),
    ("ATRIUM", re.compile(r"中庭")),
    ("P_LOBBY", re.compile(r"客梯|塔楼大堂")),
    ("BOH_LOBBY", re.compile(r"货梯")),
    ("SHAFT", re.compile(r"^竖井")),
    ("FIRE_STAIR", re.compile(r"消防楼梯")),
    ("BOH_CORRIDOR", re.compile(r"后勤通道")),
    ("BOH_ROOM", re.compile(r"后勤用房|后勤房间")),
    ("ENVELOPE", re.compile(r"项目轮廓")),
]


def category(label: str) -> str:
    for cat, rx in CATEGORIES:
        if rx.search(label):
            return cat
    return "OTHER"


# ---------- SVG path 解析 (M/L/C/Q/Z, 绝对+相对) ----------
TOK = re.compile(r"[MmLlHhVvCcSsQqTtAaZz]|[-+]?[\d.]*\d(?:[eE][-+]?\d+)?")
CMDS = set("MmLlHhVvCcSsQqTtAaZz")


def parse_path(d: str) -> list[Polygon]:
    toks = TOK.findall(d)
    i = 0
    rings: list[list[tuple[float, float]]] = []
    ring: list[tuple[float, float]] = []
    cur = (0.0, 0.0)
    first = (0.0, 0.0)
    cmd = None
    prev_ctl = None
    while i < len(toks):
        if toks[i] in CMDS:
            cmd = toks[i]
            i += 1
        if cmd is None:
            break
        rel = cmd.islower()
        c = cmd.upper()

        def take(n):
            """读取 n 个数值; 数据截断时用当前点补齐, 保证解析不崩。"""
            nonlocal i
            vals = []
            for _ in range(n):
                while i < len(toks) and toks[i] in CMDS:
                    i += 1
                if i >= len(toks):
                    vals.append(cur[len(vals) % 2])
                    continue
                vals.append(float(toks[i]))
                i += 1
            return vals

        def abs_pt(x, y):
            return (cur[0] + x, cur[1] + y) if rel else (x, y)

        if c == "M":
            if len(ring) >= 3:
                rings.append(ring)
            x, y = take(2)
            cur = abs_pt(x, y)
            first = cur
            ring = [cur]
            prev_ctl = None
            # SVG 规范: moveto 之后的坐标对是隐式 lineto
            cmd = "l" if rel else "L"
            continue
        elif c == "L":
            x, y = take(2)
            cur = abs_pt(x, y)
            ring.append(cur)
        elif c == "V":
            (y,) = take(1)
            cur = (cur[0], cur[1] + y if rel else y)
            ring.append(cur)
        elif c == "H":
            (x,) = take(1)
            cur = (cur[0] + x if rel else x, cur[1])
            ring.append(cur)
        elif c == "C":
            x1, y1, x2, y2, x, y = take(6)
            if rel:
                x1 += cur[0]; y1 += cur[1]; x2 += cur[0]; y2 += cur[1]; x += cur[0]; y += cur[1]
            p0 = cur
            for k in range(1, 25):
                s = k / 24
                mt = 1 - s
                ring.append((mt**3 * p0[0] + 3 * mt**2 * s * x1 + 3 * mt * s**2 * x2 + s**3 * x,
                             mt**3 * p0[1] + 3 * mt**2 * s * y1 + 3 * mt * s**2 * y2 + s**3 * y))
            prev_ctl = (x2, y2)
            cur = (x, y)
        elif c == "Q":
            x1, y1, x, y = take(4)
            if rel:
                x1 += cur[0]; y1 += cur[1]; x += cur[0]; y += cur[1]
            p0 = cur
            for k in range(1, 25):
                s = k / 24
                mt = 1 - s
                ring.append((mt**2 * p0[0] + 2 * mt * s * x1 + s**2 * x,
                             mt**2 * p0[1] + 2 * mt * s * y1 + s**2 * y))
            prev_ctl = (x1, y1)
            cur = (x, y)
        elif c == "S":
            x2, y2, x, y = take(4)
            if rel:
                x2 += cur[0]; y2 += cur[1]; x += cur[0]; y += cur[1]
            p0 = cur
            x1, y1 = (2 * p0[0] - prev_ctl[0], 2 * p0[1] - prev_ctl[1]) if prev_ctl else p0
            for k in range(1, 25):
                s = k / 24
                mt = 1 - s
                ring.append((mt**3 * p0[0] + 3 * mt**2 * s * x1 + 3 * mt * s**2 * x2 + s**3 * x,
                             mt**3 * p0[1] + 3 * mt**2 * s * y1 + 3 * mt * s**2 * y2 + s**3 * y))
            prev_ctl = (x2, y2)
            cur = (x, y)
        elif c == "T":
            x, y = take(2)
            if rel:
                x += cur[0]; y += cur[1]
            p0 = cur
            x1, y1 = (2 * p0[0] - prev_ctl[0], 2 * p0[1] - prev_ctl[1]) if prev_ctl else p0
            for k in range(1, 25):
                s = k / 24
                mt = 1 - s
                ring.append((mt**2 * p0[0] + 2 * mt * s * x1 + s**2 * x,
                             mt**2 * p0[1] + 2 * mt * s * y1 + s**2 * y))
            prev_ctl = (x1, y1)
            cur = (x, y)
        elif c == "A":
            take(5)
            x, y = take(2)
            cur = abs_pt(x, y)
            ring.append(cur)
        elif c == "Z":
            ring.append(first)
            if len(ring) >= 4:
                rings.append(ring)
            ring = []
            cur = first
            prev_ctl = None
        else:
            break
        if c not in ("C", "S", "Q", "T"):
            prev_ctl = None
    if len(ring) >= 3:
        rings.append(ring)
    return [Polygon(r).buffer(0) for r in rings if len(r) >= 4]


def load_hand(svg_path: Path) -> list[dict]:
    import xml.etree.ElementTree as ET
    root = ET.parse(svg_path).getroot()
    items = []

    def walk(el):
        lab = el.get(INK)
        d = el.get("d")
        if lab and d and el.tag.endswith("path"):
            for p in parse_path(d):
                if p.area > 20:
                    items.append({"label": lab, "cat": category(lab), "poly": p,
                                  "area_mm2": p.area, "cx": p.centroid.x, "cy": p.centroid.y})
        for c in el:
            walk(c)
    walk(root)
    return items


def closed_faces(doc, layer_key, min_m2=4.0):
    out = []
    for e in recursive_decompose(doc.modelspace()):
        if e.dxftype() not in ("LWPOLYLINE", "POLYLINE") or layer_key not in e.dxf.layer:
            continue
        try:
            if not (e.closed if e.dxftype() == "LWPOLYLINE" else e.is_closed):
                continue
            pts = [(p.x, p.y) for p in make_path(e).flattening(20)]
        except Exception:
            continue
        if len(pts) < 3:
            continue
        poly = Polygon(pts).buffer(0)
        if poly.area / 1e6 >= min_m2:
            out.append(poly)
    return dedupe(out)


def dedupe(polys, tol=1500):
    kept = []
    for p in sorted(polys, key=lambda q: -q.area):
        c = p.centroid
        if not any(abs(c.x - k.centroid.x) < tol and abs(c.y - k.centroid.y) < tol for k in kept):
            kept.append(p)
    return kept


def align_by_overlap(hand_shops, dxf_shops, verbose=True):
    """以店铺面重叠总面积为目标, 粗搜 rot/flip/scale 再局部精修, 比质心拟合抗缩放误差。"""
    import math
    hbx = [p["poly"].bounds for p in hand_shops]
    hx0 = min(b[0] for b in hbx); hy0 = min(b[1] for b in hbx)
    hx1 = max(b[2] for b in hbx); hy1 = max(b[3] for b in hbx)
    db = [p.bounds for p in dxf_shops]
    dx0 = min(b[0] for b in db); dy0 = min(b[1] for b in db)
    dx1 = max(b[2] for b in db); dy1 = max(b[3] for b in db)
    s0 = ((dx1 - dx0) / (hx1 - hx0) + (dy1 - dy0) / (hy1 - hy0)) / 2
    h_cx = sum(p["cx"] for p in hand_shops) / len(hand_shops)
    h_cy = sum(p["cy"] for p in hand_shops) / len(hand_shops)
    d_cx = sum(p.centroid.x for p in dxf_shops) / len(dxf_shops)
    d_cy = sum(p.centroid.y for p in dxf_shops) / len(dxf_shops)

    def make_tf(rot, flip, s, ox, oy):
        a = math.radians(rot)
        ca, sa = math.cos(a), math.sin(a)

        def tf(x, y):
            px, py = (x, -y) if flip else (x, y)
            return ((px * ca - py * sa) * s + ox, (px * sa + py * ca) * s + oy)
        return tf

    def overlap(rot, flip, s, ox, oy):
        tf = make_tf(rot, flip, s, ox, oy)
        tot = 0.0
        for it in hand_shops:
            x, y = tf(it["cx"], it["cy"])
            best = None
            for dp in dxf_shops:
                d = dp.distance(Point(x, y))
                if best is None or d < best:
                    best = d
            if best > 12000:
                continue
            ring = [tf(px, py) for px, py in it["poly"].exterior.coords]
            try:
                hpol = Polygon(ring).buffer(0)
            except Exception:
                continue
            for dp in dxf_shops:
                if dp.intersects(hpol):
                    tot += dp.intersection(hpol).area
        return tot

    # 阶段1: rot × flip × scale 粗搜, 平移用质心对齐
    trials = []
    for rot in (0, 90, 180, 270):
        for flip in (False, True):
            for k in [x / 100 for x in range(75, 126, 5)]:
                s = s0 * k
                rx, ry = make_tf(rot, flip, 1, 0, 0)(h_cx, h_cy)
                ox, oy = d_cx - rx * s, d_cy - ry * s
                trials.append((overlap(rot, flip, s, ox, oy), rot, flip, s, ox, oy))
    trials.sort(key=lambda t: -t[0])
    best = trials[0]
    if verbose:
        print(f"  粗搜最优重叠 {best[0]/1e6:.0f} ㎡  rot={best[1]} flip={best[2]} scale={best[3]:.1f}")

    # 阶段2: 围绕最优做局部精修 (scale ±3%, 平移 ±12m)
    _, rot, flip, s, ox, oy = best
    for ks in [x / 1000 for x in range(970, 1031, 10)]:
        for ddx in range(-12000, 12001, 4000):
            for ddy in range(-12000, 12001, 4000):
                v = overlap(rot, flip, s * ks, ox + ddx, oy + ddy)
                if v > best[0]:
                    best = (v, rot, flip, s * ks, ox + ddx, oy + ddy)
    v, rot, flip, scale, ox, oy = best
    if verbose:
        print(f"  精修最优重叠 {v/1e6:.0f} ㎡ (店铺总面积 {sum(p.area for p in dxf_shops)/1e6:.0f} ㎡)")
    return rot, flip, scale, ox, oy, v


def align(hand_shops, dxf_shops):
    """网格搜索相似变换 (rot×flip×scale), 目标=手绘店铺质心落入 DXF 店铺面的数量。"""
    import math
    dp = dxf_shops
    best = None
    for rot in (0, 90, 180, 270):
        for flip in (False, True):
            P = []
            for p in hand_shops:
                x, y = (p["cx"], -p["cy"]) if flip else (p["cx"], p["cy"])
                a = math.radians(rot)
                P.append((x * math.cos(a) - y * math.sin(a), x * math.sin(a) + y * math.cos(a)))
            hxs = [q[0] for q in P]; hys = [q[1] for q in P]
            dxs = [p.centroid.x for p in dp]; dys = [p.centroid.y for p in dp]
            hb = (min(hxs), min(hys), max(hxs), max(hys))
            db = (min(dxs), min(dys), max(dxs), max(dys))
            s0 = ((db[2] - db[0]) / (hb[2] - hb[0]) + (db[3] - db[1]) / (hb[3] - hb[1])) / 2
            for k in [x / 100 for x in range(70, 131, 5)]:
                s = s0 * k
                ox = db[0] - hb[0] * s
                oy = db[1] - hb[1] * s
                pts = [Point(x * s + ox, y * s + oy) for x, y in P]
                hit = 0
                resid = []
                for pt in pts:
                    dmin = min(p.distance(pt) for p in dp)
                    if dmin < 2000:
                        hit += 1
                        resid.append(dmin / 1000)
                score = (hit, -sum(resid) / max(len(resid), 1))
                if best is None or score > best[0]:
                    best = (score, rot, flip, s, ox, oy, pts)
    _, rot, flip, scale, ox, oy, pts = best
    return rot, flip, scale, ox, oy, pts


def main():
    dxf_path = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("AX-QL-1F-area_t3-转T3.dxf")
    svg_path = Path(sys.argv[2]) if len(sys.argv) > 2 else Path("L1平面图_未完成.svg")
    out = Path(sys.argv[3]) if len(sys.argv) > 3 else Path("output/hand_vs_dxf.json")
    out.parent.mkdir(parents=True, exist_ok=True)

    hand = load_hand(svg_path)
    bycat = defaultdict(list)
    for it in hand:
        bycat[it["cat"]].append(it)
    print("手绘分类统计:")
    for c, v in sorted(bycat.items(), key=lambda x: -len(x[1])):
        print(f"  {c:14s} {len(v):3d} 个  面积合计 {sum(i['area_mm2'] for i in v)/1e4:8.1f} 万 mm²(纸面)")

    doc = ezdxf.readfile(str(dxf_path))
    dxf_shops = dedupe([p for p in closed_faces(doc, "店铺分区", 1.0)])
    print(f"\nDXF 店铺分区闭合面: {len(dxf_shops)}")

    rot, flip, scale, ox, oy, pts = align(bycat["SHOP"], dxf_shops)
    print(f"\n对齐: rot={rot} flip={flip} scale={scale:.4f} mm纸面→mm实地 平移=({ox:.0f},{oy:.0f})")

    def to_cad(x, y):
        import math
        a = math.radians(rot)
        px, py = (x, -y) if flip else (x, y)
        return ((px * math.cos(a) - py * math.sin(a)) * scale + ox,
                (px * math.sin(a) + py * math.cos(a)) * scale + oy)

    # 残差: 每个手绘店铺质心到最近 DXF 店铺面的距离
    res = sorted(min(p.distance(pt) for p in dxf_shops) / 1000 for pt in pts)
    print(f"店铺质心残差 m: 中位 {res[len(res)//2]:.1f}  P90 {res[int(len(res)*.9)]:.1f}  最大 {res[-1]:.1f}")

    dxf_groups = {
        "FIRE_STAIR": dedupe(closed_faces(doc, "STAIR", 4.0) + closed_faces(doc, "A-STAIR", 4.0)),
        "SHAFT": dedupe(closed_faces(doc, "A-HOLE", 0.5)),
        "LIFT": dedupe(closed_faces(doc, "A-EVTR", 3.0)),
        "DOWN": dedupe(closed_faces(doc, "A-DOWN", 4.0)),
    }
    # T3 文件内含多层平面副本 (B1/5F/结构), 派生面必须裁剪到 L1 店铺分区范围内
    from shapely.geometry import box as shp_box
    zx = [p.bounds[0] for p in dxf_shops] + [p.bounds[2] for p in dxf_shops]
    zy = [p.bounds[1] for p in dxf_shops] + [p.bounds[3] for p in dxf_shops]
    crop = shp_box(min(zx) - 15000, min(zy) - 15000, max(zx) + 15000, max(zy) + 15000)
    print(f"\nL1 裁剪框: {crop.bounds[2]-crop.bounds[0]:.0f} × {crop.bounds[3]-crop.bounds[1]:.0f} m")
    for k in list(dxf_groups):
        before = len(dxf_groups[k])
        dxf_groups[k] = [p for p in dxf_groups[k] if crop.contains(p.centroid)]
        print(f"  {k:11s} {before:4d} → 裁剪后 {len(dxf_groups[k]):4d}")
    print("\nDXF 派生面数量:", {k: len(v) for k, v in dxf_groups.items()})

    report = {"align": {"rot": rot, "flip": flip, "scale": scale, "ox": ox, "oy": oy,
                        "shop_residual_m": {"median": res[len(res)//2], "p90": res[int(len(res)*.9)], "max": res[-1]}},
              "hand_counts": {k: len(v) for k, v in bycat.items()},
              "dxf_face_counts": {k: len(v) for k, v in dxf_groups.items()},
              "match": {}}
    print("\n=== 手绘分类多边形 vs DXF 派生面 (命中=质心落入某面) ===")
    for cat in ("SHOP", "FIRE_STAIR", "SHAFT", "BOH_LOBBY", "P_LOBBY", "ATRIUM", "BOH_CORRIDOR", "BOH_ROOM"):
        items = bycat.get(cat, [])
        if not items:
            continue
        pool = dxf_shops if cat == "SHOP" else (dxf_groups["LIFT"] if cat in ("BOH_LOBBY", "P_LOBBY") else
               dxf_groups["FIRE_STAIR"] if cat == "FIRE_STAIR" else
               dxf_groups["SHAFT"] + dxf_groups["DOWN"] if cat == "SHAFT" else None)
        if pool is None:
            print(f"  {cat:14s} {len(items):3d} 个  → DXF 无对应面来源 (需拓扑推导)")
            report["match"][cat] = {"n": len(items), "hit": 0, "note": "no source"}
            continue
        hit = 0
        dists = []
        for it in items:
            x, y = to_cad(it["cx"], it["cy"])
            pt = Point(x, y)
            dmin = min((p.distance(pt) for p in pool), default=1e9) / 1000
            dists.append(dmin)
            if dmin < 2.5 or any(p.contains(pt) for p in pool):
                hit += 1
        dists.sort()
        print(f"  {cat:14s} {len(items):3d} 个  → DXF 面 {len(pool):3d} 个  命中 {hit}/{len(items)}  "
              f"最近面距离 中位 {dists[len(dists)//2]:.1f} m / P90 {dists[int(len(dists)*.9)]:.1f} m")
        report["match"][cat] = {"n": len(items), "hit": hit, "dxf_faces": len(pool),
                                "dist_median_m": round(dists[len(dists)//2], 1),
                                "dist_p90_m": round(dists[int(len(dists)*.9)], 1)}

    # 墙体拓扑面 (推导通道)
    segs = []
    for e in recursive_decompose(doc.modelspace()):
        if e.dxftype() == "LINE" and ("A-WALL" in e.dxf.layer or "A-STAIR" in e.dxf.layer or "A-EVTR" in e.dxf.layer):
            segs.append(((e.dxf.start.x, e.dxf.start.y), (e.dxf.end.x, e.dxf.end.y)))
    print(f"\n墙/核心筒线段: {len(segs)}")
    report["wall_segments"] = len(segs)

    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print("报告:", out)


if __name__ == "__main__":
    main()
