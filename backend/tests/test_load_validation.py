from contextlib import contextmanager
from datetime import date
from decimal import Decimal, DecimalException

import psycopg
import pytest

from app import demo_market_data
from app.snapshot_loader import validate_instrument, validate_parameters, write_instrument_rows


ISIN = "RU000A000008"
TERMS = {ISIN: {"currency": "RUB", "coupon_type": "fixed", "coupon_payments_per_year": 2}}
ROW = (ISIN, "1000", "95", "4", "20")
DAY = date(2026, 12, 9)


@pytest.mark.parametrize("field, value", [
    (1, "0"), (1, "-1"), (1, None), (1, "bad"),
    (1, "NaN"), (2, "-1"), (2, "Infinity"), (3, None), (4, None),
])
def test_invalid_parameters_are_rejected_before_writing(field, value):
    row = list(ROW)
    row[field] = value
    with pytest.raises((ValueError, DecimalException)):
        validate_parameters(row, TERMS, {"RUB": Decimal("1")})


def test_floating_parameters_may_omit_duration_and_convexity():
    terms = {ISIN: {**TERMS[ISIN], "coupon_type": "floating", "coupon_payments_per_year": 4}}
    assert validate_parameters((ISIN, "1000", "95", None, None), terms, {"RUB": Decimal("1")}) == (
        ISIN, Decimal("1000"), Decimal("95"), None, None,
    )
    terms[ISIN]["coupon_payments_per_year"] = None
    with pytest.raises(ValueError, match="число купонных выплат"):
        validate_parameters(ROW, terms, {"RUB": Decimal("1")})


def test_missing_currency_rate_rejects_only_the_instrument():
    with pytest.raises(ValueError, match="Нет курса RUB"):
        validate_parameters(ROW, TERMS, {})


@pytest.mark.parametrize("row", [
    ("INVALID", "Test", "RUB", "fixed", 2),
    (ISIN, "Test", "RUB", "bad", 2),
    (ISIN, "Test", "RUB", "fixed", 0),
    (ISIN, "Test", "RUB", "fixed", True),
])
def test_invalid_instrument_terms_are_rejected(row):
    with pytest.raises(ValueError):
        validate_instrument(row)


def test_generation_continues_after_one_issue_fails(monkeypatch, caplog):
    original = demo_market_data.issue_parameters
    issues = demo_market_data.MARKET_ISSUES[:3]

    def generate(issue, day, index):
        if issue.isin == issues[1].isin:
            raise ZeroDivisionError("invalid cash flows")
        return original(issue, day, index)

    monkeypatch.setattr(demo_market_data, "issue_parameters", generate)
    rows = demo_market_data.generate_parameters(issues, DAY, 1)
    assert [row[0] for row in rows] == [issues[0].isin, issues[2].isin]
    assert issues[1].isin in caplog.text and str(DAY) in caplog.text
    assert "invalid cash flows" in caplog.text


def test_all_generation_errors_produce_an_empty_set(monkeypatch, caplog):
    def fail(*args):
        raise ValueError("bad instrument")

    monkeypatch.setattr(demo_market_data, "issue_parameters", fail)
    assert demo_market_data.generate_parameters(demo_market_data.MARKET_ISSUES[:2], DAY, 1) == []
    assert "этап=генерация" in caplog.text


class RowConnection:
    """Транзакционная модель для проверки отката пакета перед повтором строк."""

    def __init__(self, rejected, error=psycopg.errors.CheckViolation):
        self.saved = []
        self.rejected = rejected
        self.error = error

    @contextmanager
    def transaction(self):
        before = self.saved.copy()
        try:
            yield
        except Exception:
            self.saved = before
            raise

    @contextmanager
    def cursor(self):
        yield self

    def executemany(self, query, rows):
        for row in rows:
            self.execute(query, row)

    def execute(self, query, row):
        if row[1] in self.rejected:
            raise self.error("rejected row")
        self.saved.append(row)


def test_failed_batch_is_rolled_back_before_per_row_retry(caplog):
    rows = [(1, ISIN, "1000"), (1, "RU000A000016", "0"), (1, "RU000A000032", "1000")]
    connection = RowConnection({"RU000A000016"})
    saved = write_instrument_rows(connection, "INSERT", rows, "параметры", DAY)
    assert saved == connection.saved == [rows[0], rows[2]]
    assert "RU000A000016" in caplog.text and str(DAY) in caplog.text


def test_all_row_errors_return_no_saved_records():
    connection = RowConnection({ISIN})
    assert write_instrument_rows(connection, "INSERT", [(1, ISIN, "0")], "параметры", DAY) == []
    assert connection.saved == []


@pytest.mark.parametrize("error", [psycopg.OperationalError, psycopg.InterfaceError, psycopg.ProgrammingError])
def test_common_database_errors_propagate_without_per_row_retry(error):
    connection = RowConnection({"RU000A000016"}, error)
    with pytest.raises(error):
        write_instrument_rows(connection, "INSERT", [(1, ISIN, "1000"), (1, "RU000A000016", "1000")], "параметры", DAY)
    assert connection.saved == []
