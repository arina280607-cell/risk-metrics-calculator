from datetime import date, timedelta
from decimal import Decimal

import psycopg
import pytest
from fastapi.testclient import TestClient

from app import init_demo_db, snapshot_loader
from app.database import get_connection
from app.main import app


ISINS = ("RU000A000008", "RU000A000016", "RU000A000032")
DAY = date(2026, 12, 9)


@pytest.fixture
def load_data(postgres_schema, monkeypatch):
    monkeypatch.setattr(init_demo_db, "INSTRUMENTS", [
        (isin, f"TEST {isin}", "RUB", "fixed", 2) for isin in ISINS
    ])
    monkeypatch.setattr(init_demo_db, "HISTORICAL_SNAPSHOTS", [])
    monkeypatch.setattr(init_demo_db, "DEMO_DATE", DAY)
    monkeypatch.setattr(init_demo_db, "FX_RATES", [("RUB", "1")])
    monkeypatch.setattr(init_demo_db, "PARAMETERS", [
        (isin, "1000", "95", "4", "20") for isin in ISINS
    ])


def saved_isins():
    with get_connection() as connection:
        return [row["isin"] for row in connection.execute(
            "SELECT isin FROM instrument_parameters ORDER BY isin"
        ).fetchall()]


@pytest.mark.parametrize("bad_count", [1, 2])
def test_invalid_isins_are_skipped_and_other_trades_are_calculated(load_data, monkeypatch, caplog, bad_count):
    rows = init_demo_db.PARAMETERS.copy()
    for index in range(bad_count):
        rows[index] = (ISINS[index], "0", "95", "4", "20")
    monkeypatch.setattr(init_demo_db, "PARAMETERS", rows)
    init_demo_db.initialize_demo_database()
    assert saved_isins() == list(ISINS[bad_count:])
    with get_connection() as connection:
        assert connection.execute("SELECT status FROM snapshot_batches").fetchone()["status"] == "PUBLISHED"
    for isin in ISINS[:bad_count]:
        assert isin in caplog.text
    assert str(DAY) in caplog.text and "Номинал" in caplog.text

    with TestClient(app) as client:
        data = client.post("/api/v1/calculations/dv01", json={
            "trades": [{"isin": isin, "quantity": 100} for isin in ISINS],
        }).json()
    assert data["status"] == "PARTIAL_SUCCESS"
    assert data["snapshot"]["as_of_date"] == str(DAY)
    assert Decimal(data["total_value"]) == Decimal("-37.9905") * (3 - bad_count)
    assert all(row["error"]["code"] == "PARAMETER_SNAPSHOT_NOT_FOUND"
               for row in data["results"][:bad_count])


def test_all_bad_rows_leave_no_empty_or_loading_snapshot(load_data, monkeypatch, caplog):
    monkeypatch.setattr(init_demo_db, "PARAMETERS", [(isin, "0", "95", "4", "20") for isin in ISINS])
    init_demo_db.initialize_demo_database()
    with get_connection() as connection:
        assert connection.execute("SELECT count(*) AS n FROM snapshot_batches").fetchone()["n"] == 0
        assert connection.execute("SELECT count(*) AS n FROM instrument_parameters").fetchone()["n"] == 0
        assert connection.execute("SELECT count(*) AS n FROM fx_rates").fetchone()["n"] == 0
    assert "Не осталось корректных облигаций" in caplog.text


def test_empty_day_does_not_prevent_loading_a_later_day(load_data, monkeypatch):
    monkeypatch.setattr(init_demo_db, "HISTORICAL_SNAPSHOTS", [
        (DAY - timedelta(days=1), [("RUB", "1")], [(ISINS[0], "0", "95", "4", "20")]),
    ])
    init_demo_db.initialize_demo_database()
    with get_connection() as connection:
        assert connection.execute("SELECT as_of_date FROM snapshot_batches").fetchall() == [{"as_of_date": DAY}]
    assert saved_isins() == list(ISINS)


def reject_parameter_rows(isin=None):
    with get_connection() as connection:
        connection.execute("""
            CREATE FUNCTION reject_parameter_row() RETURNS trigger AS $$
            BEGIN
                IF TG_ARGV[0] = '' OR NEW.isin = TG_ARGV[0] THEN
                    RAISE EXCEPTION 'Rejected test instrument' USING ERRCODE = '23514';
                END IF;
                RETURN NEW;
            END;
            $$ LANGUAGE plpgsql;
            """)
        connection.execute(psycopg.sql.SQL("""
            CREATE TRIGGER reject_parameter_row BEFORE INSERT ON instrument_parameters
            FOR EACH ROW EXECUTE FUNCTION reject_parameter_row({})
            """).format(psycopg.sql.Literal(isin or "")))


def test_savepoints_recover_after_a_real_sql_row_error(load_data, caplog):
    reject_parameter_rows(ISINS[1])
    init_demo_db.initialize_demo_database()
    assert saved_isins() == [ISINS[0], ISINS[2]]
    with get_connection() as connection:
        assert connection.execute("SELECT status FROM snapshot_batches").fetchone()["status"] == "PUBLISHED"
    assert ISINS[1] in caplog.text and "Rejected test instrument" in caplog.text


def test_all_sql_rows_rejected_do_not_publish_a_snapshot(load_data):
    reject_parameter_rows()
    init_demo_db.initialize_demo_database()
    with get_connection() as connection:
        assert connection.execute("SELECT count(*) AS n FROM snapshot_batches").fetchone()["n"] == 0
    assert saved_isins() == []


def test_missing_rate_skips_only_affected_currency(load_data, monkeypatch):
    monkeypatch.setattr(init_demo_db, "INSTRUMENTS", [
        (isin, f"TEST {isin}", "USD" if isin == ISINS[1] else "RUB", "fixed", 2)
        for isin in ISINS
    ])
    init_demo_db.initialize_demo_database()
    assert saved_isins() == [ISINS[0], ISINS[2]]


def test_loading_accepts_a_preceding_rate(load_data, monkeypatch):
    with get_connection() as connection:
        connection.execute(
            "INSERT INTO fx_rates (as_of_date, currency, rub_per_unit) VALUES (%s, 'RUB', 1)",
            (DAY - timedelta(days=1),),
        )
    monkeypatch.setattr(init_demo_db, "FX_RATES", [])
    init_demo_db.initialize_demo_database()
    assert saved_isins() == list(ISINS)


def test_connection_error_rolls_back_the_whole_load(load_data, monkeypatch):
    original = snapshot_loader.write_instrument_rows

    def fail(connection, query, rows, stage, as_of_date=None):
        if stage == "параметры":
            connection.execute(query, rows[0])
            raise psycopg.OperationalError("connection lost")
        return original(connection, query, rows, stage, as_of_date)

    monkeypatch.setattr(snapshot_loader, "write_instrument_rows", fail)
    with pytest.raises(psycopg.OperationalError):
        init_demo_db.initialize_demo_database()
    with get_connection() as connection:
        for table in ("instruments", "snapshot_batches", "instrument_parameters", "fx_rates"):
            assert connection.execute(f"SELECT count(*) AS n FROM {table}").fetchone()["n"] == 0


def test_bad_row_does_not_fall_back_to_old_instrument_parameters(load_data, monkeypatch):
    init_demo_db.initialize_demo_database()
    monkeypatch.setattr(init_demo_db, "DEMO_DATE", DAY + timedelta(days=1))
    monkeypatch.setattr(init_demo_db, "PARAMETERS", [
        (ISINS[0], "0", "95", "4", "20"),
        *init_demo_db.PARAMETERS[1:],
    ])
    init_demo_db.initialize_demo_database()
    with TestClient(app) as client:
        data = client.post("/api/v1/calculations/dv01", json={
            "trades": [{"isin": isin, "quantity": 100} for isin in ISINS],
        }).json()
    assert data["snapshot"]["as_of_date"] == str(DAY + timedelta(days=1))
    assert data["results"][0]["error"]["code"] == "PARAMETER_SNAPSHOT_NOT_FOUND"
    assert data["status"] == "PARTIAL_SUCCESS"
