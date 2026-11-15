"""状态计算器（PRD §5，RULE-01/02/03/09/10，DEC-SHOP-04 事实口径）。

纯函数实现：同输入同输出（§5.9 幂等）。基准日恒为今日（Asia/Shanghai），无预演。
状态为派生值：不落独立状态表，由 /api/map/state 现算或读缓存。
"""
from __future__ import annotations

from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from .config import BUSINESS_TZ

CRITICAL, DELAYED, WARNING, IN_PROGRESS, COMPLETED = (
    "CRITICAL", "DELAYED", "WARNING", "IN_PROGRESS", "COMPLETED")
UNCONFIGURED, NOT_APPLICABLE = "UNCONFIGURED", "NOT_APPLICABLE"

STATE_ORDER = {CRITICAL: 0, DELAYED: 1, WARNING: 2, IN_PROGRESS: 3, COMPLETED: 4}


def today() -> date:
    return datetime.now(ZoneInfo(BUSINESS_TZ)).date()


def _d(v) -> date | None:
    if v is None:
        return None
    if isinstance(v, datetime):
        return v.date()
    return v


def node_applicable(tpl, business_format: str | None) -> bool:
    """条件性节点按业态过滤（§5.2.1，如非餐饮的厨房闭水）。"""
    cond = tpl.applicable_condition or {}
    formats = cond.get("formats")
    if not formats:
        return True
    return business_format in formats


def _stage_sequential(space, layer, templates, instances, rules, opening: date | None, D: date) -> dict:
    tpls = [t for t in templates if node_applicable(t, space.business_format)]
    tpls.sort(key=lambda t: t.seq)
    inst_by_key = {i.node_key: i for i in instances}
    total = len(tpls)
    done = sum(1 for t in tpls if (i := inst_by_key.get(t.node_key)) and i.status == "completed")

    flags: list[str] = []
    anchor_tpl = None
    anchor = None
    for t in tpls:
        i = inst_by_key.get(t.node_key)
        if i is None or i.status != "completed":
            anchor_tpl, anchor = t, i
            break

    # 检查点（§5.2.5 / §5.3）：时间规则（招商 T-90/T-45，累计 AND）+ 锚点越过未完成检查点
    checkpoint_failed = False
    checkpoint_soon = False
    max_done_seq = max((t.seq for t in tpls
                        if (i := inst_by_key.get(t.node_key)) and i.status == "completed"), default=0)
    for r in rules:
        target_seq = next((t.seq for t in tpls if t.node_key == r.target_key), None)
        if target_seq is None or opening is None:
            continue
        effective = opening + timedelta(days=r.trigger_offset_days)
        passed = max_done_seq >= target_seq
        if D >= effective and not passed:
            checkpoint_failed = True
        elif 0 <= (effective - D).days <= 7 and not passed:
            checkpoint_soon = True
    # §5.2.5 检查点不可跳过：已有更后序号节点启动（进行中/完成），而某检查点仍未完成 → 视为越过
    max_started_seq = max((t.seq for t in tpls
                           if (i := inst_by_key.get(t.node_key)) and i.status in ("in_progress", "completed")),
                          default=0)
    for t in tpls:
        if not t.is_checkpoint or t.seq >= max_started_seq:
            continue
        i = inst_by_key.get(t.node_key)
        if i is None or i.status != "completed":
            checkpoint_failed = True  # 锚点越过未完成检查点（TC 隐蔽/闭水/门头）

    # 事实深红（§5.6）：未完成检查点节点 planned_date 严格晚于开业日
    critical_reasons = []
    if opening is not None:
        for t in tpls:
            if not t.is_checkpoint:
                continue
            i = inst_by_key.get(t.node_key)
            if i is not None and i.status != "completed" and _d(i.planned_date) and _d(i.planned_date) > opening:
                critical_reasons.append({"node_key": t.node_key, "node_name": t.node_name,
                                         "planned_date": str(_d(i.planned_date))})

    overdue = 0
    remaining = None
    if anchor is not None and _d(anchor.planned_date):
        delta = (_d(anchor.planned_date) - D).days
        if delta < 0 and anchor.actual_date is None:
            overdue = -delta
        else:
            remaining = delta
    if anchor is not None and anchor.planned_date is None:
        flags.append("missing_date")
    if total and done == 0 and all((inst_by_key.get(t.node_key) is None or
                                   inst_by_key[t.node_key].status == "not_started") for t in tpls):
        flags.append("not_started")

    if critical_reasons:
        state = CRITICAL
    elif checkpoint_failed or overdue > 0:
        state = DELAYED
    elif anchor is None:
        state = COMPLETED
    elif (remaining is not None and remaining <= 7) or checkpoint_soon:
        state = WARNING
    else:
        state = IN_PROGRESS

    if anchor is not None:
        badge = {"text": f"{anchor_tpl.seq}/{total} · {anchor_tpl.abbr or anchor_tpl.node_name[:2]}", "done": False}
    else:
        badge = {"text": "竣工" if layer.layer_id == "tc" else "✓", "done": True}

    return {
        "state": state,
        "data_state": UNCONFIGURED if not instances else None,
        "flags": flags,
        "badge": badge,
        "anchor": None if anchor is None else {
            "node_key": anchor_tpl.node_key, "node_name": anchor_tpl.node_name, "seq": anchor_tpl.seq,
            "planned_date": str(_d(anchor.planned_date)) if anchor.planned_date else None,
            "actual_date": str(_d(anchor.actual_date)) if anchor.actual_date else None,
            "owner": anchor.owner, "status": anchor.status,
            "overdue_days": overdue, "remaining_days": remaining,
        },
        "overdue_days": overdue,
        "progress": {"done": done, "total": total},
        "critical_reasons": critical_reasons,
    }


def _conditions(space, conditions, opening: date | None, D: date) -> dict:
    applicable = [c for c in conditions if c.is_applicable]
    if not space.business_format or not space.area_m2 or float(space.area_m2) <= 0 or not applicable:
        return {"state": IN_PROGRESS, "data_state": UNCONFIGURED, "flags": ["unconfigured"],
                "badge": {"text": "—", "done": False}, "anchor": None, "overdue_days": 0,
                "progress": {"done": 0, "total": 0}, "critical_reasons": []}

    unready = [c for c in applicable if c.status != "就绪"]
    req_unready = [c for c in unready if c.required]
    ready_n = len(applicable) - len(unready)
    flags = []
    if any(c.value_source == "recommended" for c in applicable):
        flags.append("recommended_unsigned")
    if any(c.planned_date is None for c in unready):
        flags.append("missing_date")

    critical_reasons = []
    overdue = 0
    warn = False
    if opening is not None:
        for c in req_unready:
            if _d(c.planned_date) and _d(c.planned_date) > opening:
                critical_reasons.append({"condition_key": c.condition_key,
                                         "planned_date": str(_d(c.planned_date))})
    for c in req_unready:
        pd = _d(c.planned_date)
        if pd is None:
            continue
        delta = (pd - D).days
        if delta < 0:
            overdue = max(overdue, -delta)
        elif delta <= 7:
            warn = True
    for c in unready:
        if c.required:
            continue
        pd = _d(c.planned_date)
        if pd is not None and 0 <= (pd - D).days <= 7:
            warn = True

    if critical_reasons:
        state = CRITICAL
    elif overdue > 0:
        state = DELAYED
    elif not unready:
        state = COMPLETED
    elif warn:
        state = WARNING
    else:
        state = IN_PROGRESS

    return {
        "state": state, "data_state": None, "flags": flags,
        "badge": {"text": "✓" if not unready else f"{ready_n}/{len(applicable)}", "done": not unready},
        "anchor": None, "overdue_days": overdue,
        "progress": {"done": ready_n, "total": len(applicable)},
        "critical_reasons": critical_reasons,
    }


def _punchlist(issues, opening: date | None, D: date) -> dict:
    open_issues = [i for i in issues if i.status != "已销项"]
    critical_reasons = []
    if opening is not None:
        for i in open_issues:
            if _d(i.target_close_date) and _d(i.target_close_date) > opening:
                critical_reasons.append({"issue_id": i.id, "issue_desc": i.issue_desc[:40],
                                         "target_close_date": str(_d(i.target_close_date))})
    high_open = [i for i in open_issues if i.risk_level == "高"]
    overdue = max(((D - _d(i.target_close_date)).days for i in open_issues
                   if _d(i.target_close_date) and _d(i.target_close_date) < D), default=0)
    if critical_reasons:
        state = CRITICAL
    elif high_open:
        state = DELAYED
    elif not open_issues:
        state = COMPLETED
    else:
        state = WARNING  # 仅中/低风险未销项
    return {
        "state": state, "data_state": None, "flags": [],
        "badge": {"text": "✓" if not open_issues else str(len(open_issues)), "done": not open_issues},
        "anchor": None, "overdue_days": overdue,
        "progress": {"done": len(issues) - len(open_issues), "total": len(issues)},
        "critical_reasons": critical_reasons,
    }


def compute_space_state(space, layer, templates, instances, conditions, issues, rules,
                        opening: date | None, D: date | None = None) -> dict:
    """单空间单图层状态。调用方负责按图层装载对应数据。"""
    D = D or today()
    if layer.display_mode in ("stage", "sequential"):
        return _stage_sequential(space, layer, templates, instances, rules, opening, D)
    if layer.display_mode == "conditions":
        return _conditions(space, conditions, opening, D)
    return _punchlist(issues, opening, D)


def sort_key(item: dict):
    """左列排序（FR-12.2）：深红→红→黄→蓝→绿；同色逾期降序；无逾期按计划日升序。"""
    anchor = item.get("anchor") or {}
    planned = anchor.get("planned_date") or "9999-12-31"
    return (STATE_ORDER.get(item["state"], 9), -item.get("overdue_days", 0), planned,
            item.get("space_code", ""))


def summarize(items: list[dict]) -> dict:
    """§5.7 汇总：分母剔除 NOT_APPLICABLE；平均逾期仅红/深红。"""
    applicable = [i for i in items if i.get("data_state") != NOT_APPLICABLE]
    by_state = {s: 0 for s in STATE_ORDER}
    unconfigured = 0
    for i in applicable:
        if i.get("data_state") == UNCONFIGURED:
            unconfigured += 1
        by_state[i["state"]] = by_state.get(i["state"], 0) + 1
    done = by_state.get(COMPLETED, 0)
    red = [i for i in applicable if i["state"] in (CRITICAL, DELAYED) and i.get("overdue_days", 0) > 0]
    avg_overdue = round(sum(i["overdue_days"] for i in red) / len(red), 1) if red else 0.0
    top = sorted((i for i in applicable if i.get("overdue_days", 0) > 0),
                 key=lambda x: -x["overdue_days"])[:5]
    return {
        "total": len(applicable),
        "by_state": by_state,
        "unconfigured": unconfigured,
        "completion_rate": round(done / len(applicable), 4) if applicable else 0.0,
        "avg_overdue_days": avg_overdue,
        "top_overdue": [{"space_uid": i["space_uid"], "space_code": i["space_code"],
                         "overdue_days": i["overdue_days"], "state": i["state"]} for i in top],
    }