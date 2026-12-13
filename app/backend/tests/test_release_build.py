# -*- coding: utf-8 -*-
"""发布构建: 身份由裁决表给, 元素 id 由 uid 派生 (spec 决策 3 / §5 闸 3)。"""
import json
from pathlib import Path
import xml.etree.ElementTree as ET

import pytest

from app.release_build import ZoneIdentity, build_release

SVG_NS = "{http://www.w3.org/2000/svg}"
SOURCE = ('<svg xmlns="http://www.w3.org/2000/svg"><g id="layer-zones">'
          '<path id="L3-ZONE-01" class="space" data-space-code="" d="M0 0 L10 0 L10 10 Z">'
          '<title>L3-ZONE-01 路 100.0㎡</title></path>'
          '<path id="L3-ZONE-02" class="space" data-space-code="" d="M20 0 L30 0 L30 10 Z"/>'
          '</g><g id="layer-walls"><rect width="5" height="5"/></g></svg>')


@pytest.fixture
def src(tmp_path):
    p = tmp_path / "L3_base.svg"
    p.write_text(SOURCE, encoding="utf-8")
    return p


def identity():
    return [ZoneIdentity("L3-ZONE-01", "11111111-1111-1111-1111-111111111111", "L3-SHOP-101", "L101"),
            ZoneIdentity("L3-ZONE-02", "22222222-2222-2222-2222-222222222222", "L3-SHOP-140a", "L140a")]


def zones(root):
    return [el for el in root.iter() if "space" in (el.get("class") or "").split()]


def test_ids_are_derived_from_uid_and_serial_is_label_only(src, tmp_path):
    rep = build_release(src, tmp_path / "out", floor="L3", revision_id="r" * 16, identity=identity())
    assert rep["passed"], rep["errors"]
    root = ET.parse(tmp_path / "out" / "L3_release.svg").getroot()
    assert root.get("data-release") == "1" and root.get("data-revision") == "r" * 16
    el = zones(root)
    assert [e.get("id") for e in el] == [f"space-{i.space_uid}" for i in identity()]
    assert [e.get("data-zone-serial") for e in el] == ["L3-ZONE-01", "L3-ZONE-02"]
    assert [e.find(f"{SVG_NS}title").text for e in el] == ["L3-ZONE-01", "L3-ZONE-02"]
    assert el[1].get("data-space-code") == "L3-SHOP-140a"


def test_equal_count_different_binding_is_caught(src, tmp_path):
    """静默错配回归 (spec §7.1 / 决策 3): join 只认传入的 zone_serial→uid 表,
    几何跟着表里被裁决到的那个流水号对应的分区走, 不再从主数据 svg_element_id 继承。"""
    swapped = [ZoneIdentity("L3-ZONE-02", identity()[0].space_uid, "L3-SHOP-101", "L101"),
               ZoneIdentity("L3-ZONE-01", identity()[1].space_uid, "L3-SHOP-140a", "L140a")]
    rep = build_release(src, tmp_path / "out", floor="L3", revision_id="s" * 16, identity=swapped)
    assert rep["passed"], rep["errors"]
    root = ET.parse(tmp_path / "out" / "L3_release.svg").getroot()
    by_uid = {e.get("data-space-uid"): e.get("d") for e in zones(root)}
    # 裁决把 uid01 判给流水号 L3-ZONE-02 (源图该分区几何是 M20 0), uid02 判给 L3-ZONE-01 (M0 0)
    assert by_uid[identity()[0].space_uid].startswith("M20 0")
    assert by_uid[identity()[1].space_uid].startswith("M0 0")


def test_uncovered_serial_or_extra_zone_fails_gate(src, tmp_path):
    rep = build_release(src, tmp_path / "out", floor="L3", revision_id="t" * 16,
                        identity=identity()[:1])
    assert not rep["passed"] and "zones_covered" in [k for k, v in rep["gates"].items() if not v]
    rep2 = build_release(src, tmp_path / "out2", floor="L3", revision_id="t" * 16,
                         identity=identity() + [ZoneIdentity("L3-ZONE-03", "3" * 32, "L3-SHOP-102", "L102")])
    assert not rep2["passed"]


def test_bad_code_and_case_duplicate_are_rejected(src, tmp_path):
    bad = [ZoneIdentity("L3-ZONE-01", "a" * 32, "L3-SHOP-1", "L1", None),
           ZoneIdentity("L3-ZONE-02", "b" * 32, "L3-SHOP-102", "L102", None)]
    assert not build_release(src, tmp_path / "x", floor="L3", revision_id="u" * 16,
                             identity=bad)["passed"]
    dup = [ZoneIdentity("L3-ZONE-01", "a" * 32, "L3-SHOP-140A", "L140A", None),
           ZoneIdentity("L3-ZONE-02", "b" * 32, "L3-SHOP-140a", "L140a", None)]
    rep = build_release(src, tmp_path / "y", floor="L3", revision_id="u" * 16, identity=dup)
    assert not rep["passed"] and rep["gates"]["codes_unique_ci"] is False


def test_area_gate_only_when_ledger_area_exists(src, tmp_path):
    """L2-L5 建库后台账为空: 缺 area_m2 记为未对账, 不算失败 (决策 10)。"""
    rep = build_release(src, tmp_path / "out", floor="L3", revision_id="v" * 16, identity=identity())
    assert rep["gates"]["area_reconciled"] and rep["area_unverified"] == 2
    off = [ZoneIdentity(i.zone_serial, i.space_uid, i.space_code, i.leasing_code, 900.0)
           for i in identity()]
    rep2 = build_release(src, tmp_path / "out2", floor="L3", revision_id="v" * 16, identity=off)
    assert not rep2["passed"] and rep2["gates"]["area_reconciled"] is False


def test_not_on_plan_polygon_publishes_geometry_without_identity(src, tmp_path):
    """图纸有、业务无的分区: 图形照常发布, 元素留流水号 id, 不带任何身份属性。"""
    rows = [identity()[0], ZoneIdentity("L3-ZONE-02")]
    rep = build_release(src, tmp_path / "z", floor="L3", revision_id="x" * 16, identity=rows)
    assert rep["passed"], rep["errors"]
    el = zones(ET.parse(tmp_path / "z" / "L3_release.svg").getroot())
    assert el[1].get("id") == "L3-ZONE-02"
    assert el[1].get("data-space-uid") is None and el[1].get("data-space-code") is None
    assert el[1].get("data-zone-serial") == "L3-ZONE-02"
    assert rep["gates"]["uids_injected"] and rep["area_unverified"] == 1   # 只有 ZONE-01 参与身份闸


def test_layers_dropped_and_scripts_removed(src, tmp_path):
    rep = build_release(src, tmp_path / "out", floor="L3", revision_id="w" * 16, identity=identity())
    xml = (tmp_path / "out" / "L3_release.svg").read_text(encoding="utf-8")
    assert "layer-walls" not in xml and "<script" not in xml
    assert json.loads((tmp_path / "out" / "L3_release_report.json").read_text())["passed"] is True
