import pytest

from pbp_bot.guards import check_confirm_allowed, is_free_total, parse_money


@pytest.mark.parametrize("t", ["$ 0.00", "$0.00", " $ 0.00 ", "$0", "$\xa00.00"])
def test_free(t):
    assert is_free_total(t)


@pytest.mark.parametrize("t", ["$ 0.01", "$ 10.00", "$1,000.00", "", None, "0.00", "free",
                               "-$0.00", "$ -0.00", "$ 0.00 + tax", "$ 00.10", "€0.00"])
def test_not_free(t):
    assert not is_free_total(t)


def test_parse():
    assert str(parse_money("$ 1,234.50")) == "1234.50"


def test_guard_requires_all_totals_zero():
    assert check_confirm_allowed(["$ 0.00", "$ 0.00"], 1)[0]
    assert not check_confirm_allowed(["$ 0.00", "$ 10.00"], 1)[0]
    assert not check_confirm_allowed([], 1)[0]


def test_guard_requires_one_session():
    assert not check_confirm_allowed(["$ 0.00"], 0)[0]
    assert not check_confirm_allowed(["$ 0.00"], 2)[0]
    assert not check_confirm_allowed(["$ 0.00"], None)[0]


def test_guard_default_is_exactly_zero():
    from decimal import Decimal
    assert not check_confirm_allowed(["$ 0.01"], 1)[0]
    assert not check_confirm_allowed(["$ 0.01"], 1, Decimal("0"))[0]


def test_guard_with_explicit_paid_limit():
    from decimal import Decimal
    lim = Decimal("5.00")
    assert check_confirm_allowed(["$ 5.00", "$ 5.00"], 1, lim)[0]
    assert not check_confirm_allowed(["$ 5.01"], 1, lim)[0]
    assert not check_confirm_allowed(["free"], 1, lim)[0]       # unparsable stays unsafe
    assert not check_confirm_allowed(["$ 1.00"], 2, lim)[0]     # still exactly one session
