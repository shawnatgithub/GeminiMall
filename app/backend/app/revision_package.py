"""刷新包读取：安全解包、清单核验、内容寻址、几何去重、建议解析（spec §2）。

包是不可变的：一经上传不再修改，revision_id 由包内文件 hash 集合派生，
所以"改一个字节就换 id"由构造保证，不需要额外锁。
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import re
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import dataclass, field
from pathlib import PurePosixPath
from typing import Iterable

from .svg_primitives import parse_path

PACKAGE_SCHEMA = "choukai-refresh-package/1"
MANIFEST = "revision.json"
MAX_ENTRIES = 64
MAX_ENTRY_BYTES = 24 * 1024 * 1024          # 单层 coded svg 实测 < 1 MB, 留 20 倍余量
MAX_TOTAL_BYTES = 64 * 1024 * 1024
ZONE_ID_RX = re.compile(r'id="([A-Z]\d-ZONE-\d+)"')
FLOOR_TOKEN_RX = re.compile(r"\A[BL]\d\Z")
STATE_BY_HOW = (("分区内有", "multi"), ("在分区外", "outside"), ("未找到编号", "none"))


class PackageError(ValueError):
    def __init__(self, code: str, message: str):
        super().__init__(f"{code}: {message}")
        self.code, self.message = code, message


def canonical_revision_id(files: dict[str, str]) -> str:
    blob = json.dumps({k: files[k] for k in sorted(files)}, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:16]


def _ring(d: str) -> tuple[tuple[float, float], ...]:
    """规范化环：坐标保留 3 位小数、环起点取最小点、绕向按 next 点定向。"""
    pts = [(round(x, 3), round(y, 3)) for x, y in parse_path(d)]
    while len(pts) > 1 and pts[0] == pts[-1]:
        pts.pop()
    if not pts:
        return ()
    lo = min(range(len(pts)), key=lambda i: pts[i])
    pts = pts[lo:] + pts[:lo]
    fwd, rev = pts[1:], [pts[-1]] + pts[1:-1][::-1]
    return tuple(pts if fwd <= rev else [pts[0]] + pts[1:][::-1])


def _zone_path_ds(svg_text: str) -> list[str]:
    """取 layer-zones 内 class=space 分区的 d 串: 走 XML 解析, 与属性书写顺序无关。
    (裸正则拿 d 会把"d 写在 class 前"的分区漏掉, 去重闸就能把变过的几何当作没变。)"""
    try:
        root = ET.fromstring(svg_text)
    except ET.ParseError:      # 多根片段 (测试子串) 包成文档再读; 真病态底图会在 hash 对比处暴露
        root = ET.fromstring(f"<root>{svg_text}</root>")
    out = []
    for g in root.iter():
        if g.tag.split("}")[-1] != "g" or g.get("id") != "layer-zones":
            continue
        for p in g:
            if p.tag.split("}")[-1] == "path" and "space" in (p.get("class") or "").split():
                d = p.get("d")
                if d:
                    out.append(d)
    return out


def geometry_hashes(svg_text: str) -> frozenset[str]:
    """整层几何指纹集合：只用于判"这层几何到底动没动", 不做铺位之间配对 (决策 1)。"""
    return frozenset(hashlib.sha256(repr(_ring(d)).encode("utf-8")).hexdigest()[:16]
                     for d in _zone_path_ds(svg_text))


def zone_serials(svg_text: str) -> list[str]:
    return ZONE_ID_RX.findall(svg_text)


def _state(how: str) -> str:
    for key, value in STATE_BY_HOW:
        if key in (how or ""):
            return value
    return "unique"


def parse_suggestions(mapping_csv: str) -> list[dict]:
    """离线管线已有的四种未配状态 (spec §3 表), 名称与 shop_codes.py 写入的逐字一致。"""
    out = []
    for row in csv.DictReader(io.StringIO(mapping_csv, newline="")):
        serial = (row.get("SVG分区ID") or "").strip()
        how = (row.get("匹配方式") or "").strip()
        out.append({"zone_serial": serial, "cad_text": (row.get("CAD设计编号") or "").strip(),
                    "auto": (row.get("自动招商编号") or "").strip(),
                    "final": (row.get("最终招商编号") or "").strip(),
                    "edit": (row.get("人工修改编号(可改)") or "").strip(),
                    "how": how, "state": _state(how),
                    "area_m2": _num(row.get("面积㎡")), "space_code": (row.get("空间编码") or "").strip(),
                    "cx_m": _num(row.get("中心X_m")), "cy_m": _num(row.get("中心Y_m")),
                    "check_msgs": (row.get("检查提示") or "").strip()})
    return out


def _num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


@dataclass(frozen=True)
class RefreshPackage:
    revision_id: str
    floor: str
    source_dxf: str
    dxf_sha256: str
    drawn_date: str
    packaged_by: str
    code_rule: str
    zone_count: int
    geom_hashes: frozenset[str]
    files: dict[str, str]
    entries: dict[str, bytes] = field(repr=False, default_factory=dict)

    def text(self, name: str) -> str:
        return self.entries[name].decode("utf-8-sig", errors="replace")


def _checked_names(zf: zipfile.ZipFile) -> dict[str, zipfile.ZipInfo]:
    """zip 安全：只读中央目录。路径/重名/目录型条目逐条即拒; 压缩方式白名单、文件头偏移有界、
    单条与总量上限、条目数在扫完目录后、解压任何条目前拒掉 (清单不豁免 —— 它是唯一被信任先读的条目也得有界)。
    不用 testzip() —— 那会把炸弹条目先解压一遍。"""
    names, total = {}, 0
    for info in zf.infolist():
        p = PurePosixPath(info.filename)
        if info.is_dir() or p.is_absolute() or ".." in p.parts or info.filename.startswith(("\\", "/")):
            raise PackageError("PACKAGE_UNSAFE", f"非法条目路径: {info.filename!r}")
        # 压缩方式白名单: 管线只产出 STORED/DEFLATED, 其余 (bzip2/lzma/方法 99 ...) 的解压失败会抛出
        # OSError/LZMAError 等与家系无关的异常。只看目录即拒、不在解压前跑第三方解压器 (兼 zip bomb 面)。
        if info.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
            raise PackageError("PACKAGE_UNSAFE",
                               f"不支持的压缩方式 {info.compress_type}: {info.filename!r}")
        # 文件头偏移有界: 越界偏移会让 zipfile 去 seek/read 一个天文位置 (BytesIO 上报 BadZipFile,
        # 但基于文件/memoryview 的流会抛 OverflowError: int too large for C ssize_t, 不属任何已枚举家系)。
        # 任何合法条目的 header_offset 必落在 [0, start_dir) (start_dir = 中央目录起点); 越界即拒, 先于读取。
        if not 0 <= info.header_offset < zf.start_dir:
            raise PackageError("PACKAGE_UNSAFE", f"非法文件头偏移: {info.filename!r}")
        key = p.as_posix()
        if key in names:
            raise PackageError("PACKAGE_UNSAFE", f"重复条目路径: {key!r}")
        names[key] = info
        total += info.file_size
    if not names:
        raise PackageError("PACKAGE_EMPTY", "包内无文件")
    if len(names) > MAX_ENTRIES or total > MAX_TOTAL_BYTES:
        raise PackageError("PACKAGE_TOO_LARGE", "包内条目数或解压体积超上限")
    for key, info in names.items():
        if info.file_size > MAX_ENTRY_BYTES:
            raise PackageError("PACKAGE_TOO_LARGE",
                               f"{key} 解压后超过 {MAX_ENTRY_BYTES} 字节")
    if MANIFEST not in names:
        raise PackageError("MANIFEST_MISMATCH", f"包内缺 {MANIFEST}")
    return names


def _open_zip(data: bytes) -> zipfile.ZipFile:
    """构造 ZipFile 也是一道 zip 解析边界, 不只是 BadZipFile: 中央目录解析会因 extract_version
    过高抛 NotImplementedError、非 UTF-8 文件名抛 UnicodeDecodeError ... 这些都在 _checked_names/
    _safe_read 之前就发生。与 _safe_read 同理 —— 只包住一个 stdlib 构造 (io.BytesIO(data) 不抛),
    抛任何异常都意味着"这份字节不是可读取的 zip" → 归 PACKAGE_UNSAFE, 否则泄成 HTTP 500。
    peek_floor 与 load_package 共用, 与 _safe_read 一起构成"任何 zip 解析失败都是 PackageError"的闭环。"""
    try:
        return zipfile.ZipFile(io.BytesIO(data))
    except Exception as exc:                 # noqa: BLE001 - 仅包住 stdlib 构造, 任何异常都代包不可读
        raise PackageError("PACKAGE_UNSAFE", f"不是合法 zip: {exc}") from exc


def _safe_read(zf: zipfile.ZipFile, info: zipfile.ZipInfo, label: str) -> bytes:
    """把 zf.read() 的一切失败归一为 PackageError, 让上传路由稳定回 422 而非 500。

    zipfile.read 的失败面不是一个能穷举完的集合 (3.12.16 实测): BadZipFile/zlib.error 直继 Exception
    (zlib.error 非 ValueError 子类), 加密与不支持的解压器是 RuntimeError 系, 截断是 EOFError, ZIP64 越界
    偏移是 OverflowError ... 逐类枚举已被两轮复审证伪 (每轮都发现新一类)。_safe_read 只包住一个 stdlib
    调用 (不含任何本模块自身的逻辑), 抛任何异常都意味着"这份包读不出字节 = 恶意/畸形容纳包" → 归
    PACKAGE_UNSAFE 是语义正确的。本行故意不拢入 json.loads 等下游错误 (那些是 MANIFEST_MISMATCH)。
    前置闸 (_checked_names 的路径/压缩方式/偏移有界) 已在读取前拦走大多数病态包; 本 catch-all 是构造上的最后防线。"""
    try:
        return zf.read(info)
    except Exception as exc:                 # noqa: BLE001 - 仅包住 stdlib zf.read, 任何异常都代包不可读
        raise PackageError("PACKAGE_UNSAFE", f"{label} 解压失败: {exc}") from exc


def load_package(data: bytes, *, current_geom_hashes: Iterable[str] | None = None) -> RefreshPackage:
    zf = _open_zip(data)
    with zf:
        infos = zf.infolist()                              # 只读中央目录
        if not infos:
            raise PackageError("PACKAGE_EMPTY", "包内无文件")
        names = _checked_names(zf)                         # 路径/重名/体积/缺清单全部在此拒
        manifest_info = names[MANIFEST]                    # 首次命中的 ZipInfo, 不用同名字符串二次解析
        try:
            # 清单是唯一先被解压的条目: 形状必须在解压其它条目前验完,
            # 否则裸 AttributeError 会泄到只接 PackageError 的路由层。ValueError 拢住 json.JSONDecodeError
            # (其子类) 与天文整数触发的 int-str 限制 ValueError (非 JSONDecodeError), 两者都是不可解析的清单。
            manifest = json.loads(_safe_read(zf, manifest_info, "清单"))
        except (UnicodeDecodeError, ValueError) as exc:
            raise PackageError("PACKAGE_UNSAFE", f"清单无法解析: {exc}") from exc
        if not isinstance(manifest, dict):
            raise PackageError("MANIFEST_MISMATCH", f"清单必须是对象, 实为 {type(manifest).__name__}")
        if manifest.get("schema") != PACKAGE_SCHEMA:
            raise PackageError("MANIFEST_MISMATCH", f"清单版本不受支持: {manifest.get('schema')!r}")
        floor = str(manifest.get("floor") or "")
        if not FLOOR_TOKEN_RX.match(floor):
            raise PackageError("FLOOR_MISMATCH", f"非法楼层令牌: {floor!r}")
        claimed = manifest.get("files")
        if not isinstance(claimed, dict) or not all(
                isinstance(k, str) and isinstance(v, str) for k, v in claimed.items()):
            raise PackageError("MANIFEST_MISMATCH", "清单 files 不是字符串到字符串的映射")
        entries, actual = {}, {}
        for posix, info in names.items():
            if info is manifest_info:                   # 同一 ZipInfo 而非同名字符串
                continue
            # 逐条解压, CRC 在此强制校验; 加密/坏流的非 BadZipFile 异常由 _safe_read 收敛
            entries[posix] = _safe_read(zf, info, posix)
            actual[posix] = hashlib.sha256(entries[posix]).hexdigest()
        if claimed != actual:
            bad = sorted(set(claimed) ^ set(actual)) or sorted(
                k for k in set(claimed) & set(actual) if claimed[k] != actual[k])
            raise PackageError("MANIFEST_MISMATCH", f"清单与包内文件 hash 不一致: {bad}")
        svg_name = f"{floor}_base.svg"
        if svg_name not in entries:
            raise PackageError("MANIFEST_MISMATCH", f"包内缺底图 {svg_name}")
        svg_text = entries[svg_name].decode("utf-8", errors="replace")
        serials = zone_serials(svg_text)
        if any(not s.startswith(f"{floor}-ZONE-") for s in serials):
            raise PackageError("FLOOR_MISMATCH", f"分区流水号与声称楼层 {floor} 不符")
        if len(set(serials)) != manifest.get("zone_count"):
            raise PackageError("MANIFEST_MISMATCH",
                               f"分区数 {len(set(serials))} 与清单 {manifest.get('zone_count')} 不符")
        report_src = PurePosixPath(str(manifest.get("report_source") or "")).name
        if report_src and report_src != manifest["source_dxf"]:
            raise PackageError("MANIFEST_MISMATCH",
                               f"源图不一致: 清单 {manifest['source_dxf']} ≠ 转换报告 {report_src}")
        try:
            geom = geometry_hashes(svg_text)
        except ET.ParseError as exc:      # 哈希全对但底图非法 XML: 去重闸不得静默空集
            raise PackageError("MANIFEST_MISMATCH", f"底图 {svg_name} 不是合法 XML: {exc}") from exc
        if current_geom_hashes is not None and geom == set(current_geom_hashes):
            raise PackageError("GEOMETRY_UNCHANGED", "本包与当前生效版几何一致，无需确认")
        return RefreshPackage(revision_id=canonical_revision_id(actual), floor=manifest["floor"],
                              source_dxf=manifest["source_dxf"], dxf_sha256=manifest.get("dxf_sha256", ""),
                              drawn_date=str(manifest.get("drawn_date") or ""),
                              packaged_by=str(manifest.get("packaged_by") or ""),
                              code_rule=str(manifest.get("code_rule") or ""),
                              zone_count=manifest["zone_count"], geom_hashes=geom,
                              files=claimed, entries=entries)


def peek_floor(data: bytes) -> str:
    """只读清单里的楼层令牌 —— 上传端点要先知道是哪一层, 才能取该层生效版几何。

    这里就校验令牌: `floor` 会参与落盘路径 (releases.revision_dir), 而 `load_package` 里
    的令牌校验发生在读底图之后, 拿不到"先于任何路径使用"的保证。两处都查不是重复:
    本函数只保证不穿越, 完整核验仍由 load_package 负责。
    """
    zf = _open_zip(data)
    with zf:
        names = _checked_names(zf)           # 路径/重名/体积/缺清单全部在此拒
        # 用 _checked_names 归一后绑定的 ZipInfo 读, 而不是按字符串读: 中央目录里的
        # "./revision.json" 会被归一成 MANIFEST 而通过校验, 但 zf.read("revision.json")
        # 仍按原始名查找而 KeyError; 与 load_package 同用 ZipInfo 绑定 (Task 4 裁定)。
        # 加密(RuntimeError)/坏流(ValueError 家族) 由 _safe_read 统一收敛, 不泄 500。
        try:
            manifest = json.loads(_safe_read(zf, names[MANIFEST], "清单"))
        except (UnicodeDecodeError, ValueError) as exc:   # ValueError 含 JSONDecodeError + 天文整数 int-str 限制
            raise PackageError("PACKAGE_UNSAFE", f"清单无法解析: {exc}") from exc
    if not isinstance(manifest, dict):
        raise PackageError("MANIFEST_MISMATCH", f"清单必须是对象, 实为 {type(manifest).__name__}")
    floor = str(manifest.get("floor") or "")
    if not FLOOR_TOKEN_RX.match(floor):
        raise PackageError("FLOOR_MISMATCH", f"非法楼层令牌: {floor!r}")
    return floor
