"""演示业务数据（确定性随机，seed=20261112）。

【补】演示数据仅用于开发联调与界面验收；正式业务数据经 §8 两阶段 Excel 导入覆盖。
覆盖：业态绑定、品牌/租户/责任人、招商 8 阶段 + TC 8 节点计划/实际、工程条件实测、整改事项。
"""
from __future__ import annotations

import random
from datetime import date, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.conditions import generate_conditions, refresh_condition_status
from app.models import (NodeInstance, NodeTemplate, ProjectConfig, RectificationIssue,
                        Space, SpaceCondition)
from app.state import node_applicable

RNG = random.Random(20261112)

BRANDS = {
    "零售-首层": ["优衣库", "华为智能生活馆", "Nike Beacon", "周大福", "小米之家", "MUJI", "屈臣氏", "阿迪达斯", "周生生", "名创优品"],
    "零售-非首层": ["热风", "西西弗书店", "杂物社", "The Green Party", "海马体照相馆", "李宁", "安踏", "太平鸟"],
    "餐饮-轻餐": ["星巴克", "瑞幸咖啡", "喜茶", "麦当劳", "肯德基", "必胜客", "奈雪的茶", "汉堡王"],
    "正餐-电餐": ["海底捞", "外婆家", "绿茶餐厅", "太二酸菜鱼", "探鱼", "西塔老太太"],
    "正餐-燃气": ["西贝莜面村", "费大厨辣椒炒肉", "农耕记", "陶陶居", "南京大牌档"],
    "餐饮-美广": ["食其家", "和府捞面", "张亮麻辣烫", "杨国福麻辣烫", "大米先生", "老碗会"],
    "个护-美容美发": ["丝域养发", "奈瑞儿", "东田造型", "InNail", "樊文花"],
    "儿童娱乐": ["卡通尼乐园", "莫莉幻想", "玩具反斗城", "孩子王", "巧虎欢乐岛"],
    "KTV": ["纯K", "星聚会KTV", "唱吧麦颂"],
    "影厅-IMAX": ["万达影城IMAX", "CGV IMAX"],
    "影厅-非IMAX": ["万达影城", "CGV影城", "博纳国际影城"],
    "超市": ["盒马鲜生", "永辉超市", "Olé精品超市"],
}
OWNERS_LEASING = ["张三", "李四", "王五", "赵六", "钱七"]
OWNERS_TC = ["周九", "吴十", "郑一"]


def _fmt_for(space: Space, idx: int) -> str:
    area = float(space.area_m2 or 0)
    if space.floor == "B1":
        if space.svg_element_id == "B1-ZONE-55":
            return "超市"
        if area > 1000:
            return "影厅-非IMAX"
        if area > 700:
            return "KTV"
        if area > 500:
            return "儿童娱乐"
        return ["餐饮-轻餐", "正餐-电餐", "正餐-燃气", "餐饮-美广", "零售-非首层", "个护-美容美发"][idx % 6]
    if area > 1000:
        return "零售-首层"
    if idx % 7 == 3:
        return "餐饮-轻餐"
    if idx % 11 == 5:
        return "个护-美容美发"
    if idx % 13 == 7:
        return "儿童娱乐"
    return "零售-首层"


def seed_demo(db: Session) -> dict:
    if db.query(NodeInstance).count() > 0:
        return {"skipped": "demo data already present"}
    cfg = db.get(ProjectConfig, ("choukai-mvp", "opening_date"))
    opening = date.fromisoformat(cfg.value if cfg else "2027-02-06")
    today = date(2026, 11, 12)

    spaces = db.scalars(select(Space).filter_by(status="active").order_by(Space.space_code)).all()
    tpls = {(t.layer_id, t.node_key): t for t in db.scalars(select(NodeTemplate)).all()}
    stats = {"nodes": 0, "conditions": 0, "issues": 0}

    # 状态全覆盖演示队列（按排序后索引）：未配置 / 招商预警 / TC预警 / 条件全就绪 / 条件预警
    unconfigured_idx = {5, 23, 61, 88}
    lease_warn_idx = {3, 17, 34, 52, 70}
    tc_warn_idx = {8, 26, 44, 63, 81}
    tc_done_idx = {20, 41, 59, 77}
    cond_done_idx = {11, 29, 47, 66, 84, 92}
    cond_warn_idx = {14, 38, 57, 75, 90}
    cond_overdue_idx = {6, 33, 50, 68, 86}

    for idx, sp in enumerate(spaces):
        fmt = None if idx in unconfigured_idx else _fmt_for(sp, idx)
        sp.business_format = fmt
        leased = fmt is not None and RNG.random() < 0.72
        if leased:
            brand = RNG.choice(BRANDS[fmt])
            sp.brand_name = brand
            sp.tenant_name = brand + "（演示租户）"
            sp.name = brand
        sp.primary_owner = RNG.choice(OWNERS_LEASING)

        # ---- 招商 8 阶段（计划自 T-96 至 T-12，移交在开业前）----
        r = RNG.random()
        if not leased:
            progress = RNG.choice([0, 1, 1, 2])
        elif r < 0.30:
            progress = 8
        elif r < 0.55:
            progress = 7
        elif r < 0.80:
            progress = RNG.choice([4, 5, 6])
        else:
            progress = RNG.choice([2, 3])
        if idx in lease_warn_idx:
            progress = 7                     # 双签已过，移交临近 → WARNING
        late = RNG.random() < 0.18            # 部分铺位计划整体延后（制造逾期/深红）
        shift = RNG.choice([35, 60, 100]) if late else 0
        for seq in range(1, 9):
            key = f"ls_{['vacant','intent','location','commercial','offline','online','contract','handover'][seq-1]}"
            planned = opening - timedelta(days=(9 - seq) * 12 + RNG.randint(0, 6)) + timedelta(days=shift)
            if idx in lease_warn_idx and seq == 8:
                planned = today + timedelta(days=RNG.randint(2, 6))
            inst = NodeInstance(space_uid=sp.space_uid, layer_id="leasing", node_key=key,
                                planned_date=planned, owner=sp.primary_owner, updated_by="demo")
            if seq <= progress:
                inst.status = "completed"
                inst.actual_date = min(planned + timedelta(days=RNG.randint(-3, 4)), today)
            elif seq == progress + 1 and RNG.random() < 0.6:
                inst.status = "in_progress"
            db.add(inst)
            stats["nodes"] += 1

        # ---- TC 8 节点（条件性节点按业态过滤）----
        tc_started = progress >= 8 or idx in tc_warn_idx or idx in cond_warn_idx \
            or idx in tc_done_idx or idx in cond_overdue_idx
        tc_progress = RNG.choice([1, 2, 3, 4, 5]) if tc_started else 0
        if idx in tc_warn_idx:
            tc_progress = 3                  # 隐蔽工程临近 → WARNING
        if idx in cond_warn_idx:
            tc_progress = 2                  # 交铺临近，条件继承其计划日 → WARNING
        if idx in tc_done_idx:
            tc_progress = 8                  # 全部竣工 → COMPLETED
        if idx in cond_overdue_idx:
            tc_progress = 2                  # 交铺逾期未完成 → TC/条件 DELAYED
        tc_shift = RNG.choice([40, 80]) if RNG.random() < 0.12 else 0
        tc_keys = ["tc_drawing_first", "tc_drawing_review", "tc_handover", "tc_concealed",
                   "tc_kitchen_water", "tc_construction", "tc_shopfront", "tc_completion"]
        for key in tc_keys:
            tpl = tpls[("tc", key)]
            if not node_applicable(tpl, fmt):
                continue
            planned = opening - timedelta(days=(8 - tpl.seq) * 10 + RNG.randint(0, 5)) + timedelta(days=tc_shift)
            if idx in tc_warn_idx and key == "tc_concealed":
                planned = today + timedelta(days=RNG.randint(2, 6))
            if idx in cond_warn_idx and key == "tc_handover":
                planned = today + timedelta(days=3)
            if idx in cond_overdue_idx and key == "tc_handover":
                planned = today - timedelta(days=10)
            inst = NodeInstance(space_uid=sp.space_uid, layer_id="tc", node_key=key,
                                planned_date=planned, owner=RNG.choice(OWNERS_TC), updated_by="demo")
            if tc_started and tpl.seq <= tc_progress:
                inst.status = "completed"
                inst.actual_date = min(planned + timedelta(days=RNG.randint(-2, 5)), today)
            elif tc_started and tpl.seq == tc_progress + 1:
                inst.status = "in_progress"
            db.add(inst)
            stats["nodes"] += 1
        db.flush()

        # ---- 工程条件实例 + 部分实测 ----
        n = generate_conditions(db, sp, operator="demo")
        stats["conditions"] += n
        conds = db.scalars(select(SpaceCondition).where(SpaceCondition.space_uid == sp.space_uid)).all()
        for c in conds:
            if idx in cond_done_idx and c.standard_value is not None:
                c.actual_value = _actual_meeting(c)
                refresh_condition_status(db, c)
                c.ready_at = today - timedelta(days=RNG.randint(1, 20))
                continue
            if idx in cond_warn_idx:
                continue                     # 必需条件未就绪且计划临近 → WARNING
            roll = RNG.random()
            if roll < 0.45 and c.standard_value is not None:
                c.actual_value = _actual_meeting(c)
                refresh_condition_status(db, c)
                c.ready_at = today - timedelta(days=RNG.randint(1, 20))
            elif roll < 0.62 and c.standard_value is not None:
                c.actual_value = _actual_below(c)
                refresh_condition_status(db, c)

    # ---- 查验整改事项 ----
    issue_descs = [
        ("高", "喷淋点位与吊顶冲突，需调整"), ("高", "防火卷帘下方堆物，阻塞降落"),
        ("高", "厨房闭水试验渗漏"), ("高", "疏散通道宽度不足"),
        ("中", "门头龙骨锈蚀需更换"), ("中", "电缆桥架跨接缺失"), ("中", "地面找平开裂"),
        ("中", "新风管软接破损"), ("低", "墙面乳胶漆色差"), ("低", "标识标牌未安装"),
        ("低", "踢脚线收口粗糙"), ("中", "给水管试压记录缺失"),
    ]
    l1_spaces = [s for s in spaces if s.floor == "L1"]
    for i in range(26):
        # 深红示例定点落在 L1，便于首屏演示；其余随机
        sp = l1_spaces[(i * 7 + 3) % len(l1_spaces)] if i in (2, 9, 17) else RNG.choice(spaces)
        risk, desc = issue_descs[i % len(issue_descs)]
        raised = today - timedelta(days=RNG.randint(2, 30))
        target = raised + timedelta(days=RNG.randint(7, 40))
        if i in (2, 9, 17):                   # 3 条未销项目标晚于开业日 → 事实深红
            target = opening + timedelta(days=RNG.randint(3, 20))
        issue = RectificationIssue(space_uid=sp.space_uid, issue_desc=desc, risk_level=risk,
                                   raised_by=RNG.choice(OWNERS_TC), raised_at=raised,
                                   target_close_date=target, updated_by="demo")
        if RNG.random() < 0.4 and i not in (2, 9, 17):
            issue.status = "已销项"
            issue.closed_at = min(target, today - timedelta(days=RNG.randint(0, 5)))
            issue.closed_by = "patrol"
        elif RNG.random() < 0.5:
            issue.status = "整改中"
        db.add(issue)
        stats["issues"] += 1

    db.flush()
    return stats


def _actual_meeting(c: SpaceCondition) -> str:
    from app.conditions import CABLE_ORDER, DN_ORDER
    sv = str(c.standard_value)
    if sv.startswith("DN"):
        return sv
    if sv.startswith("YJV"):
        return sv
    if sv in ("true", "false"):
        return "true"
    try:
        return str(round(float(sv) * 1.05, 2))
    except ValueError:
        return sv


def _actual_below(c: SpaceCondition) -> str:
    from app.conditions import DN_ORDER
    sv = str(c.standard_value)
    if sv.startswith("DN") and sv in DN_ORDER:
        i = DN_ORDER.index(sv)
        return DN_ORDER[max(0, i - 1)]
    if sv.startswith("YJV"):
        return "YJV-5×10mm²"
    if sv in ("true", "false"):
        return "false"
    try:
        return str(round(float(sv) * 0.8, 2))
    except ValueError:
        return sv