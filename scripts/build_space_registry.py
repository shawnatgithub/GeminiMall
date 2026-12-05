# -*- coding: utf-8 -*-
"""
店铺空间登记表生成
==================
输入:
  output/AX-QL-1F-t3/zones_code_draft.csv   脚本从 CAD 提取的店铺分区 (含 CAD 编号文字, 质心)
  data/L1_manual_codes.csv                  人工确认的编号 (CAD 无文字的分区)
输出:
  data/L1_spaces.csv                        正式店铺登记表 (业务数据只关联 space_code)

编码规则:
  leasing_code = 招商编号, 统一为 "NL-" + 数字 + 可选小写后缀  (NL102 → NL-102, NL101A → NL-101a)
  space_code   = 楼层-类别-编号, 如 L1-SHOP-101a, 由 leasing_code 派生, 一经发布不随图纸变动

人工编码以"坐标锚点"匹配, 而不是 L1-ZONE-xx 序号 —— 序号由脚本按位置排序生成, 图纸一改就会变。

用法: python scripts/build_space_registry.py
"""
from __future__ import annotations

import csv
import math
import re
import sys
from collections import Counter
from pathlib import Path

ANCHOR_TOL_M = 3.0     # 人工锚点与分区质心的最大允许偏差


def norm_code(raw: str) -> str:
    m = re.fullmatch(r"\s*NL-?(\d+)([A-Za-z]?)\s*", raw or "")
    # 折叠到小写, 与 shop_codes.norm_code 同口径 (拆铺后缀业务写法是小写字母)
    return f"NL-{m.group(1)}{m.group(2).lower()}" if m else ""


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    root = Path(__file__).resolve().parent.parent
    with (root / "output/AX-QL-1F-t3/zones_code_draft.csv").open(encoding="utf-8-sig") as f:
        zones = list(csv.DictReader(f))
    with (root / "data/L1_manual_codes.csv").open(encoding="utf-8-sig") as f:
        manual = list(csv.DictReader(f))

    rows, problems = [], []
    for z in zones:
        cx, cy = float(z["cx_m"]), float(z["cy_m"])
        code, src, note = norm_code(z["cad_text"]), "CAD 编号文字", ""
        hits = [m for m in manual
                if math.dist((cx, cy), (float(m["anchor_cx_m"]), float(m["anchor_cy_m"]))) <= ANCHOR_TOL_M]
        if hits:
            m = hits[0]
            mc = norm_code(m["leasing_code"])
            if code and code != mc:
                problems.append(f'{z["svg_element_id"]}: CAD 文字 {code} 与人工确认 {mc} 不一致, 以人工为准')
            code, src = mc, f'人工确认 ({m["confirmed_by"]} {m["confirmed_date"]})'
        if not code:
            problems.append(f'{z["svg_element_id"]}: 无 CAD 编号文字, 也无人工确认 → 待补')
        rows.append({"space_code": f"L1-SHOP-{code[3:]}" if code else "",
                     "leasing_code": code, "level": "L1", "category": "SHOP",
                     "area_m2": z["area_m2"], "cx_m": z["cx_m"], "cy_m": z["cy_m"],
                     "zone_id_this_run": z["svg_element_id"], "cad_text_raw": z["cad_text"],
                     "code_source": src, "note": note})

    for m in manual:
        if not any(math.dist((float(r["cx_m"]), float(r["cy_m"])),
                             (float(m["anchor_cx_m"]), float(m["anchor_cy_m"]))) <= ANCHOR_TOL_M for r in rows):
            problems.append(f'人工确认 {m["leasing_code"]} 的锚点在本次图纸中找不到店铺分区 (店铺可能被调整)')
    dup = [c for c, n in Counter(r["leasing_code"] for r in rows if r["leasing_code"]).items() if n > 1]
    problems += [f"编号重复: {c}" for c in dup]

    # 面积异常提示 (仅提示, 不阻断): 大于中位数 5 倍
    areas = sorted(float(r["area_m2"]) for r in rows)
    med = areas[len(areas) // 2]
    for r in rows:
        if float(r["area_m2"]) > 5 * med:
            r["note"] = f"面积 {r['area_m2']}㎡ 远大于中位 {med:.0f}㎡, 请确认是否主力店/是否应拆分"

    rows.sort(key=lambda r: (r["leasing_code"] == "", re.sub(r"\d+", lambda m: m.group().zfill(4), r["leasing_code"])))
    out = root / "data/L1_spaces.csv"
    with out.open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)

    src_cnt = Counter(r["code_source"].split(" (")[0] for r in rows)
    print(f"店铺 {len(rows)} 个: " + ", ".join(f"{k} {v}" for k, v in src_cnt.items()))
    print(f"已编码 {sum(1 for r in rows if r['leasing_code'])} / {len(rows)}")
    for r in rows:
        if r["note"]:
            print(f"  提示 {r['leasing_code']}: {r['note']}")
    print("问题:" if problems else "问题: 无")
    for p in problems:
        print("  -", p)
    print(f"输出: {out}")


if __name__ == "__main__":
    main()
