# -*- coding: utf-8 -*-
"""递归展开模型空间所有 INSERT 到世界坐标，统计可用几何与文字，定位主平面。"""
from __future__ import annotations

import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

import ezdxf
from ezdxf.disassemble import recursive_decompose

DXF_PATH = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("AX-QL-1F-area.dxf")
OUT = Path("output/AX-QL-1F/exploded.json")

doc = ezdxf.readfile(str(DXF_PATH))
msp = doc.modelspace()

type_total: Counter = Counter()
layer_types: dict[str, Counter] = defaultdict(Counter)
closed_by_layer: Counter = Counter()
texts: list[dict] = []
closed_polys: list[dict] = []
points = []

for e in recursive_decompose(msp):
    t = e.dxftype()
    layer = e.dxf.layer
    type_total[t] += 1
    layer_types[layer][t] += 1
    try:
        if t == "LWPOLYLINE":
            pts = [(p[0], p[1]) for p in e.get_points("xy")]
            if pts:
                points.append(pts[0])
            if e.closed and len(pts) >= 3:
                closed_by_layer[layer] += 1
                xs = [p[0] for p in pts]
                ys = [p[1] for p in pts]
                # 鞋带公式面积 (块已展开到世界坐标, mm² → ㎡)
                area = 0.0
                for i in range(len(pts)):
                    x1, y1 = pts[i]
                    x2, y2 = pts[(i + 1) % len(pts)]
                    area += x1 * y2 - x2 * y1
                closed_polys.append({
                    "layer": layer, "n": len(pts),
                    "area_m2": round(abs(area) / 2 / 1e6, 2),
                    "bbox": [round(min(xs)), round(min(ys)), round(max(xs)), round(max(ys))],
                })
        elif t in ("TEXT", "MTEXT"):
            s = (e.dxf.text if t == "TEXT" else e.plain_text()).strip()
            p = e.dxf.insert
            points.append((p.x, p.y))
            if s:
                texts.append({"layer": layer, "text": s, "x": round(p.x), "y": round(p.y)})
        elif t == "LINE":
            points.append((e.dxf.start.x, e.dxf.start.y))
        elif t == "INSERT":
            points.append((e.dxf.insert.x, e.dxf.insert.y))
    except Exception:
        pass

print(f"展开后实体总数: {sum(type_total.values())}")
print(f"类型: {type_total.most_common(14)}")
print("\n== 闭合多段线按图层 ==")
for layer, n in closed_by_layer.most_common(25):
    areas = [p["area_m2"] for p in closed_polys if p["layer"] == layer]
    print(f"  {layer[:60]:60s} {n:4d}  面积㎡ min/med/max: {min(areas)}/{sorted(areas)[len(areas)//2]}/{max(areas)}")
print("\n== 文字按图层 ==")
tc = Counter(t["layer"] for t in texts)
for layer, n in tc.most_common(20):
    samples = [t["text"] for t in texts if t["layer"] == layer][:10]
    print(f"  {layer[:52]:52s} {n:4d}  {samples}")

pat = re.compile(r"(NL\s?\d{2,3}|L1[-－]?\d{2,3}|1F[-－]?\d{2,3}|^\d{3}[ABab]?$|铺|店铺)", re.I)
hits = [t for t in texts if pat.search(t["text"])]
print(f"\n== 铺号/店铺模式命中 {len(hits)} ==")
for t in hits[:50]:
    print(f"  {t['text']!r} @({t['x']},{t['y']}) layer={t['layer'][:40]}")

# 主平面聚类 (50m 格)
cluster: Counter = Counter()
for p in points:
    cluster[(round(p[0] / 50000) * 50, round(p[1] / 50000) * 50)] += 1
print("\n== 展开后空间聚类 (50m 格, m) ==")
for cell, n in cluster.most_common(10):
    print(f"  {cell} n={n}")

OUT.parent.mkdir(parents=True, exist_ok=True)
OUT.write_text(json.dumps({
    "type_totals": type_total.most_common(),
    "closed_polys": closed_polys,
    "texts": texts,
    "clusters": [{"cell_m": c, "n": n} for c, n in cluster.most_common(20)],
}, ensure_ascii=False, indent=1), encoding="utf-8")
print(f"\nJSON: {OUT}  (texts={len(texts)}, closed_polys={len(closed_polys)})")