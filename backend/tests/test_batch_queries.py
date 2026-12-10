from contextlib import contextmanager
from datetime import date, datetime, timezone
from decimal import Decimal
from unittest.mock import MagicMock

import pytest
from psycopg import IsolationLevel

from app import services
from app.schemas import CalculationRequest


FIXED = "RU000A000008"
FLOATING = "RU000A000016"
NO_PARAMETERS = "RU000A000024"
NO_FX = "RU000A000032"
UNKNOWN = "RU000A000073"
SNAPSHOT = {
    "id": 17,
    "as_of_date": date(2026, 12, 4),
    "published_at": datetime(2026, 12, 5, tzinfo=timezone.utc),
}


def parameters(isin, **changes):
    return {
        "isin": isin,
        "parameter_snapshot_id": 17,
        "currency": "RUB",
        "nominal": Decimal("1000"),
        "dirty_quote_percent": Decimal("95"),
        "fx_to_rub": Decimal("1"),
        "fx_as_of_date": date(2026, 12, 3),
        "modified_duration": Decimal("4"),
        "convexity": Decimal("20"),
        "coupon_type": "fixed",
        "coupon_payments_per_year": 2,
        **changes,
    }


def database(monkeypatch, rows, snapshot=SNAPSHOT):
    connection = MagicMock()
    snapshot_cursor = MagicMock()
    snapshot_cursor.fetchone.return_value = snapshot
    batch_cursor = MagicMock()
    batch_cursor.fetchall.return_value = rows
    connection.execute.side_effect = [snapshot_cursor, batch_cursor]

    @contextmanager
    def connect():
        yield connection

    monkeypatch.setattr(services, "get_connection", connect)
    return connection


@pytest.mark.parametrize("count", [1, 100, 1000])
def test_two_queries_for_any_number_of_duplicate_isins(monkeypatch, count):
    connection = database(monkeypatch, [parameters(FIXED)])
    data = services.process_calculation(CalculationRequest(
        trades=[{"isin": FIXED, "quantity": 100}] * count,
    ))
    assert data.status == "SUCCESS"
    assert len(data.results) == count
    assert data.total_value == Decimal("-37.9905") * count
    assert connection.execute.call_count == 2
    # Только один ISIN в параметрах единственного пакетного запроса.
    assert connection.execute.call_args.args[1] == (SNAPSHOT["as_of_date"], 17, [FIXED])
    assert data.results[0].currency == "RUB"
    assert data.results[0].fx_to_rub == Decimal("1")
    assert data.results[0].fx_as_of_date == date(2026, 12, 3)
    assert connection.isolation_level == IsolationLevel.REPEATABLE_READ
    assert connection.read_only is True


def test_batch_preserves_order_errors_and_independent_quantities(monkeypatch):
    connection = database(monkeypatch, [
        parameters(NO_PARAMETERS, parameter_snapshot_id=None),
        parameters(FLOATING, coupon_type="floating", coupon_payments_per_year=4),
        parameters(FIXED),
        parameters(NO_FX, currency="USD", fx_to_rub=None),
    ])
    data = services.process_calculation(CalculationRequest(trades=[
        {"isin": FIXED, "quantity": 100},
        {"isin": "invalid", "quantity": 100},
        {"isin": UNKNOWN, "quantity": 100},
        {"isin": FLOATING, "quantity": 100},
        {"isin": NO_PARAMETERS, "quantity": 100},
        {"isin": FIXED, "quantity": -100},
        {"isin": NO_FX, "quantity": 100},
        None,
    ]))
    assert connection.execute.call_count == 2
    assert connection.execute.call_args.args[1] == (
        SNAPSHOT["as_of_date"], 17, sorted([FIXED, FLOATING, NO_PARAMETERS, NO_FX, UNKNOWN]),
    )
    assert [row.index for row in data.results] == list(range(8))
    assert [row.status for row in data.results] == [
        "SUCCESS", "ERROR", "ERROR", "SUCCESS", "ERROR", "SUCCESS", "ERROR", "ERROR",
    ]
    assert [row.error.code for row in data.results if row.status == "ERROR"] == [
        "VALIDATION_ERROR", "INSTRUMENT_NOT_FOUND", "PARAMETER_SNAPSHOT_NOT_FOUND",
        "MISSING_INSTRUMENT_PARAMETERS", "VALIDATION_ERROR",
    ]
    assert data.results[0].result_value == -data.results[5].result_value
    assert data.total_value == Decimal("-2.375")
    assert data.status == "PARTIAL_SUCCESS"
    assert data.snapshot.id == 17


def test_all_invalid_trades_do_not_query_instrument_parameters(monkeypatch):
    connection = database(monkeypatch, [])
    data = services.process_calculation(CalculationRequest(trades=[None, {}]))
    assert connection.execute.call_count == 1
    assert data.status == "ERROR"
    assert all(row.error.code == "VALIDATION_ERROR" for row in data.results)
    assert data.snapshot.id == 17


def test_no_snapshot_still_distinguishes_existing_and_unknown_isins(monkeypatch):
    connection = database(monkeypatch, [parameters(FIXED, parameter_snapshot_id=None)], snapshot=None)
    data = services.process_calculation(CalculationRequest(trades=[
        {"isin": FIXED, "quantity": 100},
        {"isin": UNKNOWN, "quantity": 100},
    ]))
    assert connection.execute.call_count == 2
    assert connection.execute.call_args.args[1] == (None, None, [FIXED, UNKNOWN])
    assert data.snapshot is None
    assert [row.error.code for row in data.results] == [
        "PARAMETER_SNAPSHOT_NOT_FOUND", "INSTRUMENT_NOT_FOUND",
    ]


def test_fx_metadata_is_serialized_with_its_own_date(monkeypatch):
    database(monkeypatch, [parameters(FIXED, currency="USD", fx_to_rub=Decimal("92.123456789"))])
    data = services.process_calculation(CalculationRequest(trades=[
        {"isin": FIXED, "quantity": 100},
    ])).model_dump(mode="json")
    assert data["snapshot"]["as_of_date"] == "2026-12-04"
    assert data["results"][0]["currency"] == "USD"
    assert data["results"][0]["fx_to_rub"] == "92.123456789"
    assert data["results"][0]["fx_as_of_date"] == "2026-12-03"


def test_missing_fx_date_is_an_individual_trade_error(monkeypatch):
    database(monkeypatch, [parameters(FIXED), parameters(FLOATING, fx_as_of_date=None)])
    data = services.process_calculation(CalculationRequest(trades=[
        {"isin": FIXED, "quantity": 100},
        {"isin": FLOATING, "quantity": 100},
    ]))
    assert data.status == "PARTIAL_SUCCESS"
    assert data.results[1].error.code == "MISSING_INSTRUMENT_PARAMETERS"


@pytest.mark.parametrize("snapshot_date", [date(2026, 10, 27), date(2026, 12, 4)])
def test_fx_cutoff_is_the_selected_snapshot_date(monkeypatch, snapshot_date):
    connection = database(
        monkeypatch, [parameters(FIXED, fx_as_of_date=snapshot_date)],
        snapshot={**SNAPSHOT, "as_of_date": snapshot_date},
    )
    data = services.process_calculation(CalculationRequest(trades=[
        {"isin": FIXED, "quantity": 100},
    ]))
    assert connection.execute.call_args.args[1] == (snapshot_date, 17, [FIXED])
    assert data.snapshot.as_of_date == snapshot_date
    assert data.results[0].fx_as_of_date == snapshot_date
