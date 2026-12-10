"""编号归一与格式契约（§6.3，DEC-SHOP-06，RULE-CODE-01，2026-12-05 小写口径）。"""
import pytest

from app.code_contract import LEASING_RE, SPACE_CODE_RE
from seed.seed import normalize_b1, normalize_l1


def test_l1_normalization():
    assert normalize_l1("NL-101A") == "L101a"
    assert normalize_l1("NL-101") == "L101"
    assert normalize_l1("nl-134b") == "L134b"


def test_l1_normalization_accepts_new_scheme_input():
    """管线切 "L" 规则后 spaces.csv 里就是 L101a, 归一函数必须能回吞自己的输出。

    只认 NL- 前缀时 L101a 会 raise ValueError, 直接打破 conftest 建库。
    """
    assert normalize_l1("L101a") == "L101a"
    assert normalize_l1("L101A") == "L101a"
    assert normalize_l1("L-134b") == "L134b"


def test_l1_bad_code_raises():
    with pytest.raises(ValueError):
        normalize_l1("XX-101")


def test_b1_normalization_from_cad():
    # CAD 文字 B101 为准
    assert normalize_b1("B1-01", "B101") == ("B101", "B1-SHOP-101")
    assert normalize_b1("B1-55", "B155") == ("B155", "B1-SHOP-155")


def test_b1_normalization_fallback_leasing():
    assert normalize_b1("B1-07", "") == ("B107", "B1-SHOP-107")


def test_b1_suffix_folded_lowercase():
    assert normalize_b1("B1-12A", "B112A") == ("B112a", "B1-SHOP-112a")


def test_space_code_contract():
    for ok in ("L1-SHOP-101", "L1-SHOP-101A", "L1-SHOP-140a", "B1-SHOP-101", "B1-SHOP-155"):
        assert SPACE_CODE_RE.match(ok), ok
    for bad in ("L1-SHOP-1", "B1-SHOP-1001", "L6-SHOP-101", "L1_SHOP_101", "L1-SHOP-140-A"):
        assert not SPACE_CODE_RE.match(bad), bad


def test_leasing_code_contract():
    for ok in ("L101", "L101A", "L140a", "B101", "B155"):
        assert LEASING_RE.match(ok), ok
    for bad in ("NL-101A", "B1-01", "L1001", "L140-1"):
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