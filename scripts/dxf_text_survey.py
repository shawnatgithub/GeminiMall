# -*- coding: utf-8 -*-
"""全图纸文字普查: 遍历模型空间/布局/块定义内的文字, 按"正常中文 / 乱码 / 纯ASCII"分类,
并关联其样式的字体与本机可用性, 定位乱码到底来自缺字体还是编码错误。

用法: python scripts/dxf_text_survey.py <dxf路径>
"""
import os
import re
import sys
from collections import Counter, defaultdict

import ezdxf

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__))))
from analyze_dxf_fonts import resolve, CJK  # noqa: E402

# GBK 字节被当作 Latin-1/cp1252 解读后的典型乱码特征
MOJI = re.compile(r"[ÂÃåæçèéêëìíîïñòóôõöùúûüýÿ-]{2,}")
TCH_KEEP = re.compile(r"(?u)[\u4e00-\u9fff]")


def classify(t):
    if not t or not t.strip():
        return "empty"
    if CJK.search(t):
        return "cn_ok"
    if MOJI.search(t):
        return "mojibake"
    return "ascii"


def texts_of(entity):
    ty = entity.dxftype()
    try:
        if ty == "MTEXT":
            return [entity.plain_text()]
        if ty in ("TEXT", "ATTRIB", "ATTDEF"):
            return [entity.dxf.text]
        if ty == "DIMENSION":
            return [entity.dxf.text]
    except Exception:  # noqa: BLE001
        return []
    if ty.startswith("TCH") or "PROXY" in ty:
        # 天正/代理对象: 文本在原始标签流 xtags 中
        out = []
        tags = getattr(entity, "xtags", None) or getattr(entity, "tags", None)
        if tags is not None:
            for cv in tags:
                if isinstance(cv.value, str) and cv.value.strip() and cv.code not in (0, 5, 100, 102, 340, 341, 330):
                    out.append(cv.value)
        return out
    return []


def main(path):
    sys.stdout.reconfigure(errors="replace")
    doc = ezdxf.readfile(path)
    styles = {s.dxf.name: (s.dxf.font or "", s.dxf.bigfont or "") for s in doc.styles}

    buckets = defaultdict(list)
    by_style = defaultdict(Counter)
    per_block = Counter()
    proxy_types = Counter()
    total = 0

    def scan(container, where):
        nonlocal total
        for e in container:
            ty = e.dxftype()
            if "PROXY" in ty or ty.startswith(("TCH", "TSSD")):
                proxy_types[ty] += 1
            if ty not in ("TEXT", "MTEXT", "ATTRIB", "ATTDEF", "DIMENSION") \
                    and not ty.startswith("TCH") and "PROXY" not in ty:
                continue
            st = ""
            try:
                st = e.dxf.style
            except AttributeError:
                pass
            for t in texts_of(e):
                t = (t or "").strip()
                if not t:
                    continue
                total += 1
                cat = classify(t)
                by_style[st][cat] += 1
                per_block[where] += 1
                if len(buckets[cat]) < 60:
                    f, b = styles.get(st, ("?", "?"))
                    buckets[cat].append((where, ty, st[-34:], f, b, t[:34]))

    scan(doc.modelspace(), "MODEL")
    for layout in doc.layouts:
        if layout.name != "Model":
            scan(layout, "PAPER:" + layout.name[-14:])
    for blk in doc.blocks:
        if not blk.name.startswith(("*Paper", "*Model")):
            scan(blk, "BLOCK:" + blk.name[-30:])

    print("=" * 96)
    print(f"文件: {os.path.basename(path)}   可提取文字条目: {total}")
    print(f"\n--- 分类统计 ---")
    for k, v in Counter(classify(t[5]) for t in [x for lst in buckets.values() for x in lst]).items():
        print(f"    {k:10s} (样例计数, 上限60) {v}")
    print(f"    总计扫描到文字条目: {total}")

    print(f"\n--- 代理/天正对象统计 (DXF 中是否保留了原生天正实体) ---")
    print(f"    {dict(proxy_types.most_common()) or '无'}")

    print(f"\n--- 文字来源分布 (前 15) ---")
    for where, cnt in per_block.most_common(15):
        print(f"    {cnt:>6}  {where}")

    for cat, label in (("cn_ok", "正常中文"), ("mojibake", "疑似乱码"), ("ascii", "纯ASCII/数字")):
        rows = buckets.get(cat, [])
        print(f"\n--- {label} 样例 ({len(rows)} 条展示) ---")
        for where, ty, st, f, b, t in rows[:22]:
            miss = [x for x in (f, b) if x and not resolve(x)]
            flag = "  << 缺字体:" + ",".join(miss) if miss else ""
            print(f"    [{where[:24]:<24}] {ty:<10} {st:<34} {f or '-':<14}{b or '-':<12} {t}{flag}")
        if not rows:
            print("    (无)")

    print(f"\n--- 含乱码文字的样式 -> 字体映射 ---")
    for st, c in sorted(by_style.items(), key=lambda kv: -kv[1].get("mojibake", 0)):
        if c.get("mojibake"):
            f, b = styles.get(st, ("?", "?"))
            print(f"    mojibake={c['mojibake']:>4} cn_ok={c.get('cn_ok', 0):>4}  {st[:40]:<40} {f or '-'} + {b or '-'}")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1
         else r"CADFiles\GLA面积线20250429(报规版)\商业一层组合平面图.dxf")
