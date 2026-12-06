# -*- coding: utf-8 -*-
"""编号格式契约单一事实源 + 拆铺字母后缀 (spec §1.2, 决策 9)。

2026-12-06 口径: 大小写仍都收 (历史行与管理员手输都是大写混写),
但入库前一律由 code_contract.norm_code 折叠为小写 —— 本文件同时钉住这两层。
"""
import uuid

from sqlalchemy import delete, select

from app import code_contract


def _editing(client, headers, uid):
    """改号端点吃编辑租约, 不带租约头会被 begin_ui_mutation 拒掉。"""
    r = client.post(f"/api/spaces/{uid}/lease/acquire", headers=headers,
                    json={"edit_session_id": uuid.uuid4().hex})
    assert r.status_code == 200, r.text
    lease = r.json()
    return {**headers, "X-Edit-Session": lease["edit_session_id"],
            "X-Lease-Token": lease["token"], "X-Lease-Generation": str(lease["generation"])}


def _drop_spaces(db, codes):
    """清掉本用例自己建的铺位。

    POST /api/spaces 会经 initialize_shop 落下 shop_leases / shop_revisions 两份
    引用行, 两个 space_uid 外键都没级联删除, 所以必须先删子行再删 spaces。
    默认 sqlite 测试面不强制外键, 写反了本地全绿而 CI 的 postgresql 矩阵直接报
    ForeignKeyViolation —— 顺序就是这段代码存在的理由。
    """
    from app.models import ShopLease, ShopRevision, Space
    # 调用方可能先用同一个 session 读过存储值, 那张隐式事务会让 db.begin() 直接抛
    # InvalidRequestError; 不先收尾的话, 真正的断言失败会被“清理失败”的第二次异常盖掉。
    db.rollback()
    with db.begin():
        uids = select(Space.space_uid).where(Space.space_code.in_(codes))
        for model in (ShopLease, ShopRevision):
            db.execute(delete(model).where(model.space_uid.in_(uids)))
        db.execute(delete(Space).where(Space.space_code.in_(codes)))


def test_split_subcodes_are_accepted_lowercase():
    assert code_contract.valid_leasing_code("L140a")
    assert code_contract.valid_leasing_code("L140b")
    assert code_contract.valid_space_code("L1-SHOP-140a")


def test_uppercase_input_still_parses():
    """校验层大小写都收: 库里还有折叠口径之前的历史大写行, 拒收会让它们读不出。"""
    assert code_contract.valid_leasing_code("L101A")
    assert code_contract.valid_space_code("B1-SHOP-112A")


def test_norm_code_folds_only_the_trailing_letter():
    """只动末位拆铺字母: 前缀 L/B 与楼层号属于大写口径, 整体 .lower() 会拆坏它。"""
    assert code_contract.norm_code("L101A") == "L101a"
    assert code_contract.norm_code("L1-SHOP-140A") == "L1-SHOP-140a"
    assert code_contract.norm_code("B1-SHOP-112A") == "B1-SHOP-112a"
    assert code_contract.norm_code("L140") == "L140"
    assert code_contract.norm_code("L1-SHOP-140a") == "L1-SHOP-140a"
    # 折叠只看末位字母、不看形状: 连字符后缀也会被折。这不会放过非法值——
    # 形状闸是 valid_* 的事, 折叠后的 L1-SHOP-140-a 依旧被它拒掉。
    assert code_contract.norm_code("L1-SHOP-140-A") == "L1-SHOP-140-a"
    assert not code_contract.valid_space_code(code_contract.norm_code("L1-SHOP-140-A"))
    assert code_contract.norm_code(None) == ""


def test_rejects_hyphen_digit_and_bad_shapes():
    for bad in ("L140-1", "L140-A", "L14", "L1400a", "NL-140A", "B1-01"):
        assert not code_contract.valid_leasing_code(bad), bad
    for bad in ("L1-SHOP-140-A", "L6-SHOP-101", "L1-SHOP-1401", "B1_SHOP_101"):
        assert not code_contract.valid_space_code(bad), bad


def test_lowercase_suffix_survives_the_api(client, admin, db):
    body = {"space_code": "L1-SHOP-140a", "leasing_code": "L140a", "floor": "L1",
            "svg_element_id": "TEST-L1-ZONE-97"}
    r = client.post("/api/spaces", headers=admin, json=body)
    try:
        assert r.status_code == 200, r.text
        assert r.json()["leasing_code"] == "L140a"          # 小写进小写出, 不被反向折叠
    finally:
        _drop_spaces(db, ["L1-SHOP-140a"])


def test_api_folds_uppercase_suffix_on_write(client, admin, db):
    """平台输入边界也折叠 (待决定 2): 收 L142A 存 L142a。"""
    from app.models import Space
    try:
        r = client.post("/api/spaces", headers=admin, json={
            "space_code": "L1-SHOP-142A", "leasing_code": "L142A", "floor": "L1",
            "svg_element_id": "TEST-L1-ZONE-96"})
        assert r.status_code == 200, r.text
        assert r.json()["space_code"] == "L1-SHOP-142a"
        assert r.json()["leasing_code"] == "L142a"
        # 只断 API 响应会把"存下来的是大写、读时才转"这种 bug 洗掉, 所以直接读库。
        db.expire_all()
        row = db.scalar(select(Space).where(Space.space_uid == r.json()["space_uid"]))
        assert (row.space_code, row.leasing_code) == ("L1-SHOP-142a", "L142a")
    finally:
        _drop_spaces(db, ["L1-SHOP-142a"])


def test_code_change_folds_uppercase_suffix(client, admin, db):
    """改号路径与新建路径口径一致, 且重存已折叠的号不得误报 CODE_EXISTS。"""
    try:
        created = client.post("/api/spaces", headers=admin, json={
            "space_code": "L1-SHOP-143a", "leasing_code": "L143a", "floor": "L1",
            "svg_element_id": "TEST-L1-ZONE-95"}).json()
        assert created["space_code"] == "L1-SHOP-143a"
        r = client.post(f"/api/spaces/{created['space_uid']}/code-change",
                        headers=_editing(client, admin, created["space_uid"]),
                        json={"version": created["version"], "space_code": "L1-SHOP-143A",
                              "leasing_code": "L143A", "reason": "历史大写行重存"})
        assert r.status_code == 200, r.text
        assert r.json()["space_code"] == "L1-SHOP-143a"
        assert r.json()["leasing_code"] == "L143a"
    finally:
        _drop_spaces(db, ["L1-SHOP-143a"])


def test_duplicate_ignores_case(client, admin, db):
    """L140A 已存在时不得再收 L140a —— 同一铺位不能有两份 active 记录。

    写入侧已默认折叠, 但库里仍有历史大写行, 所以 func.lower 查重必须留着:
    只按精确串比会放行 "历史 L141A + 新建 L141a" 的双份 active。
    """
    try:
        assert client.post("/api/spaces", headers=admin, json={
            "space_code": "L1-SHOP-141A", "leasing_code": "L141A", "floor": "L1",
            "svg_element_id": "TEST-L1-ZONE-98"}).status_code == 200
        r = client.post("/api/spaces", headers=admin, json={
            "space_code": "L1-SHOP-141a", "leasing_code": "L141a", "floor": "L1",
            "svg_element_id": "TEST-L1-ZONE-99"})
        assert r.status_code == 409, r.text
        assert r.json()["code"] == "CODE_EXISTS"
    finally:
        _drop_spaces(db, ["L1-SHOP-141A", "L1-SHOP-141a"])


def test_endpoint_serves_the_same_pattern_as_the_single_definition(client, admin):
    """前端照此构造校验器: 端点与 code_contract 字面量必须逐字相等, 否则两套口径。

    这里刻意不断言具体正则文本 —— 改口径时只有 code_contract.py 需要动,
    本测试仍绿; 若把 pattern 抄进断言, 就又造了一处需要同步的副本。
    """
    got = client.get("/api/code-contract", headers=admin).json()
    assert got["space_code"] == code_contract.SPACE_CODE_RE.pattern
    assert got["leasing_code"] == code_contract.LEASING_RE.pattern
    assert got["suffix_case"] == "lower"          # 2026-12-06 口径: 拆铺字母小写


def test_code_contract_endpoint_requires_login(client):
    """契约端点也要登录: 编号规则是本项目的业务口径, 不对外公开。"""
    assert client.get("/api/code-contract").status_code == 401
