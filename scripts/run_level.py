# -*- coding: utf-8 -*-
"""单层加工管线一条命令跑通: 探查 → DXF转底图 → 编号映射 → 验收自检, 并把每步证据落盘。
把"文档里写的手动四步"变成脚本, 新楼层只需在 level_config.LEVELS 登记一行。

用法:
    python scripts/run_level.py --level L4 L5 B1
    python scripts/run_level.py --level L6 --probe-only        # 只出探查证据, 不写任何成果
    python scripts/run_level.py --level L2 --from codes        # 跳过前两步 (只重跑映射+自检)

图纸更新后重导了 DXF, 用同一个楼层入口换源头重跑:
    python scripts/run_level.py --level L4 --dxf <新.dxf> --dry-run   # 先试跑: 只写 output/_drift/, 末尾出漂移校对
    python scripts/run_level.py --level L4 --dxf <新.dxf> --publish    # 确认无误后落成果, 含覆盖项目根 {楼层}_base.svg
  --dry-run 不会碰 data/ 与项目根, 人工改过的映射表会先复制进漂移目录继续沿用, 对比完再决定是否 --publish。

招商编号改口径 (NLxxx → Lxxx, 写法 L401a: 前缀 + 三位序号 + 小写拆铺字母, 不写连字符) 时先试跑再定:
    python scripts/run_level.py --level L4 --code-rule L --dry-run      # 图纸未改, 只改输出口径
    python scripts/run_level.py --level L4 --code-rule Lcad --dry-run   # 图纸也改成了 Lxxx (两种写法都吃)
  规则由 shop_codes.rename_rule() 按参数生成; 以后换成 SL401a 也是一行, 不必手写正则。
  --code-rule 只影响本次运行; 正式切换要把值写回 level_config.LEVELS["code_rule"], 否则下次又跳回旧口径。

证据目录 output/_pipeline/{楼层}/:
    1_probe.txt  分区↔落位文字 全量探查 (编号格式/重复分区/无编号分区的决定性证据)
    2_convert.log dxf_to_svg 输出   3_codes.log shop_codes 输出
    4_check.txt  验收自检逐条数字 (同 output/_final_check/check_{楼层}.txt)
    试跑时证据在 output/_drift/{楼层}/, 多一份 5_drift.txt 漂移校对, 且不回写 _final_check。
安全: 默认拒绝 L1 —— L1 是已定稿的参考层, 重跑会覆写 data/L1_*.csv,
      要验证 L1 请用 scripts/test_l1_regression.py (逐字节比对, 不写成果)。
"""
from __future__ import annotations

import argparse
import getpass
import os
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from level_config import ROOT, config                    # noqa: E402
from revision_manifest import should_package             # noqa: E402
from shop_codes import CODE_RULES                        # noqa: E402

# 步骤 → (脚本, 附加参数)。stdout/stderr 一律由本脚本以 UTF-8 落盘, 避开 PowerShell 管道转码乱码
STEPS = [
    ("probe", "probe_zone_texts.py"),
    ("convert", "dxf_to_svg.py"),
    ("codes", "shop_codes.py"),
    ("check", "check_level_output.py"),
]
LOG_NAME = {"probe": "1_probe.txt", "convert": "2_convert.log",
            "codes": "3_codes.log", "check": "4_check.txt", "drift": "5_drift.txt"}
# 只有 check 步的"未通过"属于数据待确认, 前三步失败即中断
SOFT_FAIL = {"check"}


def run(step: str, args: list[str], log: Path) -> int:
    """跑一个步骤, 把全部 stdout/stderr 以 UTF-8 写进证据文件, 回显尾行与退出码。
    子进程统一强使 PYTHONIOENCODING=utf-8: Windows 下 stdout 被重定向为管道时
    默认用本地代码页(cp936), 中文会变成乱码。"""
    cmd = [sys.executable, str(Path(__file__).resolve().parent / args[0]), *args[1:]]
    proc = subprocess.run(cmd, cwd=str(ROOT), capture_output=True, text=True,
                          encoding="utf-8", errors="replace",
                          env={**os.environ, "PYTHONIOENCODING": "utf-8"})
    body = (proc.stdout or "") + (("\n" + proc.stderr) if proc.stderr.strip() else "")
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_text(body, encoding="utf-8")
    tail = [x for x in body.splitlines() if x.strip()][-6:]
    print(f"  exit={proc.returncode}  日志 {log.relative_to(ROOT)}")
    for t in tail:
        print(f"     | {t}")
    if proc.returncode and step not in SOFT_FAIL:
        for t in body.splitlines():
            if "Error" in t or "error" in t or "Traceback" in t:
                print(f"  !! {t}")
    return proc.returncode


def main() -> int:
    ap = argparse.ArgumentParser(description="DXF→SVG 单层加工管线 (含验证)")
    ap.add_argument("-l", "--level", nargs="+", required=True, help="楼层, 可多个: L4 L5 B1")
    ap.add_argument("--from", dest="start", default="probe",
                    choices=[s for s, _ in STEPS], help="从哪一步开始 (跳过之前的步骤)")
    ap.add_argument("--probe-only", action="store_true", help="只跑探查, 不转换不写成果")
    ap.add_argument("--dxf", type=Path, default=None,
                    help="新版 DXF (图纸重新导出后换源头重跑); 一次只能指定一个楼层")
    ap.add_argument("--dry-run", dest="dry_run", action="store_true",
                    help="全部产物写到 output/_drift/{楼层}/, 不碰 data/ 与项目根, 末尾自动出漂移校对")
    ap.add_argument("--shops-only", action="store_true",
                    help="Shops-only pilot; requires --dry-run and never publishes")
    ap.add_argument("--publish", action="store_true",
                    help="允许用新结果覆盖项目根的 {楼层}_base.svg 交付物 (即 dxf_to_svg --force-root)")
    ap.add_argument("--code-rule", default=None, choices=sorted(CODE_RULES),
                    help="临时换编号规则试跑 (NL/L/Lcad/B1); 正式切换要回 level_config.LEVELS 登记")
    ap.add_argument("--allow-l1", action="store_true",
                    help="确实要重跑 L1 成果时显式加此开关 (一般会覆盖 data/L1_*.csv)")
    ap.add_argument("-o", "--out", type=Path, default=ROOT / "output" / "_pipeline")
    ns = ap.parse_args()

    if ns.shops_only and not ns.dry_run:
        ap.error("--shops-only requires --dry-run for the isolated pilot")
    if ns.dry_run and ns.publish:
        raise SystemExit("--dry-run 不写成果, 与 --publish 互斥; 先 --dry-run 看漂移, 再 --publish")
    if (ns.dxf or ns.dry_run) and len(ns.level) > 1:
        raise SystemExit("--dxf / --dry-run 一次只对一个楼层: 新图纸按层不同, 漂移沙箱与人工修改副本也按层各一份")
    if ns.dxf and not Path(ns.dxf).exists():
        raise SystemExit(f"找不到指定 DXF: {ns.dxf}")

    order = [s for s, _ in STEPS]
    start = order.index(ns.start)
    only_probe = ns.probe_only
    table, hard_fail = [], False

    for lvl in ns.level:
        cfg = config(lvl, dxf=ns.dxf, code_rule=ns.code_rule)
        rule = CODE_RULES[cfg["code_rule"]]
        drift = ROOT / "output" / "_drift" / lvl          # 试跑沙箱: 固定目录, 不拿 -o (默认是正式证据区)
        dmap = drift / "mapping" / f"{lvl}_shop_mapping.csv"
        dbase = drift / f"{lvl}_base.svg"
        print(f"\n===== {lvl}  DXF={cfg['dxf']}  店铺图层={cfg['shop_layer']!r}  "
              f"编号规则={cfg['code_rule']}"
              f"{'  [试跑: 不写正式成果]' if ns.dry_run else ''} =====")
        if lvl == "L1" and not ns.allow_l1:
            print("  [跳过] L1 是参考定稿层, 重跑会覆盖现有成果; 请用 test_l1_regression.py 验证。"
                  " 确需重跑加 --allow-l1")
            continue
        if ns.dxf and not cfg["dxf"].exists():
            print(f"  [中断] DXF 不存在: {cfg['dxf']}")
            hard_fail = True
            continue
        ev = drift if ns.dry_run else ns.out / lvl
        ev.mkdir(parents=True, exist_ok=True)
        if ns.dry_run:
            # 人工改过的映射表先复制进漂移目录, 试跑继续沿用同一份修改, 便于逐行漂移对比
            drift.mkdir(parents=True, exist_ok=True)
            dmap.parent.mkdir(parents=True, exist_ok=True)
            if cfg["mapping_csv"].exists() and not dmap.exists():
                shutil.copy2(cfg["mapping_csv"], dmap)
                print(f"  [试跑] 已复制现有映射表 (含人工修改) → {dmap.relative_to(ROOT)}")
        codes, sandbox_ok = {}, True
        for i, (step, script) in enumerate(STEPS):
            if i < start or (only_probe and step != "probe"):
                continue
            args = [script, "--level", lvl]
            if ns.dxf:
                args += ["--dxf", str(cfg["dxf"])]
            if ns.shops_only and step in ("convert", "check"):
                args += ["--shops-only"]
            if ns.code_rule and step in ("codes", "check"):
                # 映射与自检必须用同一个规则, 否则自检会按旧口径报“格式不规范”
                args += ["--code-rule", ns.code_rule]
            if step == "probe":
                # 编号族形态按楼层规则传入, 不做预过滤, 只归类展示
                args += ["--code-rx", rule["family"]]
            elif step == "convert":
                if ns.dry_run:
                    args += ["--out", str(drift), "--no-root"]
                elif ns.publish:
                    args += ["--force-root"]
            elif step == "codes" and ns.dry_run:
                args += ["--out", str(drift), "--base-svg", str(dbase), "--mapping", str(dmap)]
            elif step == "check" and ns.dry_run:
                args += ["--conv-out", str(drift), "--base-svg", str(dbase), "--mapping", str(dmap)]
            codes[step] = run(step, args, ev / LOG_NAME[step])
            if codes[step] and step not in SOFT_FAIL:
                print(f"  [中断] {lvl} 在 {step} 步失败, 后续步骤不执行")
                hard_fail = True
                sandbox_ok = False
                break
            if only_probe:
                break
        # 自检报告里的未通过项直接摘出来, 免得再翻文件
        chk = ev / LOG_NAME["check"]
        if chk.exists():
            for line in chk.read_text(encoding="utf-8").splitlines():
                if "结论" in line:
                    print(f"  {line.strip()}")
                elif line.strip().startswith("[FAIL]"):
                    print(f"    {line.strip()}")
        if "check" in codes and not ns.dry_run:
            # 同步一份到全量复核目录, 保持既有证据路径可用 (试跑不回写, 免得污染现成果证据)
            fc = ROOT / "output" / "_final_check" / f"check_{lvl}.txt"
            fc.parent.mkdir(parents=True, exist_ok=True)
            fc.write_text(chk.read_text(encoding="utf-8"), encoding="utf-8")
        if ns.dry_run and dmap.exists():
            codes["drift"] = run("drift", ["drift_report.py", "--level", lvl,
                                          "--new", str(dmap)], ev / LOG_NAME["drift"])
            for line in (ev / LOG_NAME["drift"]).read_text(encoding="utf-8").splitlines():
                if line.startswith("分区/行数") or line.startswith("小结"):
                    print(f"  {line.strip()}")
        if should_package(dry_run=ns.dry_run, probe_only=only_probe, sandbox_ok=sandbox_ok):
            # 出刷新包: 上传平台的唯一入口 (spec 决策 2 —— 平台不装 ezdxf, DXF 不上传)
            # 判据住在 revision_manifest.should_package, 那里是后端测试能导入的一侧
            # 沙箱缺件 (前置步未跑完) 也只报跳过, 不拿异常顶掉管线汇总
            import revision_manifest
            try:
                man = revision_manifest.build_manifest(lvl, drift, dxf=cfg["dxf"],
                                                       packaged_by=getpass.getuser(),
                                                       code_rule=cfg["code_rule"])
            except ValueError as exc:
                print(f"  [刷新包] 跳过: {exc}")
            else:
                pkg = revision_manifest.write_package(
                    lvl, drift, man, ROOT / "output" / "_drift" / f"{lvl}_refresh.zip")
                print(f"  [刷新包] {pkg.relative_to(ROOT)}  {man['zone_count']} 分区  "
                      f"{len(man['files'])} 件  源图 {man['source_dxf']}")
        table.append((lvl, codes))

    print("\n===== 管线汇总 =====")
    for lvl, codes in table:
        marks = "  ".join(f"{s}={'-' if s not in codes else ('OK' if codes[s] == 0 else f'FAIL({codes[s]})')}"
                          for s, _ in STEPS)
        if "drift" in codes:
            d_exit = codes["drift"]
            marks += f"  drift={'OK' if d_exit == 0 else f'FAIL({d_exit})'}"
        print(f"  {lvl:<4} {marks}")
    if hard_fail:
        print("  存在硬失败步骤, 请查看对应日志")
    if any("drift" in c for _, c in table):
        print("  试跑未写正式成果; 确认 5_drift.txt 后再用 --publish 落成果")
    return 1 if hard_fail or any(c.get("check") for _, c in table) else 0


if __name__ == "__main__":
    raise SystemExit(main())
