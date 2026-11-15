# -*- coding: utf-8 -*-
"""导出 DXF 的 STYLE 表(字体定义)并统计实体实际用到的样式; 可选检查字体文件是否本机存在。

用法: python scripts/dump_dxf_styles.py <dxf路径> [更多dxf路径...]
"""
import os
import re
import sys
from collections import Counter

import ezdxf

FONT_DIRS = [
    r"D:\Program Files\AutoCad\AutoCAD 2025\Fonts",
    r"D:\Program Files\Tagent\SYS",
    r"C:\Windows\Fonts",
]

_INDEX = {}


def build_index():
    """扫描所有字体目录, 建立 小写文件名 -> 完整路径 的索引。"""
    if _INDEX:
        return _INDEX
    for d in FONT_DIRS:
        if not os.path.isdir(d):
            continue
        for root, _dirs, files in os.walk(d):
            for f in files:
                if f.lower().endswith((".shx", ".ttf", ".otf", ".ttc", ".pfb")):
                    _INDEX.setdefault(f.lower(), os.path.join(root, f))
    return _INDEX


def find_font(name: str):
    """按 AutoCAD 规则解析字体名: 去 @ 前缀(粗体变体), 无扩展名则补 .shx。"""
    if not name:
        return None
    idx = build_index()
    cands = []
    for bare in {name, name.lstrip("@"), os.path.basename(name), os.path.basename(name).lstrip("@")}:
        cands.append(bare.lower())
        root, ext = os.path.splitext(bare)
        if not ext:
            for e in (".shx", ".ttf", ".otf"):
                cands.append((root + e).lower())
        if ext.lower() == ".shx":
            cands.append(root.lower() + ".ttf")
    for c in cands:
        if c in idx:
            return idx[c]
    return None


def dump(path: str):
    doc = ezdxf.readfile(path)
    print("=" * 78)
    print(f"文件: {path}")
    print(f"DXF 版本: {doc.dxfversion}   编码: {doc.encoding}   "
          f"生成程序: {doc.header.get('$ACADCREATENAME', '') or doc.header.get('$CREATOR', '')}")
    print(f"TEXTENCODING/代码页: {doc.header.get('$DWGCODEPAGE', '')}")

    print("\n%-28s %-24s %-20s %s" % ("STYLE 名称(截断)", "主字体 font", "大字体 bigfont", "本机可用性"))
    print("-" * 108)
    missing = Counter()
    for s in list(doc.styles):
        font, big = s.dxf.font or "", s.dxf.bigfont or ""
        h1, h2 = find_font(font), find_font(big)
        if font and not h1:
            missing[font] += 1
        if big and not h2:
            missing[big] += 1
        state = []
        if font:
            state.append(f"font:{'OK ' + os.path.basename(h1) if h1 else 'MISSING'}")
        if big:
            state.append(f"big:{'OK ' + os.path.basename(h2) if h2 else 'MISSING'}")
        print("%-28s %-24s %-20s %s" % (s.dxf.name[-28:], font or "-", big or "-",
                                         "  ".join(state) if state else "(无字体文件, 用系统 TTF 族名)"))
    print(f"\n>>> 本机缺失字体汇总: {dict(missing.most_common()) or '无'}")

    used = Counter()
    for e in doc.modelspace().query("TEXT MTEXT ATTRIB INSERT DIMENSION MULTILEADER"):
        try:
            used[e.dxf.style] += 1
        except AttributeError:
            pass
    print(f"\n布局中引用样式的文字/标注实体数: {dict(used.most_common())}")

    # MTEXT 内联字体覆盖 (\f字体名;)
    inline = Counter()
    for e in doc.modelspace().query("MTEXT"):
        for m in re.finditer(r"\\f([^;|]+)(?:\|[^;]*)?;", e.text):
            inline[m.group(1)] += 1
    if inline:
        print(f"MTEXT 内联字体覆盖: {dict(inline.most_common(20))}")


if __name__ == "__main__":
    for p in sys.argv[1:] or ["AX-QL-1F-area.dxf"]:
        try:
            dump(p)
        except Exception as exc:  # noqa: BLE001
            print(f"读取失败 {p}: {type(exc).__name__}: {exc}")
