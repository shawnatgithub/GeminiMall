# -*- coding: utf-8 -*-
"""
店铺编号映射: 自动匹配 + 表格人工修正（楼层参数化）
=========================================
1. 从 DXF 读取"店铺分区"闭合线和设计阶段的店铺编号文字 (NL101 / NL101a / NL-101A ...),
   文字落在哪个分区里, 就是哪个分区的编号 (分区内没有文字时, 取 3 m 内最近的一个)
   一个分区里出现多个编号 (含 NL219+NL218 这种合并写法) 时不自动取值, 标红待人工指定
2. 生成映射表 data/{楼层}_shop_mapping.csv —— 用 Excel 打开即可修改:
     · 只需改"人工修改编号(可改)"和"备注(可改)"两列; 留空 = 采用自动编号
     · 直接改"最终招商编号"也会被识别为人工修改
3. 重跑本脚本: 人工修改按店铺位置(中心坐标)保留, 图纸更新、分区序号变了也不会丢
4. 同时输出: 正式登记表 data/{楼层}_spaces.csv、带编码的 SVG、可视化核对页

楼层 / DXF / 底图 / 映射表 / 图层名 的默认路径由 scripts/level_config.py 提供。
编号命名口径 (NL-xxx / L-xxx / B1-xx) 由 CODE_RULES + LEVELS["code_rule"] 决定,
改名看 --code-rule 与文档《DXF到SVG加工管线（含验证）》的“招商编号改名”一节。
用法: python scripts/shop_codes.py --level L2
      python scripts/shop_codes.py -l L1 --mapping data/L1_shop_mapping.csv
      python scripts/shop_codes.py -l L4 --code-rule L        # 只试新口径, 不改登记值
旧的位置参数仍可用: python scripts/shop_codes.py [dxf] [base_svg] [mapping_csv]
"""
from __future__ import annotations

import argparse
import csv
import html
import json
import logging
import math
import re
import sys
from collections import Counter
from pathlib import Path

import ezdxf
from ezdxf.disassemble import recursive_decompose
from ezdxf.path import make_path
from shapely.geometry import Point, Polygon
from shapely.ops import polylabel

logging.disable(logging.CRITICAL)
sys.path.insert(0, str(Path(__file__).parent))
from compare_hand_dxf import dedupe  # noqa: E402
from level_config import add_level_args, config  # noqa: E402
from seed_points import load_base  # noqa: E402

LEVEL = "L1"             # 由 main() 按 --level 覆盖
SHOP_LAYER = "店铺分区"  # 由 main() 按 --shop-layer 覆盖
ANCHOR_TOL_M = 3.0      # 新旧映射按店铺中心匹配的容差
NEAR_TEXT_M = 3.0       # 分区内无编号文字时, 允许取分区外多远的文字
AREA_CHANGE = 0.03      # 面积变化超过 3% 提示
LABEL_MIN_PX = 12       # 核对页编号在屏幕上的最小字号(px), 任何缩放级别下都不低于它
LABEL_SAFETY = 1.04     # 下限再留 4% 余量: 显示器缩放/<100% 浏览器缩放时不会掉到 11.9x
LABEL_FS_MIN, LABEL_FS_MAX = 0.9, 2.2   # 按面积自适应的字号上下限(SVG 单位 = m)
# 编号规则库: 楼层→规则由 level_config.LEVELS["code_rule"] 指定, 默认与 L1 相同。
#   现用规则: L (L1~L5, 招商口径) / B1 (负一层); NL 是图纸旧写法, 只剩 L6 与
#   未登记楼层的默认值; Lcad 是“图纸也改写 Lxxx”的过渡版, 未登记到任何楼层。
#   四条路线都由 rename_rule() 生成或同构, 见下。
#   rx    单个编号 (带 (\d+) 数字组 与 ([A-Za-z]?) 后缀组), 允许前后带连接符
#   one   合并写法里的一段 (如 "NL219+NL218" 写在一个文字实体里, 2F 出现)
#   head  规范化后的前缀, norm_code 拼 head + 数字 + 小写后缀; 空间编码取 head 之后的部分
#   key   供漏号硬检查使用: 文本含该关键字且含数字却未通过 rx → 判定为被过滤器吞掉
#   probe 漏号检查用的宽松形态: 前缀紧跟数字, 允许前后带少量连接符/多字母后缀
#         (如 NL201AB、+NL338)。不能只用"含 key + 有数字": B1 的 key="B1" 会撞上
#         B1-4区/B3-B1/B1电梯厅那类注释; 真编号均为 ASCII, 含中文(乱码)当噪声。
#   family 探查阶段的"编号族"宽松形态 (probe_zone_texts.py 的 --code-rx),
#         只做归类不做取舍, 目的是看清这一层的编号到底长什么样。
# 允许前后带连接符: L3 把 "NL337+NL338" 拆成两个文字实体写, 第二个是 "+NL338";
# 不容忍就会静默丢号 (同 L1 曾因小写后缀丢 4 个的同类坑, 现已由 scan_missed 硬检查拦住)


def _alt(heads) -> str:
    """前缀 alternation, 长的排在前面 (NL 先于 L), 读起来不含歧义。"""
    return "|".join(sorted(set(heads), key=len, reverse=True))


def rename_rule(out_head: str, cad_heads: tuple = ("NL",), *,
                digits: int = 3, watch: str = "cad") -> dict:
    r"""按参数生成“招商编号改口径”规则: NLxxx→Lxxx 是一行, 以后改 SLxxx 也是一行。
    不手写正则, 因为手写最容易踩的两个坑在这里变成构造上不可能:
      1) round-trip —— alternation 永远含 out_head 自己, 所以 norm_code 的输出必能被再解析。
         漏了这条就出事: check() 把 final 再喂回 norm_code, space_code 取 head 之后的部分,
         认不回自己的输出会让 space_code 全空 + 每行报“格式不规范”(上一轮试跑当场撞到过)。
      2) 位数固定 digits —— extract 对所有图层文字跑 rx 且不分图层, 放开位数就会把梁编号 L12、
         门窗编号 L1822 当铺号吃掉, NEAR_TEXT_M = 3 m 就近规则还会把它们拾给零编号分区。
    out_head   输出前缀 (招商新口径的写法, 不带分隔符就写裸字母): "L" → L401a
    cad_heads  图纸上会出现的旧写法前缀, 元组可同时给多种 (新老两版混排)
    digits     序号位数 (必须等于本层号段的位数)
    watch      "cad" 图纸没跟着改 → 漏号扫描只看旧写法, 行为与改名前逐字一致
               "all" 图纸也在改 → 漏号扫描同时盯新旧写法; 多字母前缀给宽容 probe,
               裸字母前缀只给严格 \d{digits} → L1822 不会被报成漏号
    """
    heads = (out_head,) + tuple(cad_heads)
    alt = _alt(heads)
    old = tuple(h for h in cad_heads if h != out_head)
    tolerant = lambda h: rf"\S{{0,3}}{h}\s*-?\s*\d{{1,6}}\s*[A-Za-z]{{0,3}}\s*\S{{0,3}}"
    if watch == "cad":
        key, probe = cad_heads[0], "|".join(tolerant(h) for h in cad_heads)
        family = rf"(?i)^\s*\S{{0,2}}(?:{_alt(cad_heads)})\s*-?\s*\d{{2,}}\s*[A-Za-z]?\s*\S{{0,2}}$"
    else:
        key = out_head[-1]          # NL / L / SL 同以 L 结尾 → 一个关键字覆盖全部写法
        probe = "|".join(tolerant(h) if len(h) > 1 else
                         rf"\S{{0,2}}{h}\s*-?\s*\d{{{digits}}}\s*[A-Za-z]{{0,3}}" for h in heads)
        family = rf"(?i)^\s*\S{{0,2}}(?:{alt})\s*-?\s*\d{{2,4}}\s*[A-Za-z]?\s*\S{{0,2}}$"
    hint = f"{out_head}+{digits} 位序号+可选小写字母, 如 {out_head}401a"
    if old:
        hint += f" (图纸旧写法 {'/'.join(old)} 同样接受)"
    return {"rx": rf"^\s*[+/、,]?\s*(?:{alt})\s*-?\s*(\d{{{digits}}})\s*([A-Za-z]?)\s*[+/、,]?\s*$",
            "one": rf"(?:{alt})\s*-?\s*\d{{{digits}}}\s*[A-Za-z]?",
            "head": out_head, "key": key,
            "probe": rf"^\s*(?:{probe})$", "family": family, "hint": hint}


CODE_RULES: dict[str, dict] = {
    "NL": {"rx": r"^\s*[+/、,]?\s*NL\s*-?\s*(\d+)\s*([A-Za-z]?)\s*[+/、,]?\s*$",
           "one": r"NL\s*-?\s*\d+\s*[A-Za-z]?", "head": "NL-", "key": "NL",
           "probe": r"^\s*\S{0,3}NL\s*-?\s*\d{1,6}\s*[A-Za-z]{0,3}\s*\S{0,3}$",
           "family": r"(?i)^\s*\S{0,2}NL\s*-?\s*\d{2,}\s*[A-Za-z]?\s*\S{0,2}$",
           "hint": "NL-数字+可选字母, 如 NL-101a"},
    # B1: 图上编号形如 B101~B155 (楼层码 B1 + 两位序号), 无 NL 前缀
    "B1": {"rx": r"^\s*[+/、,]?\s*B1\s*-?\s*(\d{2})\s*([A-Za-z]?)\s*[+/、,]?\s*$",
           "one": r"B1\s*-?\s*\d{2}\s*[A-Za-z]?", "head": "B1-", "key": "B1",
           "probe": r"^\s*\S{0,3}B1\s*-?\s*\d{1,4}\s*[A-Za-z]{0,3}\s*\S{0,3}$",
           "family": r"(?i)^\s*\S{0,2}B1\s*-?\s*\d{1,}\s*[A-Za-z]?\s*\S{0,2}$",
           "hint": "B1-两位序号, 如 B1-02"},
    # L / Lcad: 招商编号改口径的两条路线, 口径按 2026-12 确认值 = L401a
    #   (前缀 L + 三位序号 + 小写拆铺后缀, 中间不写连字符)。
    #   L: 图纸仍写 NL401, 招商/平台先改口径。与改名前逐字同判, 漏号关键字仍是 NL。
    #   Lcad: 图纸也改成 L401 或新旧两版混排, 漏号扫描同时盯住两种写法。
    "L": rename_rule("L", ("NL",), digits=3, watch="cad"),
    "Lcad": rename_rule("L", ("NL", "L"), digits=3, watch="all"),
}
RULE = CODE_RULES["NL"]
CODE_RX = re.compile(RULE["rx"], re.I)
COMBO_RX = re.compile(rf"^\s*({RULE['one']})(?:\s*[+/、,]\s*{RULE['one']})+\s*$", re.I)
PROBE_RX = re.compile(RULE["probe"], re.I)


def set_rule(name: str) -> None:
    """切换当前楼层的编号规则 (由 main() 按 level_config 调用)。"""
    global RULE, CODE_RX, COMBO_RX, PROBE_RX
    if name not in CODE_RULES:
        raise SystemExit(f"未登记的编号规则 {name!r}, 可选: {', '.join(CODE_RULES)}")
    RULE = CODE_RULES[name]
    CODE_RX = re.compile(RULE["rx"], re.I)
    COMBO_RX = re.compile(rf"^\s*({RULE['one']})(?:\s*[+/、,]\s*{RULE['one']})+\s*$", re.I)
    PROBE_RX = re.compile(RULE["probe"], re.I)


def code_digits(raw: str) -> str:
    """取编号里的纯数字序号部分 (不连前缀里的数字): NL-102→'102', B1-02→'02'。
    漏号判据要拿它比位数/首位, 用 norm_code 去 digits 会把 B1 前缀的 '1' 也算进去。"""
    m = CODE_RX.match(raw or "")
    return m.group(1) if m else ""

C_FINAL, C_EDIT, C_NOTE = "最终招商编号", "人工修改编号(可改)", "备注(可改)"
C_AUTO, C_CAD, C_CHECK = "自动招商编号", "CAD设计编号", "检查提示"
C_AREA, C_SPACE, C_HOW = "面积㎡", "空间编码", "匹配方式"
C_ZONE, C_X, C_Y = "SVG分区ID", "中心X_m", "中心Y_m"
COLUMNS = [C_FINAL, C_EDIT, C_NOTE, C_AUTO, C_CAD, C_CHECK, C_AREA, C_SPACE, C_HOW, C_ZONE, C_X, C_Y]
ERR_KEYS = ("编号重复", "缺编号", "格式不规范", "个编号文字")


def norm_code(raw: str) -> str:
    """按当前楼层规则规范化编号: NL102 → NL-102, NL101A → NL-101a, B102 → B1-02;
    不符合格式返回空串。

    后缀折叠方向是**小写** (2026-12-05 口径, PRD §6.3 / 决策 9): 业务写法是拆铺
    `L401a`/`L401b`, 而 CAD 文字大小写混用 (`NL101a` 与 `NL-101A` 同层并存)。
    这里保留折叠而不是按原样输出 —— 折叠才让下面的 C_FINAL 与 space_code 恒为一种
    写法, 于是第 316 行按精确字符串计数的重复号检查仍然成立; 若改成"原样保留",
    `L101a` 与 `L101A` 会被当成两个不同铺号而漏报重复。
    """
    m = CODE_RX.match(raw or "")
    return f"{RULE['head']}{m.group(1)}{m.group(2).lower()}" if m else ""


def nat_key(code: str):
    return re.sub(r"\d+", lambda m: m.group().zfill(6), code or "~")


def to_float(s):
    try:
        return float(s)
    except (TypeError, ValueError):
        return None


def extract(dxf_path: Path):
    doc = ezdxf.readfile(str(dxf_path))
    shops, texts, seen = [], [], set()
    for e in recursive_decompose(doc.modelspace()):
        t = e.dxftype()
        if t in ("TEXT", "MTEXT", "ATTRIB"):
            s = (e.dxf.text if t != "MTEXT" else e.plain_text()).strip()
            m = CODE_RX.match(s)
            combo = COMBO_RX.match(s)
            if not m and not combo:
                continue
            p = e.dxf.insert
            key = (s.upper(), round(p.x / 100), round(p.y / 100))
            if key not in seen:
                seen.add(key)
                texts.append({"raw": s, "pt": Point(p.x, p.y), "layer": e.dxf.layer,
                              "codes": [x.strip() for x in re.split(r"\s*[+/、,]\s*", s)] if combo else [s]})
        elif t in ("LWPOLYLINE", "POLYLINE") and e.dxf.layer == SHOP_LAYER:
            if not (e.closed if t == "LWPOLYLINE" else e.is_closed):
                continue
            try:
                pts = [(p.x, p.y) for p in make_path(e).flattening(5.0)]
            except Exception:
                continue
            if len(pts) >= 3:
                pg = Polygon(pts).buffer(0)
                if pg.area > 1e6:
                    shops.append(pg)
    return dedupe(shops), texts


def match(shops, texts):
    """文字落在分区内 → 归该分区; 分区内无文字 → 取 NEAR_TEXT_M 内最近的未归属文字。
    一个分区合计只拿到 1 个编号才自动取值; 多个编号 (含合并写法) 只记录原文, 交人工指定。"""
    owner, inside_of = {}, []
    for i, pg in enumerate(shops):
        ins = [k for k, t in enumerate(texts) if pg.contains(t["pt"])]
        inside_of.append(ins)
        for k in ins:
            owner[k] = i
    rows = []
    for i, pg in enumerate(shops):
        ins = inside_of[i]
        n_codes = sum(len(texts[k]["codes"]) for k in ins)
        if ins:
            raws = [texts[k]["raw"] for k in ins]
            how = "编号文字在分区内" if n_codes == 1 else f"分区内有 {n_codes} 个编号文字"
        else:
            cand = sorted((pg.distance(t["pt"]) / 1000, k) for k, t in enumerate(texts) if k not in owner)
            if cand and cand[0][0] <= NEAR_TEXT_M:
                d, k = cand[0]
                owner[k] = i
                raws, n_codes = [texts[k]["raw"]], len(texts[k]["codes"])
                how = f"编号文字在分区外 {d:.1f} m"
                if n_codes > 1:
                    how += f"; 分区内有 {n_codes} 个编号文字"
            else:
                raws, n_codes, how = [], 0, "未找到编号文字"
        c = pg.centroid
        rows.append({"poly": pg, "cx": c.x / 1000, "cy": c.y / 1000, "area": pg.area / 1e6,
                     "cad_text": " / ".join(raws), "auto": norm_code(raws[0]) if n_codes == 1 else "",
                     "how": how, "edit": "", "note": "", "old": None, "zone": ""})
    orphans = [t for k, t in enumerate(texts) if k not in owner]
    return rows, orphans

def read_mapping(path: Path):
    if not path.exists():
        return []
    return [r for r in read_csv_any(path) if to_float(r.get(C_X)) is not None]


def merge(rows, old_rows, legacy_path: Path):
    """按店铺中心坐标继承上一版映射表里的人工修改, 并检查面积变化/消失的店铺。"""
    used = set()
    for r in rows:
        best = None
        for j, o in enumerate(old_rows):
            if j in used:
                continue
            d = math.dist((r["cx"], r["cy"]), (to_float(o[C_X]), to_float(o[C_Y])))
            if d <= ANCHOR_TOL_M and (best is None or d < best[0]):
                best = (d, j)
        if best is None:
            continue
        used.add(best[1])
        o = old_rows[best[1]]
        r["old"] = o
        r["note"] = (o.get(C_NOTE) or "").strip()
        edit = (o.get(C_EDIT) or "").strip()
        final = (o.get(C_FINAL) or "").strip()
        # 用户直接改了"最终招商编号"而没填"人工修改编号"列, 也视为人工修改
        if not edit and final and final != (o.get(C_AUTO) or "").strip():
            edit = final
        r["edit"] = edit
    gone = [o for j, o in enumerate(old_rows) if j not in used]

    # 首次运行 (无上一版映射表): 吸收之前人工确认过的编号 (data/{楼层}_manual_codes.csv)
    if not old_rows and legacy_path.exists():
        with legacy_path.open(encoding="utf-8-sig", newline="") as f:
            for m in csv.DictReader(f):
                for r in rows:
                    if math.dist((r["cx"], r["cy"]), (float(m["anchor_cx_m"]), float(m["anchor_cy_m"]))) <= ANCHOR_TOL_M:
                        tag = f'{m["confirmed_by"]} {m["confirmed_date"]} 已确认'
                        if norm_code(m["leasing_code"]) != r["auto"]:
                            r["edit"] = m["leasing_code"]
                        r["note"] = "; ".join(x for x in (r["note"], tag) if x)
    return gone


def check(rows):
    for r in rows:
        raw_final = r["edit"] or r["auto"]
        r["final"] = norm_code(raw_final) or raw_final
        msgs = []
        if not r["final"]:
            msgs.append("缺编号: 请在'人工修改编号'列填写")
        elif not norm_code(r["final"]):
            msgs.append(f"格式不规范: {r['final']} (应为 {RULE['hint']})")
        if "个编号文字" in r["how"]:
            msgs.append(f"分区内有多个编号文字 ({r['cad_text']}), 请人工指定")
        elif "分区外" in r["how"]:
            msgs.append(r["how"] + ", 请核对")
        if r["edit"] and r["auto"] and norm_code(r["edit"]) != r["auto"]:
            msgs.append(f"人工编号与 CAD 设计编号 {r['auto']} 不同 (以人工为准)")
        o = r["old"]
        if o is None and r.get("has_old_table"):
            msgs.append("新增店铺 (上一版映射表中没有)")
        if o is not None:
            oa = to_float(o.get(C_AREA))
            if oa and abs(r["area"] - oa) / oa > AREA_CHANGE:
                msgs.append(f"面积变化 {oa:.1f}→{r['area']:.1f}㎡")
            oc = norm_code(o.get(C_CAD, "").split(" / ")[0])
            if oc and r["auto"] and oc != r["auto"]:
                msgs.append(f"CAD 设计编号变化 {oc}→{r['auto']}")
        r["msgs"] = msgs
    dup = {c for c, n in Counter(r["final"] for r in rows if r["final"]).items() if n > 1}
    for r in rows:
        if r["final"] in dup:
            r["msgs"].insert(0, f"编号重复: {r['final']}")
        r["space_code"] = (f"{LEVEL}-SHOP-{r['final'][len(RULE['head']):]}"
                           if norm_code(r["final"]) and r["final"] not in dup else "")
        r["is_err"] = any(k in m for m in r["msgs"] for k in ERR_KEYS)


def assign_zone_ids(rows, base_svg: Path, crop_bbox):
    """与 {楼层}_base.svg 中的分区按位置对应, 保证 SVG 分区ID 一致。"""
    _, zones, _, _ = load_base(base_svg)
    bx0, _, _, by1 = crop_bbox
    for r in rows:
        pt = polylabel(r["poly"], tolerance=200)
        p = Point((pt.x - bx0) / 1000, (by1 - pt.y) / 1000)
        r["zone"] = next((zid for zid, zp in zones.items() if zp.contains(p)), "")
        r["label_pt"] = (p.x, p.y)
    return zones

def read_csv_any(path: Path):
    """Excel 另存 CSV 时可能存成 GBK, 两种编码都尝试。"""
    for enc in ("utf-8-sig", "gbk"):
        try:
            with path.open(encoding=enc, newline="") as f:
                return list(csv.DictReader(f))
        except UnicodeDecodeError:
            continue
    raise SystemExit(f"无法识别 {path} 的编码, 请用 UTF-8 或 GBK 保存")


def write_csv(path: Path, fieldnames, rows):
    try:
        with path.open("w", encoding="utf-8-sig", newline="") as f:
            w = csv.DictWriter(f, fieldnames=fieldnames)
            w.writeheader()
            w.writerows(rows)
    except PermissionError:
        raise SystemExit(f"无法写入 {path}: 文件可能正在 Excel 中打开, 请关闭后重试")


def write_outputs(root, rows, gone, orphans, texts, zones, base_svg, map_path, out_dir, data_dir):
    rows.sort(key=lambda r: (not r["is_err"], not r["msgs"], nat_key(r["final"])))
    write_csv(map_path, COLUMNS, [{
        C_FINAL: r["final"], C_EDIT: r["edit"], C_NOTE: r["note"], C_AUTO: r["auto"],
        C_CAD: r["cad_text"], C_CHECK: "；".join(r["msgs"]), C_AREA: f"{r['area']:.2f}",
        C_SPACE: r["space_code"], C_HOW: r["how"], C_ZONE: r["zone"],
        C_X: f"{r['cx']:.2f}", C_Y: f"{r['cy']:.2f}"} for r in rows])

    ok = sorted((r for r in rows if r["space_code"]), key=lambda r: nat_key(r["final"]))
    write_csv(data_dir / f"{LEVEL}_spaces.csv",
              ["space_code", "leasing_code", "level", "category", "area_m2", "cx_m", "cy_m", "svg_zone_id", "code_source"],
              [{"space_code": r["space_code"], "leasing_code": r["final"], "level": LEVEL, "category": "SHOP",
                "area_m2": f"{r['area']:.2f}", "cx_m": f"{r['cx']:.2f}", "cy_m": f"{r['cy']:.2f}",
                "svg_zone_id": r["zone"], "code_source": "人工修改" if r["edit"] else "CAD设计编号"} for r in ok])

    # 带编码的 SVG: 填写 data-space-code / data-leasing-code, 不改动几何
    txt = base_svg.read_text(encoding="utf-8")
    by_zone = {r["zone"]: r for r in rows if r["zone"]}

    def fill(m):
        r = by_zone.get(m.group(1))
        if not r:
            return m.group(0)
        tag = m.group(0).replace('data-space-code=""', f'data-space-code="{r["space_code"]}" data-leasing-code="{r["final"]}"')
        return re.sub(r"<title>[^<]*</title>", f"<title>{html.escape(r['final'] or '未编号')} · {r['area']:.1f}㎡</title>", tag)
    coded = re.sub(rf'<path id="({re.escape(LEVEL)}-ZONE-\d+)" class="space"[^>]*>.*?</path>', fill, txt, flags=re.S)
    out_svg = out_dir / f"{LEVEL}_base_coded.svg"
    out_svg.parent.mkdir(parents=True, exist_ok=True)
    out_svg.write_text(coded, encoding="utf-8")
    write_preview(out_svg.parent / "shop_codes_preview.html", txt, zones, rows, map_path)

    n_err = sum(r["is_err"] for r in rows)
    n_warn = sum(bool(r["msgs"]) and not r["is_err"] for r in rows)
    print(f"店铺分区 {len(rows)} 个, CAD 编号文字 {len(texts)} 个")
    print("匹配方式: " + ", ".join(f"{k} {v}" for k, v in Counter(r["how"] for r in rows).items()))
    print(f"人工修改 {sum(bool(r['edit']) for r in rows)} 个;  正式编码 {len(ok)}/{len(rows)}")
    print(f"需处理 {n_err} 个, 需核对 {n_warn} 个")
    for r in rows:
        if r["msgs"]:
            print(f"  [{'处理' if r['is_err'] else '核对'}] {r['final'] or '(无编号)'} {r['zone']}: {'；'.join(r['msgs'])}")
    for t in orphans:
        print(f"  [核对] 编号文字 {t['raw']} 不在任何店铺分区内 ({t['pt'].x/1000:.1f},{t['pt'].y/1000:.1f})")
    for o in gone:
        print(f"  [核对] 上一版的 {o.get(C_FINAL)} 在本版图纸中找不到 (店铺被删除/合并/大幅移动?)")
    print(f"\n映射表 (用 Excel 修改): {map_path}")
    print(f"正式登记表:            {data_dir / f'{LEVEL}_spaces.csv'}")
    print(f"带编码的 SVG:          {out_svg}")
    print(f"核对页:                {out_svg.parent / 'shop_codes_preview.html'}")

def write_preview(path: Path, base_txt: str, zones, rows, map_path: Path):
    """核对页: 地图上直接显示每个分区的最终编号, 颜色区分 正常/需核对/需处理/人工修改。"""
    inner = re.sub(r"^.*?<svg[^>]*>", "", base_txt, count=1, flags=re.S)
    inner = re.sub(r"</svg>\s*$", "", inner)
    inner = re.sub(r'<g id="layer-zones".*?</g>', "", inner, flags=re.S)
    inner = re.sub(r'<g id="layer-labels".*?</g>', "", inner, flags=re.S)
    viewbox = re.search(r'viewBox="([^"]+)"', base_txt).group(1)
    color = {"err": "#ff4d4f", "warn": "#ffb020", "edit": "#4aa3ff", "ok": "#3ddc84"}
    state = lambda r: "err" if r["is_err"] else "warn" if r["msgs"] else "edit" if r["edit"] else "ok"  # noqa: E731
    shapes, labels, trs, data = [], [], [], []
    for i, r in enumerate(rows):
        st = state(r)
        zp = zones.get(r["zone"])
        if zp is not None:
            d = "M" + " L".join(f"{x:.2f} {y:.2f}" for x, y in zp.exterior.coords) + "Z"
            shapes.append(f'<path class="z" data-i="{i}" d="{d}" fill="{color[st]}" stroke="{color[st]}"/>')
            x, y = r["label_pt"]
            fs = max(min(math.sqrt(r["area"]) / 7, LABEL_FS_MAX), LABEL_FS_MIN)
            # data-fs = 按面积自适应的自然字号; 页面 JS 再按当前缩放抬到不低于 LABEL_MIN_PX
            labels.append(f'<text x="{x:.2f}" y="{y:.2f}" font-size="{fs:.2f}" '
                          f'data-fs="{fs:.2f}">{html.escape(r["final"] or "?")}</text>')
        trs.append(f'<tr data-i="{i}"><td><span class="dot" style="background:{color[st]}"></span>'
                   f'{html.escape(r["final"] or "(无)")}</td><td>{html.escape(r["cad_text"] or "-")}</td>'
                   f'<td>{r["area"]:.1f}</td><td>{html.escape("；".join(r["msgs"]))}</td></tr>')
        data.append({"final": r["final"], "auto": r["auto"], "edit": r["edit"], "cad": r["cad_text"],
                     "how": r["how"], "area": round(r["area"], 2), "zone": r["zone"], "msgs": r["msgs"],
                     "note": r["note"], "space": r["space_code"]})
    cnt = Counter(state(r) for r in rows)
    legend = "".join(f'<span><span class="dot" style="background:{color[k]}"></span>{n} {cnt.get(k, 0)}</span> '
                     for k, n in (("ok", "自动匹配"), ("edit", "人工修改"), ("warn", "需核对"), ("err", "需处理")))
    page = PREVIEW
    for k, v in {"viewbox": viewbox, "inner": inner, "shapes": "".join(shapes), "labels": "".join(labels),
                 "trs": "".join(trs), "legend": legend, "map": html.escape(str(map_path)),
                 "minpx": str(LABEL_MIN_PX), "safk": str(LABEL_SAFETY),
                 "data": json.dumps(data, ensure_ascii=False)}.items():
        page = page.replace(f"@@{k}@@", v)
    path.write_text(page, encoding="utf-8")


def main():
    global LEVEL, SHOP_LAYER
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description="DXF 店铺编号自动匹配 + 映射表 + 核对页")
    add_level_args(ap)
    ap.add_argument("--base-svg", type=Path, default=None, help="该层 {楼层}_base.svg 底图")
    ap.add_argument("--mapping", type=Path, default=None, help="映射表 CSV (人工修改入口)")
    ap.add_argument("--report", type=Path, default=None, help="dxf_to_svg 的 convert_report.json")
    ap.add_argument("dxf_pos", nargs="?", type=Path, help=argparse.SUPPRESS)
    ap.add_argument("base_pos", nargs="?", type=Path, help=argparse.SUPPRESS)
    ap.add_argument("map_pos", nargs="?", type=Path, help=argparse.SUPPRESS)
    ns = ap.parse_args()

    root = Path(__file__).resolve().parent.parent
    cfg = config(ns.level, dxf=ns.dxf or ns.dxf_pos, out=None, shop_layer=ns.shop_layer,
                 code_rule=ns.code_rule)
    if ns.out:
        cfg["out"] = Path(ns.out)
        cfg["base_svg"] = cfg["out"] / f"{cfg['level']}_base.svg"
        cfg["report"] = cfg["out"] / "convert_report.json"
    LEVEL, SHOP_LAYER = cfg["level"], cfg["shop_layer"]
    set_rule(cfg["code_rule"])
    dxf_path = cfg["dxf"]
    # 底图: 优先用项目根的 {楼层}_base.svg (交付物); 尚未发布则回退到 output/<站点>/ 里的转换产物
    base_svg = Path(ns.base_svg or ns.base_pos) if (ns.base_svg or ns.base_pos) else \
        (cfg["root_svg"] if cfg["root_svg"].exists() else cfg["base_svg"])
    map_path = Path(ns.mapping or ns.map_pos) if (ns.mapping or ns.map_pos) else cfg["mapping_csv"]
    report_path = Path(ns.report) if ns.report else cfg["report"]
    if not report_path.exists() and cfg["report"].exists():
        report_path = cfg["report"]
    map_path.parent.mkdir(parents=True, exist_ok=True)

    rep = json.loads(report_path.read_text(encoding="utf-8"))
    shops, texts = extract(dxf_path)
    rows, orphans = match(shops, texts)
    old = read_mapping(map_path)
    if old:
        print(f"读取上一版映射表: {len(old)} 行 (保留其中的人工修改)")
    gone = merge(rows, old, cfg["manual_csv"])
    for r in rows:
        r["has_old_table"] = bool(old)
    check(rows)
    zones = assign_zone_ids(rows, base_svg, rep["crop_bbox_mm"])
    # 使用默认映射表 → 正式输出; 指定其他映射表 (如测试副本) → 所有输出放在该表同目录, 不覆盖正式数据
    if map_path.resolve() == cfg["mapping_csv"].resolve():
        out_dir, data_dir = cfg["coded_svg"].parent, root / "data"
    else:
        out_dir = data_dir = map_path.parent
    write_outputs(root, rows, gone, orphans, texts, zones, base_svg, map_path, out_dir, data_dir)

PREVIEW = """<!doctype html><html lang="zh"><head><meta charset="utf-8"><title>店铺编号核对</title>
<style>
body{margin:0;font:13px 'Microsoft YaHei',sans-serif;background:#0b1420;color:#cfe3f0;display:flex;height:100vh}
#map{flex:1;overflow:hidden} #map svg{width:100%;height:100%;cursor:grab}
#side{width:460px;overflow:auto;border-left:1px solid #22384d;padding:10px}
.dot{display:inline-block;width:10px;height:10px;border-radius:50%;margin-right:4px;vertical-align:middle}
.z{fill-opacity:.3;stroke-width:.12;cursor:pointer} .z.hl{fill-opacity:.7;stroke:#fff;stroke-width:.35}
#lb text{fill:#fff;font-family:'Microsoft YaHei',sans-serif;text-anchor:middle;dominant-baseline:middle;
 paint-order:stroke;stroke:#0b1420;stroke-width:.25;pointer-events:none}
table{border-collapse:collapse;width:100%;font-size:12px} th{text-align:left;color:#8aa}
td{border-bottom:1px solid #1d3042;padding:3px;vertical-align:top} tr:hover{background:#16283a;cursor:pointer}
#info{background:#122233;padding:8px;border-radius:4px;min-height:60px;white-space:pre-wrap}
code{background:#16283a;padding:1px 4px;border-radius:3px;word-break:break-all}
</style></head><body>
<div id="map"><svg id="sv" xmlns="http://www.w3.org/2000/svg" viewBox="@@viewbox@@">@@inner@@
<g>@@shapes@@</g><g id="lb">@@labels@@</g></svg></div>
<div id="side"><h3>店铺编号核对</h3>
<p>@@legend@@</p>
<p>修改方法：用 Excel 打开 <code>@@map@@</code>，在<b>“人工修改编号(可改)”</b>列填写正确编号（留空 = 用 CAD 编号），
保存后重跑 <code>python scripts/shop_codes.py</code>，刷新本页即可看到结果。</p>
<p style="color:#8aa">滚轮缩放 · 拖动平移 · 点色块或表格行看详情</p>
<div id="info">点击一个店铺…</div>
<table><tr><th>最终编号</th><th>CAD 原文</th><th>㎡</th><th>提示</th></tr>@@trs@@</table></div>
<script>
const D=@@data@@;const sv=document.getElementById('sv');const vb=sv.viewBox.baseVal;
const LB=document.getElementById('lb'), MINPX=@@minpx@@*@@safk@@;
// 编号最小可读字号: 把屏幕上的 @@minpx@@px 折算回 SVG 单位, 与按面积的自然字号取大者
// (缩放时 vb.width 变小 → 下限自动变小, 所以放大后仍然按面积分大小档)
// scale 必须按 preserveAspectRatio="... meet" 的语义取 min(宽比,高比):
// 本图层是竖长的, 正常窗口里地图区是横宽的, 缩放由高度卡住; 只算宽度会高估 scale
// → 字号算小, 真实屏幕上编号会掉到 6px 左右。
function fit(){const r=sv.getBoundingClientRect();
 const s=Math.min(r.width/vb.width,r.height/vb.height)||1;
 const lim=MINPX/s;
 for(const t of LB.children){const fs=Math.max(+t.dataset.fs,lim);
  const up=Math.ceil(fs*100)/100;   // 向上取整, 保证屏幕字号不低于 MINPX
  t.setAttribute('font-size',up);t.setAttribute('stroke-width',(up*0.18).toFixed(3));}}
sv.addEventListener('wheel',e=>{e.preventDefault();const k=e.deltaY>0?1.15:1/1.15,r=sv.getBoundingClientRect();
 const mx=vb.x+(e.clientX-r.left)/r.width*vb.width,my=vb.y+(e.clientY-r.top)/r.height*vb.height;
 vb.x=mx-(mx-vb.x)*k;vb.y=my-(my-vb.y)*k;vb.width*=k;vb.height*=k;fit();},{passive:false});
window.addEventListener('resize',fit);
let drag=null;sv.onmousedown=e=>drag=[e.clientX,e.clientY];window.onmouseup=()=>drag=null;
window.onmousemove=e=>{if(!drag)return;const r=sv.getBoundingClientRect();vb.x-=(e.clientX-drag[0])/r.width*vb.width;
 vb.y-=(e.clientY-drag[1])/r.height*vb.height;drag=[e.clientX,e.clientY];};
function show(i,zoom){const r=D[i];document.querySelectorAll('.z.hl').forEach(x=>x.classList.remove('hl'));
 const el=document.querySelector('.z[data-i="'+i+'"]');if(el)el.classList.add('hl');
 document.getElementById('info').textContent=`最终编号: ${r.final||'(无)'}   空间编码: ${r.space||'(未生成)'}\\nCAD 原文: ${r.cad||'-'}   自动: ${r.auto||'-'}   人工: ${r.edit||'-'}\\n匹配: ${r.how}\\n面积: ${r.area} ㎡   SVG: ${r.zone}\\n备注: ${r.note||'-'}\\n提示: ${r.msgs.join('；')||'无'}`;
 if(zoom&&el){const b=el.getBBox();const s=Math.max(b.width,b.height)*3+10;
  vb.width=s;vb.height=s*sv.clientHeight/sv.clientWidth;vb.x=b.x+b.width/2-vb.width/2;vb.y=b.y+b.height/2-vb.height/2;fit();}}
document.querySelectorAll('.z').forEach(p=>p.onclick=()=>show(+p.dataset.i,false));
document.querySelectorAll('tr[data-i]').forEach(t=>t.onclick=()=>show(+t.dataset.i,true));
fit();
</script></body></html>"""


if __name__ == "__main__":
    main()
