from datetime import date

from psycopg import Connection


def get_latest_snapshot(connection: Connection) -> dict | None:
    return connection.execute(
        """
        SELECT id, as_of_date, published_at
        FROM snapshot_batches
        WHERE status = 'PUBLISHED'
        ORDER BY as_of_date DESC, id DESC
        LIMIT 1
        """
    ).fetchone()


def get_instrument_parameters_batch(
    connection: Connection,
    snapshot_id: int | None,
    isins: list[str],
    *,
    snapshot_date: date | None,
) -> dict[str, dict]:
    """Параметры снапшота и курсы на его дату либо ближайшую более раннюю."""
    if not isins:
        return {}

    rows = connection.execute(
        """
        WITH latest_fx AS (
            SELECT DISTINCT ON (currency) currency, rub_per_unit, as_of_date
            FROM fx_rates
            WHERE as_of_date <= %s
            ORDER BY currency, as_of_date DESC
        )
        SELECT
            i.isin,
            p.snapshot_id AS parameter_snapshot_id,
            i.currency,
            p.nominal,
            p.dirty_quote_percent,
            f.rub_per_unit AS fx_to_rub,
            f.as_of_date AS fx_as_of_date,
            p.modified_duration,
            p.convexity,
            i.coupon_type,
            i.coupon_payments_per_year
        FROM instruments i
        LEFT JOIN instrument_parameters p
            ON p.isin = i.isin AND p.snapshot_id = %s
        LEFT JOIN latest_fx f ON f.currency = i.currency
        WHERE i.isin = ANY(%s)
        """,
        (snapshot_date, snapshot_id, isins),
    ).fetchall()
    return {row["isin"]: row for row in rows}
