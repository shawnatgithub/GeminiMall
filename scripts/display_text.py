# -*- coding: utf-8 -*-
"""底图显示文字口径（PRD §7.2，2026-11-22 业务确认）
====================================================
本模块只依赖标准库，是「底图上允许显示哪些 CAD 文字」的唯一事实源，由加工管线
（scripts/dxf_to_svg.py）与发布构建（app/backend/scripts/build_release_svg.py）共用。

口径：白名单。TEXT_DISPLAY_ALLOW 为空 = 底图不显示任何 CAD 文字。

为什么不是黑名单（旧口径的坑）：原先只判位置 —— 插入点落在店铺红线内即保留，
内容闸门 TEXT_KEEP 又含 `[一-鿿]`（带中文即放行）。CAD 的业态标注本来就写在
每个铺位框里，位置判据在设计上拦不住它，于是 B1 的 商业（零售）/商业（电餐）
等 47 条、L3 的 预留后厨区域 等 12 条一路通过滤、进发布版 SVG、上了前端。
业态（spaces.business_format）、招商状态、工程条件的权威源都在库里，底图烤死
这些字等于私放第二个无人管理、不随招商更新的事实源。词表型黑名单天生不全，
图纸改版必然再漏，所以改成显式 opt-in。

编号采集不归本模块管：shop_codes.py 走自己的 CODE_RULES，底图显示过滤不得
影响它（RULE-CODE-01）。
"""
from __future__ import annotations

import re

# 显式放行清单：每项是一个整条匹配的正则（用 ^...$ 收死，避免子串误放行）。
# 空清单 = 底图 0 条 CAD 文字。确需显示某条标注时，在此加一行并同步 PRD §7.2。
TEXT_DISPLAY_ALLOW: list[str] = []


def display_text_ok(txt: str) -> bool:
    """该文字是否允许显示在底图上。命中清单任一条才放行；清单为空一律不放行。"""
    s = (txt or "").strip()
    return bool(s) and any(re.fullmatch(p, s) for p in TEXT_DISPLAY_ALLOW)
