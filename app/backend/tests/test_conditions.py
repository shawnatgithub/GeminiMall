"""工程条件：三类算子 / 面积段边界 / 推荐值转签（§5.8 / FR-11 / DEC-SHOP-05 / 附录 B）。"""
import uuid
from types import SimpleNamespace as NS

from sqlalchemy import select

from app.conditions import (band_rows, evaluate, formula_standard,
                            generate_conditions, recommended_value,
                            sign_off_recommended)
from app.models import ConditionCatalog, Space, SpaceCondition


def cat(key, op, vt="numeric", options=None):
    return NS(condition_key=key, operator=op, value_type=vt, options=options)


# ---------------------------------------------------------------- 算子
def test_numeric_gte():
    c = cat("power_density", "NUMERIC_GTE")
    assert evaluate(c, "100", "100") is True      # 等于达标
    assert evaluate(c, "100", "120") is True
    assert evaluate(c, "100", "99.9") is False
    assert evaluate(c, "100", "") is False
    assert evaluate(c, "100", None) is False


def test_enum_dn_order():
    c = cat("water_supply_dn", "ENUM_OR_BOOL", "enum",
            ["DN25", "DN40", "DN50", "DN65", "DN75", "DN80", "DN100", "DN150", "DN200"])
    assert evaluate(c, "DN50", "DN75") is True    # 高等级达标
    assert evaluate(c, "DN50", "DN50") is True
    assert evaluate(c, "DN75", "DN50") is False   # 低一级不达标
    assert evaluate(c, "DN50", "DN999") is False  # 未知规格


def test_cable_section_compare():
    c = cat("cable_spec", "ENUM_OR_BOOL", "enum", None)
    assert evaluate(c, "YJV-5×25mm²", "YJV-5×35mm²") is True
    assert evaluate(c, "YJV-5×25mm²", "YJV-5×16mm²") is False


def test_bool_ready():
    c = cat("temp_power", "ENUM_OR_BOOL", "bool")
    assert evaluate(c, "true", "true") is True
    assert evaluate(c, "true", "是") is True
    assert evaluate(c, "true", "false") is False


# ---------------------------------------------------------------- 面积段左开右闭
def test_band_left_open_right_closed(db):
    rows = band_rows(db, "零售-首层", 100.0)
    assert all(float(r.area_min) < 100.0 for r in rows)
    assert any(float(r.area_max) == 100.0 for r in rows)   # 100 落在 (0,100]
    rows2 = band_rows(db, "零售-首层", 100.01)
    assert any(float(r.area_min) == 100.0 for r in rows2)  # 100.01 落在 (100,150]
    assert all(float(r.area_max) != 100.0 for r in rows2)


def test_band_top_right_closed(db):
    # 超市最高段 (0,15000]：15000 命中，15000.01 超出
    rows = band_rows(db, "超市", 15000.0)
    assert rows and any(float(r.area_max) == 15000.0 for r in rows)
    assert band_rows(db, "超市", 15000.01) == []


# ---------------------------------------------------------------- 推荐值规则
def test_recommended_drainage_non_catering():
    v, ok = recommended_value("drainage_dn", "零售-首层", 0, 100, 30000)
    assert ok and v == "DN50"


def test_recommended_chilled_cinema_na():
    v, ok = recommended_value("chilled_water_dn", "影厅-IMAX", 0, 10000, 30000)
    assert ok is False and v is None


def test_recommended_gas_only_certain_formats():
    assert recommended_value("gas_dn", "正餐-燃气", 0, 100, 30000)[0] == "DN50"
    assert recommended_value("gas_dn", "零售-首层", 0, 100, 30000)[1] is False


def test_formula_fresh_air():
    v = formula_standard("fresh_air_total", 200.0, {"area_per_person": "5", "fresh_air_per_person": "30"})
    assert float(v) == 1200.0   # 200/5*30


def test_formula_fresh_air_missing_input():
    assert formula_standard("fresh_air_total", 200.0, {"area_per_person": "0"}) is None


# ---------------------------------------------------------------- 实例生成 + 转签
def _mk_space(db, fmt, area):
    sp = Space(space_uid=str(uuid.uuid4()), space_code=f"L1-SHOP-{uuid.uuid4().hex[:3].upper()}",
               leasing_code="L999", floor="L1", business_format=fmt, area_m2=area,
               area_drawn_m2=area, name="t", status="active", updated_by="test")
    db.add(sp)
    db.flush()
    return sp


def test_generate_required_only_for_business(db):
    sp = _mk_space(db, "零售-首层", 120.0)
    n = generate_conditions(db, sp)
    assert n > 0
    conds = db.scalars(select(SpaceCondition).where(SpaceCondition.space_uid == sp.space_uid)).all()
    for c in conds:
        cat = db.get(ConditionCatalog, c.condition_key)
        if c.value_source == "recommended":
            assert c.required is False, "推荐值未签 required 必须 false"
        else:
            assert c.required == bool(cat.required_default)
    db.rollback()


def test_sign_off_restores_required(db):
    sp = _mk_space(db, "正餐-燃气", 200.0)
    generate_conditions(db, sp)
    # 转签前：drainage_dn 推荐 required=False
    before = db.scalar(select(SpaceCondition).where(SpaceCondition.space_uid == sp.space_uid,
                                                    SpaceCondition.condition_key == "drainage_dn"))
    assert before.value_source == "recommended" and before.required is False
    sign_off_recommended(db, ["drainage_dn"], "admin")
    after = db.scalar(select(SpaceCondition).where(SpaceCondition.space_uid == sp.space_uid,
                                                   SpaceCondition.condition_key == "drainage_dn"))
    assert after.value_source == "business"
    # drainage_dn required_default=False → 转签后仍 false，但 source 已转 business
    cat = db.get(ConditionCatalog, "drainage_dn")
    assert after.required == bool(cat.required_default)
    db.rollback()


def test_sign_off_required_default_true_key(db):
    # 构造 required_default=True 的推荐矩阵行（模拟 xlsx 缺填场景），转签后实例 required 恢复 True
    from app.models import FormatSpecMatrix
    sp = _mk_space(db, "零售-首层", 120.0)
    generate_conditions(db, sp)
    c = db.scalar(select(SpaceCondition).where(SpaceCondition.space_uid == sp.space_uid,
                                               SpaceCondition.condition_key == "power_density"))
    # 矩阵行 + 实例同时置为推荐未签
    m = db.scalar(select(FormatSpecMatrix).where(FormatSpecMatrix.business_format == "零售-首层",
                                                 FormatSpecMatrix.condition_key == "power_density",
                                                 FormatSpecMatrix.area_min == 100.0))
    m.value_source = "recommended"
    c.value_source = "recommended"
    c.required = False
    db.flush()
    sign_off_recommended(db, ["power_density"], "admin")
    db.refresh(c)
    assert c.value_source == "business" and c.required is True
    db.rollback()