"""编号归一与格式契约（§6.3，DEC-SHOP-06，RULE-CODE-01）。"""
import re

import pytest

from seed.seed import normalize_b1, normalize_l1

SPACE_CODE_RE = re.compile(r"^(B[1-3]|L[1-5])-SHOP-\d{3}[A-Z]?$")
LEASING_RE = re.compile(r"^[BL]\d{3}[A-Z]?$")


def test_l1_normalization():
    assert normalize_l1("NL-101A") == "L101A"
    assert normalize_l1("NL-101") == "L101"
    assert normalize_l1("nl-134b") == "L134B"


def test_l1_bad_code_raises():
    with pytest.raises(ValueError):
        normalize_l1("XX-101")


def test_b1_normalization_from_cad():
    # CAD 文字 B101 为准
    assert normalize_b1("B1-01", "B101") == ("B101", "B1-SHOP-101")
    assert normalize_b1("B1-55", "B155") == ("B155", "B1-SHOP-155")


def test_b1_normalization_fallback_leasing():
    assert normalize_b1("B1-07", "") == ("B107", "B1-SHOP-107")


def test_b1_suffix_preserved():
    assert normalize_b1("B1-12A", "B112A") == ("B112A", "B1-SHOP-112A")


def test_space_code_contract():
    for ok in ("L1-SHOP-101", "L1-SHOP-101A", "B1-SHOP-101", "B1-SHOP-155"):
        assert SPACE_CODE_RE.match(ok), ok
    for bad in ("L1-SHOP-1", "B1-SHOP-1001", "L6-SHOP-101", "B1-SHOP-101a", "L1_SHOP_101"):
        assert not SPACE_CODE_RE.match(bad), bad


def test_leasing_code_contract():
    for ok in ("L101", "L101A", "B101", "B155"):
        assert LEASING_RE.match(ok), ok
    for bad in ("NL-101A", "B1-01", "L1001", "B101a"):
        assert not LEASING_RE.match(bad), bad


def test_seeded_codes_all_normalized(db):
    from sqlalchemy import select
    from app.models import Space
    spaces = db.scalars(select(Space).where(Space.status == "active",
                                            ~Space.svg_element_id.contains("TEST"))).all()
    assert len(spaces) == 97
    for s in spaces:
        assert SPACE_CODE_RE.match(s.space_code), s.space_code
        assert LEASING_RE.match(s.leasing_code), s.leasing_code
        assert s.svg_element_id, "svg_element_id 必须冻结留痕"
    b1 = [s for s in spaces if s.floor == "B1"]
    assert all(s.space_code.startswith("B1-SHOP-1") for s in b1)
    assert all(not s.leasing_code.startswith("B1-") for s in b1)