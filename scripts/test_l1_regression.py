# -*- coding: utf-8 -*-
"""L1 回归测试: 用参数化后的脚本重跑 L1, 再与现有 L1 成果逐字节比对。

流程 (默认): 清空 scratch → dxf_to_svg --level L1 → shop_codes --level L1
             → 逐字节比对全部 L1 产物。全程只写 scratch, 不碰任何 L1 成果文件。
用法: python scripts/test_l1_regression.py                 # 重跑 + 比对
      python scripts/test_l1_regression.py --no-run       # 不重跑, 只比对现有 scratch 产物
      python scripts/test_l1_regression.py -o 结果.txt   # 由脚本自己以 UTF-8 写结果
                                                (PowerShell 管道转码会把中文乱码)
退出码: 0 = 全部一致 (PASS), 1 = 有不一致或缺失 (FAIL)
"""
from __future__ import annotations

import argparse
import re
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from level_config import rel  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
SCRATCH = ROOT / "output" / "_regress_L1"
MAP = SCRATCH / "mapping"

# (重跑产物, 现有 L1 成果)
PAIRS = [
    ("L1_base.svg", "output/AX-QL-1F-t3/L1_base.svg"),
    ("L1_base.svg", "L1_base.svg"),
    ("zones_mapping.csv", "output/AX-QL-1F-t3/zones_mapping.csv"),
    ("convert_report.json", "output/AX-QL-1F-t3/convert_report.json"),
    ("mapping/L1_shop_mapping.csv", "data/L1_shop_mapping.csv"),
    ("mapping/L1_spaces.csv", "data/L1_spaces.csv"),
    ("mapping/L1_base_coded.svg", "output/shop_codes/L1_base_coded.svg"),
    ("mapping/L1_base_coded.svg", "output/shop_codes/L1/L1_base_coded.svg"),
    ("mapping/shop_codes_preview.html", "output/shop_codes/shop_codes_preview.html"),
    ("mapping/shop_codes_preview.html", "output/shop_codes/L1/shop_codes_preview.html"),
]
# 核对页会把映射表路径原样写进页面: scratch 目录 ≠ 正式 data 目录, 归一化后仍要求逐字节一致
NORMALIZE = {
    "mapping/shop_codes_preview.html": lambda s: s.replace(str(MAP), str(ROOT / "data")),
}


def rerun() -> None:
    """从零重跑 L1, 不依赖上一轮 scratch 残留。"""
    shutil.rmtree(SCRATCH, ignore_errors=True)
    MAP.mkdir(parents=True)
    cmds = [
        [sys.executable, "scripts/dxf_to_svg.py", "--level", "L1", "--out", str(SCRATCH)],
        [sys.executable, "scripts/shop_codes.py", "--level", "L1",
         "--out", str(SCRATCH), "--base-svg", str(SCRATCH / "L1_base.svg"),
         "--mapping", str(MAP / "L1_shop_mapping.csv")],
    ]
    for c in cmds:
        p = subprocess.run(c, cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace")
        print("  $ " + " ".join(x.split(str(ROOT) + "\\")[-1] for x in c) + f"  → exit {p.returncode}")
        if p.returncode:
            sys.exit("重跑失败:\n" + (p.stderr or p.stdout)[-2000:])


def skeleton(s: str) -> str:
    """去掉脚本块与编号标签组, 留下“数据+几何”骨架。"""
    s = re.sub(r"<script>.*?</script>", "<script/>", s, flags=re.S)
    return re.sub(r'<g id="lb">.*?</g>', "<lb/>", s, flags=re.S)


def classify(a: bytes, b: bytes) -> None:
    """把核对页差异归类, 区分“纯渲染改动”与“数据/几何真的变了”。"""
    sa, sb = a.decode("utf-8", "replace"), b.decode("utf-8", "replace")
    if skeleton(sa) == skeleton(sb):
        print("    → 骨架(几何+数据+色块+表格)完全一致, 差异仅在编号标签字号与脚本: 纯渲染改动")
    else:
        print("    → 骨架也有差异, 不只是渲染: 需逐行排查")
    la = re.findall(r'<text[^>]*>([^<]*)</text>', sa)
    lb = re.findall(r'<text[^>]*>([^<]*)</text>', sb)
    print(f"    标签个数 {len(la)}/{len(lb)}, 编号序列一致: {la == lb}")
    fa = re.findall(r'data-fs="([\d.]+)"', sa)
    fb = re.findall(r'font-size="([\d.]+)"', sa)
    if fa:
        print(f"    new 自然字号 min/max = {min(map(float, fa)):.2f}/{max(map(float, fa)):.2f}"
              f"  (旧版无 data-fs: {bool(fb and not fa)})")


def skel_nl(s: str) -> str:
    """skeleton + 换行风格归一: read_text 会把 CRLF 吃成 LF, 不能把换行差异当成内容差异。"""
    return skeleton(s.replace("\r\n", "\n"))


def rebaseline_preview() -> int:
    """刷新 L1 核对页 HTML。先自证“只改渲染”, 否则拒绝执行。"""
    new = NORMALIZE["mapping/shop_codes_preview.html"]((MAP / "shop_codes_preview.html").read_text(encoding="utf-8"))
    targets = [ROOT / "output" / "shop_codes" / "shop_codes_preview.html",
               ROOT / "output" / "shop_codes" / "L1" / "shop_codes_preview.html"]
    for q in targets:
        if not q.exists():
            print(f"[拒绝] 目标不存在, 不会新建历史成果: {rel(q)}")
            return 1
        old = q.read_text(encoding="utf-8")
        if skel_nl(new) != skel_nl(old):
            print(f"[拒绝] 与 {rel(q)} 的骨架(几何+数据)不一致, 不是纯渲染改动, 不刷新")
            return 1
        if (re.findall(r'<text[^>]*>([^<]*)</text>', new)
                != re.findall(r'<text[^>]*>([^<]*)</text>', old)):
            print(f"[拒绝] 编号序列发生变化, 不刷新 {rel(q)}")
            return 1
    for q in targets:
        q.write_text(new, encoding="utf-8", newline="\r\n")
        print(f"[已刷新] {rel(q)}  {q.stat().st_size} bytes (仅核对页, 编号序列与骨架已自证一致)")
    return 0


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description="L1 回归测试")
    ap.add_argument("--no-run", action="store_true", help="跳过重跑, 只比对现有 scratch 产物")
    ap.add_argument("-o", "--out", type=Path, help="结果写入该文件 (UTF-8, 避开 PowerShell 管道乱码)")
    ap.add_argument("--publish", action="store_true",
                    help="全部一致后, 把带编码 SVG/核对页发布到规范目录 output/shop_codes/L1/")
    ap.add_argument("--rebaseline-preview", action="store_true",
                    help="用重跑结果刷新 L1 核对页 HTML (仅当差异被判定为纯渲染改动时才执行; 几何/数据文件一律不动)")
    ns = ap.parse_args()
    if ns.out:
        ns.out.parent.mkdir(parents=True, exist_ok=True)
        fp = open(ns.out, "w", encoding="utf-8")
        sys.stdout = fp
    rc = 1
    try:
        if ns.rebaseline_preview:
            rc = rebaseline_preview()
            if rc == 0:
                print("\n=== 刷新后重比对 ===")
                ns.no_run = True
                rc = _check(ns)
        else:
            rc = _check(ns)
    finally:
        if ns.out:
            sys.stdout = sys.__stdout__
            fp.close()
            sys.stdout.reconfigure(encoding="utf-8")
            print(f"结果已写入 {ns.out}  (exit {rc})", flush=True)
    return rc


def _check(ns) -> int:
    if not ns.no_run:
        print("=== 重跑 L1 (只写 scratch) ===")
        rerun()
    print("\n=== 与现有 L1 成果逐字节比对 ===")
    fails = 0
    for new, old in PAIRS:
        p, q = SCRATCH / new, ROOT / old
        if not p.exists() or not q.exists():
            print(f"[缺失] {new} <-> {old}   new={p.exists()} old={q.exists()}")
            fails += 1
            continue
        a, b = p.read_bytes(), q.read_bytes()
        if new in NORMALIZE:
            a = NORMALIZE[new](a.decode("utf-8")).encode("utf-8")
        same = a == b
        fails += not same
        print(f"[{'一致' if same else '不一致'}] {new}  <->  {old}   {len(a)} / {len(b)} bytes")
        if not same:
            if new.endswith(".html"):
                classify(a, b)
            ta = a.decode("utf-8", "replace").splitlines()
            tb = b.decode("utf-8", "replace").splitlines()
            shown = 0
            for i in range(max(len(ta), len(tb))):
                x = ta[i] if i < len(ta) else "<无>"
                y = tb[i] if i < len(tb) else "<无>"
                if x != y:
                    print(f"    行{i+1}: new={x[:160]!r}\n           old={y[:160]!r}")
                    shown += 1
                    if shown >= 5:
                        break
    print(f"\n回归结论: {'全部一致 PASS' if not fails else str(fails) + ' 项不一致 FAIL'}")
    if ns.publish:
        if fails:
            print("存在不一致, 不发布 output/shop_codes/L1/")
        else:
            pub = ROOT / "output" / "shop_codes" / "L1"
            pub.mkdir(parents=True, exist_ok=True)
            (pub / "L1_base_coded.svg").write_bytes((MAP / "L1_base_coded.svg").read_bytes())
            (pub / "shop_codes_preview.html").write_text(
                NORMALIZE["mapping/shop_codes_preview.html"](
                    (MAP / "shop_codes_preview.html").read_text(encoding="utf-8")),
                encoding="utf-8", newline="\r\n")
            print(f"已发布 {rel(pub)}: L1_base_coded.svg + shop_codes_preview.html")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
