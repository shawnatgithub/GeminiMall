# -*- coding: utf-8 -*-
"""转换前探查: 楼层参数化, 输出任务要求的三项统计 (先探查、汇报后再转换)。
  1) 店铺图层名 + 闭合线数量 (原始/去重/面积过滤后), 以及图层上的噪声文字
  2) 编号文字所在的图层、数量, 以及它们落在哪些分区里 (0 个/1 个/≥2 个, 一区多号)
  3) DXF 是否混有其他楼层图形副本: 各楼层图层的范围、实体数, 以及店铺分区中心
     是否落在"本层图形范围"之外 (落在外面 = 疑似别层副本)
用法: python scripts/probe_shop_text.py --level L2 [--log output/_probe_L2.txt]
      python scripts/probe_shop_text.py [dxf]                 # 旧位置参数仍可用
"""
from __future__ import annotations

import argparse
import logging
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

import ezdxf
from ezdxf import bbox
from ezdxf.disassemble import recursive_decompose
from ezdxf.path import make_path
from shapely.geometry import Point, Polygon

logging.disable(logging.CRITICAL)
sys.path.insert(0, str(Path(__file__).resolve().parent))
from compare_hand_dxf import dedupe  # noqa: E402
from level_config import add_level_args, config  # noqa: E402
from shop_codes import CODE_RX, COMBO_RX  # noqa: E402

FLOOR_RX = re.compile(r"(B\d|(?<!\d)[1-9]F(?!\d))", re.I)   # 图层名里的楼层标记


def main():
    ap = argparse.ArgumentParser(description="DXF 店铺/编号文字探查 (转换前)")
    add_level_args(ap)
    ap.add_argument("--log", type=Path, help="报告写入该文件 (UTF-8, 避开 PowerShell 管道乱码)")
    ap.add_argument("dxf_pos", nargs="?", type=Path, help=argparse.SUPPRESS)
    ns = ap.parse_args()
    cfg = config(ns.level, dxf=ns.dxf or ns.dxf_pos, shop_layer=ns.shop_layer)
    fp = open(ns.log, "w", encoding="utf-8") if ns.log else None

    def p(*a):
        print(*a, file=fp if fp else sys.stdout, flush=True)

    doc = ezdxf.readfile(str(cfg["dxf"]))
    p(f"楼层 {cfg['level']}   DXF {cfg['dxf']}")
    p(f"版本 {doc.dxfversion}   INSUNITS {doc.header.get('$INSUNITS', '?')} (4=mm)")

    texts, raw_zones, by_floor, others, noise = [], [], defaultdict(list), [], Counter()
    # 先按图纸原始图层(未炸开)统计各楼层标记图层与实体数: 这才是"混入别层副本"的真实度量
    # (recursive_decompose 会把块内子实体归到子实体自己的图层, 不能用来判楼层)
    ms_layers = Counter()
    for e in doc.modelspace():
        ms_layers[e.dxf.layer] += 1
        m = FLOOR_RX.search(e.dxf.layer.upper())
        if m:
            by_floor[m.group(1).upper()].append(e)
    floor_layer_info = defaultdict(lambda: [0, 0])
    for l, c in ms_layers.items():
        m = FLOOR_RX.search(l.upper())
        if m:
            floor_layer_info[m.group(1).upper()][0] += 1
            floor_layer_info[m.group(1).upper()][1] += c
    for e in recursive_decompose(doc.modelspace()):
        t = e.dxftype()
        if t in ("TEXT", "MTEXT", "ATTRIB"):
            s = (e.dxf.text if t != "MTEXT" else e.plain_text()).strip()
            if CODE_RX.match(s) or COMBO_RX.match(s):
                pt = e.dxf.insert
                combo = COMBO_RX.match(s)
                texts.append({"raw": s, "layer": e.dxf.layer, "type": t, "pt": Point(pt.x, pt.y),
                              "codes": [x.strip() for x in re.split(r"\s*[+/、,]\s*", s)] if combo else [s]})
            elif re.search(r"NL", s, re.I):
                others.append((s, e.dxf.layer, "疑似编号但未匹配"))
            if e.dxf.layer == cfg["shop_layer"] and not (CODE_RX.match(s) or COMBO_RX.match(s)):
                noise[s] += 1
        elif t in ("LWPOLYLINE", "POLYLINE"):
            if not (e.closed if t == "LWPOLYLINE" else e.is_closed):
                continue
            try:
                pts = [(q.x, q.y) for q in make_path(e).flattening(5.0)]
            except Exception:
                continue
            if len(pts) < 3:
                continue
            pg = Polygon(pts).buffer(0)
            if e.dxf.layer == cfg["shop_layer"]:
                raw_zones.append(pg)
            elif pg.area > 1e6 and (fm := FLOOR_RX.search(e.dxf.layer.upper())) \
                    and fm.group(1).upper() != floor_tag(cfg["level"]):
                others.append((f"别层闭合面 {pg.area/1e6:.1f}㎡", e.dxf.layer, "其他楼层的大闭合线"))

    zones = dedupe(raw_zones)
    big = [z for z in zones if z.area > 1e6]

    # --- 1) 店铺图层与闭合线 ---
    p("\n=== 1) 店铺图层与闭合线 ===")
    p(f"图层名 '{cfg['shop_layer']}': 闭合线 {len(raw_zones)} 条 → 去重后 {len(zones)} 条 → 面积>1㎡ {len(big)} 条")
    if big:
        a = sorted(z.area / 1e6 for z in big)
        p(f"面积: 中位 {a[len(a)//2]:.2f}㎡  min {a[0]:.2f}  max {a[-1]:.2f}  合计 {sum(a):.2f}㎡")
        p(f"面积 > 5×中位: {[(round(v,1)) for v in a if v > 5*a[len(a)//2]] or '无'}"
          f" ; < 中位/5: {[(round(v,1)) for v in a if v < a[len(a)//2]/5] or '无'}")
    p(f"店铺图层上的非编号文字 (应为尺寸/标注): {noise.most_common(10) or '无'}")

    # --- 2) 编号文字 ---
    p("\n=== 2) 编号文字 ===")
    p(f"{len(texts)} 个文字实体, 展开后 {sum(len(t['codes']) for t in texts)} 个编号;"
      f" 实体类型 {dict(Counter(t['type'] for t in texts))}")
    p(f"所在图层: {Counter(t['layer'] for t in texts).most_common()}")
    hits = [[i for i, z in enumerate(big) if z.contains(t["pt"])] for t in texts]
    for t, h in sorted(zip(texts, hits), key=lambda x: x[0]["raw"]):
        p(f"  {t['raw']:<14s} {t['type']:<6s} 图层 {t['layer'][:44]:<44s}"
          f" ({t['pt'].x/1000:8.2f},{t['pt'].y/1000:8.2f}) 落入分区数={len(h)}")
    p(f"正好落在 1 个分区: {sum(1 for h in hits if len(h) == 1)}/{len(texts)}"
      f" ; 落在 0 个分区(区外): {sum(1 for h in hits if not h)}"
      f" ; 落在 ≥2 个分区(重叠处): {sum(1 for h in hits if len(h) > 1)}")
    zone_codes = Counter()
    for h in hits:
        for i in h:
            zone_codes[i] += 1
    p(f"分区维: 有编号的分区 {len(zone_codes)}/{len(big)} 个, 每区文字数分布 {dict(sorted(Counter(zone_codes.values()).items()))},"
      f" 无编号分区 {len(big) - len(zone_codes)} 个")
    for i, n in sorted(zone_codes.items()):
        if n > 1:
            p(f"  [一区多号] 分区索引 #{i} (面积 {big[i].area/1e6:.2f}㎡) 内有 {n} 个编号文字: "
              f"{[t['raw'] for t, h in zip(texts, hits) if i in h]}")
    for s, l, why in others:
        p(f"  [{why}] {s}  图层 {l}")

    # --- 3) 其他楼层图形副本 ---
    p("\n=== 3) 其他楼层图形副本 ===")
    here = floor_tag(cfg["level"])
    p(f"图层实体总数 {sum(ms_layers.values())}, 图层数 {len(ms_layers)}; 按图层名楼层标记统计 (图层数, 实体数):")
    for k, (nl, ne) in sorted(floor_layer_info.items(), key=lambda x: -x[1][1]):
        p(f"  {k:<3s} 图层 {nl:>3d} 个, 实体 {ne:>6d} 个{'   ← 本层' if k == here else ''}")
    empty = defaultdict(int)
    for name in {l.dxf.name for l in doc.layers} - set(ms_layers):
        m = FLOOR_RX.search(name.upper())
        if m and m.group(1).upper() != here:
            empty[m.group(1).upper()] += 1
    foreign = {k: v for k, v in floor_layer_info.items() if k != here}
    p(f"  模型空间里属于其他楼层的实体: {sum(v[1] for v in foreign.values())} 个"
      f" (占图层 {sum(v[0] for v in foreign.values())} 个): "
      f"{({k: (v[0], v[1]) for k, v in sorted(foreign.items())}) or '无'}")
    p(f"  仅在图层表里残留、模型空间为空的别层图层名: {dict(sorted(empty.items())) or '无'}")
    exts, box = {}, None
    for k, es in sorted(by_floor.items(), key=lambda x: -len(x[1])):
        try:
            ex = bbox.extents(es)
        except Exception as err:      # 个别天正代理实体算不出范围, 不影响主体判定
            p(f"  图层标记 {k:<3s} 实体 {len(es):>6d} 个  范围计算失败: {type(err).__name__}")
            continue
        exts[k] = ex
        w, h = (ex.size.x / 1000, ex.size.y / 1000) if ex.has_data else (0.0, 0.0)
        p(f"  图层标记 {k:<3s} 实体 {len(es):>6d} 个  范围 {w:.1f} × {h:.1f} m"
          f"{'   ← 本层' if k == here else ''}")
    for z in big:
        b = z.bounds
        box = b if box is None else (min(box[0], b[0]), min(box[1], b[1]), max(box[2], b[2]), max(box[3], b[3]))
    if box and here in exts and exts[here].has_data:
        e = exts[here]
        p(f"  店铺分区整体范围 {((box[2]-box[0])/1000):.1f} × {((box[3]-box[1])/1000):.1f} m;"
          f" 本层图形范围 {((e.extmax.x-e.extmin.x)/1000):.1f} × {((e.extmax.y-e.extmin.y)/1000):.1f} m")
        p("  (本层图形范围包含图框/说明区, 因而判据是下面三项: 分区中心越界 / 分区重叠 / 别层大闭合线)")
        out = [i for i, z in enumerate(big) if not (e.extmin.x - 1e6 <= z.centroid.x <= e.extmax.x + 1e6
                                                    and e.extmin.y - 1e6 <= z.centroid.y <= e.extmax.y + 1e6)]
        p(f"  中心落在本层图形范围之外的店铺分区 (疑似别层副本): {out or '无'}")
    ov = sum(1 for i in range(len(big)) for j in range(i + 1, len(big)) if big[i].intersection(big[j]).area > 1e6)
    p(f"  两两重叠 >1㎡ 的分区对 (整层副本会成批出现): {ov} 对")
    p(f"  其他楼层的大闭合线 (>1㎡): {len([1 for s, l, w in others if w == '其他楼层的大闭合线'])} 条"
      f" (不属于店铺图层, 仅作提示)")
    if fp:
        fp.close()
        sys.stdout.reconfigure(encoding="utf-8")
        print(f"报告已写入 {ns.log}", flush=True)


def floor_tag(level: str) -> str:
    """L2 → 2F, B1 → B1 (图层名里的楼层标记写法)。"""
    return level.replace("L", "") + "F" if level.startswith("L") else level


if __name__ == "__main__":
    main()
