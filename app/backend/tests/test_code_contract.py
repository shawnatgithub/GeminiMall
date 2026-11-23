# -*- coding: utf-8 -*-
"""编号格式契约单一事实源 + 拆铺字母后缀 (spec §1.2, 决策 9)。"""
from app import code_contract


def test_split_subcodes_are_accepted_lowercase():
    assert code_contract.valid_leasing_code("L140a")
    assert code_contract.valid_leasing_code("L140b")
    assert code_contract.valid_space_code("L1-SHOP-140a")


def test_uppercase_suffix_still_legal_and_not_rewritten():
    """历史值继续合法: 大小写都收, 但绝不改写存储值。"""
    assert code_contract.valid_leasing_code("L101A")
    assert code_contract.valid_space_code("B1-SHOP-112A")


def test_rejects_hyphen_digit_and_bad_shapes():
    for bad in ("L140-1", "L140-A", "L14", "L1400a", "NL-140A", "B1-01"):
        assert not code_contract.valid_leasing_code(bad), bad
    for bad in ("L1-SHOP-140-A", "L6-SHOP-101", "L1-SHOP-1401", "B1_SHOP_101"):
        assert not code_contract.valid_space_code(bad), bad


def test_release_script_pattern_matches_contract():
    """发布构建那两份抄写的正则必须与契约同 pattern —— 漂移过一次就会静默拦合法号。"""
    from scripts import build_release_svg as legacy
    assert legacy.SPACE_CODE_RE.pattern == code_contract.SPACE_CODE_RE.pattern
    assert legacy.LEASING_RE.pattern == code_contract.LEASING_RE.pattern


def test_lowercase_suffix_survives_the_api(client, admin, db):
    from sqlalchemy import delete
    from app.models import Space
    body = {"space_code": "L1-SHOP-140a", "leasing_code": "L140a", "floor": "L1",
            "svg_element_id": "TEST-L1-ZONE-97"}
    r = client.post("/api/spaces", headers=admin, json=body)
    try:
        assert r.status_code == 200, r.text
        assert r.json()["leasing_code"] == "L140a"          # 原样存储, 不折大写
    finally:
        with db.begin():
            db.execute(delete(Space).where(Space.space_code == "L1-SHOP-140a"))


def test_duplicate_ignores_case(client, admin, db):
    """L140A 已存在时不得再收 L140a —— 同一铺位不能有两份 active 记录。"""
    from sqlalchemy import delete
    from app.models import Space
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
        with db.begin():
            db.execute(delete(Space).where(Space.space_code.in_(["L1-SHOP-141A", "L1-SHOP-141a"])))
