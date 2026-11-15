# -*- coding: utf-8 -*-
"""DXF 结构体检：图层语义、闭合多段线、文字编码、空间分布聚类。输出 JSON + 控制台摘要。"""
from __future__ import annotations

import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

import ezdxf

DXF_PATH = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("AX-QL-1F-area.dxf")
OUT_JSON = Path(sys.argv[2]) if len(sys.argv) > 2 else Path("output/AX-QL-1F/analysis.json")


def text_of(e) -> str:
    try:
        if e.dxftype() == "TEXT":
            return e.dxf.text.strip()
        if e.dxftype() == "MTEXT":
            return e.plain_text().strip().replace("\n", " ")
    except Exception:
        pass
    return ""


def rep_point(e):
    """实体的代表点，用于空间聚类。"""
    try:
        t = e.dxftype()
        if t == "LWPOLYLINE":
            p = e[0]
            return (p[0], p[1])
        if t == "POLYLINE":
            v = e.vertices[0]
            return (v.dxf.location.x, v.dxf.location.y)
        if t in ("LINE",):
            return (e.dxf.start.x, e.dxf.start.y)
        if t in ("TEXT", "MTEXT", "INSERT", "POINT"):
            p = e.dxf.insert
            return (p.x, p.y)
        if t in ("CIRCLE", "ARC"):
            p = e.dxf.center
            return (p.x, p.y)
        if t == "HATCH":
            p = e.paths[0].vertices[0] if hasattr(e.paths[0], "vertices") else None
            return (p[0], p[1]) if p else None
    except Exception:
        return None
    return None


def main() -> None:
    doc = ezdxf.readfile(str(DXF_PATH))
    msp = doc.modelspace()
    h = doc.header

    layer_types: dict[str, Counter] = defaultdict(Counter)
    closed_by_layer: Counter = Counter()
    open_by_layer: Counter = Counter()
    texts_by_layer: dict[str, list[str]] = defaultdict(list)
    text_total: Counter = Counter()
    insert_blocks: Counter = Counter()
    type_total: Counter = Counter()
    cluster: Counter = Counter()
    layer_of_cluster: dict[tuple, Counter] = defaultdict(Counter)
    no_point = 0

    for e in msp:
        layer = e.dxf.layer
        t = e.dxftype()
        layer_types[layer][t] += 1
        type_total[t] += 1
        if t == "LWPOLYLINE":
            (closed_by_layer if e.closed else open_by_layer)[layer] += 1
        elif t == "POLYLINE":
            try:
                (closed_by_layer if e.is_closed else open_by_layer)[layer] += 1
            except Exception:
                open_by_layer[layer] += 1
        if t in ("TEXT", "MTEXT"):
            text_total[layer] += 1
            s = text_of(e)
            if s and len(texts_by_layer[layer]) < 8 and s not in texts_by_layer[layer]:
                texts_by_layer[layer].append(s)
        if t == "INSERT":
            insert_blocks[e.dxf.name] += 1
        p = rep_point(e)
        if p is None:
            no_point += 1
        else:
            cell = (round(p[0] / 100000) * 100, round(p[1] / 100000) * 100)  # 100m 格, 单位 m
            cluster[cell] += 1
            layer_of_cluster[cell][layer] += 1

    layers_table = []
    for lyr in doc.layers:
        name = lyr.dxf.name
        layers_table.append({
            "name": name,
            "color": lyr.dxf.color,
            "off": not lyr.is_on(),
            "frozen": lyr.is_frozen(),
            "entities": sum(layer_types.get(name, {}).values()),
        })

    top_cells = []
    for cell, n in cluster.most_common(12):
        top_cells.append({
            "cell_km": [cell[0] / 1000, cell[1] / 1000],
            "entities": n,
            "top_layers": layer_of_cluster[cell].most_common(6),
        })

    report = {
        "file": str(DXF_PATH),
        "dxf_version": doc.dxfversion,
        "encoding": doc.encoding,
        "insunits": h.get("$INSUNITS"),
        "extmin": list(h.get("$EXTMIN", (0, 0, 0))),
        "extmax": list(h.get("$EXTMAX", (0, 0, 0))),
        "layouts": {name: len(doc.layout(name)) for name in doc.layout_names()},
        "entity_type_totals": type_total.most_common(),
        "modelspace_entities": len(msp),
        "layers": sorted(layers_table, key=lambda r: -r["entities"]),
        "closed_lwpolyline_by_layer": closed_by_layer.most_common(),
        "open_polyline_by_layer": open_by_layer.most_common(),
        "text_counts_by_layer": text_total.most_common(),
        "text_samples_by_layer": dict(texts_by_layer),
        "insert_blocks_top": insert_blocks.most_common(20),
        "spatial_clusters_100m": top_cells,
        "entities_without_point": no_point,
    }
    OUT_JSON.parent.mkdir(parents=True, exist_ok=True)
    OUT_JSON.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"DXF {doc.dxfversion} | encoding={doc.encoding} | INSUNITS={h.get('$INSUNITS')} (4=mm)")
    print(f"模型空间实体: {len(msp)} | 图层总数: {len(layers_table)}")
    print(f"布局: {report['layouts']}")
    print("\n== 实体类型 ==}")
    for t, n in type_total.most_common(15):
        print(f"  {t:14s} {n}")
    print("\n== 有实体的图层 (按数量) ==")
    for r in report["layers"]:
        if r["entities"] == 0:
            continue
        tc = layer_types[r["name"]]
        flag = "OFF" if r["off"] else "on "
        print(f"  [{flag}] {r['name'][:44]:44s} n={r['entities']:6d} closed={closed_by_layer.get(r['name'],0):4d} "
              f"text={text_total.get(r['name'],0):4d}  {dict(tc.most_common(4))}")
    print("\n== 空间聚类 (100m 格, km 坐标) ==")
    for c in top_cells:
        print(f"  {c['cell_km']} n={c['entities']}  {c['top_layers'][:4]}")
    print(f"\nJSON 报告: {OUT_JSON}")


if __name__ == "__main__":
    main()