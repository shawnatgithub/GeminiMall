# -*- coding: utf-8 -*-
"""
种子点提取 (方案验证 · 第 2 步)
================================
从手绘分区 SVG 中, 为每个分区取一个"内部代表点"(polylabel, 保证落在区域内部),
换算到 CAD 坐标, 并叠加到 DXF 自动生成的 L1_base.svg 上做体检:
  · 店铺种子 是否落在 DXF 店铺分区内, 编号是否与 CAD 文字一致
  · 公区/后勤种子 是否误落进店铺分区
  · 种子是否"压墙"(离墙线过近, 说明手绘与 CAD 有偏差)
  · 同一个 DXF 店铺分区里是否落了多个种子

用法: python scripts/seed_points.py [dxf] [hand.svg] [base.svg] [outdir]
输出: <outdir>/L1_seeds.json, <outdir>/seeds_preview.html
"""
from __future__ import annotations

import csv
import html
import json
import logging
import math
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

from shapely import STRtree
from shapely.geometry import LineString, Point, Polygon
from shapely.ops import polylabel

logging.disable(logging.CRITICAL)
sys.path.insert(0, str(Path(__file__).parent))
from compare_hand_dxf import load_hand  # noqa: E402

WALL_NEAR_M = 0.30
CAT_FIX = [("PUBLIC", re.compile(r"前场|过渡"))]
CAT_CN = {"SHOP": "店铺", "PUBLIC": "前场公区", "ATRIUM": "中庭", "P_LOBBY": "客梯厅/大堂",
          "BOH_LOBBY": "货梯/货梯厅", "SHAFT": "竖井", "FIRE_STAIR": "消防楼梯",
          "BOH_CORRIDOR": "后勤通道", "BOH_ROOM": "后勤用房", "OTHER": "未分类"}
STATUS_CN = {"conflict": "冲突", "orphan": "未落入任何区域", "near_wall": "压墙/偏差", "ok": "正常"}
STATUS_COLOR = {"conflict": "#ff4d4f", "orphan": "#b18cff", "near_wall": "#ffb020", "ok": "#3ddc84"}
NUM = r"-?\d+(?:\.\d+)?"


def svg_rings(d: str):
    """L1_base 由脚本生成, 只含 M/L/Z 绝对坐标。"""
    out, ring = [], []
    for cmd, x, y in re.findall(rf"([MLZ])\s*(?:({NUM})\s+({NUM}))?", d):
        if cmd == "M":
            if len(ring) >= 2:
                out.append(ring)
            ring = [(float(x), float(y))]
        elif cmd == "L":
            ring.append((float(x), float(y)))
        elif cmd == "Z" and ring:
            ring.append(ring[0])
    if len(ring) >= 2:
        out.append(ring)
    return out


def load_base(base_svg: Path):
    txt = base_svg.read_text(encoding="utf-8")

    def layer(name):
        m = re.search(rf'<g id="{name}"[^>]*>(.*?)</g>', txt, re.S)
        return m.group(1) if m else ""

    zones = {}
    for m in re.finditer(r'<path id="([^"]+)" class="space" d="([^"]+)"', layer("layer-zones")):
        rings = svg_rings(m.group(2))
        if rings and len(rings[0]) >= 4:
            zones[m.group(1)] = Polygon(rings[0]).buffer(0)
    lines = []
    for lay in ("layer-walls", "layer-cores"):
        for d in re.findall(r'd="([^"]+)"', layer(lay)):
            lines += [LineString(r) for r in svg_rings(d) if len(r) >= 2]
    vb = re.search(r'viewBox="([^"]+)"', txt).group(1)
    return txt, zones, lines, vb

def fit_similarity(pairs):
    """纸面点→CAD 点的相似变换 (允许镜像), 复数最小二乘 + 剔除离群配对。"""
    best = None
    for flip in (False, True):
        P = [complex(x, -y if flip else y) for (x, y), _ in pairs]
        Q = [complex(*q) for _, q in pairs]
        idx = list(range(len(P)))
        for _ in range(3):
            pm = sum(P[i] for i in idx) / len(idx)
            qm = sum(Q[i] for i in idx) / len(idx)
            a = (sum((Q[i] - qm) * (P[i] - pm).conjugate() for i in idx)
                 / sum(abs(P[i] - pm) ** 2 for i in idx))
            b = qm - a * pm
            res = [abs(a * P[i] + b - Q[i]) for i in range(len(P))]
            med = sorted(res[i] for i in idx)[len(idx) // 2]
            idx = [i for i in range(len(P)) if res[i] <= max(3 * med, 3000)]
        rs = sorted(res[i] for i in idx)
        cand = (rs[len(rs) // 2], flip, a, b, rs)
        if best is None or cand[0] < best[0]:
            best = cand
    _, flip, a, b, rs = best

    def to_cad(x, y):
        w = a * complex(x, -y if flip else y) + b
        return w.real, w.imag

    return to_cad, {"flip": flip, "scale": abs(a), "rot_deg": math.degrees(math.atan2(a.imag, a.real)),
                    "res_med_m": rs[len(rs) // 2] / 1000, "res_max_m": rs[-1] / 1000, "n_used": len(rs)}


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    root = Path(__file__).resolve().parent.parent
    dxf_path = Path(sys.argv[1]) if len(sys.argv) > 1 else root / "AX-QL-1F-area_t3-转T3.dxf"
    hand_path = Path(sys.argv[2]) if len(sys.argv) > 2 else root / "L1平面图_未完成.svg"
    base_path = Path(sys.argv[3]) if len(sys.argv) > 3 else root / "L1_base.svg"
    out = Path(sys.argv[4]) if len(sys.argv) > 4 else root / "output" / "seeds"
    out.mkdir(parents=True, exist_ok=True)

    # 1) CAD → L1_base 画布 (与 dxf_to_svg.py 相同)
    rep = json.loads((root / "output/AX-QL-1F-t3/convert_report.json").read_text(encoding="utf-8"))
    bx0, _, _, by1 = rep["crop_bbox_mm"]
    to_svg = lambda x, y: ((x - bx0) / 1000, (by1 - y) / 1000)  # noqa: E731

    # 2) 手绘 → CAD 变换
    hand = [h for h in load_hand(hand_path) if h["cat"] != "ENVELOPE"]
    for h in hand:
        if h["cat"] == "OTHER":
            for cat, rx in CAT_FIX:
                if rx.search(h["label"]):
                    h["cat"] = cat
    # 按店铺编号配对 (手绘 NL1xx ↔ CAD 文字 NL1xx), 最小二乘求相似变换 —— 比质心粗搜可靠
    draft_rows = []
    draft = root / "output/AX-QL-1F-t3/zones_code_draft.csv"
    if draft.exists():
        with draft.open(encoding="utf-8-sig") as f:
            draft_rows = list(csv.DictReader(f))
    cad_pt = {r["cad_text"]: (float(r["cx_m"]) * 1000, float(r["cy_m"]) * 1000)
              for r in draft_rows if r["cad_text"]}
    pairs = [((h["cx"], h["cy"]), cad_pt[h["label"]]) for h in hand
             if h["cat"] == "SHOP" and h["label"] in cad_pt]
    to_cad, fit = fit_similarity(pairs)
    print(f"对齐: 按编号配对 {len(pairs)} 家店铺, flip={fit['flip']} 旋转={fit['rot_deg']:.2f}° "
          f"比例={fit['scale']:.2f}  配对残差 中位 {fit['res_med_m']:.2f} m / 最大 {fit['res_max_m']:.2f} m")
    print(f"手绘区域 {len(hand)} 个")

    # 3) 底图
    base_txt, zones, lines, viewbox = load_base(base_path)
    tree = STRtree(lines)
    code_by_zone = {r["svg_element_id"]: r["cad_text"] for r in draft_rows}
    print(f"底图: 店铺分区 {len(zones)} 个, 墙/核心筒线 {len(lines)} 段")

    # 4) 种子 + 体检
    seeds, name_count = [], Counter()
    for h in hand:
        poly = h["poly"]
        p = polylabel(poly, tolerance=max(math.sqrt(poly.area) / 60, 0.01))
        cx, cy = to_cad(p.x, p.y)
        sx, sy = to_svg(cx, cy)
        name_count[h["label"]] += 1
        sid = h["label"] if name_count[h["label"]] == 1 else f'{h["label"]}#{name_count[h["label"]]}'
        pt = Point(sx, sy)
        zone = next((zid for zid, zp in zones.items() if zp.contains(pt)), None)
        near = tree.nearest(pt)
        wall_d = lines[near].distance(pt) if near is not None else 99
        seeds.append({"id": sid, "name": h["label"], "category": h["cat"],
                      "category_cn": CAT_CN.get(h["cat"], h["cat"]),
                      "cad_mm": [round(cx, 1), round(cy, 1)], "svg_m": [round(sx, 3), round(sy, 3)],
                      "hand_area_m2": round(poly.area * fit["scale"] ** 2 / 1e6, 1),
                      "in_zone": zone, "zone_cad_text": code_by_zone.get(zone, "") if zone else "",
                      "wall_dist_m": round(wall_d, 2), "issues": [],
                      "_ring": [to_svg(*to_cad(x, y)) for x, y in poly.exterior.coords]})

    per_zone = defaultdict(list)
    for s in seeds:
        if s["in_zone"]:
            per_zone[s["in_zone"]].append(s)
    for s in seeds:
        iss, hard = s["issues"], False
        if s["category"] == "SHOP":
            if not s["in_zone"]:
                iss.append("店铺种子未落入任何 DXF 店铺分区")
            elif s["zone_cad_text"] and s["zone_cad_text"] not in s["name"]:
                iss.append(f'编号不一致: 手绘 {s["name"]} ↔ CAD {s["zone_cad_text"]}'); hard = True
        elif s["in_zone"]:
            iss.append(f'{s["category_cn"]}种子落进了店铺分区 {s["in_zone"]}({s["zone_cad_text"] or "无编号"})'); hard = True
        if s["in_zone"] and len(per_zone[s["in_zone"]]) > 1:
            others = [o["name"] for o in per_zone[s["in_zone"]] if o is not s]
            iss.append(f'与 {"、".join(others)} 同落一个 CAD 店铺分区'); hard = True
        if s["wall_dist_m"] < WALL_NEAR_M:
            iss.append(f'离墙线仅 {s["wall_dist_m"]} m (疑似压墙)')
        if hard:
            s["status"] = "conflict"
        elif s["category"] == "SHOP" and not s["in_zone"]:
            s["status"] = "orphan"
        elif iss:
            s["status"] = "near_wall"
        else:
            s["status"] = "ok"
    empty_zones = [(z, code_by_zone.get(z, "")) for z in zones if z not in per_zone]

    print("\n种子体检:")
    by_cat = defaultdict(Counter)
    for s in seeds:
        by_cat[s["category_cn"]][s["status"]] += 1
    for cat, c in sorted(by_cat.items(), key=lambda kv: -sum(kv[1].values())):
        print(f"  {cat:8s} 共 {sum(c.values()):3d}  " + "  ".join(f"{STATUS_CN[k]} {v}" for k, v in c.items()))
    print(f"  DXF 店铺分区里没有种子的: {len(empty_zones)} 个 {empty_zones}")
    for s in seeds:
        if s["status"] in ("conflict", "orphan"):
            print(f"   [{STATUS_CN[s['status']]}] {s['name']}: {'；'.join(s['issues'])}")

    seed_doc = {"level": "L1", "source_hand_svg": hand_path.name, "source_dxf": dxf_path.name,
                "coord": "CAD mm (与 DXF 同一坐标系)",
                "align": {k: (round(v, 4) if isinstance(v, float) else v) for k, v in fit.items()},
                "seeds": [{k: v for k, v in s.items() if not k.startswith("_")} for s in seeds],
                "empty_dxf_zones": empty_zones}
    (out / "L1_seeds.json").write_text(json.dumps(seed_doc, ensure_ascii=False, indent=1), encoding="utf-8")
    write_preview(out / "seeds_preview.html", base_txt, viewbox, seeds)
    print(f"\n输出: {out / 'L1_seeds.json'}\n      {out / 'seeds_preview.html'}")

def write_preview(path: Path, base_txt: str, viewbox: str, seeds: list[dict]):
    inner = re.sub(r"^.*?<svg[^>]*>", "", base_txt, count=1, flags=re.S)
    inner = re.sub(r"</svg>\s*$", "", inner)
    ghost, dots = [], []
    for i, s in enumerate(seeds):
        d = "M" + " L".join(f"{x:.2f} {y:.2f}" for x, y in s["_ring"]) + "Z"
        ghost.append(f'<path class="ghost" d="{d}"/>')
        x, y = s["svg_m"]
        dots.append(f'<g class="seed st-{s["status"]}" data-i="{i}">'
                    f'<circle cx="{x}" cy="{y}" r="0.9" fill="{STATUS_COLOR[s["status"]]}"/>'
                    f'<text class="sl" x="{x + 1.1}" y="{y + 0.45}">{html.escape(s["name"])}</text></g>')
    order = list(STATUS_CN)
    rows = "".join(
        f'<tr data-i="{i}"><td><span class="dot" style="background:{STATUS_COLOR[s["status"]]}"></span>'
        f'{STATUS_CN[s["status"]]}</td><td>{html.escape(s["name"])}</td><td>{s["category_cn"]}</td>'
        f'<td>{html.escape("；".join(s["issues"]))}</td></tr>'
        for i, s in sorted(enumerate(seeds), key=lambda t: order.index(t[1]["status"])))
    stat = Counter(s["status"] for s in seeds)
    legend = " ".join(f'<span><span class="dot" style="background:{STATUS_COLOR[k]}"></span>{STATUS_CN[k]} {stat.get(k, 0)}</span>'
                      for k in STATUS_COLOR)
    seeds_js = json.dumps([{k: v for k, v in s.items() if not k.startswith("_")} for s in seeds], ensure_ascii=False)
    css = """
body{margin:0;font:13px 'Microsoft YaHei',sans-serif;background:#0b1420;color:#cfe3f0;display:flex;height:100vh}
#map{flex:1;overflow:hidden} #map svg{width:100%;height:100%;cursor:grab}
#side{width:440px;overflow:auto;border-left:1px solid #22384d;padding:10px}
.dot{display:inline-block;width:10px;height:10px;border-radius:50%;margin-right:4px;vertical-align:middle}
h3{margin:6px 0} label{display:block;margin:2px 0} table{border-collapse:collapse;width:100%;font-size:12px}
td{border-bottom:1px solid #1d3042;padding:3px;vertical-align:top} tr:hover{background:#16283a;cursor:pointer}
#info{background:#122233;padding:8px;border-radius:4px;min-height:60px;white-space:pre-wrap}
.ghost{fill:rgba(255,255,255,.04);stroke:#fff;stroke-width:.12;stroke-dasharray:.6 .35;pointer-events:none}
.sl{font-size:1.1px;fill:#fff;paint-order:stroke;stroke:#0b1420;stroke-width:.25;pointer-events:none}
.seed{cursor:pointer} .seed.hl circle{stroke:#fff;stroke-width:.4}
body.noghost .ghost,body.nolabel .sl,body.nook .st-ok,body.nozone #layer-zones{display:none}"""
    js = """
const sv=document.getElementById('sv');const vb=sv.viewBox.baseVal;
const tog=(id,cls)=>document.getElementById(id).onchange=e=>document.body.classList.toggle(cls,!e.target.checked);
tog('cGhost','noghost');tog('cLabel','nolabel');tog('cOk','nook');tog('cZone','nozone');
sv.addEventListener('wheel',e=>{e.preventDefault();const k=e.deltaY>0?1.15:1/1.15,r=sv.getBoundingClientRect();
 const mx=vb.x+(e.clientX-r.left)/r.width*vb.width,my=vb.y+(e.clientY-r.top)/r.height*vb.height;
 vb.x=mx-(mx-vb.x)*k;vb.y=my-(my-vb.y)*k;vb.width*=k;vb.height*=k;},{passive:false});
let drag=null;sv.onmousedown=e=>drag=[e.clientX,e.clientY];window.onmouseup=()=>drag=null;
window.onmousemove=e=>{if(!drag)return;const r=sv.getBoundingClientRect();vb.x-=(e.clientX-drag[0])/r.width*vb.width;
 vb.y-=(e.clientY-drag[1])/r.height*vb.height;drag=[e.clientX,e.clientY];};
function show(i,zoom){const s=S[i];document.querySelectorAll('.seed.hl').forEach(x=>x.classList.remove('hl'));
 document.querySelector('.seed[data-i="'+i+'"]').classList.add('hl');
 document.getElementById('info').textContent=`${s.name}  [${s.category_cn}]\\nCAD 坐标 ${s.cad_mm.join(', ')} mm\\n手绘面积 ${s.hand_area_m2} ㎡\\n所在 DXF 店铺分区: ${s.in_zone||'无'} ${s.zone_cad_text||''}\\n离墙线 ${s.wall_dist_m} m\\n问题: ${s.issues.join('；')||'无'}`;
 if(zoom){vb.width=40;vb.height=40*sv.clientHeight/sv.clientWidth;vb.x=s.svg_m[0]-vb.width/2;vb.y=s.svg_m[1]-vb.height/2;}}
document.querySelectorAll('.seed').forEach(g=>g.onclick=e=>{e.stopPropagation();show(+g.dataset.i,false)});
document.querySelectorAll('tr[data-i]').forEach(t=>t.onclick=()=>show(+t.dataset.i,true));"""
    page = (f'<!doctype html><html lang="zh"><head><meta charset="utf-8"><title>L1 种子点预览</title>'
            f'<style>{css}</style></head><body>'
            f'<div id="map"><svg id="sv" xmlns="http://www.w3.org/2000/svg" viewBox="{viewbox}">{inner}'
            f'<g id="ghosts">{"".join(ghost)}</g><g id="seeds">{"".join(dots)}</g></svg></div>'
            f'<div id="side"><h3>L1 种子点预览</h3>'
            f'<div>每个圆点 = 手绘图里的一个分区 (取其内部代表点, 已换算到 CAD 坐标)。底图 = DXF 自动生成的 L1_base。</div>'
            f'<p>{legend}</p>'
            f'<label><input type="checkbox" id="cGhost" checked> 手绘轮廓 (白虚线, 仅对照, 以后不再维护)</label>'
            f'<label><input type="checkbox" id="cLabel" checked> 名称</label>'
            f'<label><input type="checkbox" id="cOk" checked> "正常"的种子</label>'
            f'<label><input type="checkbox" id="cZone" checked> DXF 店铺分区 (橙色)</label>'
            f'<p style="color:#8aa">滚轮缩放 · 拖动平移 · 点圆点或表格行看详情</p>'
            f'<div id="info">点击一个种子…</div><h3>问题清单</h3><table>{rows}</table></div>'
            f'<script>const S={seeds_js};{js}</script></body></html>')
    path.write_text(page, encoding="utf-8")


if __name__ == "__main__":
    main()
