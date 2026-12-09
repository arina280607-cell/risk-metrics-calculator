from decimal import Decimal

import pytest
from pydantic import ValidationError

from app.schemas import CalculationRequest, MAX_QUANTITY, MAX_TRADES, TradeInput


ISIN = "RU000A000008"


@pytest.mark.parametrize("quantity", [-MAX_QUANTITY, -1, 0, 1, MAX_QUANTITY])
def test_quantity_within_limit(quantity):
    trade = TradeInput.model_validate({"isin": ISIN, "quantity": quantity})
    assert trade.quantity == Decimal(quantity)


@pytest.mark.parametrize("quantity", [-MAX_QUANTITY - 1, MAX_QUANTITY + 1, 10**100])
def test_quantity_exceeds_limit(quantity):
    with pytest.raises(ValidationError) as error:
        TradeInput.model_validate({"isin": ISIN, "quantity": quantity})
    assert error.value.errors()[0]["type"] == "INVALID_VALUE"


def test_batch_limit():
    item = {"isin": ISIN, "quantity": 1}
    assert len(CalculationRequest(trades=[item] * MAX_TRADES).trades) == MAX_TRADES
    with pytest.raises(ValidationError) as error:
        CalculationRequest(trades=[item] * (MAX_TRADES + 1))
    assert error.value.errors()[0]["type"] == "too_long"
