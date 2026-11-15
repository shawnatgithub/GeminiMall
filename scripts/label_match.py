# -*- coding: utf-8 -*-
"""
验证 DXF 几何面能否自动挂上语义标签 (不依赖手绘图对齐)
======================================================
对每一类候选面 (楼梯/竖井/电梯/降板), 找其内部或附近的文字标注,
判断"能不能自动认出它是什么、叫什么"。

用法: python scripts/label_match.py <dxf>
"""
from __future__ import annotations

import logging
import re
import sys
from pathlib import Path

import ezdxf
from ezdxf.disassemble import recursive_decompose
from shapely.geometry import Point

logging.disable(logging.CRITICAL)
sys.path.insert(0, str(Path(__file__).parent))
from compare_hand_dxf import closed_faces, dedupe  # noqa: E402

LABEL_KINDS = [
    ("楼梯编号", re.compile(r"^详?[Dd]?\d+#楼梯$|^详人防楼梯$|^\d+#楼梯$")),
    ("井类", re.compile(r"(井|烟道|送风|排烟)$|^(风井|排烟|加压送风|新风井|柴发烟道)")),
    ("厅类", re.compile(r"(电梯厅|大堂|门厅)$")),
    ("梯类", re.compile(r"^(货梯|客梯|消防电梯|医梯)$")),
]


def main():
    src = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("AX-QL-1F-area_t3-转T3.dxf")
    doc = ezdxf.readfile(str(src))
    labels = []
    for e in recursive_decompose(doc.modelspace()):
        t = e.dxftype()
        if t not in ("TEXT", "MTEXT", "ATTRIB"):
            continue
        s = (e.dxf.text if t != "MTEXT" else e.plain_text()).strip()
        if not s or "?" in s or "%" in s:
            continue
        kind = next((k for k, rx in LABEL_KINDS if rx.match(s)), None)
        if not kind:
            continue
        try:
            p = e.dxf.insert
        except Exception:
            continue
        labels.append((kind, s, Point(p.x, p.y)))
    print(f"可用语义标签 {len(labels)} 个: " + ", ".join(
        f"{k}={sum(1 for l in labels if l[0]==k)}" for k, _ in LABEL_KINDS))

    groups = {
        "消防楼梯": dedupe(closed_faces(doc, "STAIR", 4.0) + closed_faces(doc, "A-STAIR", 4.0)),
        "竖井洞口": dedupe(closed_faces(doc, "A-HOLE", 0.5) + closed_faces(doc, "A-DOWN", 4.0)),
        "电梯": dedupe(closed_faces(doc, "A-EVTR", 3.0)),
    }
    for gname, polys in groups.items():
        print(f"\n=== {gname}: {len(polys)} 个闭合面 ===")
        named = 0
        for p in sorted(polys, key=lambda q: -q.area):
            c = p.centroid
            cand = [(l.distance(c) / 1000, k, s) for k, s, l in labels if l.distance(c) < 12000]
            cand.sort()
            top = cand[0] if cand else None
            if top:
                named += 1
                print(f"   {p.area/1e6:8.1f} ㎡ @({c.x/1000:6.1f},{c.y/1000:6.1f})  ← {top[1]}「{top[2]}」 @{top[0]:.1f}m")
            else:
                print(f"   {p.area/1e6:8.1f} ㎡ @({c.x/1000:6.1f},{c.y/1000:6.1f})  ← (无标签)")
        print(f"   → 可自动挂标签 {named}/{len(polys)}")

    # 反查: 有没有标签找不到对应面
    print("\n=== 标签侧覆盖率 ===")
    allpolys = [p for ps in groups.values() for p in ps]
    for kind, s, pt in labels:
        near = min((p.distance(pt) / 1000 for p in allpolys), default=9999)
        if near > 12:
            print(f"   「{s}」@({pt.x/1000:.1f},{pt.y/1000:.1f}) 最近面 {near:.0f} m → 无对应几何")


if __name__ == "__main__":
    main()
