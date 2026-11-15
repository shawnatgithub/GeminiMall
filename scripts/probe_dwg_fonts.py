# -*- coding: utf-8 -*-
"""从 DWG 二进制中直接提取字体引用: 扫描 ASCII 与 UTF-16LE 字符串, 匹配字体文件名/字体族名。

用法: python scripts/probe_dwg_fonts.py <dwg路径> [更多dwg路径...]
"""
import re
import sys
from collections import Counter

FONT_EXT = re.compile(r"[A-Za-z0-9_\-().+ ]{1,40}?\.(?:shx|ttf|otf|ttc)", re.I)
FONT_WORDS = re.compile(
    r"(?i)^(?:sim(?:sun|hei|kai|fang|lishu|yaohti|ming|song)|song|hei|kai|fang|"
    r"msyh|msyhui|yahei|dengxian|simsun|arial|romans|simplex|txt|isocp|gbenor|gbeitc|"
    r"gbcbig|hzdx|hzfs|tssdchn|tssdeng|tssd|gtl|composite|superos|fs64s|type|spec|"
    r"acad|amigosd|cyrillic|ital|bold|thk|zh QuanGuo|MTCAGCS|CHS|TIANZHENG|TZ)"
)
CN = re.compile(r"[\u4e00-\u9fff]")


def strings_ascii(data: bytes):
    """常规可打印字节串 (>=3)。"""
    for m in re.finditer(rb"[\x20-\x7e]{3,}", data):
        yield m.group().decode("ascii", "ignore")


def strings_utf16(data: bytes):
    """UTF-16LE 字符串: 奇偶两个对齐偏移都扫。"""
    for start in (0, 1):
        chunk = data[start:]
        for m in re.finditer(rb"(?:[\x20-\x7e]\x00){3,}", chunk):
            yield m.group().decode("utf-16-le", "ignore")


def cn_utf16(data: bytes):
    """提取包含中日韩字符的 UTF-16LE 片段, 用于判断文字是否真为乱码。"""
    out = []
    for start in (0, 1):
        d = data[start:]
        i = 0
        n = len(d) - 1
        while i < n:
            cp = d[i] | (d[i + 1] << 8)
            if 0x4E00 <= cp <= 0x9FFF or 0x3000 <= cp <= 0x30FF or cp in (0xFF08, 0xFF09):
                j = i
                buf = []
                while j < n:
                    c = d[j] | (d[j + 1] << 8)
                    if 0x20 <= c <= 0x7E or 0x4E00 <= c <= 0x9FFF or 0x3000 <= c <= 0x30FF \
                            or 0xFF00 <= c <= 0xFFEF:
                        buf.append(chr(c))
                        j += 2
                    else:
                        break
                if len(buf) >= 3 and CN.search("".join(buf)):
                    out.append("".join(buf))
                i = max(j, i + 2)
            else:
                i += 2
    return out


def probe(path: str):
    data = open(path, "rb").read()
    ver = data[:6].decode("ascii", "ignore")
    print("=" * 78)
    print(f"文件: {path}\n大小: {len(data):,} bytes   DWG 版本标记: {ver}")

    fonts = Counter()
    for s in list(strings_ascii(data)) + list(strings_utf16(data)):
        for m in FONT_EXT.findall(s):
            fonts[m.strip()] += 1
        if FONT_WORDS.match(s.strip()) and "." not in s:
            fonts[f"[族名] {s.strip()}"] += 1

    print(f"\n--- 字体文件/字体名引用 ({len(fonts)} 种) ---")
    for name, cnt in sorted(fonts.items(), key=lambda kv: (-kv[1], kv[0].lower())):
        print(f"   {cnt:6d}  {name}")

    # 样式名候选: 常见中英文样式
    styles = Counter(s for s in list(strings_ascii(data)) + list(strings_utf16(data))
                     if re.fullmatch(r"[A-Za-z][A-Za-z0-9_$\-\u4e00-\u9fff]{1,30}", s.strip())
                     and re.search(r"(?i)^(tssd|tzh|tz|hz|cn|zh|gb|win|arch|text|wz|bz|标注|文字)", s.strip()))
    if styles:
        print(f"\n--- 疑似文字样式名 ---")
        for name, cnt in styles.most_common(40):
            print(f"   {cnt:6d}  {name.strip()}")

    cn = Counter(x for x in cn_utf16(data) if len(x) <= 60)
    print(f"\n--- DWG 内含中文文本片段 (UTF-16LE 可解码 {len(cn)} 种, 总 {sum(cn.values())}) ---")
    for txt, cnt in cn.most_common(25):
        print(f"   {cnt:5d}  {txt}")
    if not cn:
        print("   (未检出可直接解码的中文 -> 文字可能以 GBK 字节或代理对象形式存储)")

    # 天正代理对象与 COMPLEX/未知记录
    for tag in (b"TCH_", b"TSSD_", b"ACAD_PROXY", b"SKY_", b"TH_"):
        print(f"   出现 {tag.decode():10s}: {data.count(tag):,} 次")
    print(f"   出现 GBK 双字节中文序列: "
          f"{sum(1 for m in re.finditer(rb'[\xb0-\xf7][\xa1-\xfe]', data)):,} 处")


if __name__ == "__main__":
    for p in sys.argv[1:] or [r"CADFiles\GLA面积线20250429(报规版)\PL01~TLST07平面图\商业一层组合平面图.dwg"]:
        probe(p)
