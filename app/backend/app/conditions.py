"""工程条件：条件目录、规格矩阵种子、实例生成与三类算子（§5.8 / FR-11 / 附录 B）。

推荐值策略 DEC-SHOP-05：value_source=recommended 的条件签字前 required=false；
签字转 business 后按条件目录 required_default 恢复必要性并触发存量重算。
"""
from __future__ import annotations

import math
import re
from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from .audit import snapshot, write_audit
from .models import (ConditionCatalog, FormatSpecMatrix, NodeInstance,
                     Space, SpaceCondition)

CONDITION_SNAPSHOT_FIELDS = [c.name for c in SpaceCondition.__table__.columns
                             if c.name not in {"created_at", "updated_at"}]
MATRIX_SNAPSHOT_FIELDS = [c.name for c in FormatSpecMatrix.__table__.columns
                          if c.name not in {"created_at", "updated_at"}]

# ---------------------------------------------------------------- 条件目录种子

DN_ORDER = ["DN25", "DN40", "DN50", "DN65", "DN75", "DN80", "DN100", "DN150", "DN200"]
CABLE_ORDER = [f"YJV-5×{s}mm²" for s in (10, 16, 25, 35, 50, 70, 95, 120, 150, 185, 240)]

# (key, 名称, value_type, operator, unit, options, formula_key, required_default)
CATALOG_SEED = [
    ("power_density", "单方电量", "numeric", "NUMERIC_GTE", "W/㎡", None, None, True),
    ("power_min_total", "最小总电量", "numeric", "NUMERIC_GTE", "W", None, None, True),
    ("cooling_density", "冷量单方", "numeric", "NUMERIC_GTE", "W/㎡", None, None, True),
    ("area_per_person", "人均占有面积", "numeric", "NUMERIC_GTE", "㎡/人", None, None, True),
    ("fresh_air_per_person", "人均新风量", "numeric", "NUMERIC_GTE", "m³/(h·人)", None, None, True),
    ("water_supply_dn", "给水管径", "enum", "ENUM_OR_BOOL", "DN", DN_ORDER, None, True),
    ("drainage_dn", "排水管径", "enum", "ENUM_OR_BOOL", "DN", DN_ORDER, None, False),
    ("smoke_exhaust_duct", "排油烟管", "numeric", "NUMERIC_GTE", "㎡", None, "smoke_exhaust_formula", False),
    ("emergency_exhaust_duct", "事故排风管", "numeric", "NUMERIC_GTE", "㎡", None, "emergency_exhaust_formula", False),
    ("makeup_air_duct", "补风管", "numeric", "NUMERIC_GTE", "㎡", None, "makeup_air_formula", False),
    ("fresh_air_total", "新风量", "formula", "FORMULA_GTE", "m³/h", None, "fresh_air_formula", False),
    ("chilled_water_dn", "冷水管", "enum", "ENUM_OR_BOOL", "DN", DN_ORDER, None, False),
    ("independent_ac", "独立空调", "bool", "ENUM_OR_BOOL", None, None, None, False),
    ("cable_spec", "电缆", "enum", "ENUM_OR_BOOL", "规格", CABLE_ORDER, "cable_formula", False),
    ("fiber_cores", "通讯光纤", "numeric", "NUMERIC_GTE", "芯", None, None, False),
    ("gas_dn", "燃气管", "enum", "ENUM_OR_BOOL", "DN", DN_ORDER, None, False),
    ("load_capacity", "荷载", "numeric", "NUMERIC_GTE", "kN/㎡", None, None, False),
]

BOOL_SEED = [
    ("partition_wall", "隔墙完成"),
    ("temp_power", "临电接通"),
    ("temp_water", "临水接通"),
    ("fire_devices", "消防设施到位"),
    ("weak_current", "弱电/通讯到位"),
    ("hvac_hookup", "空调接驳完成"),
    ("smoke_exhaust_interface", "排烟/排油烟接口完成"),
    ("makeup_air_interface", "补风接口完成"),
    ("fire_fan_interface", "消防强排接口完成"),
]

FORMATS = ["餐饮-轻餐", "正餐-电餐", "正餐-燃气", "餐饮-美广", "零售-首层", "零售-非首层",
           "个护-美容美发", "儿童娱乐", "KTV", "影厅-IMAX", "影厅-非IMAX", "超市"]
CATERING = {"餐饮-轻餐", "正餐-电餐", "正餐-燃气", "餐饮-美广"}
NON_CATERING = {"零售-首层", "零售-非首层", "个护-美容美发", "儿童娱乐", "KTV", "影厅-IMAX", "影厅-非IMAX"}
CINEMA = {"影厅-IMAX", "影厅-非IMAX"}

# xlsx 宽表列 → condition_key（6 项定稿 + 11 项推荐）
XLSX_COLS = ["power_density", "power_min_total", "cooling_density", "area_per_person",
             "fresh_air_per_person", "water_supply_dn", "drainage_dn", "smoke_exhaust_duct",
             "emergency_exhaust_duct", "makeup_air_duct", "fresh_air_total", "chilled_water_dn",
             "independent_ac", "cable_spec", "fiber_cores", "gas_dn", "load_capacity"]


# ---------------------------------------------------------------- 算子（§5.8）

def _num(v) -> float | None:
    try:
        return float(str(v).strip())
    except (TypeError, ValueError):
        return None


def _cable_section(v: str) -> float:
    m = re.search(r"×\s*(\d+(?:\.\d+)?)", str(v))
    return float(m.group(1)) if m else -1.0


def enum_rank(key: str, value: str, options: list[str] | None) -> float:
    v = str(value).strip().upper().replace("DN", "DN")
    if key == "cable_spec":
        return _cable_section(v)
    opts = [o.upper() for o in (options or DN_ORDER)]
    return float(opts.index(v)) if v in opts else -1.0


def evaluate(catalog: ConditionCatalog, standard_value, actual_value) -> bool:
    """二元达标判定：实测 ≥ 标准（数值/公式）或等级不低于（枚举）或确认到位（布尔）。"""
    if actual_value is None or str(actual_value).strip() == "":
        return False
    op = catalog.operator
    if op in ("NUMERIC_GTE", "FORMULA_GTE"):
        a, s = _num(actual_value), _num(standard_value)
        return a is not None and s is not None and a >= s
    # ENUM_OR_BOOL
    if catalog.value_type == "bool":
        return str(actual_value).strip().lower() in ("true", "1", "是", "yes", "y", "到位", "需")
    return enum_rank(catalog.condition_key, str(actual_value), catalog.options) >= \
        enum_rank(catalog.condition_key, str(standard_value), catalog.options) >= 0


# ---------------------------------------------------------------- 推荐值规则（附录 B.6）

def _drainage(fmt: str, amin: float, amax: float | None) -> str:
    if fmt in NON_CATERING:
        return "DN50"
    if fmt == "超市" and amin >= 1000:
        return "DN200"
    if amin < 150:
        return "DN75"
    if amin < 300:
        return "DN100"
    return "DN150"


def _chilled(fmt: str, amin: float) -> str | None:
    if fmt in CINEMA:
        return None                      # 冷量单方=0 → 不适用
    if amin < 150:
        return "DN40"
    if amin < 300:
        return "DN50"
    if amin < 1000:
        return "DN80"
    return "DN100"


def _cable(power_min_w: float) -> str:
    amps = power_min_w / 380.0 / math.sqrt(3) / 0.9
    for limit, sec in ((40, 10), (65, 16), (90, 25), (115, 35), (145, 50), (180, 70),
                       (220, 95), (260, 120), (300, 150), (350, 185)):
        if amps <= limit:
            return f"YJV-5×{sec}mm²"
    return "YJV-5×240mm²"


def _load(fmt: str) -> float:
    if fmt in ("超市", "影厅-IMAX"):
        return 10.0
    if fmt in ("儿童娱乐", "KTV", "正餐-电餐", "正餐-燃气", "影厅-非IMAX"):
        return 6.0
    return 4.0


def recommended_value(key: str, fmt: str, amin: float, amax: float | None,
                      power_min_w: float) -> tuple[str | None, bool]:
    """返回 (standard_value, is_applicable)。None/False → 不生成实例。"""
    if key == "drainage_dn":
        return _drainage(fmt, amin, amax), True
    if key == "smoke_exhaust_duct":
        return ("0.07㎡/100㎡", True) if fmt in CATERING else (None, False)
    if key == "emergency_exhaust_duct":
        return ("换气12次/h·净高3.5m", True) if fmt in ("正餐-燃气", "KTV") else (None, False)
    if key == "makeup_air_duct":
        return ("排油烟量80%·风速6m/s", True) if fmt in CATERING else (None, False)
    if key == "fresh_air_total":
        return (None, False) if fmt in CINEMA else ("公式:面积÷人均面积×人均新风", True)
    if key == "chilled_water_dn":
        v = _chilled(fmt, amin)
        return (v, v is not None)
    if key == "independent_ac":
        return ("true", True) if fmt in CINEMA else (None, False)
    if key == "cable_spec":
        return _cable(power_min_w), True
    if key == "fiber_cores":
        return "8", True
    if key == "gas_dn":
        return ("DN50", True) if fmt in ("正餐-燃气", "餐饮-美广", "超市") else (None, False)
    if key == "load_capacity":
        return str(_load(fmt)), True
    return None, False


def formula_standard(key: str, area: float, band_values: dict[str, str]) -> str | None:
    """实例生成时按铺位面积折算标准值（FORMULA_GTE 与断面公式）。"""
    if key == "fresh_air_total":
        app = _num(band_values.get("area_per_person"))
        fpp = _num(band_values.get("fresh_air_per_person"))
        if not app or not fpp:
            return None
        return str(round(area / app * fpp, 1))
    if key == "smoke_exhaust_duct":
        return str(max(0.03, round(area * 0.07 / 100.0, 2)))
    if key == "emergency_exhaust_duct":
        return str(max(0.05, round(area * 3.5 * 12 / 3600.0 / 10.0, 2)))
    if key == "makeup_air_duct":
        return str(max(0.05, round(area / 100.0 * 2000 * 0.8 / 3600.0 / 6.0, 2)))
    return None


# ---------------------------------------------------------------- 矩阵种子

def seed_catalog_and_matrix(db: Session, xlsx_path) -> dict:
    """读 DPGCTJ.xlsx（6 项定稿）+ 附录 B.6 推荐值规则 → condition_catalog + format_spec_matrix。"""
    import openpyxl

    for key, name, vt, op, unit, options, fkey, req in CATALOG_SEED:
        if not db.get(ConditionCatalog, key):
            db.add(ConditionCatalog(condition_key=key, condition_name=name, value_type=vt,
                                    operator=op, unit=unit, options=options, formula_key=fkey,
                                    required_default=req, manual_review_required=(vt != "numeric")))
    for key, name in BOOL_SEED:
        if not db.get(ConditionCatalog, key):
            db.add(ConditionCatalog(condition_key=key, condition_name=name, value_type="bool",
                                    operator="ENUM_OR_BOOL", unit=None, options=None,
                                    required_default=False, manual_review_required=True))

    wb = openpyxl.load_workbook(xlsx_path, data_only=True)
    ws = wb["Config"]
    rows = list(ws.iter_rows(min_row=2, values_only=True))
    created = 0
    for row in rows:
        fmt, amin, amax = str(row[0]).strip(), float(row[1]), float(row[2]) if row[2] else None
        values = {XLSX_COLS[i]: (str(row[3 + i]).strip() if row[3 + i] is not None else None)
                  for i in range(17)}
        power_min = _num(values.get("power_min_total")) or 30000.0
        for key in XLSX_COLS:
            raw = values.get(key)
            if raw:
                std, applicable = raw, True
                if key == "water_supply_dn":
                    std = f"DN{int(float(raw))}"
                source = "business"
            else:
                std, applicable = recommended_value(key, fmt, amin, amax, power_min)
                source = "recommended"
            if not applicable:
                continue
            exists = db.scalar(select(FormatSpecMatrix).where(
                FormatSpecMatrix.business_format == fmt, FormatSpecMatrix.area_min == amin,
                FormatSpecMatrix.condition_key == key))
            if exists:
                continue
            cat = db.get(ConditionCatalog, key)
            db.add(FormatSpecMatrix(business_format=fmt, area_min=amin, area_max=amax,
                                    condition_key=key, standard_value=std,
                                    unit=cat.unit if cat else None,
                                    is_applicable=True, value_source=source))
            created += 1
        # 9 项布尔就绪项：全业态全段，recommended，签字前 required=false
        for key, _name in BOOL_SEED:
            exists = db.scalar(select(FormatSpecMatrix).where(
                FormatSpecMatrix.business_format == fmt, FormatSpecMatrix.area_min == amin,
                FormatSpecMatrix.condition_key == key))
            if not exists:
                db.add(FormatSpecMatrix(business_format=fmt, area_min=amin, area_max=amax,
                                        condition_key=key, standard_value="true", unit=None,
                                        is_applicable=True, value_source="recommended"))
                created += 1
    db.flush()
    return {"matrix_rows_created": created, "catalog_items": len(CATALOG_SEED) + len(BOOL_SEED)}


# ---------------------------------------------------------------- 实例生成（FR-11）

def band_rows(db: Session, fmt: str, area: float) -> list[FormatSpecMatrix]:
    """面积段左开右闭 (min, max]；最高段 max 空=无上限。"""
    rows = db.scalars(select(FormatSpecMatrix).where(FormatSpecMatrix.business_format == fmt)).all()
    return [r for r in rows if r.area_min < area and (r.area_max is None or area <= r.area_max)]


def generate_conditions(db: Session, space: Space, operator: str = "system", *,
                        source: str = "system", batch_id: str | None = None) -> int:
    """铺位绑定业态后按 业态+面积段 自动生成标准条件；planned_date 继承 TC 进场交铺。"""
    area = float(space.area_m2 or 0)
    rows = band_rows(db, space.business_format, area) if space.business_format and area > 0 else []
    existing = {c.condition_key: c for c in db.scalars(select(SpaceCondition).where(
        SpaceCondition.project_id == space.project_id,
        SpaceCondition.space_uid == space.space_uid)).all()}
    active_keys = set()
    changed = []
    handover = db.scalar(select(NodeInstance).where(NodeInstance.space_uid == space.space_uid,
                                                    NodeInstance.layer_id == "tc",
                                                    NodeInstance.node_key == "tc_handover"))
    planned = handover.planned_date if handover else None
    band_values = {r.condition_key: r.standard_value for r in rows}
    created = 0
    for r in rows:
        if not r.is_applicable:
            continue
        cat = db.get(ConditionCatalog, r.condition_key)
        if cat is None:
            continue
        std = r.standard_value
        if cat.formula_key and cat.formula_key != "cable_formula":
            std = formula_standard(r.condition_key, area, band_values)
            if std is None:
                continue                     # 公式输入缺失（如影厅人均面积=0）→ 不生成
        active_keys.add(r.condition_key)
        required = bool(cat.required_default) and r.value_source == "business"
        cond = existing.get(r.condition_key)
        if cond is None:
            cond = SpaceCondition(project_id=space.project_id, space_uid=space.space_uid,
                                  condition_key=r.condition_key, source="standard", required=required,
                                  standard_value=std, planned_date=planned, value_source=r.value_source,
                                  status="未就绪", is_applicable=True, added_by=operator,
                                  updated_by=operator)
            db.add(cond)
            changed.append((cond, None))
            created += 1
        elif cond.source == "standard":
            values = {"required": required, "standard_value": std,
                      "value_source": r.value_source, "is_applicable": True}
            if any(getattr(cond, key) != value for key, value in values.items()):
                before = snapshot(cond, CONDITION_SNAPSHOT_FIELDS)
                for key, value in values.items():
                    setattr(cond, key, value)
                refresh_condition_status(db, cond)
                cond.version += 1
                cond.updated_by = operator
                changed.append((cond, before))
    for key, cond in existing.items():
        if cond.source == "standard" and key not in active_keys and (cond.is_applicable or cond.required):
            before = snapshot(cond, CONDITION_SNAPSHOT_FIELDS)
            cond.is_applicable = False
            cond.required = False
            cond.version += 1
            cond.updated_by = operator
            changed.append((cond, before))
    db.flush()
    for cond, before in changed:
        action = "create" if before is None else "update"
        write_audit(db, object_type="condition", object_id=cond.id,
                    action=f"import_{action}" if source == "import" else action,
                    operator=operator, before=before, after=snapshot(cond, CONDITION_SNAPSHOT_FIELDS),
                    reason="Reconcile shop standards without replacing recorded facts",
                    source=source, batch_id=batch_id)
    return created


def refresh_condition_status(db: Session, cond: SpaceCondition) -> None:
    """实测值写入后按算子自动联动 status（§9 PATCH conditions）。"""
    cat = db.get(ConditionCatalog, cond.condition_key)
    if cat is None:
        return
    ready = evaluate(cat, cond.standard_value, cond.actual_value)
    cond.status = "就绪" if ready else "未就绪"
    if ready and cond.ready_at is None:
        cond.ready_at = date.today()
    if not ready:
        cond.ready_at = None


def affected_matrix_shops(db, rows, project_id):
    formats = {r.business_format for r in rows}
    shops = db.scalars(select(Space).where(Space.project_id == project_id,
        Space.status == "active", Space.business_format.in_(formats))).all()
    return sorted((s for s in shops if any(r.business_format == s.business_format
        and r.area_min < float(s.area_m2 or 0)
        and (r.area_max is None or float(s.area_m2 or 0) <= r.area_max) for r in rows)),
        key=lambda s: s.space_uid)


def sign_off_recommended(db: Session, condition_keys: list[str] | None, operator: str, *,
                         project_id="choukai-mvp", rows=None) -> int:
    """推荐值转签（DEC-SHOP-05）：矩阵 recommended→business，存量实例 required 按 required_default 恢复。"""
    if rows is None:
        q = select(FormatSpecMatrix).where(FormatSpecMatrix.project_id == project_id,
                                           FormatSpecMatrix.value_source == "recommended")
        if condition_keys:
            q = q.where(FormatSpecMatrix.condition_key.in_(condition_keys))
        rows = db.scalars(q).all()
    shops = affected_matrix_shops(db, rows, project_id)
    for row in rows:
        before = snapshot(row, MATRIX_SNAPSHOT_FIELDS)
        row.value_source = "business"
        row.version += 1
        row.updated_by = operator
        write_audit(db, object_type="format_spec_matrix", object_id=row.id, action="sign_off",
                    operator=operator, before=before, after=snapshot(row, MATRIX_SNAPSHOT_FIELDS))
    db.flush()
    changed = 0
    for shop in shops:
        before = {c.id: c.version for c in db.scalars(select(SpaceCondition).where(
            SpaceCondition.space_uid == shop.space_uid)).all()}
        generate_conditions(db, shop, operator=operator, source="ui")
        changed += sum(before.get(c.id) != c.version for c in db.scalars(select(SpaceCondition).where(
            SpaceCondition.space_uid == shop.space_uid)).all())
    return changed