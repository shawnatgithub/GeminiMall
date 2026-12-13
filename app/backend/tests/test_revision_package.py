# -*- coding: utf-8 -*-
"""刷新包核验: 清单一致、内容寻址、几何去重、zip 安全 (spec §2)。"""
import hashlib
import io
import json
import warnings
import zipfile

import pytest

import app.revision_package as rp
from app.revision_package import (PackageError, canonical_revision_id, geometry_hashes,
                                  load_package, parse_suggestions, peek_floor, zone_serials)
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


def test_geometry_hash_ignores_attribute_order():
    """d 写在 class 之前不得逃过指纹提取: 否则去重闸把变过的几何当作没变。"""
    keep = '<g id="layer-zones"><path class="space" d="M0 0 L10 0 L10 10 Z"/></g>'
    swap = '<g id="layer-zones"><path d="M0 0 L10 0 L10 10 Z" class="space"/></g>'
    assert geometry_hashes(swap) == geometry_hashes(keep) and len(geometry_hashes(swap)) == 1
    other = '<g id="layer-zones"><path d="M0 0 L12 0 L12 8 Z" class="space"/></g>'
    assert geometry_hashes(other) != geometry_hashes(keep)


def test_geometry_hash_skips_non_space_and_foreign_layers():
    svg = ('<svg xmlns="http://www.w3.org/2000/svg">'
           '<g id="layer-zones"><path class="space" d="M0 0 L10 0 L10 10 Z"/>'
           '<path class="wall" d="M0 0 L10 0 L10 10 Z"/></g>'
           '<g id="layer-walls"><path class="space" d="M0 0 L10 0 L10 10 Z"/></g></svg>')
    assert len(geometry_hashes(svg)) == 1          # 只认 layer-zones 里的 space 分区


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
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("../../etc/passwd", "x")
        z.writestr("revision.json", json.dumps(
            {"schema": "choukai-refresh-package/1", "floor": "L3", "files": {}}))
    with pytest.raises(PackageError, match="PACKAGE_UNSAFE"):
        load_package(buf.getvalue())
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("revision.json", json.dumps({"schema": "choukai-refresh-package/9"}))
    with pytest.raises(PackageError, match="PACKAGE_UNSAFE|MANIFEST_MISMATCH"):
        load_package(buf.getvalue())


def test_oversized_and_duplicated_entries_are_refused_from_the_directory():
    """单条/总量上限与重名判定只看中央目录声明, 不预先解压; 清单形状先于目录体积闸。"""
    good = json.dumps({"schema": "choukai-refresh-package/1", "floor": "L3",
                       "files": {"dup.bin": "0" * 64}})
    buf = io.BytesIO()
    with warnings.catch_warnings():                       # dup 名正是被测输入, 不泄漏成套件噪声
        warnings.simplefilter("ignore", UserWarning)
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("revision.json", good)
            for _ in range(3):
                z.writestr("dup.bin", "x")
    with pytest.raises(PackageError, match="PACKAGE_UNSAFE") as got:
        load_package(buf.getvalue())
    assert "重复" in got.value.message
    # 合成 zip: 声明单条不超限但总量超 MAX_TOTAL_BYTES (真数据在 STORED 体里, 不靠头部谎言)
    n = 3
    chunk = rp.MAX_TOTAL_BYTES // n + 2 ** 20
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_STORED) as z:
        z.writestr("revision.json", json.dumps(
            {"schema": "choukai-refresh-package/1", "floor": "L3",
             "files": {f"p{i}.bin": "0" * 64 for i in range(n)}}))
        for i in range(n):
            z.writestr(f"p{i}.bin", b"\0" * chunk)
    with pytest.raises(PackageError, match="PACKAGE_TOO_LARGE") as got:
        load_package(buf.getvalue())
    assert "上限" in got.value.message


def test_oversized_single_entry_is_refused_without_decompressing():
    """真超限 (STORED 实字节 > 单条上限): 拒在目录闸, 未走解压。"""
    data = b"\0" * (rp.MAX_ENTRY_BYTES + 1024)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_STORED) as z:
        z.writestr("revision.json", json.dumps(
            {"schema": "choukai-refresh-package/1", "floor": "L3",
             "files": {"big.bin": hashlib.sha256(data).hexdigest()}}))
        z.writestr("big.bin", data)
    with pytest.raises(PackageError, match="PACKAGE_TOO_LARGE") as got:
        load_package(buf.getvalue())
    assert "big.bin" in got.value.message


def test_malformed_manifest_structure_is_rejected_not_crashed():
    """清单是合法 JSON 但形状不对 (数组/files 不是 dict): 必须走错误码, 不能让裸 AttributeError 泄到路由层。"""
    for body in ("[]", '{"schema": "choukai-refresh-package/1", "floor": "L3", "files": 5}',
                 '{"schema": "choukai-refresh-package/1", "floor": "L3", "files": {"a": 7}}'):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("revision.json", body)
        with pytest.raises(PackageError, match="MANIFEST_MISMATCH"):
            load_package(buf.getvalue())


def test_oversized_manifest_is_refused_from_the_directory():
    """清单不豁免单条上限: 声明超限拒在解压前, 真实高压缩比超限拒在bounded read。"""
    big = json.dumps({"schema": "choukai-refresh-package/1", "floor": "L3",
                      "pad": "z" * (rp.MAX_ENTRY_BYTES + 8)})
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("revision.json", big)                # 实存 ~数十 KB, 声明 24MB+
    with pytest.raises(PackageError, match="PACKAGE_TOO_LARGE"):
        load_package(buf.getvalue())
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_STORED) as z:
        zi = zipfile.ZipInfo("revision.json")
        zi.compress_type = zipfile.ZIP_STORED
        zi.file_size = 7                                 # 头部谎报尺寸, 实写超限字节
        with z.open(zi, "w", force_zip64=True) as f:
            f.write(b"{" + b" " * (rp.MAX_ENTRY_BYTES + 1024))
    with pytest.raises(PackageError, match="PACKAGE_UNSAFE|PACKAGE_TOO_LARGE"):
        load_package(buf.getvalue())


def test_manifest_crc_and_directory_name_never_escape_the_contract():
    """清单 CRC 损坏 -> PACKAGE_UNSAFE; 目录型 revision.json/ 不得泄成裸 KeyError。"""
    data = bytearray(make_package())
    idx = bytes(data).find(b"choukai-refresh-package/1")
    data[idx] ^= 0xFF                                    # 只坏清单体一个字节, 中央目录声明不变
    with pytest.raises(PackageError, match="PACKAGE_UNSAFE"):
        load_package(bytes(data))
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        di = zipfile.ZipInfo("revision.json/")           # 带斜杠 = 目录条目
        di.external_attr |= 0x10
        z.writestr(di, "")
        z.writestr("payload.bin", "x")
    with pytest.raises(PackageError, match="PACKAGE_UNSAFE"):
        load_package(buf.getvalue())


def test_unparseable_base_svg_is_rejected_not_crashed():
    """哈希全对但底图不是合法 XML: 去重闸不能静默空集, 必须报结构化错误。"""
    import zipfile as _z
    src = make_package()
    raw = _z.ZipFile(io.BytesIO(src))
    manifest = json.loads(raw.read("revision.json"))
    # 带 1 个合法流水号的断标签 (双引号 = 与管线产物的同口径): 流水号/分区数闸先放行, 精确到达 XML 解析闸
    broken = b'<svg><g id="layer-zones"><path id="L3-ZONE-01" class="space" d="M0 0 L1 1"/'
    manifest["files"]["L3_base.svg"] = hashlib.sha256(broken).hexdigest()
    manifest["zone_count"] = 1
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("revision.json", json.dumps(manifest, ensure_ascii=False))
        for name in raw.namelist():
            if name == "revision.json":
                continue
            z.writestr(name, broken if name == "L3_base.svg" else raw.read(name))
    with pytest.raises(PackageError, match="MANIFEST_MISMATCH") as got:
        load_package(buf.getvalue())
    assert "底图" in got.value.message


def _mark_zip_encrypted(data: bytes) -> bytes:
    """把唯一条目的本地头与中央目录 flag_bits 都置加密位 (0x1)。
    zipfile.read 开头就 `if fheader[6] & 1: raise RuntimeError('encrypted')`, 与压缩方式无关;
    不能写 zi.flag_bits=1 后用 z.open 写 —— 对可定位流 zipfile 会重写 flag_bits (数据描述符 0x8) 而丢掉加密位。"""
    raw = bytearray(data)
    raw[6] |= 0x01                                   # 本地文件头 flag_bits (sig4+ver2 之后)
    i = raw.find(b"PK\x01\x02")                       # 中央目录项 flag_bits 在 sig4+...+8
    assert i != -1
    raw[i + 8] |= 0x01
    return bytes(raw)


def test_encrypted_manifest_becomes_package_unsafe_not_crash():
    """加密清单: zipfile.read 抛裸 RuntimeError('encrypted'), 只接 PackageError 的路由层不得泄 500。
    peek_floor 与 load_package 都先读清单, 两处都要归一为 PACKAGE_UNSAFE。"""
    good = json.dumps({"schema": "choukai-refresh-package/1", "floor": "L3", "files": {}})
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_STORED) as z:
        z.writestr("revision.json", good)            # STORED: 手动补加密位不会被重算掉
    data = _mark_zip_encrypted(buf.getvalue())
    with pytest.raises(PackageError, match="PACKAGE_UNSAFE"):
        peek_floor(data)
    with pytest.raises(PackageError, match="PACKAGE_UNSAFE"):
        load_package(data)


def _set_compress_method(data: bytes, method: int) -> bytes:
    """把唯一条目的本地头与中央目录 compress_type 都改成 method (99=WinAID 等不支持方式)。
    标准库 _writecheck 不允许写非白名单方式, 所以只能事后改字节 —— 目录闸必须先看头部就拒, 不依赖实际解压。"""
    raw = bytearray(data)
    raw[8:10] = method.to_bytes(2, "little")               # 本地文件头 compress_type
    i = raw.find(b"PK\x01\x02")
    assert i != -1
    raw[i + 10:i + 12] = method.to_bytes(2, "little")      # 中央目录 compress_type
    return bytes(raw)


def test_corrupt_deflate_block_type_becomes_package_unsafe():
    """实测裸 zlib.error 逃逸 (3.12: zlib.error 直继 Exception、非 ValueError): 把合法 DEFLATE 条目
    首字节的 BTYPE 强置为保留值 3 (x & 0xF8 | 0x07), zipfile.read 抛裸 zlib.error → 必须由 _safe_read
    归一为 PACKAGE_UNSAFE, 否则只接 PackageError 的路由层泄成 500。无修复时本用例会因裸 zlib.error 而失败。"""
    blob = b"{}"                                            # 合法 raw-DEFLATE 流 (存 "{}")
    import zlib as _zlib
    comp = _zlib.compressobj(9, _zlib.DEFLATED, -_zlib.MAX_WBITS)
    deflated = comp.compress(blob) + comp.flush()
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        zi = zipfile.ZipInfo("revision.json")
        zi.compress_type = zipfile.ZIP_DEFLATED
        z.writestr(zi, deflated)                           # writestr 直接存预压字节, 不重算
    data = bytearray(buf.getvalue())
    info = zipfile.ZipFile(io.BytesIO(bytes(data))).infolist()[0]
    payload = info.header_offset + 30 + len(info.filename)  # writestr 不带数据描述符, 紧跟本地头
    data[payload] = (data[payload] & 0xF8) | 0x07           # BTYPE=11 = 保留块类型
    with pytest.raises(PackageError, match="PACKAGE_UNSAFE"):
        peek_floor(bytes(data))
    with pytest.raises(PackageError, match="PACKAGE_UNSAFE"):
        load_package(bytes(data))


def test_unsupported_compress_method_rejected_at_the_directory():
    """方法 99 (WinAID) 目录声明即拒, 不进解压路径: 拒因是"压缩方式"白名单, 而非解压期异常。"""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_STORED) as z:
        z.writestr("revision.json", "{}")
    with pytest.raises(PackageError, match="PACKAGE_UNSAFE") as got:
        load_package(_set_compress_method(buf.getvalue(), 99))
    assert "压缩方式" in got.value.message


def _set_central_header_offset(data: bytes, new_offset: int) -> bytes:
    """把唯一条目的中央目录 header_offset (cd+42, uint32) 改成越界值。合法条目的偏移必 < start_dir;
    越界后 zipfile 会去 seek 一个天文位置 (文件/memoryview 流上抛 OverflowError, BytesIO 上抛 BadZipFile,
    两者都不该泄给路由) —— 目录偏移有界闸必须在读取之前就拒。"""
    import struct
    raw = bytearray(data)
    cd = raw.find(b"PK\x01\x02")
    assert cd != -1
    struct.pack_into("<I", raw, cd + 42, new_offset)
    return bytes(raw)


def test_out_of_bounds_header_offset_rejected_at_the_directory():
    """中央目录 header_offset 越界: 拒因为"文件头偏移", 先于 zipfile.read (不依赖流类型是否抛 OverflowError)。"""
    good = json.dumps({"schema": "choukai-refresh-package/1", "floor": "L3", "files": {}})
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_STORED) as z:
        z.writestr("revision.json", good)
    data = _set_central_header_offset(buf.getvalue(), 0xFFFFFFFF)
    with pytest.raises(PackageError, match="PACKAGE_UNSAFE") as got:
        peek_floor(data)
    assert "偏移" in got.value.message
    with pytest.raises(PackageError, match="PACKAGE_UNSAFE"):
        load_package(data)


def test_unsupported_zip_version_rejected_at_construction_not_crash():
    """zipfile.ZipFile(data) 构造本身也会抛非 BadZipFile: 中央目录 extract_version 过高 → NotImplementedError
    (未进 _checked_names/_safe_read)。构造失败 = 这份包无法作为 zip 读取 → 必须归 PACKAGE_UNSAFE, 否则泄 500。"""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_STORED) as z:
        z.writestr("revision.json", "{}")
    raw = bytearray(buf.getvalue())
    raw[raw.index(b"PK\x01\x02") + 6] = 64            # 中央目录 extract_version = 6.4 (zipfile 不支持)
    with pytest.raises(PackageError, match="PACKAGE_UNSAFE"):
        peek_floor(bytes(raw))
    with pytest.raises(PackageError, match="PACKAGE_UNSAFE"):
        load_package(bytes(raw))


def test_manifest_with_oversized_int_becomes_package_unsafe_not_value_error():
    """清单里一个天文整数: json.loads 抛裸 ValueError('Exceeds the limit (4300 digits)'), 它不是
    json.JSONDecodeError 子类 (而后者又是 ValueError 子类), 原 except (UnicodeDecodeError, JSONDecodeError)
    接不住 → 泄 500。宽到 ValueError 才能接住同时保留 JSONDecodeError 既有行为。"""
    body = '{"schema": "choukai-refresh-package/1", "floor": "L3", "files": {}, "pad": ' + "9" * 5000 + "}"
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_STORED) as z:
        z.writestr("revision.json", body)
    data = buf.getvalue()
    with pytest.raises(PackageError, match="PACKAGE_UNSAFE"):
        peek_floor(data)
    with pytest.raises(PackageError, match="PACKAGE_UNSAFE"):
        load_package(data)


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
