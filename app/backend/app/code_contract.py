"""编号格式契约 (§6.3) —— 全平台唯一定义处。

历史上同一对正则在 routers/spaces.py、scripts/build_release_svg.py、
tests/test_codes.py 各抄一份, 放宽拆铺口径时就会漏改一处而静默拦合法号
(spec §1.2 的根因)。这里定义一次, 其余全部导入或用测试对账。

拆铺子序号 (决策 9): 本铺编号数字部分 + 小写字母, 如 140 → 140a / 140b。
2026-12-06 口径: 拆铺字母统一**小写**。输入仍大小写都收 (不拦管理员的写法),
但入库前一律由 norm_code 折叠为小写 —— 平台**会**改写写法, 这与早期
「按原样存储」的说法相反。查重仍必须大小写不敏感: 库里可能有折叠前写入的历史
大写值 (本库 4 行已迁移, 但已部署的其他库不保证), 若只按精确串比对
会让 L140a 与历史 L140A 成为同一铺位的双份 active 记录。
"""
from __future__ import annotations

import re

SPACE_CODE_RE = re.compile(r"^(B[1-3]|L[1-5])-SHOP-\d{3}[A-Za-z]?$")
LEASING_RE = re.compile(r"^[BL]\d{3}[A-Za-z]?$")
# 裁决页填入的编号走同一个 pattern, 不允许另有"裁决专用"正则
CODE_OUTCOME_RE = LEASING_RE

# 只吃末位的拆铺字母; 前缀 L/B 与楼层号必须保持大写, 所以不能整体 .lower()
_SUFFIX_RE = re.compile(r"[A-Za-z]$")


def norm_code(value: str | None) -> str:
    """把编号末尾的拆铺字母折叠为小写, 其余字符一字不动。

    L101A → L101a, L1-SHOP-140A → L1-SHOP-140a, L140 → L140。
    不做形状校验 (那是 valid_* 的职责)、不去空白 (调用方自己管) ——
    它只盯着末位字母，连字符后的字母也会被折 (L1-SHOP-140-A → L1-SHOP-140-a)。
    这对非法值是安全的: 折叠不改变形状合法性, 该拒的仍被 valid_* 拒掉。
    """
    return _SUFFIX_RE.sub(lambda m: m.group(0).lower(), value) if value else ""


def valid_space_code(value: str | None) -> bool:
    return bool(value) and bool(SPACE_CODE_RE.match(value))


def valid_leasing_code(value: str | None) -> bool:
    return bool(value) and bool(LEASING_RE.match(value))
