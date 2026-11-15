# -*- coding: utf-8 -*-
r"""映射表漂移校对: 同一楼层的新一版图纸产物 vs 现有成果, 按最终招商编号逐条比对。
用于判断 CAD 重新导出后店铺数据是否变化 (新增/消失/面积变化/编号变化)。
用法:
  python scripts/dxf_to_svg.py --level L1 --dxf <新版.dxf> --out output/_drift_1F
  python scripts/shop_codes.py --level L1 --dxf <新版.dxf> --out output/_drift_1F \
         --base-svg output/_drift_1F/L1_base.svg --mapping <绝对路径>output/_drift_1F/mapping/L1_shop_mapping.csv
  python scripts/drift_report.py --level L1 --new output/_drift_1F/mapping/L1_shop_mapping.csv [-o 报告.txt]
"""
from __future__ import annotations

import argparse
import csv
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from level_config import ROOT  # noqa: E402
from shop_codes import C_AREA, C_AUTO, C_CAD, C_FINAL, C_HOW, C_X, C_Y, C_ZONE, to_float  # noqa: E402

TOL_AREA = 0.03      # 面积变化提示阈值 3%
TOL_POS = 3.0        # 判断"同一家店铺"的中心点容差 (m)


def load(path: Path):
    with path.open(encoding="utf-8-sig", newline="") as f:
        return [r for r in csv.DictReader(f) if to_float(r[C_X]) is not None]


def pair(new, old):
    """优先按最终编号配对; 编号缺失或重复时按中心坐标就近配对。"""
    by_code = {}
    for r in old:
        by_code.setdefault(r[C_FINAL], r)
    used, pairs, added = set(), [], []
    for r in new:
        o = by_code.get(r[C_FINAL])
        if o is None or o[C_ZONE] in used:
            cand = [(max(abs(to_float(r[C_X]) - to_float(x[C_X])),
                         abs(to_float(r[C_Y]) - to_float(x[C_Y]))), x)
                    for x in old if x[C_ZONE] not in used]
            cand = [c for c in cand if c[0] <= TOL_POS]
            if not cand:
                added.append(r)
                continue
            o = min(cand, key=lambda c: c[0])[1]
        used.add(o[C_ZONE])
        pairs.append((r, o))
    removed = [r for r in old if r[C_ZONE] not in used]
    return pairs, added, removed


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description="映射表漂移校对")
    ap.add_argument("-l", "--level", required=True)
    ap.add_argument("--new", required=True, type=Path, help="新一版图纸生成的映射表")
    ap.add_argument("--old", type=Path, default=None, help="现有成果映射表, 默认 data/{楼层}_shop_mapping.csv")
    ap.add_argument("-o", "--out", type=Path, help="报告写入该文件 (UTF-8, 避开 PowerShell 管道乱码)")
    ns = ap.parse_args()
    if ns.out:
        ns.out.parent.mkdir(parents=True, exist_ok=True)
        sys.stdout = open(ns.out, "w", encoding="utf-8")
    new_p, old_p = Path(ns.new), (ns.old or ROOT / "data" / f"{ns.level}_shop_mapping.csv")
    new, old = load(new_p), load(old_p)
    pairs, added, removed = pair(new, old)

    print(f"=== {ns.level} 漂移校对: {new_p.name} vs {old_p.name} ===")
    print(f"分区/行数: 新 {len(new)}  旧 {len(old)}  可配对 {len(pairs)}  新增 {len(added)}  消失 {len(removed)}")
    tot_new = sum(to_float(r[C_AREA]) or 0 for r in new)
    tot_old = sum(to_float(r[C_AREA]) or 0 for r in old)
    print(f"面积合计: 新 {tot_new:.2f}㎡  旧 {tot_old:.2f}㎡  差 {tot_new - tot_old:+.2f}㎡")

    n_area = n_code = n_cad = n_how = 0
    for r, o in pairs:
        a, b = to_float(r[C_AREA]) or 0, to_float(o[C_AREA]) or 0
        if b and abs(a - b) / b > TOL_AREA:
            n_area += 1
            print(f"  [面积] {r[C_FINAL]}: {b:.2f} → {a:.2f}㎡ ({(a - b) / b:+.1%})  {o[C_ZONE]}→{r[C_ZONE]}")
        if r[C_FINAL] != o[C_FINAL]:
            n_code += 1
            print(f"  [编号] {o[C_FINAL]} → {r[C_FINAL]}  ({o[C_ZONE]}→{r[C_ZONE]})")
        if (r[C_AUTO] or "") != (o[C_AUTO] or ""):
            n_cad += 1
            print(f"  [CAD自动编号] {r[C_FINAL]}: {o[C_AUTO] or '-'} → {r[C_AUTO] or '-'}"
                  f"  (原文 {o[C_CAD] or '-'} → {r[C_CAD] or '-'})")
        if r[C_HOW] != o[C_HOW]:
            n_how += 1
            print(f"  [匹配方式] {r[C_FINAL]}: {o[C_HOW]} → {r[C_HOW]}")
    for r in added:
        print(f"  [新增] {r[C_FINAL] or '(无编号)'} {r[C_AREA]}㎡ {r[C_ZONE]} 原文 {r[C_CAD] or '-'}")
    for r in removed:
        print(f"  [消失] {r[C_FINAL] or '(无编号)'} {r[C_AREA]}㎡ {r[C_ZONE]} 原文 {r[C_CAD] or '-'}")

    print(f"\n小结: 面积变化 {n_area}, 编号变化 {n_code}, CAD 原文变化 {n_cad}, 匹配方式变化 {n_how}, "
          f"新增 {len(added)}, 消失 {len(removed)}")
    ids_new = sorted(r[C_ZONE] for r in new)
    print(f"分区ID 排序后是否相同: {ids_new == sorted(r[C_ZONE] for r in old)}"
          f" (编号↔分区ID 对应关系变化 {sum(1 for r, o in pairs if r[C_ZONE] != o[C_ZONE])} 个)")
    if ns.out:
        sys.stdout = sys.__stdout__
        sys.stdout.reconfigure(encoding="utf-8")
        print(f"报告已写入 {ns.out}", flush=True)


if __name__ == "__main__":
    main()
