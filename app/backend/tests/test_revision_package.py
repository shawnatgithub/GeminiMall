# -*- coding: utf-8 -*-
"""刷新包核验: 清单一致、内容寻址、几何去重、zip 安全 (spec §2)。"""
import json
import zipfile

import pytest

from app.revision_package import (PackageError, canonical_revision_id, geometry_hashes,
                                   load_package, parse_suggestions, zone_serials)
from refresh_fixture import make_package


def test_revision_id_is_content_addressed():
    a = canonical_revision_id({"b.svg": "2" * 64, "a.json": "1" * 64})
    b = canonical_revision_id({"a.json": "1" * 64, "b.svg": "2" * 64})
    assert a == b and len(a) == 16                       # 键序无关
    assert a != canonical_revision_id({"a.json": "1" * 64, "b.svg": "3" * 64})


def test_geometry_hash_set_ignores_zone_order():
    one = '<g id="layer-zones"><path id="L3-ZONE-01" class="space" d="M0 0 L10 0 L10 10 Z"/>' \
          '<path id="L3-ZONE-02" class="space" d="M20 0 L30 0 L30 10 Z"/></g>'
    moved = '<g id="layer-zones"><path id="L3-ZONE-99" class="space" d="M20 0 L30 0 L30 10 Z"/>' \
            '<path id="L3-ZONE-01" class="space" d="M0 0 L10 0 L10 10 Z"/></g>'
    assert geometry_hashes(one) == geometry_hashes(moved)     # 与流水号与顺序无关
    assert len(geometry_hashes(one)) == 2


def test_geometry_hash_detects_equal_count_different_shape():
    """等数换号正是静默错配场景: 形状变了 hash 集必变, 否则去重闸形同虚设。"""
    keep = '<g id="layer-zones"><path class="space" d="M0 0 L10 0 L10 10 Z"/></g>'
    swap = '<g id="layer-zones"><path class="space" d="M0 0 L12 0 L12 8 Z"/></g>'
    assert geometry_hashes(keep) != geometry_hashes(swap)


def test_zone_serials_follow_document_order():
    svg = ('<g id="layer-zones"><path id="L3-ZONE-02" class="space" d="M0 0 L1 0 L1 1 Z"/>'
           '<path id="L3-ZONE-01" class="space" d="M0 0 L1 0 L1 1 Z"/></g>')
    assert zone_serials(svg) == ["L3-ZONE-02", "L3-ZONE-01"]


def test_suggestions_map_the_four_offline_states():
    rows = parse_suggestions(MAP_CSV)
    by_state = {r["state"] for r in rows}
    assert by_state == {"unique", "multi", "outside", "none"}
    assert [r["zone_serial"] for r in rows] == ["L3-ZONE-01", "L3-ZONE-02", "L3-ZONE-03", "L3-ZONE-04"]
    assert rows[0]["auto"] == "NL-101" and rows[0]["cad_text"] == "NL101"
    assert rows[1]["check_msgs"] == "分区内有多个编号文字 (NL337；NL338), 请人工指定"


def test_load_package_verifies_every_hash():
    pkg = load_package(make_package())
    assert pkg.floor == "L3" and pkg.zone_count == 2
    assert pkg.packaged_by == "Panda"
    assert len(pkg.geom_hashes) == 2 and all(len(h) == 16 for h in pkg.geom_hashes)
    assert pkg.revision_id == canonical_revision_id(pkg.files)


def test_tampered_payload_is_rejected():
    data = make_package(tamper="L3_base.svg")
    with pytest.raises(PackageError, match="MANIFEST_MISMATCH"):
        load_package(data)


def test_geometry_dedupe_gate_refers_same_set():
    data = make_package()
    current = geometry_hashes(
        zipfile.ZipFile(__import__("io").BytesIO(data)).read("L3_base.svg").decode())
    with pytest.raises(PackageError, match="GEOMETRY_UNCHANGED"):
        load_package(data, current_geom_hashes=current)


def test_floor_token_is_rejected_before_any_path_use():
    """floor 会拼进落盘目录, 非法令牌必顶在取底图之前就被拒 (Task 6 存储依赖此不变量)。"""
    for bad in ("../L3", "L33", "", "l3"):
        with pytest.raises(PackageError, match="FLOOR_MISMATCH") as got:
            load_package(repack(make_package(), floor=bad))
    assert "令牌" in got.value.message


def test_serial_prefix_must_match_the_claimed_floor():
    """声称 L4 却拿着 L3 的底图：文件名对了也不能逃过流水号比对。"""
    with pytest.raises(PackageError, match="FLOOR_MISMATCH") as got:
        load_package(repack(make_package(), floor="L4", rename_entries=True))
    assert "分区流水号" in got.value.message


def repack(data: bytes, *, floor: str | None = None, rename_entries: bool = False) -> bytes:
    """只改清单里的 floor; rename_entries=True 时把包内 L3 前缀一起改掉,
    从而制造“声称楼层与底图分区号不符”而不是“缺底图”。内容不动所以 hash 仍对得上。"""
    import io
    raw = zipfile.ZipFile(io.BytesIO(data))
    manifest = json.loads(raw.read("revision.json"))
    if floor is not None:
        manifest["floor"] = floor
    if rename_entries:
        manifest["files"] = {k.replace("L3", manifest["floor"]): v
                             for k, v in manifest["files"].items()}
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("revision.json", json.dumps(manifest, ensure_ascii=False))
        for name in raw.namelist():
            if name == "revision.json":
                continue
            target = name.replace("L3", manifest["floor"]) if rename_entries else name
            z.writestr(target, raw.read(name))
    return buf.getvalue()


def test_empty_package_is_rejected():
    import io
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w"):
        pass
    with pytest.raises(PackageError, match="PACKAGE_EMPTY"):
        load_package(buf.getvalue())


def test_zip_slip_and_bomb_are_rejected():
    import io
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("../../etc/passwd", "x")
        z.writestr("revision.json", "{}")
    with pytest.raises(PackageError, match="PACKAGE_UNSAFE"):
        load_package(buf.getvalue())
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("revision.json", json.dumps({"schema": "choukai-refresh-package/9"}))
    with pytest.raises(PackageError, match="PACKAGE_UNSAFE|MANIFEST_MISMATCH"):
        load_package(buf.getvalue())


# 检查提示里带逗号与换行是管线的真实产物 (data/*_shop_mapping.csv 就这么写), 所以该字段
# 必须按 CSV 规则加引号; 不加引号会让整行列位右移, 断言就变成了在测一个不存在的表。
MAP_CSV = (
    "最终招商编号,人工修改编号(可改),备注(可改),自动招商编号,CAD设计编号,检查提示,面积㎡,"
    "空间编码,匹配方式,SVG分区ID,中心X_m,中心Y_m\r\n"
    "NL-101,,,NL-101,NL101,,120.50,L3-SHOP-101,编号文字在分区内,L3-ZONE-01,10.0,20.0\r\n"
    ",,,NL-,NL337 / NL338,\"分区内有多个编号文字 (NL337；NL338), 请人工指定\","
    "300.0,,分区内有 2 个编号文字,L3-ZONE-02,30.0,40.0\r\n"
    "NL-103,,,NL-103,NL103,\"编号文字在分区外 1.2 m, 请核对\",90.0,L3-SHOP-103,"
    "编号文字在分区外 1.2 m,L3-ZONE-03,50.0,60.0\r\n"
    ",,,,,缺编号: 请在'人工修改编号'列填写,45.0,,未找到编号文字,L3-ZONE-04,70.0,80.0\r\n"
)
