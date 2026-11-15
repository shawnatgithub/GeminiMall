# -*- coding: utf-8 -*-
"""探明门符号块、门编号标签、卫生间位置的可用性。"""
import collections
import logging
import math
import warnings
from pathlib import Path

import ezdxf

warnings.filterwarnings("ignore")
logging.disable(logging.WARNING)

doc = ezdxf.readfile("AX-QL-1F-area_t3-转T3.dxf")
msp = doc.modelspace()

names = collections.Counter()
for b in doc.blocks:
    if "DorLib" in b.name:
        names[b.name] = len(list(b))
print("门库块定义:", dict(names))
for bn in names:
    blk = doc.blocks.get(bn)
    rr, xs, ys = [], [], []
    for e in blk:
        t = e.dxftype()
        if t == "ARC":
            rr.append(e.dxf.radius)
            xs.append(e.dxf.center.x)
            ys.append(e.dxf.center.y)
        elif t == "LINE":
            xs += [e.dxf.start.x, e.dxf.end.x]
            ys += [e.dxf.start.y, e.dxf.end.y]
        elif t == "LWPOLYLINE":
            for p in e.get_points():
                xs.append(p[0])
                ys.append(p[1])
    w = (max(xs) - min(xs)) / 1000 if xs else 0
    print(f"  {bn}: n={names[bn]} 弧半径={[round(r/1000,2) for r in rr]} 宽={w:.2f}m")

syms, labels = [], []
for e in msp:
    if e.dxftype() != "INSERT":
        continue
    n = e.dxf.name
    if "DorLib" in n:
        syms.append((e.dxf.insert.x, e.dxf.insert.y, e.dxf.rotation, n.split("$")[-1]))
    for a in (e.attribs or []):
        tx = (a.dxf.text or "").strip()
        if tx.startswith(("FM", "M", "BM", "TLM")):
            labels.append((e.dxf.insert.x, e.dxf.insert.y, tx, n))
print()
print("门符号 INSERT:", len(syms), " 门编号标签:", len(labels))
print("符号样例:", [(round(x, 1), round(y, 1), r, k) for x, y, r, k in syms[:4]])
print("标签样例:", [(round(x, 1), round(y, 1), t) for x, y, t, _ in labels[:4]])
ds = sorted(min((math.dist((lx, ly), (sx, sy)) for sx, sy, _, _ in syms), default=1e9)
            for lx, ly, _, _ in labels)
if ds:
    print("标签→最近符号 距离 m: min %.2f med %.2f p90 %.2f max %.2f"
          % (ds[0], ds[len(ds)//2], ds[int(len(ds)*0.9)], ds[-1]))
fm = sum(1 for _, _, t, _ in labels if t.startswith(("FM", "TLM")))
print("防火门(FM/TLM)标签数:", fm, " 普通门标签数:", len(labels) - fm)
print("标签图层:", collections.Counter(
    e.dxf.layer for e in msp if e.dxftype() == "INSERT" and any(
        (a.dxf.text or "").strip().startswith(("FM", "M")) for a in (e.attribs or []))))
