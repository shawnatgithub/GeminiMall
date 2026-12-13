# -*- coding: utf-8 -*-
"""通用"分区 ↔ 落位文字"探查: 不按任何编号规则预过滤, 把每个闭合分区里出现的
全部文字原样列出来, 用来回答两个问题:
  1) 这一层的编号到底长什么样 (L1/L2/L3 是 NLxxx, 别的层可能是别的前缀/纯数字)
  2) 哪些分区没有编号 / 有重复分区 / 一个分区里有几个候选编号
与 probe_unknown_layers.py 的分工: 那个脚本按 NL 规则统计"符合几条", 会漏掉
"格式不同但确实是编号"的文字; 本脚本一个过滤器都不加, 只做几何落位。

用法:
    python scripts/probe_zone_texts.py --level L4 --log output/_zone_L4.txt
    python scripts/probe_zone_texts.py --level B1 --shop-layer 260128商业线 --log output/_zone_B1.txt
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
from level_config import add_level_args, config  # noqa: E402

MIN_AREA_M2 = 1.0
# 形似"铺位编号"的通用形态: 1~4 个字母 + 可选连字符 + 2~5 位数字 + 可选 1 个字母后缀
# 门窗表(M1822/FM?1823/BM1830)、柱表(800x800)、标高(H-0.05) 都会误命中, 故只作提示
CODEISH = re.compile(r"^[A-Za-z]{1,4}\s*-?\s*\d{2,5}\s*[A-Za-z]?$")
# L1 编号族的宽松形态: 允许前后带连接符(+NL410)、任意位数、大小写混写(NL405b)
NLISH = re.compile(r"(?i)^\s*\S{0,2}NL\s*-?\s*\d{2,}\s*[A-Za-z]?\s*\S{0,2}$")


def nl_family(dxf_path: Path, rx=NLISH):
    """全 DXF 扫一遍编号族文字 (不做几何落位), 返回 [(原文, 图层)]。"""
    doc = ezdxf.readfile(str(dxf_path))
    out = []
    for e in recursive_decompose(doc.modelspace()):
        t = e.dxftype()
        if t in ("TEXT", "MTEXT", "ATTRIB"):
            s = (e.dxf.text if t != "MTEXT" else e.plain_text()).strip()
            if s and NLISH.match(s):
                out.append((s, e.dxf.layer))
    return out


def load(dxf_path: Path, layer: str):
    """返回 (分区多边形列表, 文字列表) —— 文字不做任何过滤。"""
    doc = ezdxf.readfile(str(dxf_path))
    polys, texts = [], []
    for e in recursive_decompose(doc.modelspace()):
        t = e.dxftype()
        if t in ("LWPOLYLINE", "POLYLINE") and e.dxf.layer == layer:
            closed = e.closed if t == "LWPOLYLINE" else e.is_closed
            if not closed:
                continue
            try:
                pts = [(p.x, p.y) for p in make_path(e).flattening(5.0)]
            except Exception:
                continue
            if len(pts) < 3:
                continue
            pg = Polygon(pts).buffer(0)
            if pg.area / 1e6 > MIN_AREA_M2:
                polys.append(pg)
        elif t in ("TEXT", "MTEXT", "ATTRIB"):
            s = (e.dxf.text if t != "MTEXT" else e.plain_text()).strip()
            if s:
                texts.append({"raw": s, "layer": e.dxf.layer,
                              "pt": Point(e.dxf.insert.x, e.dxf.insert.y)})
    return polys, texts


def dup_groups(polys):
    """面积相同(±0.05㎡)且重心重合(±0.5m)的分区归为一组 —— T3 常见的重复绘制。"""
    used, out = set(), []
    for i, a in enumerate(polys):
        if i in used:
            continue
        grp = [i]
        for j in range(i + 1, len(polys)):
            if j in used:
                continue
            b = polys[j]
            if abs(a.area - b.area) / 1e6 < 0.05 and a.centroid.distance(b.centroid) < 500:
                grp.append(j)
                used.add(j)
        used.add(i)
        out.append(grp)
    return out


def main():
    ap = argparse.ArgumentParser(description="分区↔落位文字 探查")
    add_level_args(ap)
    ap.add_argument("--log", type=Path, help="报告写入该文件 (UTF-8)")
    ap.add_argument("--max-text", type=int, default=8, help="每区最多列几条文字")
    ap.add_argument("--code-rx", default=None,
                    help="编号形态正则, 默认 ~NL\\d~ ; B1 这类不同前缀的层传自己的 (如 '^B1\\d{2}$')")
    ns = ap.parse_args()
    rx = re.compile(ns.code_rx) if ns.code_rx else NLISH
    if ns.code_rx:
        globals()["NLISH"] = rx
    cfg = config(ns.level, dxf=ns.dxf, shop_layer=ns.shop_layer)
    fp = open(ns.log, "w", encoding="utf-8") if ns.log else None

    def p(*a):
        s = " ".join(str(x) for x in a)
        print(s)
        if fp:
            fp.write(s + "\n")

    polys, texts = load(cfg["dxf"], cfg["shop_layer"])
    # 分区按 北→南、西→东 排序, 与 dxf_to_svg 的 ZONE 序号口径一致
    polys.sort(key=lambda g: (-round(g.centroid.y / 10000), g.centroid.x))
    p(f"楼层 {cfg['level']}   DXF {cfg['dxf']}   图层 {cfg['shop_layer']!r}")
    p(f"闭合分区 {len(polys)} 个 (>{MIN_AREA_M2}㎡)   文字实体 {len(texts)} 条 (未做任何过滤)")

    dups = [g for g in dup_groups(polys) if len(g) > 1]
    p(f"\n=== 1) 重合分区 (面积相同+重心重合, 重复绘制) {len(dups)} 组 ===")
    for g in dups:
        a = polys[g[0]]
        p(f"  序号 {[i + 1 for i in g]}  面积 {a.area / 1e6:.2f}㎡  "
          f"重心 ({a.centroid.x / 1000:.1f}, {a.centroid.y / 1000:.1f})")

    by_zone = defaultdict(list)
    for t in texts:
        for i, pg in enumerate(polys):
            if pg.contains(t["pt"]):
                by_zone[i].append(t)
    outside = [t for t in texts
               if not any(pg.contains(t["pt"]) for pg in polys)]

    p(f"\n=== 2) 逐分区落位文字 ===")
    n_empty = n_one = n_multi = 0
    for i, pg in enumerate(polys):
        ts = by_zone.get(i, [])
        uniq = sorted(set(t["raw"] for t in ts))
        cands = [u for u in uniq if CODEISH.match(u)]
        tag = "空" if not uniq else ("1" if len(cands) == 1 else f"{len(cands)}候选")
        if not uniq:
            n_empty += 1
        elif len(cands) == 1:
            n_one += 1
        else:
            n_multi += 1
        p(f"  [#{i + 1:02d}] {pg.area / 1e6:>8.2f}㎡ ({pg.centroid.x / 1000:>7.1f},"
          f"{pg.centroid.y / 1000:>7.1f}) 候选{tag} 文字{len(uniq)}条 | "
          + " / ".join(repr(u) for u in uniq[:ns.max_text])
          + (" …" if len(uniq) > ns.max_text else ""))
    p(f"\n  小结: 无文字 {n_empty} 个, 恰 1 个形似编号 {n_one} 个, 其他 {n_multi} 个")

    # --- 2b) 只看编号族 (NLish): 这是判断"编号格式是否和 L1 相同"的决定性证据 ---
    p(f"\n=== 2b) 逐分区的编号族文字 (形态 ~NL\\d~, 允许前缀连接符/小写后缀) ===")
    n_nl = n_nl0 = n_nl2 = 0
    for i, pg in enumerate(polys):
        uniq = sorted({t["raw"] for t in by_zone.get(i, []) if NLISH.match(t["raw"])})
        if not uniq:
            p(f"  [#{i + 1:02d}] 编号族 0 条   面积 {pg.area / 1e6:>8.2f}㎡ "
              f"({pg.centroid.x / 1000:.1f},{pg.centroid.y / 1000:.1f})")
            n_nl0 += 1
        elif len(uniq) > 1:
            p(f"  [#{i + 1:02d}] 编号族 {len(uniq)} 条 {uniq}   面积 {pg.area / 1e6:.2f}㎡")
            n_nl2 += 1
        else:
            n_nl += 1
    p(f"  去重前: 恰 1 条 {n_nl} 个 / 0 条 {n_nl0} 个 / 多条 {n_nl2} 个")
    keep = {g[0] for g in dup_groups(polys)}
    n_nl = sum(1 for i in keep if len({t['raw'] for t in by_zone.get(i, []) if NLISH.match(t['raw'])}) == 1)
    n_nl0 = sum(1 for i in keep if not any(NLISH.match(t['raw']) for t in by_zone.get(i, [])))
    p(f"  重合分区去重后 {len(keep)} 个: 恰 1 条编号 {n_nl} 个, 0 条 {n_nl0} 个")
    fam = nl_family(cfg["dxf"], rx)
    p(f"  全 DXF 编号族文字 {len(fam)} 条, 去重 {len(set(s for s, _ in fam))} 种, 图层: "
      + ", ".join(sorted({l for _, l in fam})))
    p("  原文清单: " + ", ".join(sorted(set(s for s, _ in fam))))

    p(f"\n=== 3) 落在所有分区之外的'形似编号'文字 (共 {len(outside)} 条文字在外) ===")
    out_cand = sorted({t["raw"] for t in outside if CODEISH.match(t["raw"])})
    p("  " + (", ".join(repr(u) for u in out_cand[:60]) or "无"))

    p(f"\n=== 4) 文字图层 TOP12 (按落位到分区的条数) ===")
    cnt = Counter(t["layer"] for ts in by_zone.values() for t in ts)
    for lyr, c in cnt.most_common(12):
        samp = Counter(t["raw"] for ts in by_zone.values() for t in ts if t["layer"] == lyr)
        p(f"  {lyr:<58} {c:>4} 条  样本: " + ", ".join(repr(k) for k, _ in samp.most_common(6)))

    if fp:
        fp.close()


if __name__ == "__main__":
    main()
