"""Excel 两阶段导入导出（§8，DATA-01/02，template_version=shop-mvp-1.0）。

- 5 Sheet：空间业务属性 / 节点数据 / 整改事项 / 交付条件 / 规格矩阵。
- 语义：缺失行不删除；空单元格保留现值（显式清空哨兵 `<清空>` 仅限计划类字段）；
  计划类填写覆盖，状态类填写覆盖、留空保留。
- 幂等：file_hash + idempotency_key；预检快照版本，确认时冲突行跳过不静默覆盖。
- 整批拒绝：模板版本不符 / 缺 Sheet / 表头结构性错误；行级错误跳过记日志。
"""
from __future__ import annotations

import hashlib
import io
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation

import openpyxl
from fastapi import HTTPException
from openpyxl.packaging.custom import StringProperty
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import state
from .audit import snapshot, write_audit
from .conditions import FORMATS, generate_conditions, refresh_condition_status
from .import_state import record_state
from .config import TEMPLATE_VERSION
from .models import (ConditionCatalog, FormatSpecMatrix, ImportBatch, ImportRowError,
                     NodeInstance, NodeTemplate, RectificationIssue, Space,
                     SpaceCondition)
from .security import ROLE_ADMIN, ROLE_BIZ, assert_master_data_write, field_visible

SHEETS = {
    "空间业务属性": ["space_code", "business_format", "name", "brand_name", "tenant_name", "primary_owner"],
    "节点数据": ["space_code", "layer_id", "node_key", "planned_date", "actual_date", "status", "owner", "remark"],
    "整改事项": ["space_code", "issue_desc", "risk_level", "raised_by", "raised_at", "target_close_date", "status", "closed_at"],
    "交付条件": ["space_code", "condition_key", "source", "required", "standard_value", "planned_date", "ready_at", "actual_value", "remark"],
    "规格矩阵": ["business_format", "area_min", "area_max", "condition_key", "standard_value", "unit", "is_applicable", "value_source"],
}
CLEAR = "<清空>"
PLAN_FIELDS = {"planned_date", "owner", "remark", "required", "standard_value", "value_source",
               "business_format", "name", "brand_name", "tenant_name", "primary_owner",
               "issue_desc", "risk_level", "target_close_date", "raised_by", "raised_at",
               "unit", "is_applicable", "area_min", "area_max"}
NODE_STATUS = ("not_started", "in_progress", "completed")
ISSUE_STATUS = ("未整改", "整改中", "已销项")
LAYERS = ("leasing", "tc", "conditions", "punchlist")


class StructuralError(Exception):
    pass


def _cell(v) -> str:
    if v is None:
        return ""
    if isinstance(v, datetime):
        return v.date().isoformat()
    if isinstance(v, date):
        return v.isoformat()
    if isinstance(v, float) and v == int(v):
        return str(int(v))
    return str(v).strip()


def parse_workbook(data: bytes) -> dict[str, list[dict]]:
    wb = openpyxl.load_workbook(io.BytesIO(data), data_only=True)
    version = None
    for prop in getattr(wb, "custom_doc_props", []):
        if prop.name == "template_version":
            version = prop.value
    if version != TEMPLATE_VERSION:
        raise StructuralError(f"模板版本不符：{version!r}，须为 {TEMPLATE_VERSION}（整批拒绝）")
    out = {}
    for name, headers in SHEETS.items():
        if name not in wb.sheetnames:
            raise StructuralError(f"缺少 Sheet「{name}」（整批拒绝）")
        ws = wb[name]
        rows = list(ws.iter_rows(values_only=True))
        if not rows:
            out[name] = []
            continue
        header = [_cell(h) for h in rows[0]]
        if header[:len(headers)] != headers:
            raise StructuralError(f"Sheet「{name}」表头不符（整批拒绝）：{header}")
        parsed = []
        for idx, row in enumerate(rows[1:], start=2):
            if all(_cell(v) == "" for v in row):
                continue
            parsed.append({"_row": idx, **{h: _cell(row[i]) if i < len(row) else ""
                                           for i, h in enumerate(headers)}})
        out[name] = parsed
    return out


def _valid_date(s: str) -> bool:
    try:
        date.fromisoformat(s)
        return True
    except ValueError:
        return False


def _bool(s: str) -> bool | None:
    if s == "":
        return None
    if s.lower() in ("true", "1", "是", "yes"):
        return True
    if s.lower() in ("false", "0", "否", "no"):
        return False
    return None


def precheck(db: Session, sheets: dict, user) -> dict:
    """Dry-run：枚举/格式/引用校验 + 差异对比 + 版本快照。不落业务库。"""
    errors: list[dict] = []
    diffs: list[dict] = []
    payload: dict[str, list] = {}
    snapshot_versions: dict = {}
    # space_code 是导入的唯一 join 键。库里现在存的是小写后缀 (L1-SHOP-134a),
    # 而管理员在表里很可能还是按老写法大写填 (L1-SHOP-134A): 大小写敏感的字典
    # 查找会让整行静默判为"空间编码不存在"。两侧都折小写，历史表与新建表都能对上。
    spaces = {s.space_code.lower(): s for s in db.scalars(select(Space).where(
        Space.status == "active", Space.project_id == user.project_id)).all()}
    from .import_state import matrix_state, shop_states
    initial_shops = shop_states(db, user.project_id, [s.space_uid for s in spaces.values()])
    initial_matrix = matrix_state(db, user.project_id)
    tpls = {(t.layer_id, t.node_key): t for t in db.scalars(select(NodeTemplate)).all()}
    cats = {c.condition_key for c in db.scalars(select(ConditionCatalog)).all()}
    managed = set(user.managed_layers or []) if user.role == ROLE_BIZ else set(LAYERS)

    def err(sheet, row, field, reason, raw=None):
        errors.append({"sheet": sheet, "row_no": row["_row"], "field": field,
                       "reason": reason, "raw": raw or row})

    def space_of(sheet, row):
        sp = spaces.get((row["space_code"] or "").lower())
        if sp is None:
            err(sheet, row, "space_code", f"空间编码不存在：{row['space_code']}")
        else:
            row['_space_uid'] = sp.space_uid
        return sp

    def diff(sheet, row, obj, obj_type, fields, creates=False):
        changes = []
        for f in fields:
            new = row.get(f, "")
            if new == "":
                continue
            old = getattr(obj, f, None) if obj is not None else None
            old_s = _cell(old)
            if new == CLEAR:
                if f in PLAN_FIELDS:
                    changes.append({"field": f, "old": old_s, "new": None})
                continue
            if old_s != new:
                changes.append({"field": f, "old": old_s, "new": new})
        if obj is not None:
            snapshot_versions[f"{obj_type}:{obj.id if hasattr(obj, 'id') else obj.space_uid}"] = obj.version
        if changes or creates:
            diffs.append({"sheet": sheet, "row_no": row["_row"],
                          "key": row.get("space_code") or row.get("business_format"),
                          "action": "create" if creates else "update", "changes": changes})

    def valid_dates(sheet, row, fields):
        valid = True
        for field in fields:
            value = row.get(field, "")
            if value == CLEAR and field == "planned_date":
                continue
            if value and not _valid_date(value):
                err(sheet, row, field, "Date must be YYYY-MM-DD")
                valid = False
        return valid

    # ---- 空间业务属性 ----
    payload["空间业务属性"] = []
    for row in sheets.get("空间业务属性", []):
        sp = space_of("空间业务属性", row)
        if sp is None:
            continue
        if row["business_format"] and row["business_format"] not in FORMATS:
            err("空间业务属性", row, "business_format", "业态不在 12 类枚举内")
            continue
        row = dict(row)
        if row["business_format"] == (sp.business_format or ""):
            row["business_format"] = ""
        try:
            assert_master_data_write(user, {"business_format"} if row["business_format"] else set())
        except HTTPException as exc:
            err("空间业务属性", row, "business_format", exc.detail["message"])
            continue
        diff("空间业务属性", row, sp, "space",
             ["business_format", "name", "brand_name", "tenant_name", "primary_owner"])
        payload["空间业务属性"].append(row)

    # ---- 节点数据 ----
    payload["节点数据"] = []
    for row in sheets.get("节点数据", []):
        sp = space_of("节点数据", row)
        if sp is None:
            continue
        if row["layer_id"] not in LAYERS:
            err("节点数据", row, "layer_id", "图层非法")
            continue
        if user.role == ROLE_BIZ and row["layer_id"] not in managed:
            err("节点数据", row, "layer_id", "超出 managed_layers 管辖范围")
            continue
        if (row["layer_id"], row["node_key"]) not in tpls:
            err("节点数据", row, "node_key", "节点不在该图层模板内")
            continue
        if row["status"] and row["status"] not in NODE_STATUS:
            err("节点数据", row, "status", "status 枚举非法")
            continue
        if not valid_dates("节点数据", row, ("planned_date", "actual_date")):
            continue
        inst = db.scalar(select(NodeInstance).where(NodeInstance.space_uid == sp.space_uid,
                                                    NodeInstance.layer_id == row["layer_id"],
                                                    NodeInstance.node_key == row["node_key"]))
        diff("节点数据", row, inst, "node",
             ["planned_date", "actual_date", "status", "owner", "remark"], creates=inst is None)
        payload["节点数据"].append(row)

    # ---- 整改事项 ----
    payload["整改事项"] = []
    for row in sheets.get("整改事项", []):
        sp = space_of("整改事项", row)
        if sp is None:
            continue
        if user.role == ROLE_BIZ and "punchlist" not in managed:
            err("整改事项", row, "layer_id", "超出 managed_layers 管辖范围")
            continue
        if row["risk_level"] and row["risk_level"] not in ("高", "中", "低"):
            err("整改事项", row, "risk_level", "risk_level 须为 高/中/低")
            continue
        if row["status"] and row["status"] not in ISSUE_STATUS:
            err("整改事项", row, "status", "status 枚举非法")
            continue
        if not valid_dates("整改事项", row, ("raised_at", "target_close_date", "closed_at")):
            continue
        if not row['issue_desc'] or row['issue_desc'] == CLEAR:
            err('整改事项', row, 'issue_desc', 'Issue description is required')
            continue
        row = dict(row)
        query = select(RectificationIssue).where(RectificationIssue.space_uid == sp.space_uid,
                                                RectificationIssue.issue_desc == row['issue_desc'])
        if row['raised_at']:
            query = query.where(RectificationIssue.raised_at == date.fromisoformat(row['raised_at']))
        matches = db.scalars(query).all()
        if len(matches) > 1:
            err('整改事项', row, 'raised_at', 'Ambiguous issue; supply its raised_at date')
            continue
        existing = matches[0] if matches else None
        if not row['raised_at']:
            row['raised_at'] = _cell(existing.raised_at) if existing else state.today().isoformat()
        if existing is None and not row['risk_level']:
            err('整改事项', row, 'risk_level', 'New issues require a risk level')
            continue
        if existing and existing.status == '已销项' and row['status'] in ('未整改', '整改中'):
            err('整改事项', row, 'status', 'Reopening requires a reason; use the issue editor')
            continue
        effective_status = row['status'] or (existing.status if existing else '未整改')
        if row['closed_at'] and effective_status != '已销项':
            err('整改事项', row, 'closed_at', 'Only closed issues may have a closure date')
            continue
        if effective_status == '已销项' and not row['closed_at'] and not (existing and existing.closed_at):
            row['closed_at'] = state.today().isoformat()
        if existing is None and not row["target_close_date"]:
            err("整改事项", row, "target_close_date", "新事项 target_close_date 必填")
            continue
        diff("整改事项", row, existing, "issue",
             ["issue_desc", "risk_level", "raised_by", "raised_at", "target_close_date",
              "status", "closed_at"], creates=existing is None)
        payload["整改事项"].append(row)

    # ---- 交付条件 ----
    payload["交付条件"] = []
    for row in sheets.get("交付条件", []):
        sp = space_of("交付条件", row)
        if sp is None:
            continue
        if user.role == ROLE_BIZ and "conditions" not in managed:
            err("交付条件", row, "layer_id", "超出 managed_layers 管辖范围")
            continue
        if row["condition_key"] not in cats:
            err("交付条件", row, "condition_key", "条件不在目录内")
            continue
        if row["source"] and row["source"] not in ("standard", "custom"):
            err("交付条件", row, "source", "source 须为 standard/custom")
            continue
        if row["required"] and _bool(row["required"]) is None:
            err("交付条件", row, "required", "required 须为布尔值")
            continue
        if not valid_dates("交付条件", row, ("planned_date", "ready_at")):
            continue
        existing = db.scalar(select(SpaceCondition).where(SpaceCondition.space_uid == sp.space_uid,
                                                          SpaceCondition.condition_key == row["condition_key"]))
        if existing is None and row["source"] == "custom" and not row["planned_date"]:
            err("交付条件", row, "planned_date", "特定条件 planned_date 必填")
            continue
        diff("交付条件", row, existing, "condition",
             ["required", "standard_value", "planned_date", "ready_at", "actual_value", "remark"],
             creates=existing is None)
        payload["交付条件"].append(row)

    # ---- 规格矩阵 ----
    payload["规格矩阵"] = []
    for row in sheets.get("规格矩阵", []):
        if user.role == ROLE_BIZ:
            err("规格矩阵", row, "*", "规格矩阵仅 Admin 可导入")
            continue
        if row["business_format"] not in FORMATS:
            err("规格矩阵", row, "business_format", "业态不在 12 类枚举内")
            continue
        if row["condition_key"] not in cats:
            err("规格矩阵", row, "condition_key", "条件不在目录内")
            continue
        bounds = {}
        for field in ('area_min', 'area_max'):
            raw = row[field]
            if field == 'area_max' and raw in ('', CLEAR):
                bounds[field] = None
                continue
            try:
                value = Decimal(raw)
                if (not value.is_finite() or value < 0 or value > Decimal('99999999.99')
                        or value != value.quantize(Decimal('0.01'))):
                    raise ValueError()
                bounds[field] = value
            except (InvalidOperation, ValueError):
                err('规格矩阵', row, field, 'Area must be a finite nonnegative value with at most two decimal places')
        if len(bounds) != 2:
            continue
        if bounds['area_max'] is not None and bounds['area_max'] <= bounds['area_min']:
            err('规格矩阵', row, 'area_max', 'Upper bound must exceed the lower bound')
            continue
        if row["value_source"] and row["value_source"] not in ("business", "recommended"):
            err("规格矩阵", row, "value_source", "value_source 枚举非法")
            continue
        if row["is_applicable"] and _bool(row["is_applicable"]) is None:
            err("规格矩阵", row, "is_applicable", "is_applicable 须为布尔值")
            continue
        existing = db.scalar(select(FormatSpecMatrix).where(
            FormatSpecMatrix.project_id == user.project_id,
            FormatSpecMatrix.business_format == row["business_format"],
            FormatSpecMatrix.area_min == bounds['area_min'],
            FormatSpecMatrix.condition_key == row["condition_key"]))
        diff("规格矩阵", row, existing, "matrix",
             ["area_max", "standard_value", "unit", "is_applicable", "value_source"], creates=existing is None)
        payload["规格矩阵"].append(row)

    snapshot_versions['__shops'] = initial_shops
    snapshot_versions['__matrix'] = initial_matrix
    return {"errors": errors, "diffs": diffs, "payload": payload,
            "snapshot": snapshot_versions,
            "stats": {"rows": sum(len(v) for v in payload.values()),
                      "changes": len(diffs), "errors": len(errors)}}


# ---------------------------------------------------------------- 确认提交（异步执行体）

def apply_batch(db: Session, batch: ImportBatch, operator: str) -> dict:
    payload = batch.payload or {}
    errors: list[dict] = []
    applied = 0
    # 与预检侧同步大小写不敏感查找, 否则预检过了、执行时反而匹配不上而整行丢弃。
    spaces = {s.space_code.lower(): s for s in db.scalars(select(Space).where(
        Space.status == "active", Space.project_id == batch.project_id)).all()}
    tpls = {(t.layer_id, t.node_key): t for t in db.scalars(select(NodeTemplate)).all()}

    def set_fields(obj, row, fields):
        for f in fields:
            v = row.get(f, "")
            if v == "":
                continue
            if v == CLEAR:
                if f in PLAN_FIELDS:
                    setattr(obj, f, None)
                continue
            setattr(obj, f, v)

    def audit(obj_type, obj, action, before=None):
        nonlocal applied
        applied += 1
        db.flush()
        db.refresh(obj)
        write_audit(db, object_type=obj_type, object_id=obj.id if hasattr(obj, "id") else obj.space_uid,
                    action=action, operator=operator, before=before,
                    after=record_state(obj), source="import",
                    batch_id=batch.batch_id)

    def row_fields(t):
        return {"space": ["business_format", "name", "brand_name", "tenant_name", "primary_owner"],
                "node": ["planned_date", "actual_date", "status", "owner", "remark"],
                "issue": ["issue_desc", "risk_level", "raised_by", "raised_at", "target_close_date", "status", "closed_at"],
                "condition": ["required", "standard_value", "actual_value", "planned_date", "ready_at", "status", "remark"],
                "matrix": ["standard_value", "unit", "is_applicable", "value_source"]}[t]

    # Apply shared standards before operational rows, so explicit measurements
    # are evaluated against the final standard in this same transaction.
    matrix_formats = set()
    for row in payload.get('规格矩阵', []):
        matrix_formats.add(row['business_format'])
        m = db.scalar(select(FormatSpecMatrix).where(FormatSpecMatrix.project_id == batch.project_id,
            FormatSpecMatrix.business_format == row['business_format'],
            FormatSpecMatrix.area_min == float(row['area_min']),
            FormatSpecMatrix.condition_key == row['condition_key']))
        before = record_state(m) if m else None
        if m is None:
            m = FormatSpecMatrix(project_id=batch.project_id, business_format=row['business_format'],
                area_min=Decimal(row['area_min']),
                condition_key=row['condition_key'], updated_by=operator)
            db.add(m)
        else:
            m.version += 1
            m.updated_by = operator
        if row.get('area_max'):
            m.area_max = None if row['area_max'] == CLEAR else Decimal(row['area_max'])
        set_fields(m, row, ['standard_value', 'unit', 'value_source'])
        if row.get('is_applicable'):
            m.is_applicable = _bool(row['is_applicable'])
        audit('matrix', m, 'import_create' if before is None else 'import_update', before)
    for shop in spaces.values():
        if shop.business_format in matrix_formats:
            generate_conditions(db, shop, operator=operator, source='import', batch_id=batch.batch_id)

    # 空间业务属性
    for row in payload.get("空间业务属性", []):
        sp = spaces.get((row["space_code"] or "").lower())
        if sp is None:
            continue
        before = record_state(sp)
        old_fmt = sp.business_format
        set_fields(sp, row, row_fields("space"))
        sp.version += 1
        sp.updated_by = operator
        if sp.business_format != old_fmt:
            generate_conditions(db, sp, operator=operator, source="import", batch_id=batch.batch_id)
        audit("space", sp, "import_update", before)

    # 节点数据
    for row in payload.get("节点数据", []):
        sp = spaces.get((row["space_code"] or "").lower())
        if sp is None:
            continue
        inst = db.scalar(select(NodeInstance).where(NodeInstance.space_uid == sp.space_uid,
                                                    NodeInstance.layer_id == row["layer_id"],
                                                    NodeInstance.node_key == row["node_key"]))
        if inst is None:
            tpl = tpls.get((row["layer_id"], row["node_key"]))
            inst = NodeInstance(space_uid=sp.space_uid, layer_id=row["layer_id"],
                                node_key=row["node_key"],
                                template_version=tpl.template_version if tpl else "1",
                                updated_by=operator)
            db.add(inst)
            db.flush()
            set_fields(inst, row, row_fields("node"))
            _dates(inst, row, ("planned_date", "actual_date"))
            audit("node", inst, "import_create")
        else:
            before = record_state(inst)
            set_fields(inst, row, row_fields("node"))
            _dates(inst, row, ("planned_date", "actual_date"))
            inst.version += 1
            inst.updated_by = operator
            audit("node", inst, "import_update", before)

    # 整改事项
    for row in payload.get("整改事项", []):
        sp = spaces.get((row["space_code"] or "").lower())
        if sp is None:
            continue
        issue = db.scalar(select(RectificationIssue).where(
            RectificationIssue.space_uid == sp.space_uid,
            RectificationIssue.issue_desc == row["issue_desc"],
            RectificationIssue.raised_at == (date.fromisoformat(row['raised_at']) if row['raised_at'] else None)))
        if issue is None:
            issue = RectificationIssue(space_uid=sp.space_uid, updated_by=operator)
            set_fields(issue, row, row_fields("issue"))
            _dates(issue, row, ("raised_at", "target_close_date", "closed_at"))
            if not issue.raised_at:
                issue.raised_at = state.today()
            if not issue.raised_by:
                issue.raised_by = operator
            if issue.status == '已销项':
                issue.closed_by = operator
            db.add(issue)
            db.flush()
            audit("issue", issue, "import_create")
        else:
            before = record_state(issue)
            set_fields(issue, row, row_fields("issue"))
            _dates(issue, row, ("raised_at", "target_close_date", "closed_at"))
            if issue.status == '已销项' and not issue.closed_by:
                issue.closed_by = operator
            issue.version += 1
            issue.updated_by = operator
            audit("issue", issue, "import_update", before)

    # 交付条件
    for row in payload.get("交付条件", []):
        sp = spaces.get((row["space_code"] or "").lower())
        if sp is None:
            continue
        cond = db.scalar(select(SpaceCondition).where(SpaceCondition.space_uid == sp.space_uid,
                                                      SpaceCondition.condition_key == row["condition_key"]))
        if cond is None:
            cond = SpaceCondition(space_uid=sp.space_uid, condition_key=row["condition_key"],
                                  source=row["source"] or "custom", added_by=operator,
                                  updated_by=operator)
            db.add(cond)
            db.flush()
            set_fields(cond, row, ["standard_value", "actual_value", "remark"])
            _dates(cond, row, ("planned_date", "ready_at"))
            if row.get("required"):
                cond.required = _bool(row["required"])
            cat = db.get(ConditionCatalog, cond.condition_key)
            cond.value_source = "business" if cond.source == "custom" else (
                cat and "recommended" or "business")
            refresh_condition_status(db, cond)
            audit("condition", cond, "import_create")
        else:
            before = record_state(cond)
            set_fields(cond, row, ["standard_value", "actual_value", "remark"])
            _dates(cond, row, ("planned_date", "ready_at"))
            if row.get("required"):
                cond.required = _bool(row["required"])
            refresh_condition_status(db, cond)
            cond.version += 1
            cond.updated_by = operator
            audit("condition", cond, "import_update", before)

    for e in errors:
        db.add(ImportRowError(batch_id=batch.batch_id, sheet=e["sheet"], row_no=e["row_no"],
                              field=e.get("field"), reason=e["reason"], raw=e.get("raw")))
    batch.stats = {"applied": applied, "errors": len(errors),
                   "finished_at": datetime.now(timezone.utc).isoformat()}
    batch.status = "done"
    db.flush()
    return batch.stats


def _dates(obj, row, fields):
    for f in fields:
        v = row.get(f, "")
        if v == CLEAR and f in PLAN_FIELDS:
            setattr(obj, f, None)
        elif v:
            setattr(obj, f, date.fromisoformat(v))


# ---------------------------------------------------------------- 导出

def export_workbook(db: Session, user) -> bytes:
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    wb.custom_doc_props.append(StringProperty(name="template_version", value=TEMPLATE_VERSION))
    role = user.role

    def sheet(name, headers, rows):
        ws = wb.create_sheet(name)
        ws.append(headers)
        for r in rows:
            ws.append(r)

    visible = lambda f: field_visible(db, f, role)
    space_headers = [h for h in SHEETS["空间业务属性"] if visible(h)]
    spaces = db.scalars(select(Space).where(Space.status == "active").order_by(Space.space_code)).all()
    smap = {s.space_uid: s.space_code for s in spaces}
    srows = []
    for s in spaces:
        full = {"space_code": s.space_code, "business_format": s.business_format, "name": s.name,
                "brand_name": s.brand_name, "tenant_name": s.tenant_name, "primary_owner": s.primary_owner}
        srows.append([full[h] for h in space_headers])
    sheet("空间业务属性", space_headers, srows)

    nodes = db.scalars(select(NodeInstance)).all()
    sheet("节点数据", SHEETS["节点数据"],
          [[smap.get(n.space_uid), n.layer_id, n.node_key, _cell(n.planned_date),
            _cell(n.actual_date), n.status, n.owner, n.remark] for n in nodes
           if n.space_uid in smap])

    issues = db.scalars(select(RectificationIssue)).all()
    sheet("整改事项", SHEETS["整改事项"],
          [[smap.get(i.space_uid), i.issue_desc, i.risk_level, i.raised_by, _cell(i.raised_at),
            _cell(i.target_close_date), i.status, _cell(i.closed_at)] for i in issues
           if i.space_uid in smap])

    conds = db.scalars(select(SpaceCondition)).all()
    sheet("交付条件", SHEETS["交付条件"],
          [[smap.get(c.space_uid), c.condition_key, c.source, c.required, c.standard_value,
            _cell(c.planned_date), _cell(c.ready_at), c.actual_value, c.remark] for c in conds
           if c.space_uid in smap])

    matrix = db.scalars(select(FormatSpecMatrix)).all()
    sheet("规格矩阵", SHEETS["规格矩阵"],
          [[m.business_format, float(m.area_min), float(m.area_max) if m.area_max else None,
            m.condition_key, m.standard_value, m.unit, m.is_applicable, m.value_source] for m in matrix])

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def file_hash(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()