from datetime import timedelta
from decimal import Decimal

import psycopg
import pytest
from fastapi.testclient import TestClient

from app import init_demo_db
from app.database import get_connection
from app.main import app


URL = "/api/v1/calculations/dv01"


@pytest.fixture
def demo_client(postgres_schema):
    init_demo_db.initialize_demo_database()
    with TestClient(app) as client:
        yield client


@pytest.mark.parametrize(
    "isin, position, result",
    [
        ("RU000A000008", "86579.8", "-30.5166685998822"),
        ("RU000A000016", "100300", "-2.5075"),
        ("RU000A000032", "8528211", "-2281.7749646833155"),
        ("RU000A000040", "101783.3", "-9.0377382993193"),
    ],
)
def test_demo_calculations(demo_client, isin, position, result):
    response = demo_client.post(URL, json={"trades": [{"isin": isin, "quantity": 100}]})
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "SUCCESS"
    assert Decimal(data["results"][0]["position_value"]) == Decimal(position)
    assert Decimal(data["total_value"]) == Decimal(result)
    assert data["snapshot"]["as_of_date"] == str(init_demo_db.DEMO_DATE)
    assert data["snapshot"]["published_at"] is not None


@pytest.mark.parametrize(
    "isin, code",
    [
        ("RU000A000024", "PARAMETER_SNAPSHOT_NOT_FOUND"),
        ("RU000A000057", "PARAMETER_SNAPSHOT_NOT_FOUND"),
        ("RU000A000065", "PARAMETER_SNAPSHOT_NOT_FOUND"),
        ("RU000A000073", "INSTRUMENT_NOT_FOUND"),
    ],
)
def test_demo_data_errors(demo_client, isin, code):
    response = demo_client.post(
        URL,
        json={"trades": [
            {"isin": isin, "quantity": 100},
            {"isin": "RU000A000008", "quantity": 100},
        ]},
    )
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "PARTIAL_SUCCESS"
    assert data["results"][0]["error"]["code"] == code
    assert Decimal(data["total_value"]) == Decimal("-30.5166685998822")


def test_demo_can_be_loaded_twice(demo_client):
    with get_connection() as connection:
        original = connection.execute(
            "SELECT * FROM snapshot_batches ORDER BY as_of_date"
        ).fetchall()
    init_demo_db.initialize_demo_database()
    with get_connection() as connection:
        snapshots = connection.execute(
            "SELECT * FROM snapshot_batches ORDER BY as_of_date"
        ).fetchall()
        assert snapshots == original
        assert len(snapshots) == 23
        for table, count in [
            ("instruments", 67), ("fx_rates", 86), ("instrument_parameters", 1292)
        ]:
            row = connection.execute(
                psycopg.sql.SQL("SELECT count(*) AS count FROM {}").format(
                    psycopg.sql.Identifier(table)
                )
            ).fetchone()
            assert row["count"] == count


def test_failed_demo_load_rolls_back(postgres_schema, monkeypatch):
    monkeypatch.setattr(init_demo_db, "FX_RATES", [("RUB", "1"), ("USD", "0")])
    with pytest.raises(ValueError, match="Некорректный валютный курс USD"):
        init_demo_db.initialize_demo_database()

    with get_connection() as connection:
        assert connection.execute("SELECT count(*) AS count FROM snapshot_batches").fetchone()["count"] == 0
        assert connection.execute("SELECT count(*) AS count FROM instruments").fetchone()["count"] == 0
        assert connection.execute("SELECT count(*) AS count FROM instrument_parameters").fetchone()["count"] == 0
        assert connection.execute("SELECT count(*) AS count FROM fx_rates").fetchone()["count"] == 0


def test_latest_currency_rate_is_returned_with_its_date(demo_client):
    with get_connection() as connection:
        connection.execute(
            """
            INSERT INTO snapshot_batches (id, as_of_date, status, published_at)
            VALUES (100, %s, 'PUBLISHED', CURRENT_TIMESTAMP)
            """,
            (init_demo_db.DEMO_DATE + timedelta(days=3),),
        )
        connection.execute(
            "INSERT INTO fx_rates (as_of_date, currency, rub_per_unit) VALUES (%s, 'USD', 100)",
            (init_demo_db.DEMO_DATE + timedelta(days=3),),
        )
        connection.execute(
            """
            INSERT INTO instrument_parameters
            SELECT 100, isin, nominal, dirty_quote_percent,
                   modified_duration, convexity
            FROM instrument_parameters p
            JOIN snapshot_batches s ON s.id = p.snapshot_id
            WHERE p.isin = 'RU000A000032' AND s.as_of_date = %s
            """,
            (init_demo_db.DEMO_DATE,),
        )
    response = demo_client.post(
        URL, json={"trades": [{"isin": "RU000A000032", "quantity": 100}]}
    )
    assert response.status_code == 200
    data = response.json()
    assert data["snapshot"]["id"] == 100
    assert Decimal(data["results"][0]["position_value"]) == Decimal("9475790")
    assert data["results"][0]["currency"] == "USD"
    assert data["results"][0]["fx_to_rub"] == "100"
    assert data["results"][0]["fx_as_of_date"] == str(init_demo_db.DEMO_DATE + timedelta(days=3))


def test_static_terms_are_shared_while_nominal_and_market_data_change(demo_client):
    with get_connection() as connection:
        rows = connection.execute(
            """
            SELECT s.as_of_date, i.currency, i.coupon_type,
                   i.coupon_payments_per_year, p.nominal, p.dirty_quote_percent,
                   p.modified_duration, p.convexity
            FROM instrument_parameters p
            JOIN instruments i ON i.isin = p.isin
            JOIN snapshot_batches s ON s.id = p.snapshot_id
            WHERE p.isin = 'RU000A000040' AND s.as_of_date <= %s
            ORDER BY s.as_of_date
            """,
            (init_demo_db.BASELINE_DATE,),
        ).fetchall()
    assert [str(row["as_of_date"]) for row in rows] == [
        "2026-10-23", "2026-10-26", "2026-10-27"
    ]
    assert [row["nominal"] for row in rows] == [
        Decimal("1200"), Decimal("1100"), Decimal("1000")
    ]
    assert all(
        (row["currency"], row["coupon_type"], row["coupon_payments_per_year"])
        == ("RUB", "fixed", 2)
        for row in rows
    )
    assert len({row["dirty_quote_percent"] for row in rows}) == 3
    assert len({row["modified_duration"] for row in rows}) == 3
    assert len({row["convexity"] for row in rows}) == 3


def test_loading_new_snapshot_does_not_update_instrument_terms(demo_client, monkeypatch):
    with get_connection() as connection:
        original = connection.execute("SELECT * FROM instruments ORDER BY isin").fetchall()
        # Любой UPDATE справочника при добавлении снэпшота должен сломать тест.
        connection.execute(
            """
            CREATE FUNCTION reject_instrument_update() RETURNS trigger AS $$
            BEGIN
                RAISE EXCEPTION 'Instrument terms must not be updated';
            END;
            $$ LANGUAGE plpgsql;
            CREATE TRIGGER reject_update BEFORE UPDATE ON instruments
            FOR EACH ROW EXECUTE FUNCTION reject_instrument_update();
            """
        )
    monkeypatch.setattr(init_demo_db, "DEMO_DATE", init_demo_db.DEMO_DATE + timedelta(days=3))
    init_demo_db.initialize_demo_database()
    with get_connection() as connection:
        assert connection.execute("SELECT * FROM instruments ORDER BY isin").fetchall() == original
        assert connection.execute("SELECT count(*) AS count FROM snapshot_batches").fetchone()["count"] == 24


def test_conflicting_instrument_terms_are_not_overwritten(demo_client, monkeypatch, caplog):
    with get_connection() as connection:
        connection.execute(
            "UPDATE instruments SET coupon_payments_per_year = 12 WHERE isin = 'RU000A000016'"
        )
    monkeypatch.setattr(init_demo_db, "DEMO_DATE", init_demo_db.DEMO_DATE + timedelta(days=3))
    init_demo_db.initialize_demo_database()
    with get_connection() as connection:
        row = connection.execute(
            "SELECT coupon_payments_per_year FROM instruments WHERE isin = 'RU000A000016'"
        ).fetchone()
        assert row["coupon_payments_per_year"] == 12
        assert connection.execute("SELECT count(*) AS count FROM snapshot_batches").fetchone()["count"] == 24
        assert connection.execute(
            "SELECT count(*) AS count FROM instrument_parameters p "
            "JOIN snapshot_batches s ON s.id = p.snapshot_id "
            "WHERE s.as_of_date = %s AND p.isin = 'RU000A000016'",
            (init_demo_db.DEMO_DATE,),
        ).fetchone()["count"] == 0
    assert "RU000A000016" in caplog.text
    assert "Параметры выпуска отличаются" in caplog.text


def test_missing_fx_is_reported_as_missing_parameter(demo_client):
    with get_connection() as connection:
        connection.execute(
            """
            DELETE FROM fx_rates
            WHERE currency = 'USD'
            """,
        )
    data = demo_client.post(
        URL, json={"trades": [{"isin": "RU000A000032", "quantity": 100}]}
    ).json()
    assert data["status"] == "ERROR"
    assert data["results"][0]["error"]["code"] == "MISSING_INSTRUMENT_PARAMETERS"
    assert "fx_to_rub" in data["results"][0]["error"]["message"]


def test_rates_can_be_added_without_creating_a_snapshot(demo_client):
    with get_connection() as connection:
        connection.execute(
            "INSERT INTO fx_rates (as_of_date, currency, rub_per_unit) VALUES (%s, 'USD', 120)",
            (init_demo_db.DEMO_DATE + timedelta(days=1),),
        )
        assert connection.execute(
            "SELECT count(*) AS count FROM snapshot_batches"
        ).fetchone()["count"] == 23

    data = demo_client.post(
        URL, json={"trades": [{"isin": "RU000A000032", "quantity": 100}]}
    ).json()
    assert data["snapshot"]["as_of_date"] == str(init_demo_db.DEMO_DATE)
    # Курс новее выбранного снапшота сохраняется, но не используется в его расчёте.
    assert Decimal(data["results"][0]["position_value"]) == Decimal("8528211")
    assert Decimal(data["results"][0]["fx_to_rub"]) == Decimal("90")
    assert data["results"][0]["fx_as_of_date"] == str(init_demo_db.DEMO_DATE)


def test_previous_rate_is_used_when_no_update_arrived(demo_client):
    with get_connection() as connection:
        connection.execute(
            "DELETE FROM fx_rates WHERE as_of_date = %s AND currency = 'USD'",
            (init_demo_db.DEMO_DATE,),
        )
        expected = connection.execute(
            "SELECT as_of_date, rub_per_unit FROM fx_rates WHERE currency = 'USD' "
            "ORDER BY as_of_date DESC LIMIT 1"
        ).fetchone()
    data = demo_client.post(
        URL, json={"trades": [{"isin": "RU000A000032", "quantity": 100}]}
    ).json()
    assert data["status"] == "SUCCESS"
    assert data["results"][0]["fx_as_of_date"] == str(expected["as_of_date"])
    assert Decimal(data["results"][0]["fx_to_rub"]) == expected["rub_per_unit"]
    assert Decimal(data["results"][0]["position_value"]) == Decimal("94757.9") * expected["rub_per_unit"]


def test_each_currency_uses_snapshot_or_nearest_preceding_rate(demo_client):
    snapshot_date = init_demo_db.DEMO_DATE
    rates = [
        (snapshot_date, "USD", "101"),
        (snapshot_date - timedelta(days=1), "USD", "100"),
        (snapshot_date - timedelta(days=1), "EUR", "110"),
        (snapshot_date - timedelta(days=3), "EUR", "109"),
        (snapshot_date - timedelta(days=2), "CNY", "13"),
        (snapshot_date, "RUB", "1"),
        (snapshot_date + timedelta(days=1), "USD", "999"),
        (snapshot_date + timedelta(days=1), "EUR", "999"),
    ]
    with get_connection() as connection:
        connection.execute("DELETE FROM fx_rates")
        connection.cursor().executemany(
            "INSERT INTO fx_rates (as_of_date, currency, rub_per_unit) VALUES (%s, %s, %s)",
            rates,
        )
    isins = ["RU000A000032"] + [
        next(isin for isin, _, cur, *_ in init_demo_db.INSTRUMENTS if cur == currency)
        for currency in ("EUR", "CNY", "RUB")
    ]
    data = demo_client.post(URL, json={
        "trades": [{"isin": isin, "quantity": 100} for isin in isins],
    }).json()
    assert data["status"] == "SUCCESS"
    assert data["snapshot"]["as_of_date"] == str(init_demo_db.DEMO_DATE)
    expected = {
        "USD": ("101", snapshot_date),
        "EUR": ("110", snapshot_date - timedelta(days=1)),
        "CNY": ("13", snapshot_date - timedelta(days=2)),
        "RUB": ("1", init_demo_db.DEMO_DATE),
    }
    for row in data["results"]:
        rate, day = expected[row["currency"]]
        assert Decimal(row["fx_to_rub"]) == Decimal(rate)
        assert row["fx_as_of_date"] == str(day)


def test_only_rates_after_snapshot_are_treated_as_missing(demo_client):
    with get_connection() as connection:
        connection.execute("DELETE FROM fx_rates WHERE currency = 'USD'")
        connection.execute(
            "INSERT INTO fx_rates (as_of_date, currency, rub_per_unit) VALUES (%s, 'USD', 999)",
            (init_demo_db.DEMO_DATE + timedelta(days=1),),
        )
    data = demo_client.post(
        URL, json={"trades": [{"isin": "RU000A000032", "quantity": 100}]}
    ).json()
    assert data["status"] == "ERROR"
    assert data["results"][0]["error"]["code"] == "MISSING_INSTRUMENT_PARAMETERS"


def test_existing_independent_rates_are_not_overwritten(demo_client, monkeypatch):
    new_date = init_demo_db.DEMO_DATE + timedelta(days=1)
    with get_connection() as connection:
        connection.execute("INSERT INTO fx_rates (as_of_date, currency, rub_per_unit) VALUES (%s, 'USD', 105)", (new_date,))
    monkeypatch.setattr(init_demo_db, "DEMO_DATE", new_date)
    init_demo_db.initialize_demo_database()
    with get_connection() as connection:
        assert connection.execute(
            "SELECT rub_per_unit FROM fx_rates WHERE as_of_date = %s AND currency = 'USD'",
            (new_date,),
        ).fetchone()["rub_per_unit"] == Decimal("105")
