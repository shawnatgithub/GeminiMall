# -*- coding: utf-8 -*-
"""在墙体网络上用防火门/门窗线补门洞, 再做面域化, 统计能自动切出多少个"房间/通道"面。

用法: python scripts/derive_faces.py
"""
from __future__ import annotations

import json
import logging
import sys
import warnings
from pathlib import Path

import ezdxf
from shapely.geometry import LineString, MultiLineString, Point, Polygon
from shapely.ops import polygonize_full, unary_union

warnings.filterwarnings("ignore")
logging.getLogger("ezdxf").setLevel(logging.ERROR)

SRC = Path(sys.argv[1] if len(sys.argv) > 1 else "AX-QL-1F-area_t3-转T3.dxf")
OUT = Path("output/derive_faces")
OUT.mkdir(parents=True, exist_ok=True)

BRIDGE_KEYS = ("A-FIRE-DOOR", "A-WBLK", "A-DOOR", "DOOR")
WALL_KEYS = ("A-WALL", "INTERNAL WALL", "A-HDRL", "S-0-WALL", "WALL", "A-DETL-METAL")
STOP_KEYS = ("A-EVTR", "A-STAIR", "A-LATRINE", "A-HOLE", "A-DOWN", "S-0-COLS", "S-1-COLS",
             "COLS-DASH", "TZ", "A-FIRE-DOOR", "A-WBLK", "DOOR")
SHOP_LAYER = "店铺分区"


def segs(e):
    t = e.dxftype()
    try:
        if t == "LINE":
            yield LineString([(e.dxf.start.x, e.dxf.start.y), (e.dxf.end.x, e.dxf.end.y)])
        elif t in ("LWPOLYLINE", "POLYLINE"):
            from ezdxf.path import make_path
            pts = [(p.x, p.y) for p in make_path(e).flattening(30.0)]
            if len(pts) >= 2:
                yield LineString(pts)
        elif t in ("ARC", "CIRCLE", "ELLIPSE", "SPLINE"):
            from ezdxf.path import make_path
            pts = [(p.x, p.y) for p in make_path(e).flattening(30.0)]
            if len(pts) >= 2:
                yield LineString(pts)
    except Exception:
        pass


def main() -> None:
    doc = ezdxf.readfile(str(SRC))
    msp = doc.modelspace()
    from ezdxf.disassemble import recursive_decompose

    walls, bridges, shops, gnd = [], [], [], []
    for e in recursive_decompose(msp):
        if e.dxftype() == "ACAD_PROXY_ENTITY":
            continue
        L = e.dxf.layer.upper()
        if e.dxf.layer == SHOP_LAYER:
            if e.closed:
                from ezdxf.path import make_path
                pts = [(p.x, p.y) for p in make_path(e).flattening(5.0)]
                if len(pts) >= 3:
                    p = Polygon(pts)
                    if p.area > 1e6:
                        shops.append(p.buffer(0))
            continue
        if "GROUND" in L:
            gnd.extend(list(segs(e)))
        elif any(k in L for k in BRIDGE_KEYS):
            bridges.extend(list(segs(e)))
        elif any(k in L for k in WALL_KEYS):
            walls.extend(list(segs(e)))
        elif any(k in L for k in STOP_KEYS):
            walls.extend(list(segs(e)))

    net = unary_union(walls + bridges)
    polys, cut_edges, not_valid, holes = polygonize_full(net)
    faces = [g for g in polys.geoms if isinstance(g, Polygon) and g.area > 2e6]
    faces.sort(key=lambda p: -p.area)

    shop_u = unary_union(shops)
    cands = []
    if gnd:
        gpolys, _, _, _ = polygonize_full(unary_union(gnd))
        cands = [g for g in gpolys.geoms if isinstance(g, Polygon) and g.contains(shop_u)]
    envelope = min(cands, key=lambda p: p.area) if cands else None

    unassigned = []
    for f in faces:
        if envelope is not None and not f.intersects(envelope):
            continue
        ov = max((f.intersection(s).area / f.area for s in shops), default=0.0)
        if ov <= 0.5:
            unassigned.append(f)

    assigned = []
    free = unassigned
    if envelope is not None:
        circ = []
        for f in free:
            if not f.intersects(envelope):
                continue
            g = f.intersection(envelope).buffer(0)
            for part in getattr(g, "geoms", [g]):
                if part.area > 2e6:
                    circ.append(part)
    else:
        circ = free
    report = {
        "source": str(SRC),
        "net_segments": len(walls) + len(bridges),
        "bridge_segments": len(bridges),
        "ground_segments": len(gnd),
        "cut_edges": len(list(cut_edges.geoms)),
        "not_valid": len(list(not_valid.geoms)),
        "faces_gt_2m2": len(faces),
        "faces_area_total_m2": round(sum(f.area for f in faces) / 1e6, 1),
        "envelope_area_m2": round(envelope.area / 1e6, 1) if envelope else None,
        "shop_faces": len(shops),
        "circulation_faces": len(circ),
        "circulation_area_m2": round(sum(f.area for f in circ) / 1e6, 1),
        "circulation_area_band_m2": [[round(f.area / 1e6, 1), round(f.centroid.x / 1000, 1),
                                      round(f.centroid.y / 1000, 1)] for f in circ[:60]],
        "largest_faces_m2": [round(f.area / 1e6, 1) for f in faces[:15]],
    }
    (OUT / "derive_faces_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    eb = envelope.bounds if envelope else (0, 0, 1, 1)
    W = (eb[2] - eb[0]) / 1000 + 10
    H = (eb[3] - eb[1]) / 1000 + 10
    offx = lambda x: (x - eb[0]) / 1000 + 5
    offy = lambda y: (eb[3] - y) / 1000 + 5

    def d(poly):
        return "M" + "L".join(f"{offx(px):.1f} {offy(py):.1f}"
                              for px, py in poly.exterior.coords) + "Z"

    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W:.0f} {H:.0f}">',
             '<rect width="100%" height="100%" fill="#0d1727"/>',
             '<style>.c{fill:rgba(60,200,120,.35);stroke:#2fa46a;stroke-width:.1}'
             '.s{fill:rgba(240,166,60,.4);stroke:#f0a63c;stroke-width:.1}'
             '.e{fill:none;stroke:#4aa3ff;stroke-width:.4}'
             'text{font:2.5px sans-serif;fill:#e6edf5}</style>']
    if envelope:
        parts.append(f'<path class="e" d="{d(envelope)}"/>')
    parts.append('<g>')
    for f in circ:
        parts.append(f'<path class="c" d="{d(f)}"/>')
    parts.append('</g><g>')
    for s in shops:
        parts.append(f'<path class="s" d="{d(s)}"/>')
    parts.append('</g>')
    for f in circ[:60]:
        parts.append(f'<text x="{offx(f.centroid.x):.1f}" y="{offy(f.centroid.y):.1f}" '
                     f'text-anchor="middle">{f.area/1e6:.0f}</text>')
    parts.append("</svg>")
    svg = "".join(parts)
    (OUT / "faces.svg").write_text(svg, encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2)[:2000])


if __name__ == "__main__":
    main()
