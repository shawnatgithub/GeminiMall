# -*- coding: utf-8 -*-
"""刷新包清单与打包（spec §2）。管线侧只做清单, 不做任何平台判断。"""
import json
import re
from pathlib import Path
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts"))

import pytest                           # noqa: E402
import level_config                     # noqa: E402
import revision_manifest as rm          # noqa: E402


@pytest.fixture
def sandbox(tmp_path):
    """按 output/_drift/L4 的真实布局铺一个最小沙箱。"""
    d = tmp_path / "_drift" / "L4"
    (d / "mapping").mkdir(parents=True)
    (d / "L4_base.svg").write_text(
        '<svg xmlns="http://www.w3.org/2000/svg"><g id="layer-zones">'
        '<path id="L4-ZONE-01" class="space" d="M0 0 L10 0 L10 10 Z"/>'
        '<path id="L4-ZONE-02" class="space" d="M20 0 L30 0 L30 10 Z"/></g></svg>',
        encoding="utf-8")
    (d / "convert_report.json").write_text(json.dumps(
        {"source": "CADFiles/x/AX-QL-4F-area_t3.dxf", "zones": 2}), encoding="utf-8")
    (d / "zones_mapping.csv").write_text("svg_element_id,cx_m\n", encoding="utf-8-sig")
    (d / "mapping" / "L4_shop_mapping.csv").write_text("最终招商编号\n", encoding="utf-8-sig")
    (d / "mapping" / "L4_spaces.csv").write_text("space_code\n", encoding="utf-8-sig")
    (d / "mapping" / "L4_base_coded.svg").write_text("<svg/>", encoding="utf-8")
    (d / "mapping" / "shop_codes_preview.html").write_text("<html/>", encoding="utf-8")
    for name in ("1_probe.txt", "2_convert.log", "3_codes.log", "4_check.txt", "5_drift.txt"):
        (d / name).write_text("evidence", encoding="utf-8")
    return d, tmp_path / "AX-QL-4F-area_t3.dxf"


def test_manifest_lists_every_payload_with_real_hash(sandbox):
    d, dxf = sandbox
    dxf.write_bytes(b"")          # DXF 不入库, 只取文件名与 sha256
    man = rm.build_manifest("L4", d, dxf=dxf, packaged_by="Panda")
    assert man["schema"] == "choukai-refresh-package/1"
    assert man["floor"] == "L4"
    assert man["source_dxf"] == "AX-QL-4F-area_t3.dxf"
    assert man["packaged_by"] == "Panda"
    assert man["zone_count"] == 2
    assert man["dxf_sha256"] == "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
    assert man["files"]["L4_base.svg"] == rm.sha256_file(d / "L4_base.svg")
    assert man["files"]["mapping/L4_shop_mapping.csv"] == rm.sha256_file(d / "mapping" / "L4_shop_mapping.csv")
    assert "revision.json" not in man["files"]          # 清单不哈希自己, 否则自指
    assert set(man["files"]) == set(rm.PACKAGE_FILES)


def test_manifest_reports_missing_required_file(sandbox):
    d, dxf = sandbox
    (d / "zones_mapping.csv").unlink()
    with pytest.raises(ValueError, match="zones_mapping.csv"):
        rm.build_manifest("L4", d, dxf=dxf)


def test_zone_count_comes_from_svg_not_from_report(sandbox):
    d, dxf = sandbox
    (d / "convert_report.json").write_text('{"zones": 999}', encoding="utf-8")
    assert rm.build_manifest("L4", d, dxf=dxf)["zone_count"] == 2


def test_write_package_puts_manifest_at_root(sandbox):
    d, dxf = sandbox
    man = rm.build_manifest("L4", d, dxf=dxf, packaged_by="Panda")
    zip_path = rm.write_package("L4", d, man, d.parent / "L4_refresh.zip")
    with zipfile.ZipFile(zip_path) as z:
        names = set(z.namelist())
        assert names == set(rm.PACKAGE_FILES) | {"revision.json"}
        assert json.loads(z.read("revision.json"))["floor"] == "L4"
        assert z.testzip() is None


def test_report_source_separators_are_normalized(sandbox):
    """Windows 产的回斜杠源图路径会让后端 Task 4 的 PurePosixPath(...).name 判不同图。"""
    from posixpath import basename
    d, dxf = sandbox
    (d / "convert_report.json").write_text(json.dumps(
        {"source": "CADFiles\\GLA面积线20260713\\AX-QL-4F-area_t3.dxf"}), encoding="utf-8")
    man = rm.build_manifest("L4", d, dxf=dxf)
    assert man["report_source"] == "CADFiles/GLA面积线20260713/AX-QL-4F-area_t3.dxf"
    assert basename(man["report_source"]) == man["source_dxf"]


def test_build_manifest_records_the_effective_code_rule(sandbox):
    """--code-rule 只改本次运行; 清单记成登记默认值就会误报包内建议的生成口径."""
    d, dxf = sandbox
    # 默认值回 LEVELS 取, 不写死字面量: L1~L5 已于 2026-12 口径切到 "L",
    # 这里再钉一个 "NL" 只会让改登记时漏掉本测试 (上一版就是这么坏的)。
    registered = level_config.LEVELS["L4"]["code_rule"]
    assert rm.build_manifest("L4", d, dxf=dxf)["code_rule"] == registered
    # 覆盖值必须与登记值不同, 否则本测试的两条断言等价于没断
    override = "NL" if registered == "L" else "L"
    assert rm.build_manifest("L4", d, dxf=dxf, code_rule=override)["code_rule"] == override


def test_cli_accepts_an_output_outside_the_repo(sandbox, capsys):
    """-o 指到仓外不得在成功出包后报错退出。"""
    d, dxf = sandbox
    out = d.parent / "picked_up_by_operator.zip"
    assert rm.main(["--level", "L4", "--sandbox", str(d), "--dxf", str(dxf),
                    "--out", str(out)]) == 0
    assert out.is_file()
    assert json.loads(capsys.readouterr().out)["revision_files"] == len(rm.PACKAGE_FILES)


@pytest.mark.parametrize("dry_run,probe_only,sandbox_ok,expect", [
    (True,  False, True,  True),    # 完整试跑: 出包
    (False, False, True,  False),   # 正式路径不需要包
    (True,  True,  True,  False),   # 只探查: 沙箱没有本轮转换成果
    (True,  False, False, False),   # 前置步硬失败: 沙箱还是上一轮旧几何
    (False, True,  False, False),
])
def test_packaging_decision_table(dry_run, probe_only, sandbox_ok, expect):
    """出包判据是布尔函数, 因此能被后端测试直接覆盖 (不依赖 CAD 环境)。"""
    assert rm.should_package(dry_run=dry_run, probe_only=probe_only,
                             sandbox_ok=sandbox_ok) is expect


def test_run_level_defers_the_packaging_decision_to_the_module():
    """run_level 链着 ezdxf, 而后端环境不装它 (决策 2) —— 判据必须外提到本模块。"""
    src = (ROOT / "scripts" / "run_level.py").read_text(encoding="utf-8")
    assert "from revision_manifest import should_package" in src
    assert re.search(r"if should_package\(", src)
    assert "ns.dry_run and not only_probe" not in src      # 同一判据不得两处各写一份
