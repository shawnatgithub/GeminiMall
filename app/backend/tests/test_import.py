"""Excel 两阶段导入导出（§8，DATA-01/02，API-04/05/06）。"""
import io
import uuid

import openpyxl
from openpyxl.packaging.custom import StringProperty

from app.config import TEMPLATE_VERSION
from app.excelio import CLEAR, SHEETS


def _wb(rows_by_sheet, version=TEMPLATE_VERSION):
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    if version is not None:
        wb.custom_doc_props.append(StringProperty(name="template_version", value=version))
    for name, headers in SHEETS.items():
        ws = wb.create_sheet(name)
        ws.append(headers)
        for row in rows_by_sheet.get(name, []):
            ws.append(row)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _precheck(client, admin, data, idem=None):
    url = "/api/import/excel/precheck"
    if idem:
        url += f"?idempotency_key={idem}"
    return client.post(url, headers=admin,
                       files={"file": ("t.xlsx", data,
                                       "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")})


def _confirm(client, admin, batch_id):
    r = client.post(f"/api/import/excel/confirm?batch_id={batch_id}", headers=admin)
    assert r.status_code == 200, r.text
    return r.json()


def _space(client, admin):
    r = client.get("/api/spaces?page=1&page_size=1", headers=admin)
    return r.json()["items"][0]


# ---------------------------------------------------------------- 整批拒绝
def test_wrong_template_version_rejected(client, admin):
    data = _wb({}, version="shop-mvp-0.9")
    r = _precheck(client, admin, data)
    assert r.status_code == 422
    assert r.json()["detail"]["code"] == "STRUCTURAL_REJECT"


def test_missing_version_rejected(client, admin):
    data = _wb({}, version=None)
    r = _precheck(client, admin, data)
    assert r.status_code == 422


def test_bad_header_rejected(client, admin):
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    wb.custom_doc_props.append(StringProperty(name="template_version", value=TEMPLATE_VERSION))
    for name in SHEETS:
        ws = wb.create_sheet(name)
        ws.append(["wrong_header"])
    buf = io.BytesIO()
    wb.save(buf)
    r = _precheck(client, admin, buf.getvalue())
    assert r.status_code == 422
    assert r.json()["detail"]["code"] == "STRUCTURAL_REJECT"


# ---------------------------------------------------------------- 行级错误
def test_row_error_bad_space_code(client, admin):
    data = _wb({"空间业务属性": [["NO-SUCH-CODE", "零售-首层", "x", "", "", ""]]})
    r = _precheck(client, admin, data)
    assert r.status_code == 200
    d = r.json()
    assert d["stats"]["errors"] >= 1
    errs = client.get(f"/api/import/tasks/{d['batch_id']}/errors", headers=admin).json()
    assert any(e["field"] == "space_code" for e in errs["items"])


def test_row_error_bad_format_enum(client, admin):
    sp = _space(client, admin)
    data = _wb({"空间业务属性": [[sp["space_code"], "不存在的业态", "x", "", "", ""]]})
    r = _precheck(client, admin, data)
    assert r.json()["stats"]["errors"] >= 1


# ---------------------------------------------------------------- 幂等
def test_idempotent_replay(client, admin):
    sp = _space(client, admin)
    data = _wb({"空间业务属性": [[sp["space_code"], "", "幂等测试", "", "", ""]]})
    idem = uuid.uuid4().hex
    r1 = _precheck(client, admin, data, idem)
    r2 = _precheck(client, admin, data, idem)
    assert r1.json()["batch_id"] == r2.json()["batch_id"]
    assert r2.json().get("idempotent_replay") is True


# ---------------------------------------------------------------- 确认应用 + 语义
def test_confirm_applies_and_empty_keeps(client, admin):
    sp = _space(client, admin)
    # 先设品牌
    client.patch(f"/api/spaces/{sp['space_uid']}", headers=admin,
                 json={"version": sp["version"], "brand_name": "原品牌", "name": "原名"})
    cur = client.get(f"/api/spaces/{sp['space_uid']}", headers=admin).json()
    # 导入：name 覆盖，brand_name 留空 → 保留
    data = _wb({"空间业务属性": [[sp["space_code"], "", "新名", "", "", ""]]})
    batch = _precheck(client, admin, data).json()
    _confirm(client, admin, batch["batch_id"])
    status = client.get(f"/api/import/tasks/{batch['batch_id']}", headers=admin).json()
    assert status["status"] == "done"
    after = client.get(f"/api/spaces/{sp['space_uid']}", headers=admin).json()
    assert after["name"] == "新名"
    assert after["brand_name"] == "原品牌"   # 空单元格保留现值


def test_clear_sentinel(client, admin):
    sp = _space(client, admin)
    client.patch(f"/api/spaces/{sp['space_uid']}", headers=admin,
                 json={"version": sp["version"], "primary_owner": "张三"})
    data = _wb({"空间业务属性": [[sp["space_code"], "", "", "", "", CLEAR]]})
    batch = _precheck(client, admin, data).json()
    _confirm(client, admin, batch["batch_id"])
    after = client.get(f"/api/spaces/{sp['space_uid']}", headers=admin).json()
    assert after["primary_owner"] in (None, "")


def test_missing_rows_not_deleted(client, admin):
    # 导入仅 1 行，其余空间不受影响
    before = client.get("/api/spaces?page=1&page_size=1", headers=admin).json()["total"]
    sp = _space(client, admin)
    data = _wb({"空间业务属性": [[sp["space_code"], "", "唯一行", "", "", ""]]})
    batch = _precheck(client, admin, data).json()
    _confirm(client, admin, batch["batch_id"])
    after = client.get("/api/spaces?page=1&page_size=1", headers=admin).json()["total"]
    assert after == before


def test_version_conflict_skipped(client, admin):
    sp = _space(client, admin)
    data = _wb({"空间业务属性": [[sp["space_code"], "", "冲突测试", "", "", ""]]})
    batch = _precheck(client, admin, data).json()
    # 预检后他人修改 → 版本抬升
    client.patch(f"/api/spaces/{sp['space_uid']}", headers=admin,
                 json={"version": sp["version"], "name": "他人改"})
    _confirm(client, admin, batch["batch_id"])
    errs = client.get(f"/api/import/tasks/{batch['batch_id']}/errors", headers=admin).json()
    assert any("版本冲突" in e["reason"] for e in errs["items"])
    after = client.get(f"/api/spaces/{sp['space_uid']}", headers=admin).json()
    assert after["name"] == "他人改"   # 冲突行未覆盖


# ---------------------------------------------------------------- 导出
def test_export_viewer_columns_filtered(client, admin, viewer):
    r = client.get("/api/export/excel", headers=viewer)
    assert r.status_code == 200
    assert "choukai_export_viewer_" in r.headers["content-disposition"]
    wb = openpyxl.load_workbook(io.BytesIO(r.content))
    headers = [c.value for c in wb["空间业务属性"][1]]
    assert "brand_name" not in headers and "area_m2" not in headers
    assert "space_code" in headers
    # admin 导出含品牌列
    ra = client.get("/api/export/excel", headers=admin)
    wba = openpyxl.load_workbook(io.BytesIO(ra.content))
    ha = [c.value for c in wba["空间业务属性"][1]]
    assert "brand_name" in ha


def test_export_roundtrip_template_version(client, admin):
    r = client.get("/api/export/excel", headers=admin)
    wb = openpyxl.load_workbook(io.BytesIO(r.content))
    props = {p.name: p.value for p in wb.custom_doc_props}
    assert props.get("template_version") == TEMPLATE_VERSION
    assert set(wb.sheetnames) == set(SHEETS.keys())