"""状态计算器边界（§5，RULE-01/02/03/09/10，DEC-SHOP-04 事实口径）。纯函数，无 DB。"""
from datetime import date, timedelta
from types import SimpleNamespace as NS

from app.state import (COMPLETED, CRITICAL, DELAYED, IN_PROGRESS, UNCONFIGURED,
                       WARNING, compute_space_state)

OPENING = date(2027, 2, 6)
D = date(2026, 11, 12)


def tpl(seq, key, cp=False, formats=None):
    return NS(seq=seq, node_key=key, node_name=key, abbr=key[:2], is_checkpoint=cp,
              applicable_condition={"formats": formats} if formats else None)


def inst(key, status="not_started", planned=None, actual=None):
    return NS(node_key=key, status=status, planned_date=planned, actual_date=actual, owner="o")


def layer(mode="stage", lid="leasing"):
    return NS(display_mode=mode, layer_id=lid)


def space(fmt="零售-首层", area=120.0):
    return NS(business_format=fmt, area_m2=area)


LEASE = [tpl(i, f"n{i}", cp=(i in (7, 8))) for i in range(1, 9)]
RULES = [NS(target_key="n7", trigger_offset_days=-90),
         NS(target_key="n8", trigger_offset_days=-45)]


def calc(templates, instances, rules=None, opening=OPENING, d=D, sp=None, ly=None):
    return compute_space_state(sp or space(), ly or layer(), templates, instances,
                               [], [], rules or [], opening, d)


# ---------------------------------------------------------------- 事实深红
def test_critical_checkpoint_planned_strictly_after_opening():
    # 检查点 n7 未完成且 planned > opening → CRITICAL
    ins = [inst(f"n{i}", "completed") for i in range(1, 7)]
    ins.append(inst("n7", "in_progress", planned=OPENING + timedelta(days=1)))
    r = calc(LEASE, ins, RULES)
    assert r["state"] == CRITICAL
    assert r["critical_reasons"][0]["node_key"] == "n7"


def test_equal_opening_not_critical():
    # planned == opening 不触发深红（严格大于）
    ins = [inst(f"n{i}", "completed") for i in range(1, 7)]
    ins.append(inst("n7", "in_progress", planned=OPENING))
    r = calc(LEASE, ins, RULES)
    assert r["state"] != CRITICAL


def test_non_checkpoint_after_opening_not_critical():
    # 非检查点 n3 planned > opening 不触发深红
    ins = [inst("n1", "completed"), inst("n2", "completed"),
           inst("n3", "in_progress", planned=OPENING + timedelta(days=10))]
    r = calc(LEASE, ins, RULES)
    assert r["state"] != CRITICAL


# ---------------------------------------------------------------- 检查点时间规则
def test_checkpoint_t90_effective_date_boundary():
    # T-90 = opening-90 = 2026-11-08；D=11-12 已生效，n7 未完成 → DELAYED
    ins = [inst(f"n{i}", "completed") for i in range(1, 5)]
    ins.append(inst("n5", "in_progress", planned=D + timedelta(days=30)))
    r = calc(LEASE, ins, RULES)
    assert r["state"] == DELAYED
    # 生效日前一天（11-07）：7 天内生效且未达标 → WARNING
    r2 = calc(LEASE, ins, RULES, d=date(2026, 11, 7))
    assert r2["state"] == WARNING
    # 远未生效（10-01，距生效 38 天）且计划充裕 → IN_PROGRESS
    r3 = calc(LEASE, ins, RULES, d=date(2026, 10, 1))
    assert r3["state"] == IN_PROGRESS


def test_checkpoint_cumulative_and():
    # n7 完成但 n8 未完成：T-90 过、T-45 未生效 → 不 FAILED；锚点 n8 计划充裕 → IN_PROGRESS
    ins = [inst(f"n{i}", "completed") for i in range(1, 8)]
    ins.append(inst("n8", "in_progress", planned=OPENING - timedelta(days=20)))
    r = calc(LEASE, ins, RULES)
    assert r["state"] == IN_PROGRESS


def test_anchor_past_incomplete_checkpoint_delayed():
    # TC：锚点 n5 越过未完成检查点 n4 → DELAYED
    tcs = [tpl(i, f"t{i}", cp=(i in (4, 7))) for i in range(1, 9)]
    ins = [inst("t1", "completed"), inst("t2", "completed"), inst("t3", "completed"),
           inst("t4", "not_started"), inst("t5", "in_progress", planned=D + timedelta(days=30))]
    r = calc(tcs, ins, [], ly=layer("sequential", "tc"))
    assert r["state"] == DELAYED


# ---------------------------------------------------------------- 逾期 / 预警 / 完成
def test_anchor_overdue_delayed():
    ins = [inst("n1", "in_progress", planned=D - timedelta(days=5))]
    r = calc(LEASE, ins, [])
    assert r["state"] == DELAYED
    assert r["overdue_days"] == 5


def test_warning_within_7_days():
    ins = [inst("n1", "in_progress", planned=D + timedelta(days=7))]
    r = calc(LEASE, ins, [])
    assert r["state"] == WARNING
    ins2 = [inst("n1", "in_progress", planned=D + timedelta(days=8))]
    assert calc(LEASE, ins2, [])["state"] == IN_PROGRESS


def test_completed_when_no_anchor():
    ins = [inst(f"n{i}", "completed") for i in range(1, 9)]
    r = calc(LEASE, ins, RULES)
    assert r["state"] == COMPLETED
    assert r["badge"]["done"] is True


def test_missing_date_flag():
    ins = [inst("n1", "in_progress", planned=None)]
    r = calc(LEASE, ins, [])
    assert "missing_date" in r["flags"]


def test_not_started_flag():
    r = calc(LEASE, [], [])
    assert "not_started" in r["flags"]
    assert r["data_state"] == UNCONFIGURED


# ---------------------------------------------------------------- 条件图层
def cond(key, required=True, status="未就绪", planned=None, applicable=True, src="business"):
    return NS(condition_key=key, required=required, status=status, planned_date=planned,
              is_applicable=applicable, value_source=src)


def test_conditions_unconfigured_without_format():
    r = compute_space_state(space(fmt=None), layer("conditions", "conditions"), [], [], [], [], [], OPENING, D)
    assert r["data_state"] == UNCONFIGURED


def test_conditions_critical_required_after_opening():
    cs = [cond("power", planned=OPENING + timedelta(days=1))]
    r = compute_space_state(space(), layer("conditions", "conditions"), [], [], cs, [], [], OPENING, D)
    assert r["state"] == CRITICAL


def test_conditions_recommended_not_required_no_critical():
    # 推荐值未转签 required=False，即使 planned>opening 也不深红
    cs = [cond("fresh", required=False, planned=OPENING + timedelta(days=5), src="recommended")]
    r = compute_space_state(space(), layer("conditions", "conditions"), [], [], cs, [], [], OPENING, D)
    assert r["state"] != CRITICAL
    assert "recommended_unsigned" in r["flags"]


def test_conditions_completed_all_ready():
    cs = [cond("power", status="就绪"), cond("water", status="就绪")]
    r = compute_space_state(space(), layer("conditions", "conditions"), [], [], cs, [], [], OPENING, D)
    assert r["state"] == COMPLETED


# ---------------------------------------------------------------- 整改图层
def issue(risk="高", status="未整改", target=None):
    return NS(id="i", issue_desc="desc", risk_level=risk, status=status, target_close_date=target)


def test_punchlist_critical_target_after_opening():
    iss = [issue(target=OPENING + timedelta(days=3))]
    r = compute_space_state(space(), layer("punchlist", "punchlist"), [], [], [], iss, [], OPENING, D)
    assert r["state"] == CRITICAL


def test_punchlist_high_open_delayed():
    iss = [issue(risk="高", target=D + timedelta(days=10))]
    r = compute_space_state(space(), layer("punchlist", "punchlist"), [], [], [], iss, [], OPENING, D)
    assert r["state"] == DELAYED


def test_punchlist_midlow_warning():
    iss = [issue(risk="中", target=D + timedelta(days=10))]
    r = compute_space_state(space(), layer("punchlist", "punchlist"), [], [], [], iss, [], OPENING, D)
    assert r["state"] == WARNING


def test_punchlist_completed_no_open():
    iss = [issue(status="已销项", target=D - timedelta(days=1))]
    r = compute_space_state(space(), layer("punchlist", "punchlist"), [], [], [], iss, [], OPENING, D)
    assert r["state"] == COMPLETED


# ---------------------------------------------------------------- 条件性节点过滤
def test_kitchen_water_not_applicable_non_catering():
    tcs = [tpl(1, "t1"), tpl(2, "tc_kitchen_water", cp=True,
                             formats=["餐饮-轻餐", "正餐-电餐", "正餐-燃气", "餐饮-美广"]),
           tpl(3, "t3")]
    ins = [inst("t1", "completed"), inst("t3", "in_progress", planned=D + timedelta(days=30))]
    r = calc(tcs, ins, [], sp=space(fmt="零售-首层"), ly=layer("sequential", "tc"))
    assert r["progress"]["total"] == 2  # 闭水被过滤