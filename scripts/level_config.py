# -*- coding: utf-8 -*-
"""楼层配置 (供 dxf_to_svg.py / shop_codes.py 共用)
==================================================
把"哪个楼层 → 用哪个 DXF、输出到哪个目录、SVG/映射表叫什么名字、分区 ID 前缀是什么"
集中在本文件, 脚本内不再写死 L1 / 店铺分区 / L1-ZONE- / convert_report.json 路径。
新增楼层只需在 LEVELS 里补一行, 不要复制脚本改一份楼层专用版。

用法:
    from level_config import config, add_level_args, resolve
    cfg = resolve(parser)          # 由 --level / --dxf / --out / --shop-layer 得出
    cfg["base_svg"]                # 该层底图路径
"""
from __future__ import annotations

import argparse
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SHOP_LAYER = "店铺分区"                      # DXF 中店铺闭合线所在图层 (各层同名)

# 20260713 更新版: 天正切片导出的 DXF 目录
T3_DIR = Path("CADFiles/GLA面积线20260713(更新版)/DXFfromT3Sliced")

# level → 输入 DXF(相对项目根) + 转换产物目录名 output/<site>/
# L1 沿用生成现有成果时使用的根目录旧副本 AX-QL-1F-area_t3-转T3.dxf, 以保证回归可比对
# 可选键 (不写则用全局默认 店铺分区 / NL 规则):
#   shop_layer  该层店铺闭合线所在图层 (B1 来源不同, 图层名不一样)
#   code_rule   该楼层的编号规则名, 对应 shop_codes.CODE_RULES 的键
# 地上各层招商编号统一 "L" 口径 (2026-12-05 确认): 前缀 L + 三位序号, 首位数字即楼层
# (L2 层为 L2XX), 拆铺用字母后缀; 图纸上仍写作 NL###, 由规则读出后改发 L###。
# B1 走 "B1" 规则 (B + 三位), L6 不在产品范围 (FLOORS 已排除), 沿用默认 NL 不改。
LEVELS: dict[str, dict] = {
    # B1 探查结论 (output/_zone_B1_biz.txt): 无 "店铺分区" 图层, 店铺闭合线在
    # "260128商业线" (55 条、无重合副本), 编号 B101~B155 连续 55 个,
    # 在图层 AX-DXS-B1-plan$0$A-ANNO-TEXT —— 图层名与编号前缀均与 L1 不同
    "B1": {"dxf": T3_DIR / "AX-DXS-B1-area(G)_t8_t3.dxf", "site": "AX-DXS-B1-t3",
           "shop_layer": "260128商业线", "code_rule": "B1"},
    "L1": {"dxf": Path("dont_read_this_fold/AX-QL-1F-area_t3-转T3.dxf"), "site": "AX-QL-1F-t3",
           "code_rule": "L"},
    "L2": {"dxf": T3_DIR / "AX-QL-2F-area_t3.dxf", "site": "AX-QL-2F-t3", "code_rule": "L"},
    "L3": {"dxf": T3_DIR / "AX-QL-3F-area_t3.dxf", "site": "AX-QL-3F-t3", "code_rule": "L"},
    "L4": {"dxf": T3_DIR / "AX-QL-4F-area_t3.dxf", "site": "AX-QL-4F-t3", "code_rule": "L"},
    "L5": {"dxf": T3_DIR / "AX-QL-5F-area_t3.dxf", "site": "AX-QL-5F-t3", "code_rule": "L"},
    "L6": {"dxf": T3_DIR / "AX-QL-6F-area_t3.dxf", "site": "AX-QL-6F-t3"},
}


def config(level: str, *, dxf: Path | None = None, out: Path | None = None,
           shop_layer: str | None = None, code_rule: str | None = None) -> dict:
    """返回该楼层的全部路径与命名配置 (相对路径一律相对项目根)。
    code_rule 只用于试跑新编号口径 (如 NLxxx→Lxxx 改名), 正式切换仍要写回 LEVELS。"""
    if level not in LEVELS:
        raise SystemExit(f"未登记的楼层 {level!r}, 可选: {', '.join(sorted(LEVELS))}; "
                         f"新楼层请在 scripts/level_config.py 的 LEVELS 中补一行")
    site = LEVELS[level]["site"]
    dxf = Path(dxf) if dxf else Path(LEVELS[level]["dxf"])
    out = Path(out) if out else ROOT / "output" / site
    shop_layer = shop_layer or LEVELS[level].get("shop_layer", SHOP_LAYER)
    code_rule = code_rule or LEVELS[level].get("code_rule", "NL")
    return {
        "level": level,
        "shop_layer": shop_layer,
        "code_rule": code_rule,
        "zone_prefix": f"{level}-ZONE-",
        "dxf": dxf,
        "out": out,
        "report": out / "convert_report.json",
        "zones_csv": out / "zones_mapping.csv",
        "base_svg": out / f"{level}_base.svg",
        "root_svg": ROOT / f"{level}_base.svg",
        "mapping_csv": ROOT / "data" / f"{level}_shop_mapping.csv",
        "manual_csv": ROOT / "data" / f"{level}_manual_codes.csv",
        "spaces_csv": ROOT / "data" / f"{level}_spaces.csv",
        "coded_svg": ROOT / "output" / "shop_codes" / level / f"{level}_base_coded.svg",
    }


def add_level_args(ap: argparse.ArgumentParser) -> None:
    ap.add_argument("-l", "--level", default="L1", help="楼层标识 (L1/L2/.../B1), 默认 L1")
    ap.add_argument("--dxf", type=Path, default=None, help="输入 DXF, 默认取该楼层登记的线路径")
    ap.add_argument("--out", type=Path, default=None, help="转换产物目录, 默认 output/<站点>/")
    ap.add_argument("--shop-layer", default=None,
                    help=f"DXF 中店铺闭合线图层名, 默认取该楼层登记值 (未登记则为 {SHOP_LAYER})")
    ap.add_argument("--code-rule", default=None,
                    help="编号规则名 (NL/L/Lcad/B1), 默认取该楼层登记值; 只用于试跑新口径, "
                         "正式切换请回 LEVELS[\"code_rule\"]")


def resolve(ap: argparse.ArgumentParser, argv=None) -> dict:
    ns = ap.parse_args(argv)
    cfg = config(ns.level, dxf=ns.dxf, out=ns.out, shop_layer=ns.shop_layer,
                 code_rule=getattr(ns, "code_rule", None))
    cfg["cli"] = ns
    return cfg


def rel(path: Path) -> str:
    """报告/SVG 中记录的源文件路径: 项目根内用相对路径, 根外用文件名。"""
    p = Path(path) if not Path(path).is_absolute() else Path(path)
    try:
        return str(p.resolve().relative_to(ROOT))
    except ValueError:
        return Path(path).name
