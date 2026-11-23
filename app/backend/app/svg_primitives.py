"""SVG 解析与清理原语（自 build_release_svg.py 原样搬出，供发布构建与刷新包共用）。

放 app/ 包内: `release_build` 与 `revision_package` 用相对导入即可, 不做任何 sys.path 手术;
`build_release_svg.py` 的脚本入口自己插入 app/backend 后 `from app.svg_primitives import …`
—— `app/__init__.py` 只有一行 docstring, 导入它没有副作用。

这里只放 parse_path / poly_from_path (刷新包的几何指纹需要它们)。图层常量、
path_from_poly / clean_element / safe_parse 随发布构建改造一起搬, 不在本文件提前占位。
"""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET

from shapely.geometry import Polygon

SVG_NS = "http://www.w3.org/2000/svg"
ET.register_namespace("", SVG_NS)

ZONE_ID_RX = re.compile(r'id="([A-Z]\d-ZONE-\d+)"')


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
