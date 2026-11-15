# -*- coding: utf-8 -*-
"""列出原始 DXF 中可读的中文文字及其位置, 用于找卫生间/前后勤线索。"""
import logging
import re
import warnings
from collections import Counter

import ezdxf
from ezdxf.disassemble import recursive_decompose

warnings.filterwarnings("ignore")
logging.disable(logging.CRITICAL)

CJK = re.compile(r"[一-鿿]")
TARGET = ("卫生间", "厕所", "洗手", "盥洗", "母婴", "哺乳", "客服", "服务", "中庭", "入口",
          "扶梯", "电梯", "货梯", "楼梯", "通道", "后勤", "前场", "管理", "垃圾", "卸货")

for fn in ["AX-QL-1F-area.dxf", "AX-QL-1F-area_t3-转T3.dxf"]:
    doc = ezdxf.readfile(fn)
    cn = Counter()
    loc = {}
    for e in recursive_decompose(doc.modelspace()):
        t = e.dxftype()
        try:
            if t == "MTEXT":
                txt = e.plain_text()
            elif t in ("TEXT", "ATTRIB"):
                txt = e.dxf.text
            else:
                continue
        except Exception:
            continue
        txt = (txt or "").strip()
        if not CJK.search(txt):
            continue
        cn[txt[:20]] += 1
        try:
            p = e.dxf.insert
            loc.setdefault(txt[:20], (round(p.x / 1000, 1), round(p.y / 1000, 1)))
        except Exception:
            pass
    print("#" * 16, fn, "可读中文文字种类:", len(cn), "总条数:", sum(cn.values()))
    for k, v in cn.most_common(30):
        print(f"   {v:4d}  {k}  @{loc.get(k)}")
    print("   -- 命中管理关键词 --")
    for k, v in cn.items():
        if any(g in k for g in TARGET):
            print(f"   {v:4d}  {k}  @{loc.get(k)}")
