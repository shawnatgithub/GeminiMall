"""SVG 解析与清理原语（自 build_release_svg.py 原样搬出，供发布构建与刷新包共用）。

放 app/ 包内: `release_build` 与 `revision_package` 用相对导入即可, 不做任何 sys.path 手术;
`build_release_svg.py` 的脚本入口自己插入 app/backend 后 `from app.svg_primitives import …`
—— `app/__init__.py` 只有一行 docstring, 导入它没有副作用。

几何原语 parse_path / poly_from_path / path_from_poly 供刷新包与发布构建共用;
图层与属性常量、clean_element / safe_parse 随发布构建改造 (Task 5) 从
build_release_svg.py 逐字搬入, 让旧脚本与新 release_build 走同一份实现。
"""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from pathlib import Path

from shapely.geometry import Polygon

SVG_NS = "http://www.w3.org/2000/svg"
ET.register_namespace("", SVG_NS)

ZONE_ID_RX = re.compile(r'id="([A-Z]\d-ZONE-\d+)"')

KEEP_LAYERS = {"layer-zones", "layer-labels", "layer-columns", "layer-voids"}
DROP_LAYERS = {"layer-walls", "layer-cores", "layer-facade", "layer-axes"}
STRIP_ATTRS = {"style", "fill", "stroke", "stroke-width", "stroke-dasharray", "opacity",
               "fill-opacity", "stroke-opacity"}


def parse_path(d: str) -> list[tuple[float, float]]:
    """解析 m/l/h/v/c/z（绝对/相对），c 采样展平。返回环顶点。"""
    tokens = re.findall(r"([MmLlHhVvCcZz])|(-?\d*\.?\d+(?:e-?\d+)?)", d)
    seq = [t[0] or t[1] for t in tokens]
    pts, cur, start, cmd, i = [], (0.0, 0.0), (0.0, 0.0), None, 0
    while i < len(seq):
        t = seq[i]
        if t.isalpha():
            cmd = t
            i += 1
            if cmd in "Zz":
                pts.append(start)
                cur = start
            continue
        if cmd in ("M", "m", "L", "l"):
            x, y = float(seq[i]), float(seq[i + 1])
            i += 2
            cur = (cur[0] + x, cur[1] + y) if cmd.islower() else (x, y)
            if cmd in "Mm" and not pts:
                start = cur
            pts.append(cur)
        elif cmd in ("H", "h"):
            x = float(seq[i]); i += 1
            cur = (cur[0] + x if cmd.islower() else x, cur[1])
            pts.append(cur)
        elif cmd in ("V", "v"):
            y = float(seq[i]); i += 1
            cur = (cur[0], cur[1] + y if cmd.islower() else y)
            pts.append(cur)
        elif cmd in ("C", "c"):
            nums = [float(v) for v in seq[i:i + 6]]; i += 6
            if cmd.islower():
                nums = [nums[0] + cur[0], nums[1] + cur[1], nums[2] + cur[0],
                        nums[3] + cur[1], nums[4] + cur[0], nums[5] + cur[1]]
            p0 = cur
            for s in range(1, 13):
                t = s / 12.0
                mt = 1 - t
                x = mt**3 * p0[0] + 3 * mt**2 * t * nums[0] + 3 * mt * t**2 * nums[2] + t**3 * nums[4]
                y = mt**3 * p0[1] + 3 * mt**2 * t * nums[1] + 3 * mt * t**2 * nums[3] + t**3 * nums[5]
                pts.append((x, y))
            cur = (nums[4], nums[5])
        else:
            i += 1
    return pts


def poly_from_path(d: str) -> Polygon:
    pts = parse_path(d)
    if len(pts) >= 3 and pts[0] == pts[-1]:
        pts = pts[:-1]
    return Polygon(pts)


def path_from_poly(poly: Polygon) -> str:
    coords = list(poly.exterior.coords)
    parts = [f"M{coords[0][0]:.3f} {coords[0][1]:.3f}"]
    parts += [f"L{x:.3f} {y:.3f}" for x, y in coords[1:]]
    parts.append("Z")
    return " ".join(parts)


def clean_element(el: ET.Element) -> None:
    for a in list(el.attrib):
        if a in STRIP_ATTRS:
            del el.attrib[a]
    for child in list(el):
        tag = child.tag.split("}")[-1]
        if tag in ("script", "metadata", "image", "foreignObject", "style"):
            el.remove(child)
        else:
            clean_element(child)


def safe_parse(src: Path) -> ET.ElementTree:
    """加固：拒绝 DTD/实体声明（防实体膨胀/外部实体），再交 ElementTree。"""
    text = src.read_text(encoding="utf-8")
    if re.search(r"<!\s*(DOCTYPE|ENTITY)", text, re.I):
        raise ValueError(f"{src}: 含 DTD/ENTITY 声明，拒绝解析")
    return ET.ElementTree(ET.fromstring(text))
