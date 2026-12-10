from datetime import date
from decimal import Decimal
from pathlib import Path

import psycopg
import pytest

from app.database import get_connection


MIGRATION = (
    Path(__file__).resolve().parents[1]
    / "migrations" / "002_fx_rates_by_date.sql"
)


@pytest.fixture
def snapshot_linked_rates(postgres_schema):
    with get_connection() as connection:
        connection.execute(
            """
            DROP TABLE fx_rates;
            CREATE TABLE fx_rates (
                snapshot_id BIGINT NOT NULL REFERENCES snapshot_batches(id),
                currency VARCHAR(3) NOT NULL,
                rub_per_unit NUMERIC NOT NULL CHECK (rub_per_unit > 0),
                PRIMARY KEY (snapshot_id, currency)
            );
            INSERT INTO snapshot_batches (id, as_of_date, status, published_at)
            VALUES (17, '2026-12-01', 'PUBLISHED', CURRENT_TIMESTAMP),
                   (23, '2026-12-02', 'PUBLISHED', CURRENT_TIMESTAMP);
            INSERT INTO instruments VALUES
                ('RU000A000008', 'Test', 'RUB', 'fixed', 2);
            INSERT INTO instrument_parameters VALUES
                (17, 'RU000A000008', 1000, 95, 4, 20);
            INSERT INTO fx_rates (snapshot_id, currency, rub_per_unit) VALUES
                (17, 'RUB', 1), (17, 'USD', 90.123456789),
                (23, 'RUB', 1), (23, 'USD', 91.987654321);
            """
        )


def migrate():
    with get_connection() as connection:
        connection.autocommit = True
        connection.execute(MIGRATION.read_text(encoding="utf-8"))


def test_fx_migration_preserves_dates_values_and_other_tables(snapshot_linked_rates):
    with get_connection() as connection:
        original = {
            table: connection.execute(f"SELECT * FROM {table}").fetchall()
            for table in ("instruments", "instrument_parameters", "snapshot_batches")
        }
    migrate()
    with get_connection() as connection:
        rows = connection.execute(
            "SELECT * FROM fx_rates ORDER BY as_of_date, currency"
        ).fetchall()
        assert rows == [
            {"as_of_date": date(2026, 12, 1), "currency": "RUB", "rub_per_unit": Decimal("1")},
            {"as_of_date": date(2026, 12, 1), "currency": "USD", "rub_per_unit": Decimal("90.123456789")},
            {"as_of_date": date(2026, 12, 2), "currency": "RUB", "rub_per_unit": Decimal("1")},
            {"as_of_date": date(2026, 12, 2), "currency": "USD", "rub_per_unit": Decimal("91.987654321")},
        ]
        for table, records in original.items():
            assert connection.execute(f"SELECT * FROM {table}").fetchall() == records

        # У курсов нет внешнего ключа: дата допустима без какого-либо снапшота.
        connection.execute("INSERT INTO fx_rates (as_of_date, currency, rub_per_unit) VALUES ('2026-12-03', 'USD', 92)")
        connection.execute("DELETE FROM snapshot_batches WHERE id = 23")
        assert connection.execute(
            "SELECT count(*) AS count FROM fx_rates WHERE as_of_date = '2026-12-02'"
        ).fetchone()["count"] == 2
        with pytest.raises(psycopg.errors.UniqueViolation):
            with connection.transaction():
                connection.execute("INSERT INTO fx_rates (as_of_date, currency, rub_per_unit) VALUES ('2026-12-01', 'USD', 100)")
        with pytest.raises(psycopg.errors.CheckViolation):
            with connection.transaction():
                connection.execute("INSERT INTO fx_rates (as_of_date, currency, rub_per_unit) VALUES ('2026-12-03', 'EUR', 0)")


def test_unresolvable_date_rolls_back_migration(snapshot_linked_rates):
    with get_connection() as connection:
        connection.execute("ALTER TABLE fx_rates DROP CONSTRAINT fx_rates_snapshot_id_fkey")
        connection.execute("INSERT INTO fx_rates (snapshot_id, currency, rub_per_unit) VALUES (999, 'USD', 90)")
        original = connection.execute(
            "SELECT * FROM fx_rates ORDER BY snapshot_id, currency"
        ).fetchall()
    with pytest.raises(psycopg.errors.NotNullViolation):
        migrate()
    with get_connection() as connection:
        assert connection.execute(
            "SELECT * FROM fx_rates ORDER BY snapshot_id, currency"
        ).fetchall() == original


def test_fresh_schema_has_independent_date_rates(postgres_schema):
    with get_connection() as connection:
        connection.execute("INSERT INTO fx_rates (as_of_date, currency, rub_per_unit) VALUES ('2026-12-03', 'USD', 92)")
        row = connection.execute("SELECT * FROM fx_rates").fetchone()
        assert row["as_of_date"] == date(2026, 12, 3)
        assert "snapshot_id" not in row
