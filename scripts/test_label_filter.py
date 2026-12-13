# -*- coding: utf-8 -*-
"""底图显示文字口径自检 (2026-11-22 业务确认): 底图不显示任何 CAD 业务文字。

背景 (残留 bug 的根因): 旧口径只判位置 —— dxf_to_svg 的 TEXT_KEEP 含 `[一-鿿]`,
凡带中文即放行, 唯一的内容闸门是"插入点落在店铺红线内"。而 CAD 的业态标注
本来就写在每个铺位框里, 位置判据在设计上拦不住它。实测 B1 有 47 条文字进了
svg/release/B1_release.svg (商业（电餐）×27、商业（零售）×12 等), L3 有 12 条
预留后厨区域/预留给排水点位区域, B1 还有 3 条轴网 ATTRIB (T-3/T-4) 因 TEXT_GROUPS
含 axes 被改标 labels 漏进标注层。业态/招商状态/工程条件的权威源在库
(spaces.business_format 等, PRD §4/FR-11), 底图烤死这些字等于私放第二个
无人管理、不会随招商更新的事实源。

新口径: 显示文字改**白名单** —— dxf_to_svg.TEXT_DISPLAY_ALLOW 显式放行清单,
默认为空, 即底图 0 条 CAD 文字。想显示某条标注必须显式加清单, 图纸改版不会
再自动漏进来 (黑名单口径天生不全)。

守住 RULE-CODE-01: 编号采集由 shop_codes.py 独立负责, 显示文字过滤不得影响它,
故本测试同时断言 B1 的分区数与编号文字数不因白名单而变。

用法: python scripts/test_label_filter.py [-o output/_label.txt] [--no-e2e]
退出码: 0 = 全部通过, 1 = 有失败项
"""
from __future__ import annotations

import argparse
import re
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import dxf_to_svg  # noqa: E402
import level_config  # noqa: E402
import shop_codes  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
SCRATCH = ROOT / "output" / "_label_filter"

# 2026-11-22 实测会显示在底图上的全部残留文字 (svg/{楼层}_base.svg layer-labels)
RESIDUAL = [
    "商业（零售）", "商业（电餐）",                      # B1 业态标注 ×39
    "送风机房", "通风夹墙", "空调机房", "封闭空间",        # B1 工程条件标注 ×5
    "预留后厨区域", "预留给排水点位区域",                  # L3 工程条件标注 ×12
    "T-4", "T-3", "3-2", "3-3",                          # 轴网 ATTRIB 漏进标注层
    "NL219+NL218", "NL405a", "NL411-1",                  # L2/L4 铺位号组合提示
]

# B1 图纸真值 (level_config 注释: 编号 B101~B155 连续 55 个, 无重合副本)
B1_ZONES = 55
B1_CODE_TEXTS = 55


def chk(ok: bool, msg: str, fails: list) -> None:
    print(f"  [{'OK ' if ok else 'FAIL'}] {msg}")
    if not ok:
        fails.append(msg)


def test_whitelist_semantics(fails: list) -> None:
    print("=== 白名单语义 ===")
    has_api = (hasattr(dxf_to_svg, "TEXT_DISPLAY_ALLOW") and hasattr(dxf_to_svg, "display_text_ok"))
    chk(has_api, "dxf_to_svg 提供 TEXT_DISPLAY_ALLOW 清单与 display_text_ok() 判据", fails)
    if not has_api:
        fails.append("白名单 API 缺失, 后续项无法判定")
        return
    chk(isinstance(dxf_to_svg.TEXT_DISPLAY_ALLOW, list),
        "dxf_to_svg.TEXT_DISPLAY_ALLOW 为清单 (单一事实源, 不在函数里另编正则)", fails)
    chk(not dxf_to_svg.TEXT_DISPLAY_ALLOW,
        f"默认清单为空 = 底图不显示任何 CAD 文字 (当前 {dxf_to_svg.TEXT_DISPLAY_ALLOW})", fails)
    for s in RESIDUAL:
        chk(not dxf_to_svg.display_text_ok(s), f"实测残留文字应被拒: {s!r}", fails)

    print("\n=== 白名单是显式放行, 不是一刀切永不显示 ===")
    saved = list(dxf_to_svg.TEXT_DISPLAY_ALLOW)
    try:
        dxf_to_svg.TEXT_DISPLAY_ALLOW[:] = ["^卫生间$", "^消防控制$"]
        chk(dxf_to_svg.display_text_ok("卫生间"), "加清单后 ^卫生间$ 应放行", fails)
        chk(not dxf_to_svg.display_text_ok("商业（零售）"),
            "未列入清单的业态文字仍被拒 (放行是逐条 opt-in)", fails)
        chk(not dxf_to_svg.display_text_ok("A卫生间B"),
            "清单按整条匹配, 不得被子串误放行", fails)
    finally:
        dxf_to_svg.TEXT_DISPLAY_ALLOW[:] = saved


def run_b1_convert() -> str:
    """把 B1 跑到 scratch, 返回底图 SVG 文本 (不碰任何正式成果)。"""
    shutil.rmtree(SCRATCH, ignore_errors=True)
    SCRATCH.mkdir(parents=True)
    cmd = [sys.executable, "scripts/dxf_to_svg.py", "--level", "B1", "--out", str(SCRATCH)]
    p = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    if p.returncode:
        sys.exit("B1 转换失败:\n" + (p.stderr or p.stdout)[-2000:])
    return (SCRATCH / "B1_base.svg").read_text(encoding="utf-8")


def test_e2e_base_svg(fails: list) -> None:
    print("\n=== 端到端: B1 底图不再带 CAD 文字 ===")
    svg = run_b1_convert()
    texts = re.findall(r"<text[^>]*>([^<]*)</text>", svg)
    chk(not texts, f"底图 <text> 应为 0 (实得 {len(texts)}: {sorted(set(texts))[:6]})", fails)
    zones = re.findall(r'<path id="B1-ZONE-\d+" class="space"', svg)
    chk(len(zones) == B1_ZONES, f"分区几何不受影响: {len(zones)} = {B1_ZONES}", fails)
    print(f"\n=== 端到端: 其余楼层底图同样 0 条文字 ===")
    for lv in ["L1", "L2", "L3", "L4", "L5"]:
        p = ROOT / "svg" / f"{lv}_base.svg"
        if not p.exists():
            print(f"  [SKIP] svg/{lv}_base.svg 不存在")
            continue
        n = len(re.findall(r"<text[^>]*>", p.read_text(encoding="utf-8")))
        print(f"  [INFO] 现有成果 {lv}_base.svg 仍有 {n} 条文字 (待管线重跑清除)")


def test_code_collection_untouched(fails: list) -> None:
    print("\n=== RULE-CODE-01: 编号采集不受显示文字过滤影响 ===")
    cfg = level_config.config("B1")
    # extract 靠两个模块全局驱动 (编号规则 + 店铺图层), 不先设会退成默认值而漏采
    shop_codes.set_rule(cfg["code_rule"])
    shop_codes.SHOP_LAYER = cfg["shop_layer"]
    shops, texts = shop_codes.extract(Path(cfg["dxf"]))
    n_codes = sum(len(t["codes"]) for t in texts)
    chk(len(shops) == B1_ZONES, f"B1 店铺分区仍 {len(shops)} 个 (期望 {B1_ZONES})", fails)
    chk(len(texts) == B1_CODE_TEXTS, f"B1 编号文字仍 {len(texts)} 条 (期望 {B1_CODE_TEXTS})", fails)
    chk(n_codes == B1_CODE_TEXTS, f"B1 展开后编号仍 {n_codes} 个 (期望 {B1_CODE_TEXTS})", fails)


def main() -> int:
    ap = argparse.ArgumentParser(description="底图显示文字口径自检")
    ap.add_argument("-o", "--out", type=Path, help="结果写入该文件 (UTF-8, 避开 PowerShell 管道乱码)")
    ap.add_argument("--no-e2e", action="store_true", help="跳过读 DXF 的端到端项, 只查白名单语义")
    ns = ap.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    fp = None
    if ns.out:
        ns.out.parent.mkdir(parents=True, exist_ok=True)
        fp = open(ns.out, "w", encoding="utf-8")
        sys.stdout = fp
    fails: list = []
    try:
        test_whitelist_semantics(fails)
        if ns.no_e2e:
            print("\n[SKIP] --no-e2e: 未读 DXF")
        else:
            test_e2e_base_svg(fails)
        test_code_collection_untouched(fails)
        print(f"\n=== 结论: {'全部通过 PASS' if not fails else str(len(fails)) + ' 项失败 FAIL'} ===")
    finally:
        if fp:
            sys.stdout = sys.__stdout__
            fp.close()
            sys.stdout.reconfigure(encoding="utf-8")
            print(f"结果已写入 {ns.out}  (exit {1 if fails else 0})", flush=True)
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
