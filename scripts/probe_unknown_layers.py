# -*- coding: utf-8 -*-
"""探查"图层名/编号格式与 L1 不一致"的楼层: 把决策所需的事实一次性列全。
针对 B1/L6 这类店铺图层为空、L4/L5 这类闭合线与编号数量不匹配的楼层, 回答:
  1) 该 DXF 里到底哪些图层挂了闭合线 (数量/面积), 供判断真正的店铺图层叫什么
  2) 编号文字实际长什么样 (原文样本 + 所在图层), 供判断编号前缀规则
  3) 闭合线去重前后差异 (L4/L5 出现 38→27 / 38→22, 需确认是真重复还是块嵌套副本)
  4) 有闭合线但分区内无编号的分区清单 (缺号分区)
用法: python scripts/probe_unknown_layers.py --level B1 [--log output/_unknown_B1.txt]
"""
from __future__ import annotations

import argparse
import logging
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

import ezdxf
from ezdxf.disassemble import recursive_decompose
from ezdxf.path import make_path
from shapely.geometry import Point, Polygon

logging.disable(logging.CRITICAL)
sys.path.insert(0, str(Path(__file__).resolve().parent))
from compare_hand_dxf import dedupe  # noqa: E402
from level_config import add_level_args, config  # noqa: E402
import shop_codes  # noqa: E402

MIN_AREA_MM = 1e6      # >1 ㎡


def code_rx():
    """当前楼层规则下的编号形态 (由 main 中 set_rule 切换)。"""
    return shop_codes.CODE_RX, shop_codes.COMBO_RX


def closed_faces(entities, layer_cnt):
    out = []
    for e in entities:
        t = e.dxftype()
        if t not in ("LWPOLYLINE", "POLYLINE"):
            continue
        if not (e.closed if t == "LWPOLYLINE" else e.is_closed):
            continue
        try:
            pts = [(p.x, p.y) for p in make_path(e).flattening(5.0)]
        except Exception:
            continue
        if len(pts) >= 3:
            pg = Polygon(pts).buffer(0)
            if pg.area > MIN_AREA_MM:
                out.append((pg, e.dxf.layer))
                layer_cnt[e.dxf.layer] += 1
    return out


def main():
    ap = argparse.ArgumentParser(description="非标准楼层探查")
    add_level_args(ap)
    ap.add_argument("--log", type=Path, help="报告写入该文件 (UTF-8)")
    ns = ap.parse_args()
    cfg = config(ns.level)
    shop_codes.set_rule(cfg["code_rule"])
    CODE_RX, COMBO_RX = code_rx()
    fp = open(ns.log, "w", encoding="utf-8") if ns.log else None

    def p(*a):
        s = " ".join(str(x) for x in a)
        print(s)
        if fp:
            fp.write(s + "\n")

    doc = ezdxf.readfile(str(cfg["dxf"]))
    ents = list(recursive_decompose(doc.modelspace()))

    p(f"楼层 {cfg['level']}   DXF {cfg['dxf']}")
    p(f"实体总数 {len(ents)}   类型 {dict(Counter(e.dxftype() for e in ents).most_common(6))}")

    # --- 1) 哪些图层挂了闭合线 ---
    p("\n=== 1) 挂有闭合线(面积>1㎡)的图层 TOP15 ===")
    cnt = Counter()
    faces = closed_faces(ents, cnt)
    area_by = defaultdict(float)
    for pg, lyr in faces:
        area_by[lyr] += pg.area / 1e6
    for lyr, c in cnt.most_common(15):
        p(f"  {lyr:<52} 闭合线 {c:>3} 条   面积合计 {area_by[lyr]:>9.1f} ㎡")
    p(f"  合计 {len(faces)} 条闭合线, 涉及 {len(cnt)} 个图层")

    # --- 2) 文字实体长什么样 ---
    p("\n=== 2) 文字实体: 按图层归类 + 原文样本 ===")
    by_layer = defaultdict(list)
    for e in ents:
        t = e.dxftype()
        if t in ("TEXT", "MTEXT", "ATTRIB"):
            s = (e.dxf.text if t != "MTEXT" else e.plain_text()).strip()
            if s:
                by_layer[e.dxf.layer].append(s)
    n_strict = sum(1 for v in by_layer.values() for s in v if CODE_RX.match(s) or COMBO_RX.match(s))
    p(f"  文字图层 {len(by_layer)} 个, 文字 {sum(len(v) for v in by_layer.values())} 条, "
      f"其中符合 NL 规则 {n_strict} 条")
    for lyr, vs in sorted(by_layer.items(), key=lambda kv: -len(kv[1]))[:10]:
        c = Counter(vs)
        p(f"  {lyr:<52} {len(vs):>4} 条  样本: "
          + ", ".join(repr(k) for k, _ in c.most_common(8)))

    # --- 3) 去重前后 ---
    p("\n=== 3) 闭合线去重 (compare_hand_dxf.dedupe, 容差 1500mm) ===")
    for lyr in [l for l, _ in cnt.most_common(6)]:
        sub = [f for f, l in faces if l == lyr]
        dd = dedupe(sub, 1500)
        p(f"  {lyr:<52} {len(sub)} 条 → 去重 {len(dd)} 条")

    # --- 4) 店铺图层上的分区缺号情况 ---
    p(f"\n=== 4) 登记的店铺图层 {cfg['shop_layer']!r} 的落位情况 ===")
    shops = [f for f, l in faces if l == cfg["shop_layer"]]
    texts = []
    for e in ents:
        t = e.dxftype()
        if t in ("TEXT", "MTEXT", "ATTRIB"):
            s = (e.dxf.text if t != "MTEXT" else e.plain_text()).strip()
            if CODE_RX.match(s) or COMBO_RX.match(s):
                texts.append({"raw": s, "pt": Point(e.dxf.insert.x, e.dxf.insert.y), "layer": e.dxf.layer})
    p(f"  分区 {len(shops)} 个, 编号文字 {len(texts)} 个")
    hit = set()
    for i, pg in enumerate(shops):
        n = sum(1 for t in texts if pg.contains(t["pt"]))
        if n:
            hit.add(i)
    p(f"  含编号的分区 {len(hit)}/{len(shops)} 个, 缺编号分区 {len(shops) - len(hit)} 个")
    for i in sorted(set(range(len(shops))) - hit):
        c = shops[i].centroid
        p(f"    [缺号] 面积 {shops[i].area/1e6:>8.2f} ㎡  中心 ({c.x/1000:.1f}, {c.y/1000:.1f})")
    for t in texts:
        if not any(pg.contains(t["pt"]) for pg in shops):
            p(f"    [区外] 编号 {t['raw']!r} 图层 {t['layer']} "
              f"({t['pt'].x/1000:.1f}, {t['pt'].y/1000:.1f})")
    if fp:
        fp.close()


if __name__ == "__main__":
    main()
