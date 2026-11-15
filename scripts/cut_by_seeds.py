# -*- coding: utf-8 -*-
"""
种子点 → 自动切出空间轮廓 (方案验证 · 第 3 步)
==============================================
1. 店铺 / 楼梯 / 竖井 / 电梯井: 直接取 CAD 中包含种子点的闭合线
2. 其余(公区/后勤): 建筑轮廓 - 店铺 - 墙柱核心筒, 在门洞处切开 → 若干"块"
   · 块内只有 1 个种子 → 轮廓完全来自 CAD, 零人工
   · 块内有多个种子 → 需要细分, 对比两种方式:
       A 纯自动: 按离种子的距离平分 (Voronoi)
       C 种子+切割线: 切割线从手绘图一次性迁移而来, 之后只维护这些线
3. 与手绘轮廓逐个比对 IoU

用法: python scripts/cut_by_seeds.py
输出: output/cut_by_seeds/ (L1_cutlines.json, regions.json, cut_preview.html)
"""
from __future__ import annotations

import csv
import html
import json
import logging
import math
import re
import sys
import warnings
from collections import Counter, defaultdict
from pathlib import Path

import ezdxf
from ezdxf.disassemble import recursive_decompose
from shapely import STRtree, make_valid, prepare, voronoi_polygons
from shapely.geometry import LineString, MultiPoint, Point, Polygon, box
from shapely.ops import polygonize_full, unary_union

warnings.filterwarnings("ignore")
logging.disable(logging.CRITICAL)
sys.path.insert(0, str(Path(__file__).parent))
from compare_hand_dxf import dedupe, load_hand  # noqa: E402
from derive_front_boh import CORE_KEYS, FIRE_RE, WALL_KEYS, door_width_mm, flatten  # noqa: E402
from seed_points import CAT_CN, CAT_FIX, fit_similarity, load_base  # noqa: E402

WALL_HALF = 100.0       # 墙线膨胀为 200mm 障碍
RAY_MAX = 3000.0        # 门洞向两侧找墙的最大距离
CUT_HALF = 60.0         # 切割线半宽
COL_KEYS = ("COLS", "梯柱", "A-COLUMN", "S-0-WALL", "S-1-COLS")
SEM_RULES = {"FIRE_STAIR": ("STAIR", 4.0), "SHAFT_H": ("A-HOLE", 0.5),
             "SHAFT_D": ("A-DOWN", 4.0), "LIFT": ("A-EVTR", 3.0)}


def polys(g, min_mm2=0.0):
    return [p for p in getattr(g, "geoms", [g])
            if isinstance(p, Polygon) and not p.is_empty and p.area >= min_mm2]


def lines_of(g):
    if g is None or g.is_empty:
        return []
    if g.geom_type == "LineString":
        return [g]
    return [x for gg in getattr(g, "geoms", []) for x in lines_of(gg)]

def load_cad(dxf_path: Path) -> dict:
    doc = ezdxf.readfile(str(dxf_path))
    msp = doc.modelspace()
    walls, cores, cols, gnd, shops = [], [], [], [], []
    sem = defaultdict(list)
    for e in recursive_decompose(msp):
        t = e.dxftype()
        lay = e.dxf.layer
        L = lay.upper()
        pts = flatten(e)
        if not pts or len(pts) < 2:
            continue
        closed = t in ("LWPOLYLINE", "POLYLINE") and (e.closed if t == "LWPOLYLINE" else e.is_closed)
        if closed and len(pts) >= 3:
            if lay == "店铺分区":
                p = Polygon(pts).buffer(0)
                if p.area >= 1e6:
                    shops.append(p)
                continue
            for k, (key, m2) in SEM_RULES.items():
                if key in L:
                    p = Polygon(pts).buffer(0)
                    if p.area >= m2 * 1e6:
                        sem[k].append(p)
        ls = LineString(pts)
        if "GROUND" in L:
            gnd.append(ls)
        elif any(k in L for k in WALL_KEYS):
            walls.append(ls)
        elif any(k in L for k in COL_KEYS):
            cols.append(ls)
        elif any(k in L for k in CORE_KEYS):
            cores.append(ls)
    shops = dedupe(shops)
    shop_u = unary_union(shops)
    sb = shop_u.bounds
    crop = box(sb[0] - 20000, sb[1] - 20000, sb[2] + 20000, sb[3] + 20000)
    prepare(crop)
    walls = [w for w in walls if crop.intersects(w)]
    cores = [c for c in cores if crop.intersects(c)]
    cols = [c for c in cols if crop.intersects(c)]
    gnd = [g for g in gnd if crop.intersects(g)]
    inside = lambda ps: dedupe([p for p in ps if crop.contains(p.centroid)])  # noqa: E731
    sem = {"FIRE_STAIR": inside(sem["FIRE_STAIR"]),
           "SHAFT": inside(sem["SHAFT_H"] + sem["SHAFT_D"]),
           "LIFT": inside(sem["LIFT"])}

    gates = []
    for e in msp:
        if e.dxftype() != "INSERT" or "DorLib" not in e.dxf.name:
            continue
        txt = " ".join((a.dxf.text or "") for a in (e.attribs or [])).strip()
        if crop.contains(Point(e.dxf.insert.x, e.dxf.insert.y)):
            gates.append((e.dxf.insert.x, e.dxf.insert.y, e.dxf.rotation or 0.0, txt,
                          bool(FIRE_RE.match(txt or " "))))

    gpoly, _, _, _ = polygonize_full(unary_union(gnd))
    cov = [g for g in polys(gpoly) if g.area > 0.4 * shop_u.area
           and g.buffer(400).intersection(shop_u).area > 0.95 * shop_u.area]
    if not cov:
        raise SystemExit("建筑轮廓 (A-GROUND) 无法闭合")
    envelope = min(cov, key=lambda p: p.area)

    # 障碍只用"真正分隔空间"的线: 墙 + 建筑外轮廓 + 柱 + 电梯井(实心)。
    # 不用楼梯踏步、电梯轿厢内线、洞口填充线、梁线 —— 它们会把房间内部填死或切碎。
    # 楼梯/竖井外框是"闭合线", 其轮廓本身当墙; 内部踏步/填充不当障碍
    sem_rings = [q.exterior for k in ("FIRE_STAIR", "SHAFT") for p in sem[k] for q in polys(p)]
    obstacle = unary_union(walls + gnd + cols + sem_rings).buffer(WALL_HALF)
    cpoly, _, _, _ = polygonize_full(unary_union(cols))
    solids = [make_valid(g).buffer(0) for g in sem["LIFT"] + [g for g in polys(cpoly) if g.area < 4e6]]
    obstacle = unary_union([obstacle.buffer(0)] + [s for s in solids if not s.is_empty]).buffer(0)
    prepare(obstacle)
    residual = envelope.difference(unary_union([shop_u, obstacle])).buffer(0)
    residual = residual.buffer(-120).buffer(120).buffer(0)
    prepare(residual)

    strips = []
    for x, y, rot, txt, _fire in gates:
        dx, dy = math.cos(math.radians(rot)), math.sin(math.radians(rot))
        nx, ny = -dy, dx
        c = None
        for off in (0, 300, -300, 600, -600, 900, -900, 1200, -1200):
            q = Point(x + nx * off, y + ny * off)
            if residual.contains(q):
                c = q
                break
        if c is None:
            continue
        span = max(door_width_mm(txt) / 2, 200.0)
        for sgn in (1, -1):
            d = 100.0
            while d < RAY_MAX and not obstacle.contains(Point(c.x + dx * sgn * d, c.y + dy * sgn * d)):
                d += 100.0
            span = max(span, min(d - 100.0, RAY_MAX))
        seg = LineString([(c.x - dx * span, c.y - dy * span), (c.x + dx * span, c.y + dy * span)])
        strips.append(seg.buffer(80.0, cap_style=3))
    cut = residual.difference(unary_union(strips)).buffer(0) if strips else residual
    blocks = polys(cut, 2e6)
    print(f"CAD: 墙线 {len(walls)}  核心筒线 {len(cores)}  店铺 {len(shops)}  门 {len(gates)}(切开 {len(strips)})  "
          f"楼梯面 {len(sem['FIRE_STAIR'])}  竖井面 {len(sem['SHAFT'])}  电梯面 {len(sem['LIFT'])}")
    print(f"     建筑轮廓 {envelope.area/1e6:.0f}㎡  公区+后勤剩余空间 {residual.area/1e6:.0f}㎡ → 门洞切开后 {len(blocks)} 块")
    return {"shops": shops, "sem": sem, "blocks": blocks, "envelope": envelope}

def load_seeds(root: Path, hand_path: Path):
    """重算种子 (与 seed_points.py 同法) 并保留手绘轮廓的 CAD 坐标版, 供迁移切割线与比对。"""
    from shapely.ops import polylabel
    hand = [h for h in load_hand(hand_path) if h["cat"] != "ENVELOPE"]
    for h in hand:
        if h["cat"] == "OTHER":
            for cat, rx in CAT_FIX:
                if rx.search(h["label"]):
                    h["cat"] = cat
    with (root / "output/AX-QL-1F-t3/zones_code_draft.csv").open(encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))
    cad_pt = {r["cad_text"]: (float(r["cx_m"]) * 1000, float(r["cy_m"]) * 1000) for r in rows if r["cad_text"]}
    pairs = [((h["cx"], h["cy"]), cad_pt[h["label"]]) for h in hand
             if h["cat"] == "SHOP" and h["label"] in cad_pt]
    to_cad, fit = fit_similarity(pairs)
    seeds = []
    for h in hand:
        p = polylabel(h["poly"], tolerance=max(math.sqrt(h["poly"].area) / 60, 0.01))
        outline = Polygon([to_cad(x, y) for x, y in h["poly"].exterior.coords]).buffer(0)
        seeds.append({"name": h["label"], "cat": h["cat"], "pt": Point(*to_cad(p.x, p.y)), "hand": outline})
    return seeds


def nearest_partition(block: Polygon, groups: dict[str, Polygon]) -> dict[str, Polygon]:
    """把 block 按"离哪个手绘轮廓最近"划分 (轮廓边界加密采样 → Voronoi)。"""
    pts, lab = [], []
    for name, g in groups.items():
        for ring in [p.exterior for p in polys(g)]:
            n = max(int(ring.length / 400), 8)
            for k in range(n):
                q = ring.interpolate(k / n, normalized=True)
                pts.append(q)
                lab.append(name)
    cells = voronoi_polygons(MultiPoint(pts), extend_to=block.buffer(5000))
    tree = STRtree(pts)
    acc = defaultdict(list)
    for c in polys(cells):
        idx = tree.query(c)
        hit = [i for i in idx if c.contains(pts[i]) or c.touches(pts[i])]
        if hit:
            acc[lab[hit[0]]].append(c)
    out = {}
    for name in groups:
        # 手绘轮廓内部的部分优先归自己 (防止细长空间被邻居的边界点"抢走")
        own = clean(clean(groups[name]).intersection(block))
        part = clean(unary_union([clean(c) for c in acc.get(name, [])])).intersection(block)
        out[name] = clean(unary_union([own, clean(part)]))
    # 去重叠: 按手绘面积从小到大占位
    taken = Polygon()
    for name in sorted(out, key=lambda k: groups[k].area):
        out[name] = clean(out[name].difference(taken))
        taken = clean(unary_union([taken, out[name]]))
    return out


def clean(g):
    """修复自相交/悬空洞, 只保留面。"""
    if g is None or g.is_empty:
        return Polygon()
    g = make_valid(g)
    ps = [p.buffer(0) for p in polys(g) if p.area > 1]
    return unary_union(ps) if ps else Polygon()


def derive_cutlines(block: Polygon, parts: dict[str, Polygon]) -> list[tuple[LineString, str, str]]:
    """相邻两部分的公共边界 = 切割线 (化简 + 两端外延以确保切透到墙)。"""
    edge = block.boundary.buffer(250)
    lines = []
    names = [n for n in parts if not parts[n].is_empty]
    for i in range(len(names)):
        for j in range(i + 1, len(names)):
            a, b = parts[names[i]], parts[names[j]]
            if a.distance(b) > 1:
                continue
            seg = a.boundary.intersection(b.buffer(5))
            for ln in lines_of(seg):
                for piece in lines_of(ln.difference(edge)):
                    if piece.length >= 400:
                        lines.append((extend(piece.simplify(250), 800), names[i], names[j]))
    return lines


def extend(ln: LineString, d: float) -> LineString:
    c = list(ln.coords)
    if len(c) < 2:
        return ln
    (x0, y0), (x1, y1) = c[0], c[1]
    (xa, ya), (xb, yb) = c[-2], c[-1]
    l0 = math.hypot(x1 - x0, y1 - y0) or 1
    l1 = math.hypot(xb - xa, yb - ya) or 1
    c[0] = (x0 - (x1 - x0) / l0 * d, y0 - (y1 - y0) / l0 * d)
    c[-1] = (xb + (xb - xa) / l1 * d, yb + (yb - ya) / l1 * d)
    return LineString(c)


def split_by_lines(block: Polygon, lines: list[LineString], seeds_here: list[dict]):
    """方式 C: 用切割线切开 block, 每片看落了哪个种子; 无种子的碎片并给相邻最长边的一方。"""
    lines = [t[0] if isinstance(t, tuple) else t for t in lines]
    pieces = polys(block.difference(unary_union([l.buffer(CUT_HALF, cap_style=2) for l in lines])).buffer(0)
                   if lines else block, 0.05e6)
    owner, orphan = {}, []
    for i, p in enumerate(pieces):
        names = {s["name"] for s in seeds_here if p.contains(s["pt"])}
        if len(names) == 1:
            owner[i] = names.pop()
        elif len(names) > 1:
            owner[i] = "|".join(sorted(names))   # 冲突: 缺切割线
        else:
            orphan.append(i)
    for _ in range(3):
        for i in list(orphan):
            best, bl = None, 0
            for j, nm in owner.items():
                sh = pieces[i].buffer(CUT_HALF * 2 + 20).intersection(pieces[j]).area
                if sh > bl:
                    best, bl = nm, sh
            if best:
                owner[i] = best
                orphan.remove(i)
    res = defaultdict(list)
    for i, nm in owner.items():
        res[nm].append(pieces[i].buffer(CUT_HALF + 10, join_style=2))
    out = {nm: unary_union(ps).intersection(block).buffer(0) for nm, ps in res.items()}
    return out, [pieces[i] for i in orphan]


def voronoi_split(block: Polygon, seeds_here: list[dict]) -> dict[str, Polygon]:
    """方式 A: 纯按种子点距离平分, 无任何人工数据。"""
    cells = voronoi_polygons(MultiPoint([s["pt"] for s in seeds_here]), extend_to=block.buffer(5000))
    acc = defaultdict(list)
    for c in polys(cells):
        for s in seeds_here:
            if c.contains(s["pt"]):
                acc[s["name"]].append(c.intersection(block))
                break
    return {nm: unary_union(ps).buffer(0) for nm, ps in acc.items()}

def iou(a, b):
    if a is None or b is None or a.is_empty or b.is_empty:
        return 0.0
    u = a.union(b).area
    return a.intersection(b).area / u if u else 0.0


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    root = Path(__file__).resolve().parent.parent
    out = root / "output" / "cut_by_seeds"
    out.mkdir(parents=True, exist_ok=True)
    cad = load_cad(root / "AX-QL-1F-area_t3-转T3.dxf")
    seeds = load_seeds(root, root / "L1平面图_未完成.svg")
    print(f"种子: {len(seeds)} 个")

    # 同名多块 (如"后勤通道东NL128至NL135" 3 块) 视为同一管理单元
    by_name = defaultdict(list)
    for s in seeds:
        by_name[s["name"]].append(s)
    hand_of = {n: unary_union([s["hand"] for s in ss]).buffer(0) for n, ss in by_name.items()}
    cat_of = {n: ss[0]["cat"] for n, ss in by_name.items()}

    result = {}        # name → {"C": poly, "A": poly, "src": 来源说明}
    used = set()

    # 1) 语义面: 店铺 / 楼梯 / 竖井 / 货梯 直接取 CAD 闭合线
    sem_pool = {"SHOP": cad["shops"], "FIRE_STAIR": cad["sem"]["FIRE_STAIR"],
                "SHAFT": cad["sem"]["SHAFT"] + cad["sem"]["LIFT"], "BOH_LOBBY": cad["sem"]["LIFT"]}
    for n, ss in by_name.items():
        pool = sem_pool.get(cat_of[n])
        if not pool:
            continue
        hits = [p for p in pool for s in ss if p.contains(s["pt"])]
        if hits and all(any(p.contains(s["pt"]) for p in hits) for s in ss):
            g = unary_union(hits).buffer(0)
            result[n] = {"C": g, "A": g, "src": "CAD 闭合线直接取用", "auto": True}
            used.add(n)

    # 2) 剩余空间块: 一块一种子 → 直接取; 一块多种子 → A/C 两种方式细分
    cutlines, conflicts, orphan_area = [], [], 0.0
    block_info = []
    for bi, blk in enumerate(cad["blocks"]):
        here = [s for s in seeds if s["name"] not in used and blk.contains(s["pt"])]
        names = sorted({s["name"] for s in here})
        block_info.append({"id": bi, "m2": round(blk.area / 1e6, 1), "seeds": names})
        if not names:
            orphan_area += blk.area
            continue
        if len(names) == 1:
            n = names[0]
            prev = result.get(n)
            g = blk if prev is None else unary_union([prev["C"], blk])
            result[n] = {"C": g, "A": g, "src": "墙/门围合, 块内唯一种子", "auto": True}
            continue
        groups = {n: hand_of[n] for n in names}
        parts = nearest_partition(blk, groups)
        lines = derive_cutlines(blk, parts)
        cutlines += [(ln, a, b, bi) for ln, a, b in lines]
        c_res, orphans = split_by_lines(blk, lines, here)
        a_res = voronoi_split(blk, here)
        # 切割线没切透 → 同一片里有多个种子: 记为冲突, 该片内退回按距离平分, 保证每个单元都有轮廓
        for nm in [k for k in c_res if "|" in k]:
            g = c_res.pop(nm)
            conflicts.append({"block": bi, "names": nm.split("|"), "m2": round(g.area / 1e6, 1)})
            for sub, sg in voronoi_split(g, [s for s in here if s["name"] in nm.split("|")]).items():
                c_res[sub] = clean(unary_union([c_res.get(sub, Polygon()), sg]))
        for nm, g in c_res.items():
            prev = result.get(nm)
            result[nm] = {"C": g if prev is None else unary_union([prev["C"], g]),
                          "A": a_res.get(nm, Polygon()) if prev is None else unary_union([prev["A"], a_res.get(nm, Polygon())]),
                          "src": f"块内 {len(names)} 个种子, 需切割线", "auto": False}
        for nm in names:
            result.setdefault(nm, {"C": Polygon(), "A": a_res.get(nm, Polygon()),
                                   "src": f"块内 {len(names)} 个种子, 切割后未分到", "auto": False})

    # 3) 比对
    rows = []
    for n in by_name:
        r = result.get(n)
        h = hand_of[n]
        rows.append({"name": n, "cat": cat_of[n], "cat_cn": CAT_CN.get(cat_of[n], cat_of[n]),
                     "src": r["src"] if r else "未生成 (种子不在任何可切分空间内)",
                     "auto": bool(r and r["auto"]),
                     "hand_m2": round(h.area / 1e6, 1),
                     "c_m2": round(r["C"].area / 1e6, 1) if r else 0,
                     "iou_c": round(iou(r["C"], h), 3) if r else 0,
                     "iou_a": round(iou(r["A"], h), 3) if r else 0})
    write_report(out, cad, seeds, by_name, hand_of, result, rows, cutlines, conflicts, block_info, orphan_area)

CAT_COLOR = {"SHOP": "#f0a63c", "PUBLIC": "#4aa3ff", "ATRIUM": "#3ddcc0", "P_LOBBY": "#9b8cff",
             "BOH_LOBBY": "#2f6cf8", "SHAFT": "#f820cf", "FIRE_STAIR": "#ff5a5a",
             "BOH_CORRIDOR": "#9aa4ad", "BOH_ROOM": "#e6e04a", "OTHER": "#888"}


def write_report(out, cad, seeds, by_name, hand_of, result, rows, cutlines, conflicts, block_info, orphan_area):
    root = out.parent.parent
    rep = json.loads((root / "output/AX-QL-1F-t3/convert_report.json").read_text(encoding="utf-8"))
    bx0, _, _, by1 = rep["crop_bbox_mm"]
    sx = lambda x: (x - bx0) / 1000  # noqa: E731
    sy = lambda y: (by1 - y) / 1000  # noqa: E731

    def d_poly(g):
        s = []
        for p in polys(g):
            for ring in [p.exterior] + list(p.interiors):
                s.append("M" + " L".join(f"{sx(x):.2f} {sy(y):.2f}" for x, y in ring.coords) + "Z")
        return " ".join(s)

    def d_line(ln):
        return "M" + " L".join(f"{sx(x):.2f} {sy(y):.2f}" for x, y in ln.coords)

    # --- 切割线文件 (以后人工维护的就是它 + 种子文件) ---
    (out / "L1_cutlines.json").write_text(json.dumps({
        "level": "L1", "coord": "CAD mm", "note": "从手绘图一次性迁移; 每条线分开两个相邻管理单元",
        "lines": [{"id": f"CUT-{i+1:03d}", "between": [a, b], "block": bi,
                   "length_m": round(ln.length / 1000, 1),
                   "coords": [[round(x, 1), round(y, 1)] for x, y in ln.coords]}
                  for i, (ln, a, b, bi) in enumerate(cutlines)]}, ensure_ascii=False, indent=1), encoding="utf-8")
    (out / "regions.json").write_text(json.dumps(
        {"rows": rows, "conflicts": conflicts, "blocks": block_info,
         "unseeded_block_m2": round(orphan_area / 1e6, 1)}, ensure_ascii=False, indent=1), encoding="utf-8")

    # --- 控制台汇总 ---
    by_src = Counter(r["src"].split(",")[0] for r in rows)
    print(f"\n生成结果 ({len(rows)} 个管理单元):")
    for k, v in by_src.most_common():
        print(f"  {v:3d}  {k}")
    print(f"切割线 {len(cutlines)} 条, 冲突 {len(conflicts)} 处, 无种子空白块 {orphan_area/1e6:.0f}㎡")
    for cat in sorted({r["cat_cn"] for r in rows}):
        rs = [r for r in rows if r["cat_cn"] == cat]
        med = lambda k: sorted(r[k] for r in rs)[len(rs) // 2]  # noqa: E731
        print(f"  {cat:8s} n={len(rs):3d}  IoU中位 C(种子+切割线) {med('iou_c'):.2f}  A(纯自动) {med('iou_a'):.2f}  "
              f"零人工 {sum(r['auto'] for r in rs)}")

    # --- 预览 HTML ---
    base_txt, _, _, viewbox = load_base(root / "L1_base.svg")
    inner = re.sub(r"^.*?<svg[^>]*>", "", base_txt, count=1, flags=re.S)
    inner = re.sub(r"</svg>\s*$", "", inner)
    inner = re.sub(r'<g id="layer-zones".*?</g>', "", inner, flags=re.S)
    inner = re.sub(r'<g id="layer-labels".*?</g>', "", inner, flags=re.S)
    reg_c, reg_a, hand, dots = [], [], [], []
    for i, r in enumerate(rows):
        n, col = r["name"], CAT_COLOR.get(r["cat"], "#888")
        res = result.get(n)
        if res:
            reg_c.append(f'<path class="rg" data-i="{i}" fill="{col}" stroke="{col}" d="{d_poly(res["C"])}"/>')
            reg_a.append(f'<path class="rg" data-i="{i}" fill="{col}" stroke="{col}" d="{d_poly(res["A"])}"/>')
        hand.append(f'<path class="hd" d="{d_poly(hand_of[n])}"/>')
        for s in by_name[n]:
            dots.append(f'<circle class="sd" cx="{sx(s["pt"].x):.2f}" cy="{sy(s["pt"].y):.2f}" r=".6"/>')
    cuts = "".join(f'<path class="ct" d="{d_line(ln)}"><title>{html.escape(a)} | {html.escape(b)}</title></path>'
                   for ln, a, b, _ in cutlines)
    order = sorted(range(len(rows)), key=lambda i: (rows[i]["auto"], rows[i]["iou_c"]))
    trs = "".join(
        f'<tr data-i="{i}"><td>{html.escape(rows[i]["name"])}</td><td>{rows[i]["cat_cn"]}</td>'
        f'<td>{"自动" if rows[i]["auto"] else "切割线"}</td><td>{rows[i]["iou_c"]:.2f}</td>'
        f'<td>{rows[i]["iou_a"]:.2f}</td><td>{rows[i]["hand_m2"]}/{rows[i]["c_m2"]}</td></tr>' for i in order)
    stats = {"rows": len(rows), "auto": sum(r["auto"] for r in rows), "ncuts": len(cutlines),
             "conflicts": len(conflicts), "orphan": round(orphan_area / 1e6)}
    page = PAGE
    for k, v in {"viewbox": viewbox, "inner": inner, "reg_c": "".join(reg_c), "reg_a": "".join(reg_a),
                 "hand": "".join(hand), "cuts": cuts, "dots": "".join(dots), "trs": trs,
                 "rows": json.dumps(rows, ensure_ascii=False), **{k: str(v) for k, v in stats.items()}}.items():
        page = page.replace("@@" + k + "@@", v)
    (out / "cut_preview.html").write_text(page, encoding="utf-8")
    print(f"\n输出: {out / 'cut_preview.html'}\n      {out / 'L1_cutlines.json'}\n      {out / 'regions.json'}")

PAGE = """<!doctype html><html lang="zh"><head><meta charset="utf-8"><title>L1 种子点自动切分验证</title>
<style>
body{margin:0;font:13px 'Microsoft YaHei',sans-serif;background:#0b1420;color:#cfe3f0;display:flex;height:100vh}
#map{flex:1;overflow:hidden} #map svg{width:100%;height:100%;cursor:grab}
#side{width:470px;overflow:auto;border-left:1px solid #22384d;padding:10px}
h3{margin:6px 0} label{display:block;margin:2px 0} .k{color:#ffd166;font-weight:bold}
table{border-collapse:collapse;width:100%;font-size:12px} th{text-align:left;color:#8aa}
td{border-bottom:1px solid #1d3042;padding:3px} tr:hover{background:#16283a;cursor:pointer}
.rg{fill-opacity:.38;stroke-width:.1} .rg.hl{fill-opacity:.75;stroke:#fff;stroke-width:.3}
.hd{fill:none;stroke:#fff;stroke-width:.14;stroke-dasharray:.6 .35;pointer-events:none}
.ct{fill:none;stroke:#ff3bd4;stroke-width:.35} .sd{fill:#fff;stroke:#0b1420;stroke-width:.15}
body.modeA #gC,body:not(.modeA) #gA{display:none}
body.nohand #gH,body.nocut #gK,body.nodot #gS{display:none}
#info{background:#122233;padding:8px;border-radius:4px;min-height:40px;white-space:pre-wrap}
</style></head><body>
<div id="map"><svg id="sv" xmlns="http://www.w3.org/2000/svg" viewBox="@@viewbox@@">@@inner@@
<g id="gC">@@reg_c@@</g><g id="gA">@@reg_a@@</g><g id="gH">@@hand@@</g><g id="gK">@@cuts@@</g><g id="gS">@@dots@@</g></svg></div>
<div id="side">
<h3>种子点 → 自动切分轮廓</h3>
<p>彩色块 = 脚本根据 <b>CAD 墙线 + 门洞 + 种子点</b> 生成的轮廓；白虚线 = 你手绘的轮廓（对照用）；粉色线 = 切割线。</p>
<p>管理单元 <span class="k">@@rows@@</span> 个，其中 <span class="k">@@auto@@</span> 个完全由 CAD 自动得出（零人工）；
其余靠 <span class="k">@@ncuts@@</span> 条切割线细分；冲突 @@conflicts@@ 处；没有种子的空白空间 @@orphan@@ ㎡。</p>
<label><input type="radio" name="m" checked onchange="document.body.classList.remove('modeA')"> 方式 C：种子 + 切割线</label>
<label><input type="radio" name="m" onchange="document.body.classList.add('modeA')"> 方式 A：纯自动（按种子距离平分，无切割线）</label>
<label><input type="checkbox" checked onchange="document.body.classList.toggle('nohand',!this.checked)"> 手绘轮廓</label>
<label><input type="checkbox" checked onchange="document.body.classList.toggle('nocut',!this.checked)"> 切割线</label>
<label><input type="checkbox" checked onchange="document.body.classList.toggle('nodot',!this.checked)"> 种子点</label>
<p style="color:#8aa">滚轮缩放 · 拖动平移 · 点色块或表格行看详情。IoU = 与手绘轮廓的重合度（1 = 完全一致）</p>
<div id="info">点击一个区域…</div>
<table><tr><th>名称</th><th>类别</th><th>来源</th><th>IoU C</th><th>IoU A</th><th>手绘/生成㎡</th></tr>@@trs@@</table>
</div>
<script>
const R=@@rows@@;const sv=document.getElementById('sv');const vb=sv.viewBox.baseVal;
sv.addEventListener('wheel',e=>{e.preventDefault();const k=e.deltaY>0?1.15:1/1.15,r=sv.getBoundingClientRect();
 const mx=vb.x+(e.clientX-r.left)/r.width*vb.width,my=vb.y+(e.clientY-r.top)/r.height*vb.height;
 vb.x=mx-(mx-vb.x)*k;vb.y=my-(my-vb.y)*k;vb.width*=k;vb.height*=k;},{passive:false});
let drag=null;sv.onmousedown=e=>drag=[e.clientX,e.clientY];window.onmouseup=()=>drag=null;
window.onmousemove=e=>{if(!drag)return;const r=sv.getBoundingClientRect();vb.x-=(e.clientX-drag[0])/r.width*vb.width;
 vb.y-=(e.clientY-drag[1])/r.height*vb.height;drag=[e.clientX,e.clientY];};
function show(i,zoom){const r=R[i];document.querySelectorAll('.rg.hl').forEach(x=>x.classList.remove('hl'));
 const els=document.querySelectorAll('.rg[data-i="'+i+'"]');els.forEach(x=>x.classList.add('hl'));
 document.getElementById('info').textContent=`${r.name} [${r.cat_cn}]\\n来源: ${r.src}\\n手绘 ${r.hand_m2}㎡ / 生成 ${r.c_m2}㎡\\n重合度 IoU: 方式C ${r.iou_c}  方式A ${r.iou_a}`;
 if(zoom){const vis=[...els].find(x=>x.getBBox().width>0);if(!vis)return;const b=vis.getBBox();const s=Math.max(b.width,b.height)*2.2+8;
  vb.width=s;vb.height=s*sv.clientHeight/sv.clientWidth;vb.x=b.x+b.width/2-vb.width/2;vb.y=b.y+b.height/2-vb.height/2;}}
document.querySelectorAll('.rg').forEach(p=>p.onclick=()=>show(+p.dataset.i,false));
document.querySelectorAll('tr[data-i]').forEach(t=>t.onclick=()=>show(+t.dataset.i,true));
</script></body></html>"""


if __name__ == "__main__":
    main()
