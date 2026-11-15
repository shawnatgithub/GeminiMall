# -*- coding: utf-8 -*-
"""在两个 DXF 里找可读的卫生间文字/图块, 作为前场例外规则的依据。"""
import logging
import re
import warnings
from collections import Counter

import ezdxf
from ezdxf.disassemble import recursive_decompose

warnings.filterwarnings("ignore")
logging.disable(logging.CRITICAL)

KEYS = ["卫生间", "厕所", "洗手间", "WC", "LATRINE", "lvtry", "TOIL", "盥洗", "化妆室", "母婴", "哺乳"]

for fn in ["AX-QL-1F-area.dxf", "AX-QL-1F-area_t3-转T3.dxf"]:
    print("#" * 18, fn)
    doc = ezdxf.readfile(fn)
    hits = Counter()
    for b in doc.blocks:
        if any(k.lower() in b.name.lower() for k in KEYS):
            hits["block:" + b.name] += 1
    for e in recursive_decompose(doc.modelspace()):
        t = e.dxftype()
        try:
            txt = e.plain_text() if t == "MTEXT" else (e.dxf.text if t in ("TEXT", "ATTRIB") else "")
        except Exception:
            continue
        txt = (txt or "").strip()
        if txt and any(k.lower() in txt.lower() for k in KEYS):
            hits["text:" + txt[:16]] += 1
    print("  命中:", len(hits))
    for k, v in hits.most_common(20):
        print(f"   {v:4d}  {k}")
