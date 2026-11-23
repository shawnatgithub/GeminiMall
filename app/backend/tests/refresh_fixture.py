# -*- coding: utf-8 -*-
"""刷新包测试夹具：造一份结构合法的单层包 (spec §2 沙箱清单)。

本夹具只造包。`rev_env` 清理夹具定义在 `app/backend/tests/conftest.py`（Task 6 Step 3），不追加到本文件 —— pytest 不会从不以
`test_` 开头的模块里发现 fixture。本任务的
用例全部是纯函数测试、不入库，因此不需要清理器。

为什么几何与 mapping 都按楼层生成而不是写成常量：Task 6 起要用例会用到 L3/L4 两个
互不干扰的层（现有 296 个后端测试没有任何一个碰 L2-L5，所以这两层是安全的“测试专用
层”），Task 9 还要“同几何、不同包”的用例 —— 常量字典满时就会开始 KeyError。
"""
from __future__ import annotations

import hashlib
import io
import json
import re
import zipfile

ZONES = (("01", "M0 0 L10 0 L10 10 Z"), ("02", "M20 0 L30 0 L30 10 Z"))


def _moved(d: str) -> str:
    """坐标整体平移, 制造"几何真的改了"而不只是流水号改了 (Task 6 的正例用例需要)。"""
    return re.sub(r"\d+(?:\.\d+)?", lambda m: str(float(m.group()) + 7.5), d)


def base_svg(floor: str, *, shift_geometry: bool = False) -> str:
    parts = [f'<path id="{floor}-ZONE-{n}" class="space" data-space-code="" '
             f'd="{_moved(d) if shift_geometry else d}"/>' for n, d in ZONES]
    return ('<svg xmlns="http://www.w3.org/2000/svg"><g id="layer-zones">'
            + "".join(parts) + "</g></svg>")


def mapping_csv(floor: str) -> str:
    """列名与 how 文案逐字抄 scripts/shop_codes.py（否则解析测试会变成假测试）。"""
    return (
        "最终招商编号,人工修改编号(可改),备注(可改),自动招商编号,CAD设计编号,检查提示,面积㎡,"
        "空间编码,匹配方式,SVG分区ID,中心X_m,中心Y_m\r\n"
        f"NL-101,,,NL-101,NL101,,120.50,{floor}-SHOP-101,编号文字在分区内,{floor}-ZONE-01,5.0,5.0\r\n"
        f",,,,NL337 / NL338,分区内有 2 个编号文字,300.0,,分区内有 2 个编号文字,{floor}-ZONE-02,25.0,5.0\r\n")


def make_package(*, floor: str = "L3", tamper: str = "", variant: int = 0,
                 shift_geometry: bool = False) -> bytes:
    """生成与 scripts/revision_manifest.py 同构的包。

    tamper         指定改哪个文件的内容，制造“清单声称的 hash 与包内实算不符”；
    variant        只改 1_probe.txt —— revision_id 变而几何 hash 集合不变，供去重闸
                   与“不同包但几何一致”的用例使用；
    shift_geometry 改底图坐标, 供“几何真的变了”的正例使用 (与 variant 互斥地作用于
                   几何 hash 集合)。
    """
    files = {f"{floor}_base.svg": base_svg(floor, shift_geometry=shift_geometry),
             "convert_report.json": json.dumps({"source": f"CADFiles/{floor}_new.dxf"}),
             "zones_mapping.csv": "svg_element_id,cx_m\n",
             f"mapping/{floor}_shop_mapping.csv": mapping_csv(floor),
             f"mapping/{floor}_spaces.csv": "space_code\n",
             f"mapping/{floor}_base_coded.svg": "<svg/>",
             f"mapping/{floor}_base.svg": "<svg/>",
             "mapping/shop_codes_preview.html": "<html/>",
             "1_probe.txt": f"probe {variant}", "2_convert.log": "e",
             "3_codes.log": "e", "4_check.txt": "e"}
    manifest = {"schema": "choukai-refresh-package/1", "floor": floor,
                "source_dxf": f"{floor}_new.dxf", "dxf_sha256": "0" * 64,
                "drawn_date": "2026-07-13", "packaged_by": "Panda", "code_rule": "NL",
                "report_source": f"CADFiles/{floor}_new.dxf",
                "zone_count": len(ZONES),
                "files": {k: hashlib.sha256(v.encode()).hexdigest() for k, v in files.items()}}
    if tamper:
        # 篡改必须发生在清单算完 hash 之后: 制造"声称 hash ≠ 实算 hash"。
        # 注释体不带数字/流水号样式, 否则会被后续扫描拾取、把报错推给更晚的校验。
        files[tamper] = files[tamper] + " <!--×-->"
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("revision.json", json.dumps(manifest, ensure_ascii=False, sort_keys=True))
        for k, v in files.items():
            z.writestr(k, v)
    return buf.getvalue()
