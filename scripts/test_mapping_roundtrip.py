# -*- coding: utf-8 -*-
"""映射表往返测试: 在副本上模拟人工修改 (含 Excel 常见的 GBK 保存), 重跑后检查是否保留/报错。
用法: python -I scripts/test_mapping_roundtrip.py <副本csv路径>"""
import csv
import sys
from pathlib import Path

p = Path(sys.argv[1])
with p.open(encoding="utf-8-sig", newline="") as f:
    rows = list(csv.DictReader(f))
    fields = list(rows[0])
for r in rows:
    if r["最终招商编号"] == "NL-103":
        r["人工修改编号(可改)"] = "nl150"          # 情况1: 填人工编号 (小写/无横杠, 应被规范化为 NL-150)
        r["备注(可改)"] = "测试: 招商调整"
    if r["最终招商编号"] == "NL-104":
        r["最终招商编号"] = "NL-102"              # 情况2: 直接改最终列, 且与 NL-102 重复 → 应报"编号重复"
with p.open("w", encoding="gbk", newline="") as f:  # 情况3: Excel 另存为 GBK
    w = csv.DictWriter(f, fieldnames=fields)
    w.writeheader()
    w.writerows(rows)
print("已写入测试修改 (GBK):", p)
