# -*- coding: utf-8 -*-
"""分析 DXF 的字体依赖: STYLE 表组合统计 + 本机可用性 + 实体实际用字 + 乱码与天正代理诊断。

用法: python scripts/analyze_dxf_fonts.py <dxf路径>
"""
import os
import re
import sys
from collections import Counter, defaultdict

import ezdxf

FONT_DIRS = [
    r"D:\Program Files\AutoCad\AutoCAD 2025\Fonts",
    r"D:\Program Files\Tagent\SYS",
    r"C:\Windows\Fonts",
    r"D:\Program Files\Tagent",
]

_INDEX = {}


def build_index():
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


def resolve(name):
    """按 AutoCAD 规则解析字体文件名 -> 本机完整路径, 解析不到返回 None。"""
    if not name:
        return None
    idx = build_index()
    cands = set()
    for bare in {name, name.lstrip("@"), os.path.basename(name),
                 os.path.basename(name).lstrip("@")}:
        cands.add(bare.lower())
        root, ext = os.path.splitext(bare)
        if not ext:
            for e in (".shx", ".ttf", ".otf"):
                cands.add((root + e).lower())
        else:
            cands.add((root + ".shx").lower())
            cands.add((root + ".ttf").lower())
    for c in sorted(cands):
        if c in idx:
            return idx[c]
    return None


CJK = re.compile(r"[\u4e00-\u9fff]")
MOJI = re.compile(r"[ÂÃåæç¦­°±²³µ¶·¹º»¼½¾¿À-ÿ]{2,}")


def main(path):
    sys.stdout.reconfigure(errors="replace")
    try:
        doc = ezdxf.readfile(path)
    except Exception as exc:  # noqa: BLE001
        print(f"[!] 常规读取失败({exc}), 改用 recover 模式 ...")
        from ezdxf import recover
        doc, _auditor = recover.readfile(path)

    print("=" * 92)
    print(f"文件      : {os.path.basename(path)}   ({os.path.getsize(path):,} bytes)")
    print(f"DXF 版本  : {doc.dxfversion}   文本编码: {doc.encoding}   "
          f"代码页: {doc.header.get('$DWGCODEPAGE', 'N/A')}")
    print(f"生成程序  : {doc.header.get('$ACADCREATENAME', 'N/A') or 'N/A'}   "
          f"插入单位: {doc.header.get('$INSUNITS', 'N/A')}")

    # ---------- 1. STYLE 表字体组合 ----------
    combos = defaultdict(list)
    for s in doc.styles:
        combos[(s.dxf.font or "", s.dxf.bigfont or "")].append(s.dxf.name)
    print(f"\n【1】STYLE 表共 {len(list(doc.styles))} 条, 去重后字体组合 {len(combos)} 种:")
    print(f"{'主字体 font':<20} {'大字体 bigfont':<18} {'样式数':>6}  本机可用性")
    print("-" * 92)
    missing = Counter()
    for (font, big), names in sorted(combos.items(), key=lambda kv: -len(kv[1])):
        st = []
        for f in (font, big):
            if not f:
                continue
            st.append(f"{'OK ' + os.path.basename(resolve(f)) if resolve(f) else 'MISSING:' + f}")
            if not resolve(f):
                missing[f] += len(names)
        tag = "  ".join(st) if st else "(无字体文件 -> TrueType 族名, 见下方 TTF 检查)"
        print(f"{font or '-':<20} {big or '-':<18} {len(names):>6}  {tag}")

    # ---------- 2. 实体实际使用的样式 ----------
    used = Counter()
    text_ents = 0
    for e in doc.modelspace().query("TEXT MTEXT ATTRIB ATTDEF"):
        text_ents += 1
        used[e.dxf.style] += 1
    # 块定义内部(天正/图框常用)
    for blk in doc.blocks:
        for e in blk:
            if e.dxftype() in ("TEXT", "MTEXT", "ATTRIB", "ATTDEF"):
                used[e.dxf.style] += 1
    print(f"\n【2】模型空间文字实体 {text_ents} 个; 全部(含块内)文字样式引用 {sum(used.values())} 处, "
          f"涉及 {len(used)} 个样式")
    stylemap = {s.dxf.name: (s.dxf.font or "", s.dxf.bigfont or "") for s in doc.styles}
    miss_used = []
    for name, cnt in used.most_common(18):
        f, b = stylemap.get(name, ("?", "?"))
        okflag = "OK" if (not f or resolve(f)) and (not b or resolve(b)) else "MISS-FONT"
        if okflag != "OK":
            miss_used.append((name, cnt, f, b))
        print(f"    {cnt:>7}  {name[-46:]:<46} {f or '-':<16} {b or '-':<12} {okflag}")

    # ---------- 3. 真正"被用到且缺失"的字体 ----------
    hard = Counter()
    for name, cnt, f, b in miss_used:
        for x in (f, b):
            if x and not resolve(x):
                hard[x] += cnt
    print(f"\n【3】>>> 实际被文字使用、且本机确实缺失的字体文件: "
          f"{dict(hard.most_common()) or '无'}")

    # ---------- 4. MTEXT 内联字体覆盖 ----------
    inline = Counter()
    for e in doc.modelspace().query("MTEXT"):
        for m in re.finditer(r"\\f([^;|\\]+)(?:\|[^;]*)?;", e.text):
            inline[m.group(1)] += 1
        for m in re.finditer(r"\\F([^;|\\]+)(?:\|[^;]*)?;", e.text):
            inline["(TTF)" + m.group(1)] += 1
    print(f"\n【4】MTEXT 内联字体覆盖 \\f:\\F: {dict(inline.most_common(15)) or '无'}")

    # ---------- 5. 天正代理对象 / 乱码诊断 ----------
    types = Counter(e.dxftype() for e in doc.modelspace())
    proxy = sum(v for k, v in types.items() if "PROXY" in k or k.startswith("ACAD_"))
    tch = {k: v for k, v in types.items() if k.upper().startswith(("TCH", "TSSD"))}
    print(f"\n【5】模型空间实体类型 {len(types)} 种; 代理对象 {proxy} 个; 原生天正对象 {tch or '无'}")
    print(f"    前 12 类: {dict(types.most_common(12))}")

    cn_cnt = moj = 0
    samples, mSamples = [], []
    for e in doc.modelspace().query("TEXT MTEXT"):
        t = e.plain_text() if e.dxftype() == "MTEXT" else e.dxf.text
        t = (t or "").strip()
        if CJK.search(t):
            cn_cnt += 1
            if len(samples) < 12:
                samples.append(t[:26])
        elif MOJI.search(t) and len(t) > 2:
            moj += 1
            if len(mSamples) < 12:
                mSamples.append(t[:26])
    print(f"\n【6】文本可读性: 含正常中文 {cn_cnt} 条 | 疑似 Latin-1 乱码 {moj} 条")
    print("    正常中文样例: " + " | ".join(samples))
    print("    乱码样例     : " + " | ".join(mSamples))


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1
         else r"CADFiles\GLA面积线20250429(报规版)\商业一层组合平面图.dxf")
