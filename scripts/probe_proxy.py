# -*- coding: utf-8 -*-
"""探测: 1) 代理图形能否还原几何/文字 2) INSERT 块内部实体 3) 空间语义图层是否存在。"""
from __future__ import annotations

import re
import sys
from collections import Counter
from pathlib import Path

import ezdxf
from ezdxf.proxygraphic import ProxyGraphic

DXF_PATH = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("AX-QL-1F-area.dxf")

doc = ezdxf.readfile(str(DXF_PATH))
msp = doc.modelspace()

# ---- 1. 代理图形 ----
proxy_total = 0
proxy_with_gfx = 0
gfx_bytes = 0
virt_types: Counter = Counter()
virt_texts: list[str] = []
virt_layers: Counter = Counter()
parse_fail = 0
for e in msp:
    if e.dxftype() != "ACAD_PROXY_ENTITY":
        continue
    proxy_total += 1
    data = getattr(e, "proxy_graphic", None)
    if not data:
        continue
    proxy_with_gfx += 1
    gfx_bytes += len(data)
    try:
        pg = ProxyGraphic(data, doc)
        for ve in pg.virtual_entities():
            t = ve.dxftype()
            virt_types[t] += 1
            virt_layers[ve.dxf.layer] += 1
            if t == "TEXT":
                s = ve.dxf.text.strip()
                if s and len(virt_texts) < 60:
                    virt_texts.append(s)
            elif t == "MTEXT":
                s = ve.plain_text().strip()
                if s and len(virt_texts) < 60:
                    virt_texts.append(s)
    except Exception as ex:
        parse_fail += 1
        if parse_fail <= 3:
            print(f"  解析失败样例: {type(ex).__name__}: {ex}")

print(f"代理实体: {proxy_total} | 含代理图形: {proxy_with_gfx} | 图形字节: {gfx_bytes/1e6:.1f}MB | 解析失败: {parse_fail}")
print(f"还原虚拟实体: {sum(virt_types.values())}  类型: {virt_types.most_common(12)}")
print(f"虚拟实体图层 top: {virt_layers.most_common(8)}")
print(f"还原文字样例 ({len(virt_texts)}): {virt_texts[:40]}")

# ---- 2. INSERT 块内容 ----
print("\n== INSERT 块 ==")
insert_names = Counter(e.dxf.name for e in msp if e.dxftype() == "INSERT")
block_report = []
for name, n in insert_names.most_common(30):
    try:
        blk = doc.blocks[name]
    except Exception:
        block_report.append((name, n, "块定义缺失"))
        continue
    tc = Counter(e.dxftype() for e in blk)
    texts = []
    closed = 0
    for e in blk:
        if e.dxftype() == "LWPOLYLINE" and e.closed:
            closed += 1
        if e.dxftype() in ("TEXT", "MTEXT") and len(texts) < 6:
            s = e.dxf.text.strip() if e.dxftype() == "TEXT" else e.plain_text().strip()
            if s:
                texts.append(s)
    block_report.append((name, n, dict(tc.most_common(5)), closed, texts))
for row in block_report:
    print(f"  {row}")

# ---- 3. 语义图层是否存在 ----
print("\n== 图层表中的空间语义图层 ==")
for lyr in doc.layers:
    n = lyr.dxf.name
    if re.search(r"SPACE|SPAC|AREA|面积|铺|SHOP", n, re.I):
        print(f"  {n}")

# ---- 4. 全文件文字搜索铺号模式 (含块内) ----
print("\n== 铺号模式搜索 (TEXT/MTEXT, 含块定义) ==")
pat = re.compile(r"(NL\s?\d{2,3}|L1[-－]?\d{2,3}|[A-Z]?\d{3}\s*铺)", re.I)
hits = Counter()
for e in msp:
    if e.dxftype() in ("TEXT", "MTEXT"):
        s = e.dxf.text if e.dxftype() == "TEXT" else e.plain_text()
        if pat.search(s):
            hits[s.strip()] += 1
for blk in doc.blocks:
    for e in blk:
        if e.dxftype() in ("TEXT", "MTEXT"):
            s = e.dxf.text if e.dxftype() == "TEXT" else e.plain_text()
            if pat.search(s):
                hits[s.strip()] += 1
print(f"  命中 {sum(hits.values())}: {list(hits)[:30]}")
print(f"  代理图形还原文字中命中: {[s for s in virt_texts if pat.search(s)][:30]}")