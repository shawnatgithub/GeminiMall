# -*- coding: utf-8 -*-
"""编号规则自检 (任务要求 3): 固化 L1 踩过的坑 —— 过滤规则不能丢掉带小写后缀的编号。
覆盖: NLxxx / NLxxxa / nl-xxx / 空格与连字符变体 → 统一写成 NL-xxxa (后缀折叠到小写, 决策 9);
      合并写法 NL219+NL218 由 COMBO_RX 识别 (2F 出现);
      以及"像编号却被拒"的漏网判据 (check_level_output.scan_missed);
      B1 这类不同前缀的楼层用同一套判据不能误报 (B1-4区/B3-B1 不是铺号);
      招商编号改名 NLxxx→Lxxx 的两条路线: L (已登记到 L1~L5 的现行规则) 与
      Lcad (图纸改写 Lxxx 的过渡版, 梁/门窗编号 L12、L1822 不能当铺号)。
用法: python scripts/test_code_rules.py [-o output/_rules.txt]
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import shop_codes
from check_level_output import LOOSE_RX
from shop_codes import norm_code

# (原文, 期望 norm_code) —— 小写后缀必须与大写后缀归一为同一个号, 且统一落成小写
NORM_CASES = [
    ("NL201", "NL-201"), ("NL201A", "NL-201a"), ("NL201a", "NL-201a"),
    ("nl201a", "NL-201a"), ("NL-201", "NL-201"), ("NL-201a", "NL-201a"),
    ("NL 201 a", "NL-201a"), ("  NL201A  ", "NL-201a"), ("NL101B", "NL-101b"),
    ("NL101b", "NL-101b"),
    # L3 实测: "NL337+NL338" 被 CAD 拆成两个文字实体, 第二个带前导 +
    ("+NL338", "NL-338"), ("NL338+", "NL-338"), ("、NL338", "NL-338"), ("+NL338a", "NL-338a"),
]
# 必须被识别为"编号文字"的原文 (CODE_RX 或 COMBO_RX 命中, 否则会被静默丢弃)
ACCEPTED = ["NL201", "NL201a", "nl-201A", "+NL338", "NL338+", "NL219+NL218", "NL219/NL218", "NL219、NL218", "NL219,NL218"]
# 必须被过滤器拒掉的噪声 (不是铺号)
REJECTED = ["NL", "NL201AB", "NL201-1", "509.30m", "2", "", "  ", "店铺分区", "N L201"]
# 被拒、但形似 NL 编号 → 漏网扫描应归入硬性 missed (可能是真铺号被丢)
# NL411-1 是 L4 实测的"带连字符子序号"写法: 前缀紧跟数字却被 CODE_RX 拒 → 必须报出来
# 交人工确认编号格式, 不能被静默吞掉。
MISSED_hits = ["NL201AB", "NL201-1", "nl 201 ab", "NL411-1", "NL411-2"]
# 含 NL 但不是"前缀紧跟数字"的铺号形态 → 归噪声 (否则会在后续楼层误报卡住)
NL_NOISE = ["NL", "NL层", "NL-", "NL 号", "电梯NL"]
# 被拒、不含 NL 但形似编号 → 先归 loose, 再由 scan_missed 用几何/位数判据筛出可疑漏号
LOOSE_hits = ["201A", "A201", "101b", "P201"]
# 被拒且不算形似编号 (不应误报)
LOOSE_miss = ["509.30m", "2", "店铺分区"]

# --- B1 规则 (编号 B101~B155, 前缀里带数字, 是对漏网判据的压力测试) ---
B1_NORM = [("B102", "B1-02"), ("B1-02", "B1-02"), ("b155", "B1-55"), ("B1 12", "B1-12"),
           ("+B130", "B1-30"), ("B130a", "B1-30a"), ("B130A", "B1-30a")]
B1_ACCEPTED = ["B102", "B155", "b1-07", "+B130"]
B1_REJECTED = ["B1", "B10", "B1000", "B1-4区", "B3-B1", "1#商铺(B1-L1)", "B1电梯厅", "509.30m"]
# 前缀紧跟数字却被拒 → 应报 missed
B1_MISSED = ["B1-4A", "B102ab"]
# 含 "B1" 但不是铺号形态 (含中文/前缀后无数字) → 必须是噪声, 不能误报
# "B1-4??" 是 T3 导出把 "B1-4区" 的中文丢成 ASCII '?' 的乱码, 同归噪声
B1_NOISE = ["B1-4区", "B3-B1", "1#商铺(B1-L1)", "B1电梯厅", "B1", "FB1", "260128商业线",
            "B1-4??", "B1-1??"]
B1_LOOSE = ["201A", "490"]
# 位数判据: B1 的序号位数是 2, 不能把前缀里的 1 算进去 (否则 3 位尺寸标注会被误判)
B1_WIDTHS = {2}

# --- L 规则 (招商口径, 已登记到 L1~L5): 同时吃 NL401/L401, 输出 L401a ---
# 口径确认值: 前缀 + 三位序号 + 小写拆铺后缀, 中间不写连字符 (所以下面期望都是 L201 而非 L-201)
L_NORM = [("NL201", "L201"), ("NL201a", "L201a"), ("NL-201", "L201"),
          ("nl101b", "L101b"), ("+NL338", "L338"), ("NL 201 a", "L201a"),
          # 图纸大写写法必须折叠成小写 (业务写 L101a, 不写 L101A)
          ("NL201A", "L201a"), ("NL101B", "L101b"),
          # round-trip: 自己的输出必须能再被自己解析, 否则 space_code 全空
          ("L201", "L201"), ("L-201", "L201"), ("L 201 a", "L201a")]

# --- Lcad 规则 (图纸也改写为 Lxxx 的过渡版): 两种写法都吃, 输出统一 Lxxx ---
LCAD_NORM = [("L401", "L401"), ("L-401a", "L401a"), ("NL401", "L401"),
             ("+NL401", "L401"), ("NL-401A", "L401a"), ("L 401 A", "L401a")]
LCAD_ACCEPTED = ["L401", "NL401", "L-401A", "NL401+NL402", "L401/L402", "、L401"]
LCAD_REJECTED = ["L1822", "M1822", "FM1822", "L12", "L18'22", "SLAB1", "L", "L401ABCD",
                 "158.99m", "NL411-1", ""]
LCAD_MISSED = ["NL411-1", "L401AB"]
# 含 L 但不是铺号形态 → 不能进漏号名单 (梁 L12 / 门窗 L1822 / SLAB1 / 中文注释)
LCAD_NOISE = ["L", "SLAB1", "L电梯厅", "梁L12"]
# 形似但无 3 位号段特征 → 归形似/噪声, 由几何+位数判据在实跑里筛
LCAD_LOOSE = ["L1822", "M1822", "L12", "401A", "201A"]
LCAD_WIDTHS = {3}

# 每条规则都要在此登记一个 round-trip 样本 (图上写法 → 本规则输出 → 能被再解析)
RT_SAMPLE = {"NL": "NL101a", "B1": "B102", "L": "NL401a", "Lcad": "L401a"}


def bucket(s: str) -> str:
    """复刻 check_level_output.scan_missed 的纯规则分流: code / missed / loose / noise。
    (loose 之后是否升级为"可疑漏号"还取决于几何与位数判据, 那几个变量不在本测试范围)"""
    if shop_codes.CODE_RX.match(s) or shop_codes.COMBO_RX.match(s):
        return "code"
    key = shop_codes.RULE["key"]
    if key in s.upper() and "?" in s:
        return "noise"      # 中文丢成 '?' 的乱码注释, 不计漏号
    if key in s.upper() and s.isascii() and shop_codes.PROBE_RX.match(s):
        return "missed"
    parts = re.split(r"\s*[+/、,]\s*", s)
    return "loose" if any(LOOSE_RX.match(p) for p in parts) else "noise"


def chk(ok: bool, msg: str, fails: list) -> None:
    print(f"  [{'OK ' if ok else 'FAIL'}] {msg}")
    if not ok:
        fails.append(msg)


def run_rule(fails, cases, accepted, rejected, missed, noise, loose, widths):
    for raw, want in cases:
        got = norm_code(raw)
        chk(got == want, f"norm_code({raw!r}) = {got!r} (期望 {want!r})", fails)
    for s in accepted:
        chk(bool(shop_codes.CODE_RX.match(s) or shop_codes.COMBO_RX.match(s)),
            f"应被识别为编号: {s!r}", fails)
    for s in rejected:
        chk(not (shop_codes.CODE_RX.match(s) or shop_codes.COMBO_RX.match(s)),
            f"应被拒为噪声: {s!r}", fails)
    for s in missed:
        chk(bucket(s) == "missed", f"形似编号被拒应归 missed (硬报错): {s!r}", fails)
    for s in noise:
        chk(bucket(s) == "noise", f"含前缀关键字但不是铺号形态应归噪声: {s!r}", fails)
    for s in loose:
        chk(bucket(s) in ("loose", "noise"), f"不含前缀关键字不应进漏网名单: {s!r} → {bucket(s)}", fails)
    got = {len(shop_codes.code_digits(c)) for c in accepted if shop_codes.code_digits(c)}
    chk(got <= widths, f"序号位数判据 code_digits 不含前缀数字: {got or '∅'} ⊆ {widths}", fails)


def main():
    import argparse
    ap = argparse.ArgumentParser(description="编号规则自检")
    ap.add_argument("-o", "--out", type=Path, help="报告同时写入该文件 (UTF-8, 避开 PowerShell 管道乱码)")
    ns = ap.parse_args()
    if ns.out:
        ns.out.parent.mkdir(parents=True, exist_ok=True)
        sys.stdout = open(ns.out, "w", encoding="utf-8")
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    fails = []

    print("=== 编号规则自检 · NL 规则 (L1~L5) ===")
    shop_codes.set_rule("NL")
    run_rule(fails, NORM_CASES, ACCEPTED, REJECTED, MISSED_hits, NL_NOISE + LOOSE_miss,
             LOOSE_hits, {2, 3, 4, 5, 6})

    # 大小写后缀必须归一到同一编号 (L1 丢过 4 个带后缀的), 且归一到小写形态
    chk(norm_code("NL101a") == norm_code("NL101A") == "NL-101a",
        "小写后缀与大写后缀归一为同一编号且统一小写 (PRD §6.3 拆铺写法)", fails)
    # 合并写法展开后得到 2 个编号
    combo = [x.strip() for x in re.split(r"\s*[+/、,]\s*", "NL219+NL218")]
    chk([norm_code(c) for c in combo] == ["NL-219", "NL-218"], f"NL219+NL218 展开 = {combo}", fails)
    # 空间编码格式 {楼层}-SHOP-{编号}
    head = shop_codes.RULE["head"]
    chk(f"L2-SHOP-{norm_code('NL201a')[len(head):]}" == "L2-SHOP-201a", "空间编码 = {楼层}-SHOP-{编号}", fails)

    print("\n=== 编号规则自检 · B1 规则 (负一层, 前缀含数字) ===")
    shop_codes.set_rule("B1")
    run_rule(fails, B1_NORM, B1_ACCEPTED, B1_REJECTED, B1_MISSED, B1_NOISE, B1_LOOSE, B1_WIDTHS)
    head = shop_codes.RULE["head"]
    chk(f"B1-SHOP-{norm_code('B102')[len(head):]}" == "B1-SHOP-02", "B1 空间编码 = B1-SHOP-{两位序号}", fails)

    # --- 招商编号改名 (NLxxx → Lxxx) 两条路线的口径固化 ---
    print("\n=== 编号规则自检 · L 规则 (图纸仍写 NL, 输出改 L401a) ===")
    shop_codes.set_rule("L")
    run_rule(fails, L_NORM, ACCEPTED, REJECTED, MISSED_hits, NL_NOISE + LOOSE_miss,
             LOOSE_hits, {3})
    nl_rx = re.compile(shop_codes.CODE_RULES["NL"]["rx"], re.I)
    nl_combo = re.compile(rf"^\s*({shop_codes.CODE_RULES['NL']['one']})"
                          rf"(?:\s*[+/、,]\s*{shop_codes.CODE_RULES['NL']['one']})+\s*$", re.I)
    # 图上现存写法都是 NL 形态 → 这一批样本上两条规则必须逐字同判
    same = [s for s in ACCEPTED + REJECTED + MISSED_hits + NL_NOISE + LOOSE_hits + LOOSE_miss
            if bool(shop_codes.CODE_RX.match(s) or shop_codes.COMBO_RX.match(s))
            != bool(nl_rx.match(s) or nl_combo.match(s))]
    chk(not same, f"L 规则对图纸 NL 形态的采纳/拒绝与 NL 逐字一致 (差异: {same or '无'})", fails)
    rt = [s for s, c in L_NORM if norm_code(norm_code(c)) != c or norm_code(s) != c]
    chk(not rt, f"L 规则 round-trip 成立 (输出能再被自己解析, 否则空间编码会全空): {rt or '无'}", fails)
    chk(shop_codes.RULE["key"] == "NL", "L 规则的漏号关键字仍为 NL (漏号检查行为零变化)", fails)
    head = shop_codes.RULE["head"]
    chk(f"L2-SHOP-{norm_code('NL201a')[len(head):]}" == "L2-SHOP-201a",
        "改名后空间编码仅后缀变小写 (仍 {楼层}-SHOP-{序号}, 不至于让已挂状态断链)", fails)

    print("\n=== 编号规则自检 · Lcad 规则 (图纸改写为 Lxxx 的过渡版) ===")
    shop_codes.set_rule("Lcad")
    run_rule(fails, LCAD_NORM, LCAD_ACCEPTED, LCAD_REJECTED, LCAD_MISSED,
             LCAD_NOISE, LCAD_LOOSE, LCAD_WIDTHS)
    chk(shop_codes.code_digits("L401A") == "401" and shop_codes.code_digits("NL401") == "401",
        "Lcad 序号位数恒为 3 位 (梁 L12 / 门窗 L1822 不产位数)", fails)

    # --- 全体规则的 round-trip 总查: 新登记一条编号规则必须同时在 RT_SAMPLE 补一项 ---
    print("\n=== 编号规则自检 · 全规则 round-trip (改名类规则最容易踩的坑) ===")
    rt_bad = []
    for name in shop_codes.CODE_RULES:
        shop_codes.set_rule(name)
        s = RT_SAMPLE.get(name)
        if s is None:
            rt_bad.append(f"{name} 未登记 RT_SAMPLE 样本")
            continue
        c1, c2 = norm_code(s), norm_code(norm_code(s))
        # check() 把 final 再喂回 norm_code, space_code 取 head 之后的部分:
        # 认不回自己的输出→ space_code 全空 + 每行报“格式不规范”
        if not c1 or c1 != c2 or not c1.startswith(shop_codes.RULE["head"]):
            rt_bad.append(f"{name}: {s!r}→{c1!r}→{c2!r}")
            continue
        if not re.match(r"^\d+[a-z]?$", c1[len(shop_codes.RULE["head"]):]):
            rt_bad.append(f"{name}: {c1!r} 剥 head 后不是“数字+可选小写字母”, 不合空间编码契约")
    chk(not rt_bad, f"每条规则都吃自己的输出且剥 head 后仍合空间编码格式: {rt_bad or '无'}", fails)

    # --- 下一代口径 (如 SLxxx) 不必手写正则: rename_rule 参数化验证 ---
    print("\n=== 编号规则自检 · rename_rule 工厂 (以假想的 SL401a 为例, 未登记入库) ===")
    shop_codes.CODE_RULES["_SL"] = shop_codes.rename_rule("SL", ("NL", "L"), digits=3, watch="all")
    shop_codes.set_rule("_SL")
    run_rule(fails, [("NL401", "SL401"), ("L401a", "SL401a"), ("SL401", "SL401"),
                    ("SL-401a", "SL401a"), ("L401A", "SL401a")],
             ["NL401", "L401", "SL401A", "NL401+NL402", "、SL401"],
             LCAD_REJECTED + ["SLAB1"], ["NL411-1"], LCAD_NOISE, ["L1822", "401A"], {3})
    chk(shop_codes.RULE["key"] == "L", "SL 口径的漏号关键字仍为 L (NL/L/SL 三种写法一并盯住)", fails)
    chk(norm_code(norm_code("nl401b")) == "SL401b", "SL 口径 round-trip 成立 (工厂参数化不靠手写正则)", fails)
    del shop_codes.CODE_RULES["_SL"]
    shop_codes.set_rule("NL")   # 复位, 避免影响同进程后续使用

    print(f"\n=== 结论: {'全部通过' if not fails else str(len(fails)) + ' 项失败'} ===")
    return 1 if fails else 0


if __name__ == "__main__":
    raise SystemExit(main())
