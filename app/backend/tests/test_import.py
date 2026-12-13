"""Excel 两阶段导入导出（§8，DATA-01/02，API-04/05/06）。"""
import io
import uuid

import openpyxl
import pytest
from openpyxl.packaging.custom import StringProperty

from app.config import TEMPLATE_VERSION
from app.excelio import CLEAR, SHEETS
from test_api import _editing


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
    from app.import_jobs import claim_next, execute_claim
    claim = claim_next('import-test-worker', batch_id)
    if claim:
        execute_claim(claim)
    return r.json()


def _space(client, admin):
    r = client.get("/api/spaces?page=1&page_size=1", headers=admin)
    return r.json()["items"][0]


# ---------------------------------------------------------------- 整批拒绝
def test_wrong_template_version_rejected(client, admin):
    data = _wb({}, version="shop-mvp-0.9")
    r = _precheck(client, admin, data)
    assert r.status_code == 422
    assert r.json()["code"] == "STRUCTURAL_REJECT"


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
    assert r.json()["code"] == "STRUCTURAL_REJECT"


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


def test_import_join_ignores_suffix_case(client, admin):
    """库里存的是折叠后的小写后缀 (L1-SHOP-146a)，管理员手工表里往往还写大写。

    space_code 是导入唯一的 join 键，而它从来不在可写字段清单里。大小写敏感的
    字典查找不会抛错，只会把整行静默判成“空间编码不存在”——所以预检和执行
    两段都要过，否则会出现预检通过、执行时反而丢行。
    """
    created = client.post("/api/spaces", headers=admin, json={
        "space_code": "L1-SHOP-146A", "leasing_code": "L146A", "floor": "L1",
        "svg_element_id": f"L1-ZONE-TEST-{uuid.uuid4().hex[:4]}"}).json()
    assert created["space_code"] == "L1-SHOP-146a"
    legacy_row = ["L1-SHOP-146A", "", "大小写不敏感回填", "", "", ""]
    batch = _precheck(client, admin, _wb({"空间业务属性": [legacy_row]}), uuid.uuid4().hex).json()
    assert batch["stats"]["errors"] == 0, batch
    _confirm(client, admin, batch["batch_id"])
    got = client.get(f"/api/spaces/{created['space_uid']}", headers=admin).json()
    assert got["name"] == "大小写不敏感回填"
    assert got["space_code"] == "L1-SHOP-146a"      # 导入不得把老写法回写


# ---------------------------------------------------------------- 幂等
def test_idempotent_replay(client, admin):
    sp = _space(client, admin)
    data = _wb({"空间业务属性": [[sp["space_code"], "", "幂等测试", "", "", ""]]})
    idem = uuid.uuid4().hex
    r1 = _precheck(client, admin, data, idem)
    r2 = _precheck(client, admin, data, idem)
    assert r1.json()["batch_id"] == r2.json()["batch_id"]
    assert r2.json().get("idempotent_replay") is True


def test_slow_precheck_does_not_block_other_requests(client, admin, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event
    from app.routers import imports
    entered, release = Event(), Event()
    original = imports.parse_workbook
    data = _wb({})
    def slow_parse(data):
        entered.set()
        assert release.wait(timeout=10), 'Precheck test did not release parser'
        return original(data)
    monkeypatch.setattr(imports, 'parse_workbook', slow_parse)
    with ThreadPoolExecutor(max_workers=2) as pool:
        upload = pool.submit(_precheck, client, admin, data, uuid.uuid4().hex)
        try:
            assert entered.wait(timeout=5)
            health = pool.submit(client.get, '/api/health/live')
            assert health.result(timeout=2).status_code == 200
            assert not upload.done()
        finally:
            release.set()
        assert upload.result(timeout=10).status_code == 200


def test_oversized_precheck_rejects_before_parsing(client, admin, monkeypatch):
    from app.routers import imports
    monkeypatch.setattr(imports, 'MAX_UPLOAD_BYTES', 1024)
    def unexpected_parse(data):
        pytest.fail('Oversized workbook reached parser')
    monkeypatch.setattr(imports, 'parse_workbook', unexpected_parse)
    response = _precheck(client, admin, b'x' * 1025, uuid.uuid4().hex)
    assert response.status_code == 413
    assert response.json()['code'] == 'FILE_TOO_LARGE'


def test_racing_prechecks_return_one_batch_with_one_audit(client, admin, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    from starlette.datastructures import UploadFile
    from sqlalchemy import select
    from app.db import SessionLocal
    from app.models import AuditLog, User
    from app.routers import imports
    data = _wb({'空间业务属性': [[_space(client, admin)['space_code'], '', 'Concurrent precheck', '', '', '']]})
    idem = uuid.uuid4().hex
    barrier = Barrier(2)
    original = imports.precheck
    def overlap(*args):
        result = original(*args)
        barrier.wait(timeout=10)
        return result
    monkeypatch.setattr(imports, 'precheck', overlap)
    def request():
        with SessionLocal() as db:
            user = db.scalar(select(User).where(User.username == 'admin'))
            return imports.precheck_excel(UploadFile(io.BytesIO(data)), idem, user, db)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: request(), range(2)))
    assert results[0]['batch_id'] == results[1]['batch_id']
    assert sum(bool(r.get('idempotent_replay')) for r in results) == 1
    with SessionLocal() as db:
        logs = db.scalars(select(AuditLog).where(AuditLog.batch_id == results[0]['batch_id'])).all()
        assert [log.action for log in logs] == ['precheck']


@pytest.mark.parametrize('minimum,maximum,field', [
    ('NaN', '', 'area_min'), ('Infinity', '', 'area_min'), ('-1', '', 'area_min'),
    ('1.234', '', 'area_min'), ('100000000', '', 'area_min'),
    ('100', 'NaN', 'area_max'), ('100', 'Infinity', 'area_max'),
    ('100', '99', 'area_max'), ('100', '100', 'area_max'),
])
def test_invalid_matrix_bounds_are_row_errors_not_worker_failures(client, admin, minimum, maximum, field):
    data = _wb({'规格矩阵': [['零售-首层', minimum, maximum, 'power_density', '10', '', True, 'business']]})
    response = _precheck(client, admin, data, uuid.uuid4().hex)
    assert response.status_code == 200, response.text
    batch = response.json()
    assert batch['stats']['rows'] == 0
    errors = client.get(f"/api/import/tasks/{batch['batch_id']}/errors", headers=admin).json()['items']
    assert any(e['field'] == field for e in errors)


@pytest.mark.parametrize('description,risk,field', [('', '高', 'issue_desc'), (CLEAR, '高', 'issue_desc'), ('New issue', '', 'risk_level')])
def test_missing_required_issue_fields_are_row_errors(client, admin, description, risk, field):
    sp = _space(client, admin)
    data = _wb({'整改事项': [[sp['space_code'], description, risk, '', '', '2030-05-03', '', '']]})
    batch = _precheck(client, admin, data, uuid.uuid4().hex).json()
    assert batch['stats']['rows'] == 0
    errors = client.get(f"/api/import/tasks/{batch['batch_id']}/errors", headers=admin).json()['items']
    assert any(e['field'] == field for e in errors)


# ---------------------------------------------------------------- 确认应用 + 语义
def test_confirm_applies_and_empty_keeps(client, admin):
    sp = _space(client, admin)
    # 先设品牌
    response = client.patch(f"/api/spaces/{sp['space_uid']}",
                            headers=_editing(client, admin, sp["space_uid"]),
                            json={"version": sp["version"], "brand_name": "原品牌", "name": "原名"})
    assert response.status_code == 200, response.text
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
    response = client.patch(f"/api/spaces/{sp['space_uid']}",
                            headers=_editing(client, admin, sp["space_uid"]),
                            json={"version": sp["version"], "primary_owner": "张三"})
    assert response.status_code == 200, response.text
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
    response = client.patch(f"/api/spaces/{sp['space_uid']}",
                            headers=_editing(client, admin, sp["space_uid"]),
                            json={"version": sp["version"], "name": "他人改"})
    assert response.status_code == 200, response.text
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