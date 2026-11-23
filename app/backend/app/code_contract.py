"""编号格式契约 (§6.3) —— 全平台唯一定义处。

历史上同一对正则在 routers/spaces.py、scripts/build_release_svg.py、
tests/test_codes.py 各抄一份, 放宽拆铺口径时就会漏改一处而静默拦合法号
(spec §1.2 的根因)。这里定义一次, 其余全部导入或用测试对账。

拆铺子序号 (决策 9): 本铺编号数字部分 + 小写字母, 如 140 → 140a / 140b。
大小写均合法且按原样存储 —— 平台不改写管理员输入的写法; 唯一性因此必须
大小写不敏感 (见 routers/spaces.py 的查重), 否则 L140a 与历史值 L140A
会成为同一铺位的双份 active 记录。
"""
from __future__ import annotations

import re

SPACE_CODE_RE = re.compile(r"^(B[1-3]|L[1-5])-SHOP-\d{3}[A-Za-z]?$")
LEASING_RE = re.compile(r"^[BL]\d{3}[A-Za-z]?$")
# 裁决页填入的编号走同一个 pattern, 不允许另有"裁决专用"正则
CODE_OUTCOME_RE = LEASING_RE


def valid_space_code(value: str | None) -> bool:
    return bool(value) and bool(SPACE_CODE_RE.match(value))


def valid_leasing_code(value: str | None) -> bool:
    return bool(value) and bool(LEASING_RE.match(value))
