from pathlib import Path

import psycopg
import pytest
from psycopg import sql

from app.database import get_connection


MIGRATION = (
    Path(__file__).resolve().parents[1]
    / "migrations" / "001_move_instrument_attributes.sql"
)


@pytest.fixture
def legacy_database(postgres_schema):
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
            ALTER TABLE instruments
                DROP COLUMN currency,
                DROP COLUMN coupon_type,
                DROP COLUMN coupon_payments_per_year;
            ALTER TABLE instrument_parameters
                ADD COLUMN currency VARCHAR(3) NOT NULL,
                ADD COLUMN coupon_type TEXT NOT NULL
                    CHECK (coupon_type IN ('fixed', 'floating')),
                ADD COLUMN coupon_payments_per_year INTEGER
                    CHECK (coupon_payments_per_year > 0),
                ADD FOREIGN KEY (snapshot_id, currency)
                    REFERENCES fx_rates(snapshot_id, currency);

            INSERT INTO instruments VALUES
                ('RU000A000008', 'TEST fixed'),
                ('RU000A000024', 'TEST without parameters');
            INSERT INTO snapshot_batches (id, as_of_date, status, published_at)
            VALUES
                (1, '2026-10-26', 'PUBLISHED', CURRENT_TIMESTAMP),
                (2, '2026-10-27', 'PUBLISHED', CURRENT_TIMESTAMP);
            INSERT INTO fx_rates (snapshot_id, currency, rub_per_unit) VALUES
                (1, 'RUB', 1), (2, 'RUB', 1), (2, 'USD', 90);
            INSERT INTO instrument_parameters (
                snapshot_id, isin, nominal, dirty_quote_percent,
                modified_duration, convexity, currency, coupon_type,
                coupon_payments_per_year
            ) VALUES
                (1, 'RU000A000008', 1100, 94, 4.1, 21, 'RUB', 'fixed', 2),
                (2, 'RU000A000008', 1000, 95, 4, 20, 'RUB', 'fixed', 2);
            """
        )


def migrate():
    with get_connection() as connection:
        connection.autocommit = True
        connection.execute(MIGRATION.read_text(encoding="utf-8"))


def test_migration_moves_static_terms_and_preserves_history(legacy_database):
    migrate()
    with get_connection() as connection:
        instruments = connection.execute(
            "SELECT * FROM instruments ORDER BY isin"
        ).fetchall()
        assert instruments == [
            {
                "isin": "RU000A000008", "name": "TEST fixed", "currency": "RUB",
                "coupon_type": "fixed", "coupon_payments_per_year": 2,
            },
            {
                "isin": "RU000A000024", "name": "TEST without parameters",
                "currency": None, "coupon_type": None, "coupon_payments_per_year": None,
            },
        ]
        rows = connection.execute(
            "SELECT * FROM instrument_parameters ORDER BY snapshot_id"
        ).fetchall()
        assert len(rows) == 2
        assert [row["nominal"] for row in rows] == [1100, 1000]
        assert [row["dirty_quote_percent"] for row in rows] == [94, 95]
        assert all("currency" not in row and "coupon_type" not in row
                   and "coupon_payments_per_year" not in row for row in rows)
        # После переноса ограничение на неизвестный ISIN продолжает действовать.
        with pytest.raises(psycopg.errors.ForeignKeyViolation):
            with connection.transaction():
                connection.execute(
                    """
                    INSERT INTO instrument_parameters
                    VALUES (2, 'RU000A000073', 1000, 95, 4, 20)
                    """
                )


@pytest.mark.parametrize("field, value", [
    ("currency", "USD"),
    ("coupon_type", "floating"),
    ("coupon_payments_per_year", 4),
    ("coupon_payments_per_year", None),
])
def test_conflicting_terms_abort_migration_without_data_loss(legacy_database, field, value):
    with get_connection() as connection:
        connection.execute(
            sql.SQL("UPDATE instrument_parameters SET {} = %s WHERE snapshot_id = 2")
            .format(sql.Identifier(field)),
            (value,),
        )
        original = connection.execute(
            "SELECT * FROM instrument_parameters ORDER BY snapshot_id"
        ).fetchall()
    with pytest.raises(psycopg.errors.RaiseException, match="RU000A000008"):
        migrate()
    with get_connection() as connection:
        assert connection.execute(
            "SELECT * FROM instrument_parameters ORDER BY snapshot_id"
        ).fetchall() == original
        instrument = connection.execute("SELECT * FROM instruments LIMIT 1").fetchone()
        assert set(instrument) == {"isin", "name"}
