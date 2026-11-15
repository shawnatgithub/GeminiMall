# -*- coding: utf-8 -*-
"""检查店铺分区多边形的位置/面积分布，以及 ATTRIB 属性文字与邻近文字。"""
from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path

import ezdxf
from ezdxf.disassemble import recursive_decompose

doc = ezdxf.readfile(sys.argv[1] if len(sys.argv) > 1 else "AX-QL-1F-area.dxf")
msp = doc.modelspace()

attribs = []
zones = []
all_texts = []
for e in recursive_decompose(msp):
    t = e.dxftype()
    try:
        if t == "ATTRIB":
            p = e.dxf.insert
            attribs.append({"tag": e.dxf.tag, "text": e.dxf.text.strip(), "x": round(p.x), "y": round(p.y), "layer": e.dxf.layer})
        elif t in ("TEXT", "MTEXT"):
            s = (e.dxf.text if t == "TEXT" else e.plain_text()).strip()
            p = e.dxf.insert
            if s:
                all_texts.append({"text": s, "x": p.x, "y": p.y, "layer": e.dxf.layer})
        elif t == "LWPOLYLINE" and e.closed and e.dxf.layer == "店铺分区":
            pts = [(p[0], p[1]) for p in e.get_points("xy")]
            xs, ys = [p[0] for p in pts], [p[1] for p in pts]
            area = abs(sum(pts[i][0] * pts[(i + 1) % len(pts)][1] - pts[(i + 1) % len(pts)][0] * pts[i][1]
                           for i in range(len(pts)))) / 2 / 1e6
            cx, cy = sum(xs) / len(xs), sum(ys) / len(ys)
            zones.append({"n": len(pts), "area_m2": round(area, 2), "cx": round(cx), "cy": round(cy),
                          "bbox": [round(min(xs)), round(min(ys)), round(max(xs)), round(max(ys))]})
    except Exception:
        pass

print(f"== ATTRIB 属性文字 ({len(attribs)}) ==")
for a in attribs[:60]:
    print(f"  tag={a['tag']!r} text={a['text']!r} @({a['x']},{a['y']}) layer={a['layer'][:44]}")

print(f"\n== 店铺分区多边形 ({len(zones)}) ==")
zones.sort(key=lambda z: -z["area_m2"])
for i, z in enumerate(zones):
    # 找落在 bbox 内或中心附近的文字
    x0, y0, x1, y1 = z["bbox"]
    near = [t["text"] for t in all_texts
            if x0 - 2000 <= t["x"] <= x1 + 2000 and y0 - 2000 <= t["y"] <= y1 + 2000]
    near_a = [a["text"] for a in attribs
              if x0 - 2000 <= a["x"] <= x1 + 2000 and y0 - 2000 <= a["y"] <= y1 + 2000]
    print(f"  #{i+1:02d} area={z['area_m2']:8.2f}㎡ n={z['n']:3d} center=({z['cx']},{z['cy']}) 文字={near[:6]} 属性={near_a[:4]}")

xs = [z["cx"] for z in zones]
ys = [z["cy"] for z in zones]
print(f"\n分区中心范围: x {min(xs)}~{max(xs)}, y {min(ys)}~{max(ys)} (mm)")

# 保存供转换器使用
out = Path("output/AX-QL-1F/zones_probe.json")
out.write_text(json.dumps({"zones": zones, "attribs": attribs}, ensure_ascii=False, indent=1), encoding="utf-8")
print(f"JSON: {out}")