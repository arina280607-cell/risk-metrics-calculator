from decimal import Decimal

import pytest

from app.calculator import calculate_dv01


@pytest.mark.parametrize("fx, expected_value, expected_dv01", [
    ("1", "95000", "-37.9905"),       # RUB
    ("90", "8550000", "-3419.145"),   # USD
    ("100", "9500000", "-3799.05"),   # EUR
    ("12.5", "1187500", "-474.88125"), # CNY
    ("0.6", "57000", "-22.7943"),     # JPY, per one unit
])
@pytest.mark.parametrize("direction", [1, -1, 0])
def test_fixed_coupon_any_currency(fx, expected_value, expected_dv01, direction):
    result = calculate_dv01(
        quantity=Decimal(100 * direction),
        nominal=Decimal("1000"),
        dirty_quote_percent=Decimal("95"),
        fx=Decimal(fx),
        modified_duration=Decimal("4"),
        convexity=Decimal("20"),
    )
    assert result.position_value == Decimal(expected_value) * direction
    assert result.result_value == Decimal(expected_dv01) * direction


@pytest.mark.parametrize("fx, expected_dv01", [
    ("1", "-2.375"),
    ("90", "-213.75"),
    ("100", "-237.5"),
    ("12.5", "-29.6875"),
    ("0.6", "-1.425"),
])
def test_floating_coupon_any_currency(fx, expected_dv01):
    result = calculate_dv01(
        quantity=Decimal("100"),
        nominal=Decimal("1000"),
        dirty_quote_percent=Decimal("95"),
        fx=Decimal(fx),
        is_floating=True,
        coupon_payments_per_year=4,
    )
    assert result.duration_used == Decimal("0.25")
    assert result.convexity_used == 0
    assert result.result_value == Decimal(expected_dv01)


@pytest.mark.parametrize("fx", ["0", "-1", "NaN", "Infinity"])
def test_invalid_currency_rate(fx):
    with pytest.raises(ValueError):
        calculate_dv01(
            quantity=Decimal("100"),
            nominal=Decimal("1000"),
            dirty_quote_percent=Decimal("95"),
            fx=Decimal(fx),
            modified_duration=Decimal("4"),
            convexity=Decimal("20"),
        )
