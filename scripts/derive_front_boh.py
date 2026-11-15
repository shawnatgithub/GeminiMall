# -*- coding: utf-8 -*-
"""前场 / 后勤自动分区（防火门阻断法）

规则（与人工判断一致）:
  1. 宽通道 = 面客区域(前场)主体, 作为种子
  2. 从宽通道通往窄通道的第一个防火门 = 前场-后勤分界线
  3. 例外: 面客区域通往卫生间的通道, 无论有无防火门都算前场

做法: 建筑轮廓 - 店铺 - 墙/柱/核心筒 = 剩余空间; 用每个防火门处沿门扇方向
      向两侧延伸到墙, 生成"门洞隔断条", 从剩余空间减去 → 得到区域块图;
      区域块之间的邻接只发生在门洞上, 因此图边自带"是否防火门"属性;
      从宽块做 BFS, 跨越"宽→窄的防火门"即判为后勤, 卫生间例外。

用法: python scripts/derive_front_boh.py
"""
from __future__ import annotations

import json
import logging
import math
import re
import warnings
import collections
from pathlib import Path

import ezdxf
from ezdxf.disassemble import recursive_decompose
from ezdxf.path import make_path
from shapely.geometry import LineString, Point, Polygon
from shapely.ops import polygonize_full, unary_union

warnings.filterwarnings("ignore")
logging.disable(logging.WARNING)

SRC = Path("AX-QL-1F-area_t3-转T3.dxf")
OUT = Path("output/front_boh")
OUT.mkdir(parents=True, exist_ok=True)

WALL_HALF_M = 0.10          # 墙线膨胀成 200mm 厚障碍
WIDE_MIN_M = 4.5            # 估算宽度 ≥ 该值视为宽通道(面客)
BOH_TYP_M = 3.0             # 后勤通道典型宽度, 仅用于报告
RAY_MAX_M = 3.0             # 门洞延伸找墙的最大距离
RESTROOM_REACH_M = 16.0     # 门后区域内, 距卫生间该范围内的通道算前场

WALL_KEYS = ("A-WALL", "INTERNAL WALL", "220 ", "A-HDRL", "S-0-WALL", "RFA-P-砼墙",
             "WALL", "A-DETL-METAL")
CORE_KEYS = ("A-EVTR", "A-STAIR", "A-LATRINE", "A-HOLE", "COLS", "梯柱", "S-0-",
             "A-COLUMN", "STAIR")
SHOP_LAYER = "店铺分区"
FIRE_RE = re.compile(r"^(FM|TLM)")


def flatten(e, tol=20.0):
    t = e.dxftype()
    try:
        if t == "LINE":
            return [(e.dxf.start.x, e.dxf.start.y), (e.dxf.end.x, e.dxf.end.y)]
        if t in ("LWPOLYLINE", "POLYLINE", "ARC", "CIRCLE", "ELLIPSE", "SPLINE"):
            return [(p.x, p.y) for p in make_path(e).flattening(tol)]
    except Exception:
        return None
    return None


def door_width_mm(text: str) -> int:
    """FM甲2223 / M1822 / FM?1220(22) → 洞口宽 mm (前两位数字×100)。"""
    digits = re.sub(r"[^0-9]", "", text or "")
    for i in range(0, max(0, len(digits) - 1)):
        w = int(digits[i:i + 2]) * 100
        if 600 <= w <= 4500:
            return w
    return 1000


def main() -> None:
    doc = ezdxf.readfile(str(SRC))
    msp = doc.modelspace()

    walls, cores, shops, gnd, latrine = [], [], [], [], []
    for e in recursive_decompose(msp):
        L = e.dxf.layer.upper()
        if "LATRINE" in L:
            pts = flatten(e, 10.0)
            if pts:
                latrine.extend(pts)
        if e.dxftype() == "INSERT" and "DorLib" in e.dxf.name:
            continue
        pts = flatten(e)
        if not pts or len(pts) < 2:
            continue
        if e.dxf.layer == SHOP_LAYER and getattr(e, "closed", False):
            p = Polygon(flatten(e, 5.0) or []).buffer(0)
            if p.area > 1e6:
                shops.append(p)
            continue
        if "GROUND" in L:
            gnd.append(LineString(pts))
            continue
        if any(k in L for k in WALL_KEYS):
            walls.append(LineString(pts))
        elif any(k in L for k in CORE_KEYS):
            cores.append(LineString(pts))

    # 门: 位置 + 旋转 + 编号(是否防火门/洞口宽)
    gates_raw = []
    for e in msp:
        if e.dxftype() != "INSERT" or "DorLib" not in e.dxf.name:
            continue
        txt = " ".join((a.dxf.text or "") for a in (e.attribs or []))
        gates_raw.append((e.dxf.insert.x, e.dxf.insert.y, e.dxf.rotation or 0.0,
                          txt.strip(), bool(FIRE_RE.match(txt.strip() or " "))))

    wall_net = unary_union(walls + cores + gnd)
    print(f"采集: 墙线{len(walls)} 核筒线{len(cores)} 店铺{len(shops)} 轮廓线{len(gnd)} "
          f"卫生间点{len(latrine)} 门{len(gates_raw)}")
    obstacle = wall_net.buffer(WALL_HALF_M * 1000)

    # 轮廓: A-GROUND 成面; 若未严格闭合则用"几乎包住全部店铺"的最大面兜底
    shop_u = unary_union(shops)
    gpoly, _, _, _ = polygonize_full(unary_union(gnd))
    gf = [g for g in gpoly.geoms if isinstance(g, Polygon)]
    shop_cov = [g for g in gf if g.area > 0.4 * shop_u.area
                and g.buffer(400).intersection(shop_u).area > 0.95 * shop_u.area]
    envelope = min(shop_cov, key=lambda p: p.area) if shop_cov else None
    if envelope is None:
        raise SystemExit(
            f"轮廓不可恢复: ground={len(gnd)} faces={len(gf)} cov={len(shop_cov)} "
            + str([(round(g.length / 1000, 1), g.is_ring, [round(v / 1000, 1) for v in g.bounds])
                   for g in gnd]))

    # 核心筒成面, 加强障碍
    cpoly, _, _, _ = polygonize_full(unary_union(cores))
    core_faces = [g for g in cpoly.geoms if isinstance(g, Polygon) and 0.3e6 < g.area < 400e6]
    obstacle = unary_union([obstacle, unary_union(core_faces)]) if core_faces else obstacle

    residual = envelope.difference(unary_union([shop_u, obstacle])).buffer(0)
    residual = residual.buffer(-120).buffer(120).buffer(0)     # 清理墙缝毛刺
    comps0 = [g for g in getattr(residual, "geoms", [residual]) if g.area > 3e6]
    res_union = unary_union(comps0)

    # 门洞隔断条: 先沿门扇法线把中心吸附到洞口(剩余空间内), 再沿门扇方向向两侧延伸到墙
    gates = []
    for x, y, rot, txt, is_fire in gates_raw:
        dx, dy = math.cos(math.radians(rot)), math.sin(math.radians(rot))
        nx, ny = -dy, dx
        r = door_width_mm(txt)
        cx = cy = None
        for off in (0, 300, -300, 600, -600, 900, -900, 1200, -1200):
            px, py = x + nx * off, y + ny * off
            if res_union.contains(Point(px, py)):
                cx, cy = px, py
                break
            if cx is None and res_union.distance(Point(px, py)) * 1000 <= 1500:
                cx, cy = px, py      # 兜底: 落在洞口附近
        if cx is None:
            continue
        span = max(r / 2, 200.0)
        for sgn in (1, -1):
            d = 100.0
            while d < RAY_MAX_M * 1000:
                if obstacle.contains(Point(cx + dx * sgn * d, cy + dy * sgn * d)):
                    break
                d += 100.0
            span = max(span, min(d - 100.0, RAY_MAX_M * 1000))
        seg = LineString([(cx - dx * span, cy - dy * span), (cx + dx * span, cy + dy * span)])
        gates.append({"fire": is_fire, "text": txt, "w_mm": r, "x": cx, "y": cy,
                      "poly": seg.buffer(80.0, cap_style=3).buffer(0)})
    gate_polys = [g for g in gates if res_union.intersects(g["poly"])]

    cut = residual.difference(unary_union([g["poly"] for g in gate_polys])).buffer(0)
    blocks = [b for b in getattr(cut, "geoms", [cut]) if isinstance(b, Polygon) and b.area > 3e6]

    def width_est(p):
        q = p.buffer(200).buffer(-200)          # 平滑后周长更接近真实通道宽
        return 2.0 * q.area / q.length / 1000 if q.length else 0.0

    wmap = {i: width_est(b) for i, b in enumerate(blocks)}

    # 邻接: 两条块之间距离 <0.6m 视为被某个洞口/墙分隔, 用中点落在哪个门条判定是否为门
    from shapely.ops import nearest_points
    from shapely.strtree import STRtree

    gate_tree = STRtree([g["poly"] for g in gate_polys]) if gate_polys else None
    adj = {i: {} for i in range(len(blocks))}
    touched = {}
    btree = STRtree(blocks)
    pairs = set()
    for i, b in enumerate(blocks):
        for j in btree.query(b.buffer(600)):
            j = int(j)
            if j <= i:
                continue
            pairs.add((i, j))
    for gi, g in enumerate(gate_polys):
        hits = [i for i, b in enumerate(blocks) if b.intersects(g["poly"])]
        for a in hits:
            for b2 in hits:
                if a != b2:
                    prev = adj[a].get(b2)
                    if prev is None or (g["fire"] and not prev["fire"]):
                        adj[a][b2] = {"fire": g["fire"], "gi": gi}
                        touched.setdefault(a, []).append(gi)

    for i, j in pairs:
        d = blocks[i].distance(blocks[j])
        if d > 600:
            continue
        p1, p2 = nearest_points(blocks[i], blocks[j])
        link = LineString([p1, p2])
        mid = Point((p1.x + p2.x) / 2, (p1.y + p2.y) / 2)
        gi = None
        if gate_tree is not None:
            cand = [int(k) for k in gate_tree.query(mid.buffer(400))]
            cand = [k for k in cand if gate_polys[k]["poly"].intersects(link)]
            if cand:
                gi = min(cand, key=lambda k: gate_polys[k]["poly"].distance(mid))
        if gi is not None:
            fire = gate_polys[gi]["fire"]
            prev = adj[i].get(j)
            if prev is None or (fire and not prev["fire"]):
                adj[i][j] = {"fire": fire, "gi": gi}
                adj[j][i] = {"fire": fire, "gi": gi}
            for a, b2 in ((i, j), (j, i)):
                if gi not in touched.setdefault(a, []):
                    touched[a].append(gi)
    gate_eff = collections.Counter()
    for gi in range(len(gate_polys)):
        n = sum(1 for i in adj for e in adj[i].values() if e["gi"] == gi) // 2
        gate_eff[(min(n, 3), gate_polys[gi]["fire"])] += 1

    # 卫生间聚类: A-LATRINE 几何 + 可选人工补充 output/front_boh/restrooms.csv (x_m,y_m)
    clusters = []
    if latrine:
        lp = unary_union([Point(p).buffer(1500) for p in latrine]).buffer(0)
        clusters = list(getattr(lp, "geoms", [lp]))
    extra = OUT / "restrooms.csv"
    if extra.exists():
        for line in extra.read_text(encoding="utf-8").splitlines()[1:]:
            parts = line.split(",")
            if len(parts) >= 2:
                clusters.append(Point(float(parts[0]) * 1000, float(parts[1]) * 1000))
    if clusters:
        merged = unary_union([c.buffer(1500) for c in clusters]).buffer(0)
        clusters = list(getattr(merged, "geoms", [merged]))

    def near_restroom(p):
        if not clusters:
            return None
        return min(clusters, key=lambda c: c.distance(p.centroid))

    # 前场 = 从宽通道出发, 不经过任何防火门可达的区域(普通门可通行)。
    # 分界门 = 一侧在前场的防火门 —— 即"从宽通道走出去遇到的第一道防火门"。
    adj_open = {i: {j: v for j, v in adj[i].items() if not v["fire"]}
                for i in range(len(blocks))}
    seeds = [i for i, w in wmap.items() if w >= WIDE_MIN_M]
    front_set = set(seeds)
    stack = list(seeds)
    while stack:
        cur = stack.pop()
        for nb in adj_open[cur]:
            if nb not in front_set:
                front_set.add(nb)
                stack.append(nb)
    fire_all = {gi for i in adj for e in adj[i].values() if e["fire"] for gi in [e["gi"]]}
    boundary_gi = {gi for gi in fire_all
                   if any(e["gi"] == gi and (i in front_set or j in front_set)
                          for i in adj for j, e in adj[i].items())}

    def network_reach(src, limit):
        d = {src: 0.0}
        q = [src]
        while q:
            cur = q.pop(0)
            if d[cur] >= limit:
                continue
            for nb in adj[cur]:
                nd = d[cur] + math.dist(blocks[cur].centroid.coords[0],
                                        blocks[nb].centroid.coords[0]) / 1000
                if nb not in d or nd < d[nb]:
                    d[nb] = nd
                    q.append(nb)
        return d

    # 例外: 通往卫生间的后勤通道(距前场 ≤ RESTROOM_REACH_M 且近卫生间) 回判前场
    exception = {}
    for i, b in enumerate(blocks):
        if i in front_set or not adj[i]:
            continue
        c = near_restroom(b)
        if c is None or c.distance(b.centroid) / 1000 > 20:
            continue
        if any(nb in front_set for nb in network_reach(i, RESTROOM_REACH_M)):
            exception[i] = "卫生间通道"

    kclass = {}
    for i in range(len(blocks)):
        if i in exception:
            kclass[i] = "EXCEPTION"
        elif i in front_set:
            kclass[i] = "FRONT"
        elif boundary_gi & {e["gi"] for e in adj[i].values()}:
            kclass[i] = "BOH"
        elif adj[i]:
            kclass[i] = "BOH"
        else:
            kclass[i] = "UNREACHED"
    front = [i for i, c in kclass.items() if c in ("FRONT", "EXCEPTION")]
    boh = [i for i, c in kclass.items() if c == "BOH"]
    unreachable = [i for i, c in kclass.items() if c == "UNREACHED"]
    exception = {i: t for i, t in exception.items() if kclass.get(i) == "EXCEPTION"}

    eb0 = envelope.bounds
    front_area = sum(blocks[i].area for i in front) / 1e6
    boh_area = sum(blocks[i].area for i in boh) / 1e6

    # 前场范围内的空洞(中庭/采光顶/电梯厅被当作障碍抠掉的部分), 供确认是否应并回前场
    front_holes = []
    for i in front:
        for ring in blocks[i].interiors:
            h = Polygon(ring)
            if h.area > 20e6:
                front_holes.append({"m2": round(h.area / 1e6, 1),
                                    "e_m": round((h.centroid.x - eb0[0]) / 1000, 1),
                                    "n_m": round((eb0[3] - h.centroid.y) / 1000, 1)})

    # 前后勤分界门清单 = 需要门禁/卷帘联动/开业检查的位置
    boundary = []
    for gi in sorted(boundary_gi):
        g = gate_polys[gi]
        sides = sorted({kclass[i] for i in adj if gi in [e["gi"] for e in adj[i].values()]})
        boundary.append({"gi": gi, "door": g["text"], "width_mm": g["w_mm"],
                         "x_m": round(g["x"] / 1000, 2), "y_m": round(g["y"] / 1000, 2),
                         "e_m": round((g["x"] - eb0[0]) / 1000, 1),
                         "n_m": round((eb0[3] - g["y"]) / 1000, 1),
                         "sides": sides})
    report_tail = {"boundary_door_count": len(boundary), "boundary_doors": boundary,
                   "front_holes_gt20m2": sorted(front_holes, key=lambda z: -z["m2"]),
                   "envelope_origin_m": [round(eb0[0] / 1000, 1), round(eb0[1] / 1000, 1),
                                         round(eb0[2] / 1000, 1), round(eb0[3] / 1000, 1)]}
    report = {
        "source": str(SRC),
        "rule": "宽通道种子→跨越宽窄间首个防火门即后勤; 卫生间通道例外回判前场",
        "wide_min_m": WIDE_MIN_M,
        "envelope_m2": round(envelope.area / 1e6, 1),
        "shop_m2": round(shop_u.area / 1e6, 1),
        "residual_m2": round(residual.area / 1e6, 1),
        "residual_components": len(comps0),
        "doors_total": len(gates_raw),
        "fire_doors": sum(1 for g in gates_raw if g[4]),
        "gates_used": len(gate_polys),
        "gate_effectiveness": {f"sides={k[0]}_fire={k[1]}": v for k, v in sorted(gate_eff.items())},
        "blocks": len(blocks),
        "front_blocks": len(front),
        "front_m2": round(front_area, 1),
        "boh_blocks": len(boh),
        "boh_m2": round(boh_area, 1),
        "restroom_exception_blocks": len(exception),
        "restroom_clusters": [[round(c.centroid.x / 1000, 1), round(c.centroid.y / 1000, 1),
                               round(c.area / 1e6, 1)] for c in clusters],
        "unreached_blocks": len(unreachable),
        "unreached_m2": round(sum(blocks[i].area for i in unreachable) / 1e6, 1),
        "width_hist_m": sorted(round(w, 1) for w in wmap.values()),
        "blocks_detail": [
            {"id": i, "m2": round(blocks[i].area / 1e6, 1), "width_est_m": round(wmap[i], 2),
             "class": kclass[i],
             "cx": round(blocks[i].centroid.x / 1000, 1),
             "cy": round(blocks[i].centroid.y / 1000, 1),
             "doors": [gate_polys[gi]["text"] for gi in touched.get(i, [])][:4]}
            for i in range(len(blocks))],
    }
    report.update(report_tail)
    (OUT / "front_boh_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    eb = envelope.bounds
    offx = lambda x: (x - eb[0]) / 1000 + 5
    offy = lambda y: (eb[3] - y) / 1000 + 5
    W = (eb[2] - eb[0]) / 1000 + 10
    H = (eb[3] - eb[1]) / 1000 + 10

    def d(p):
        return "M" + "L".join(f"{offx(px):.1f} {offy(py):.1f}" for px, py in p.exterior.coords) + "Z"

    css = {"FRONT": "f", "BOH": "b", "EXCEPTION": "x", "UNREACHED": "u"}
    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W:.0f} {H:.0f}">',
             '<rect width="100%" height="100%" fill="#0d1727"/>',
             '<style>.f{fill:rgba(64,200,128,.42);stroke:#39b877;stroke-width:.12}'
             '.b{fill:rgba(220,80,70,.42);stroke:#c8504a;stroke-width:.12}'
             '.x{fill:rgba(90,220,190,.5);stroke:#5adcc0;stroke-width:.12}'
             '.u{fill:rgba(140,140,150,.28);stroke:#8a8a94;stroke-width:.08}'
             '.s{fill:rgba(240,166,60,.30);stroke:#f0a63c;stroke-width:.10}'
             '.g{fill:rgba(255,220,60,.75);stroke:none}.n{fill:rgba(120,160,255,.5)}'
             '.bd{fill:#ff3b30;stroke:#fff;stroke-width:.18}'
             '.r{fill:rgba(210,120,255,.35);stroke:#c07ae0;stroke-width:.15}'
             '.e{fill:none;stroke:#4aa3ff;stroke-width:.5}'
             'text{font:2.2px sans-serif;fill:#dfe8f2}</style>']
    parts.append(f'<path class="e" d="{d(envelope)}"/>')
    for c in clusters[:40]:
        parts.append(f'<path class="r" d="{d(c.buffer(-1150).buffer(1150))}"/>')
    parts.append("<g>")
    for i in range(len(blocks)):
        parts.append(f'<path class="{css[kclass[i]]}" d="{d(blocks[i])}"/>')
    parts.append("</g><g>")
    for s in shops:
        parts.append(f'<path class="s" d="{d(s)}"/>')
    bnd = {b["gi"] for b in boundary}
    for gi, g in enumerate(gate_polys):
        cls = "bd" if gi in bnd else ("g" if g["fire"] else "n")
        parts.append(f'<path class="{cls}" d="{d(g["poly"])}"/>')
    parts.append("</g>")
    for i in range(len(blocks)):
        b = blocks[i]
        parts.append(f'<text x="{offx(b.centroid.x):.1f}" y="{offy(b.centroid.y):.1f}" '
                     f'text-anchor="middle">{i}</text>')
    parts.append("</svg>")
    (OUT / "front_boh.svg").write_text("".join(parts), encoding="utf-8")

    print(json.dumps({k: v for k, v in report.items() if k != "blocks_detail"},
                     ensure_ascii=False, indent=2))

    # ASCII 预览: 终端里直接看分区是否合理 (F=前场 B=后勤 X=卫生间例外 .=未定 o=店铺 #=障碍)
    CELL = 3.0
    ob = envelope.bounds
    cols = int((ob[2] - ob[0]) / (CELL * 1000)) + 1
    rows = int((ob[3] - ob[1]) / (CELL * 1000)) + 1
    grid = []
    for ry in range(rows):
        y = ob[3] - (ry + 0.5) * CELL * 1000
        line = []
        for rx in range(cols):
            x = ob[0] + (rx + 0.5) * CELL * 1000
            pt = Point(x, y)
            ch = "."
            if not envelope.contains(pt):
                ch = " "
            else:
                for s in shops:
                    if s.contains(pt):
                        ch = "o"
                        break
                if ch == ".":
                    for i, b in enumerate(blocks):
                        if b.contains(pt):
                            ch = {"FRONT": "F", "BOH": "B", "EXCEPTION": "X",
                                  "UNREACHED": "?"}[kclass[i]]
                            break
                    else:
                        ch = "#"
            line.append(ch)
        grid.append("".join(line))
    print(f"\nASCII 预览 (每格 {CELL:.0f} m, 上=北): ")
    print("   " + "".join(str((ob[0] // 1000 + c * CELL) // 10 % 10) for c in range(cols)))
    for r in grid:
        print("   " + r)

    print("最大的 12 个块:")
    for bd in sorted(report["blocks_detail"], key=lambda z: -z["m2"])[:12]:
        print(f"  #{bd['id']:3d} {bd['m2']:8.1f}㎡ 宽{bd['width_est_m']:5.2f}m "
              f"{bd['class']:10s} @({bd['cx']},{bd['cy']}) 门:{bd['doors']}")


if __name__ == "__main__":
    main()
