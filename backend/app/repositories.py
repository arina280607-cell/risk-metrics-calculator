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
) -> dict[str, dict]:
    """Один запрос на уникальные ISIN, включая инструменты без параметров."""
    if not isins:
        return {}

    rows = connection.execute(
        """
        SELECT
            i.isin,
            p.snapshot_id AS parameter_snapshot_id,
            i.currency,
            p.nominal,
            p.dirty_quote_percent,
            f.rub_per_unit AS fx_to_rub,
            p.modified_duration,
            p.convexity,
            i.coupon_type,
            i.coupon_payments_per_year
        FROM instruments i
        LEFT JOIN instrument_parameters p
            ON p.isin = i.isin AND p.snapshot_id = %s
        LEFT JOIN snapshot_batches s ON s.id = p.snapshot_id
        LEFT JOIN fx_rates f
            ON f.as_of_date = s.as_of_date AND f.currency = i.currency
        WHERE i.isin = ANY(%s)
        """,
        (snapshot_id, isins),
    ).fetchall()
    return {row["isin"]: row for row in rows}
