from datetime import date
from decimal import Decimal

from fastapi.testclient import TestClient
from psycopg import sql

from app import init_demo_db
from app.database import get_connection
from app.demo_market_data import MARKET_INSTRUMENTS, MARKET_ISSUES, MARKET_SNAPSHOTS
from app.main import app
from app.validators import is_valid_isin


def test_market_data_covers_valid_distinct_issues_and_complete_history():
    isins = {issue.isin for issue in MARKET_ISSUES}
    assert len(isins) == 60
    assert all(is_valid_isin(isin) for isin in isins)
    assert len({issue.name for issue in MARKET_ISSUES}) == 60
    assert {issue.currency for issue in MARKET_ISSUES} == {"RUB", "USD", "CNY", "EUR"}
    assert {issue.frequency for issue in MARKET_ISSUES} == {2, 4, 12}
    assert {issue.coupon_type for issue in MARKET_ISSUES} == {"fixed", "floating"}
    assert len(MARKET_SNAPSHOTS) == 20
    assert MARKET_SNAPSHOTS[0][0] == date(2026, 11, 9)
    assert MARKET_SNAPSHOTS[-1][0] == date(2026, 12, 4)
    for day, rates, parameters in MARKET_SNAPSHOTS:
        assert day.weekday() < 5
        assert len(parameters) == 60
        assert {row[0] for row in parameters} == isins
        assert {currency for currency, _ in rates} == {"RUB", "USD", "CNY", "EUR"}
        assert all(Decimal(rate) > 0 for _, rate in rates)
        for issue, row in zip(MARKET_ISSUES, parameters, strict=True):
            assert Decimal(row[1]) > 0
            assert Decimal("75") < Decimal(row[2]) < Decimal("125")
            if issue.coupon_type == "fixed":
                assert 0 < Decimal(row[3]) < Decimal((issue.maturity - day).days) / 365
                assert Decimal(row[4]) > 0
            else:
                assert row[3:] == (None, None)


def test_amortization_changes_outstanding_nominal_in_snapshots():
    amortizing = {issue.isin for issue in MARKET_ISSUES if issue.amortization_date}
    assert len(amortizing) == 4
    for day, _, parameters in MARKET_SNAPSHOTS:
        expected_nominal = Decimal("1000") if day < date(2026, 11, 23) else Decimal("800")
        assert all(
            Decimal(row[1]) == expected_nominal for row in parameters if row[0] in amortizing
        )


def test_every_market_issue_can_be_calculated_in_one_portfolio(postgres_schema):
    init_demo_db.initialize_demo_database()
    with TestClient(app) as client:
        response = client.post("/api/v1/calculations/dv01", json={
            "trades": [{"isin": isin, "quantity": 100} for isin, *_ in MARKET_INSTRUMENTS],
        })
    assert response.status_code == 200
    data = response.json()
    assert data["snapshot"]["as_of_date"] == "2026-12-04"
    assert data["status"] == "SUCCESS"
    assert len(data["results"]) == 60
    assert all(row["status"] == "SUCCESS" for row in data["results"])
    assert all(Decimal(row["position_value"]) > 0 for row in data["results"])
    assert all(Decimal(row["result_value"]) < 0 for row in data["results"])
    assert sum(Decimal(row["result_value"]) for row in data["results"]) == Decimal(data["total_value"])


def test_expansion_preserves_previously_loaded_records(postgres_schema, monkeypatch):
    tables = ("instruments", "snapshot_batches", "instrument_parameters", "fx_rates")
    with monkeypatch.context() as legacy:
        legacy.setattr(init_demo_db, "INSTRUMENTS", init_demo_db.INSTRUMENTS[:7])
        legacy.setattr(init_demo_db, "DEMO_DATE", init_demo_db.BASELINE_DATE)
        legacy.setattr(init_demo_db, "HISTORICAL_SNAPSHOTS", init_demo_db.HISTORICAL_SNAPSHOTS[:2])
        legacy.setattr(init_demo_db, "PARAMETERS", init_demo_db.BASELINE_PARAMETERS)
        legacy.setattr(init_demo_db, "FX_RATES", [("RUB", "1"), ("USD", "90")])
        init_demo_db.initialize_demo_database()
    with get_connection() as connection:
        original = {
            table: connection.execute(sql.SQL("SELECT * FROM {}").format(sql.Identifier(table))).fetchall()
            for table in tables
        }
    init_demo_db.initialize_demo_database()
    with get_connection() as connection:
        for table in tables:
            current = connection.execute(sql.SQL("SELECT * FROM {}").format(sql.Identifier(table))).fetchall()
            assert all(row in current for row in original[table])
        assert connection.execute("SELECT count(*) AS count FROM instruments").fetchone()["count"] == 67
        assert connection.execute("SELECT count(*) AS count FROM snapshot_batches").fetchone()["count"] == 23
