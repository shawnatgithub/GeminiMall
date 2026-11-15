# -*- coding: utf-8 -*-
"""单个编号形态文字的落位取证: 它到底在哪个分区里、离哪些分区多远、
和"未找到编号文字"的分区是不是同一批 —— 用来回答"这个被过滤器拒掉的文字是真铺号吗"。
不做任何过滤, 只按几何落位; 结论交由人工判断 (任务约定: 编号格式与 L1 不同就停下来问)。

用法:
    python scripts/probe_text_location.py --level L4 --target NL411
    python scripts/probe_text_location.py --level B1 --target B1- --log output/_loc_B1.txt
"""
from __future__ import annotations

import argparse
import csv
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import shop_codes
from check_level_output import texts_of
from level_config import config
from shop_codes import C_CHECK, C_FINAL, C_HOW, C_ZONE, extract, norm_code


def main():
    ap = argparse.ArgumentParser(description="编号形态文字落位取证")
    ap.add_argument("-l", "--level", default="L4")
    ap.add_argument("-t", "--target", default="NL411", help="要定位的文字子串 (不区分大小写)")
    ap.add_argument("--log", type=Path, help="报告写入该文件 (UTF-8)")
    ns = ap.parse_args()
    fp = open(ns.log, "w", encoding="utf-8") if ns.log else None

    def p(*a):
        s = " ".join(str(x) for x in a)
        print(s)
        if fp:
            fp.write(s + "\n")

    cfg = config(ns.level)
    shop_codes.SHOP_LAYER = cfg["shop_layer"]
    shop_codes.set_rule(cfg["code_rule"])
    dxf = Path(cfg["dxf"])
    shops, texts = extract(dxf)
    p(f"=== {cfg['level']}  图层 {cfg['shop_layer']!r}  分区 {len(shops)}  "
      f"已采纳编号文字 {len(texts)} ===\n")

    p(f"--- 含 {ns.target!r} 的文字实体 ---")
    n = 0
    for t in texts_of(dxf):
        s = t["raw"].strip()
        if ns.target.upper() not in s.upper():
            continue
        n += 1
        ins = [i for i, pg in enumerate(shops) if pg.contains(t["pt"])]
        near = sorted((pg.distance(t["pt"]) / 1000, i) for i, pg in enumerate(shops))[:2]
        p(f"  {s!r} 层={t['layer']} mm=({t['pt'].x:.0f},{t['pt'].y:.0f})")
        p(f"    落在分区 {ins or '无'} ; 最近分区 " + ", ".join(f"#{i + 1} {d:.2f}m" for d, i in near))
        p(f"    CODE_RX 命中={bool(shop_codes.CODE_RX.match(s))} "
          f"norm_code={norm_code(s)!r} PROBE_RX(漏号判据)={bool(shop_codes.PROBE_RX.match(s))}")
    p(f"  合计 {n} 个\n")

    p("--- 没有任何已采纳编号文字的分区 ---")
    for i, pg in enumerate(shops):
        if not any(pg.contains(t["pt"]) for t in texts):
            p(f"  #{i + 1} 面积 {pg.area / 1e6:.2f}㎡ 重心 ({pg.centroid.x:.0f},{pg.centroid.y:.0f})")

    p("\n--- 映射表中缺编号或有检查提示的行 ---")
    with cfg["mapping_csv"].open(encoding="utf-8-sig", newline="") as f:
        for r in csv.DictReader(f):
            if r[C_FINAL] and not r[C_CHECK]:
                continue
            p(f"  {r[C_ZONE]} 最终={r[C_FINAL]!r} CAD={r['CAD设计编号']!r} "
              f"方式={r[C_HOW]!r} 检查={r[C_CHECK]!r}")

    lead = {shop_codes.code_digits(c)[:1] for t in texts for c in t["codes"] if shop_codes.code_digits(c)}
    width = {len(shop_codes.code_digits(c)) for t in texts for c in t["codes"] if shop_codes.code_digits(c)}
    p(f"\n本层已采纳编号: 首位数字集合={sorted(lead)} 序号位数集合={sorted(width)}")
    if fp:
        fp.close()


if __name__ == "__main__":
    main()
