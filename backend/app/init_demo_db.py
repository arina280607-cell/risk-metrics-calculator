from datetime import date

from app.database import get_connection
from app.demo_market_data import MARKET_INSTRUMENTS, MARKET_SNAPSHOTS


# Все значения учебные, не являются данными рыночного источника.
BASELINE_DATE = date(2026, 10, 27)
DEMO_DATE = MARKET_SNAPSHOTS[-1][0]
INSTRUMENTS = [
    ("RU000A000008", "DEMO: фиксированный купон, RUB", "RUB", "fixed", 2),
    ("RU000A000016", "DEMO: плавающий купон, RUB", "RUB", "floating", 4),
    ("RU000A000024", "DEMO: инструмент без параметров", None, None, None),
    ("RU000A000032", "DEMO: фиксированный купон, USD", "USD", "fixed", 2),
    ("RU000A000040", "DEMO: короткая облигация с фиксированным купоном, RUB", "RUB", "fixed", 2),
    ("RU000A000057", "DEMO: отсутствует дюрация", "RUB", "fixed", 2),
    ("RU000A000065", "DEMO: отсутствует частота купона", "RUB", "floating", None),
    *MARKET_INSTRUMENTS,
]

FX_RATES = MARKET_SNAPSHOTS[-1][1]

# isin, nominal, dirty_quote_percent, modified_duration, convexity
BASELINE_PARAMETERS = [
    ("RU000A000008", "1000", "86.5798", "3.5255", "16.2622"),
    ("RU000A000016", "1000", "100.3000", None, None),
    ("RU000A000032", "1000", "94.7579", "2.6760", "8.7779"),
    ("RU000A000040", "1000", "101.7833", "0.8880", "1.2158"),
    ("RU000A000057", "1000", "86.5798", None, "16.2622"),
    ("RU000A000065", "1000", "100.3000", None, None),
]
PARAMETERS = [*BASELINE_PARAMETERS, *MARKET_SNAPSHOTS[-1][2]]

# Предыдущие даты: те же ISIN, но другие рыночные параметры и курсы.
# У RU000A000040 текущий номинал снижается 1200 → 1100 → 1000.
HISTORICAL_SNAPSHOTS = [
    (
        date(2026, 10, 23),
        [("RUB", "1"), ("USD", "88")],
        [
            ("RU000A000008", "1000", "86.1000", "3.5400", "16.4000"),
            ("RU000A000016", "1000", "100.1000", None, None),
            ("RU000A000032", "1000", "94.1000", "2.6900", "8.9000"),
            ("RU000A000040", "1200", "101.5000", "0.9000", "1.2400"),
        ],
    ),
    (
        date(2026, 10, 26),
        [("RUB", "1"), ("USD", "89")],
        [
            ("RU000A000008", "1000", "86.3000", "3.5300", "16.3000"),
            ("RU000A000016", "1000", "100.2000", None, None),
            ("RU000A000032", "1000", "94.4000", "2.6800", "8.8000"),
            ("RU000A000040", "1100", "101.6000", "0.8900", "1.2200"),
        ],
    ),
    (BASELINE_DATE, [("RUB", "1"), ("USD", "90")], BASELINE_PARAMETERS),
    *[
        (day, rates, [*BASELINE_PARAMETERS, *parameters])
        for day, rates, parameters in MARKET_SNAPSHOTS[:-1]
    ],
]


def initialize_demo_database() -> None:
    with get_connection() as connection:
        with connection.cursor() as cursor:
            cursor.executemany(
                """
                INSERT INTO instruments (
                    isin, name, currency, coupon_type, coupon_payments_per_year
                ) VALUES (%s, %s, %s, %s, %s)
                ON CONFLICT (isin) DO NOTHING
                """,
                INSTRUMENTS,
            )

        instruments = connection.execute(
            """
            SELECT isin, currency, coupon_type, coupon_payments_per_year
            FROM instruments
            WHERE isin = ANY(%s)
            """,
            ([isin for isin, *_ in INSTRUMENTS],),
        ).fetchall()
        expected = {
            isin: (currency, coupon_type, frequency)
            for isin, _, currency, coupon_type, frequency in INSTRUMENTS
        }
        for instrument in instruments:
            isin = instrument["isin"]
            attributes = (
                instrument["currency"],
                instrument["coupon_type"],
                instrument["coupon_payments_per_year"],
            )
            if attributes != expected.get(isin):
                raise ValueError(
                    f"{isin}: параметры выпуска в справочнике отличаются от учебных"
                )

        created = []
        snapshots = [*HISTORICAL_SNAPSHOTS, (DEMO_DATE, FX_RATES, PARAMETERS)]
        for as_of_date, rates, parameters in snapshots:
            snapshot = connection.execute(
                """
                INSERT INTO snapshot_batches (as_of_date, status)
                VALUES (%s, 'LOADING')
                ON CONFLICT (as_of_date) DO NOTHING
                RETURNING id
                """,
                (as_of_date,),
            ).fetchone()
            if snapshot is None:
                continue

            snapshot_id = snapshot["id"]
            with connection.cursor() as cursor:
                cursor.executemany(
                    """
                    INSERT INTO fx_rates (as_of_date, currency, rub_per_unit)
                    VALUES (%s, %s, %s)
                    ON CONFLICT (as_of_date, currency) DO NOTHING
                    """,
                    [(as_of_date, *rate) for rate in rates],
                )
                cursor.executemany(
                    """
                    INSERT INTO instrument_parameters (
                        snapshot_id, isin, nominal, dirty_quote_percent,
                        modified_duration, convexity
                    ) VALUES (%s, %s, %s, %s, %s, %s)
                    """,
                    [(snapshot_id, *row) for row in parameters],
                )

            missing_rate = connection.execute(
                """
                SELECT p.isin, i.currency
                FROM instrument_parameters p
                JOIN instruments i ON i.isin = p.isin
                JOIN snapshot_batches s ON s.id = p.snapshot_id
                LEFT JOIN fx_rates f
                    ON f.as_of_date = s.as_of_date AND f.currency = i.currency
                WHERE p.snapshot_id = %s AND f.currency IS NULL
                ORDER BY p.isin
                LIMIT 1
                """,
                (snapshot_id,),
            ).fetchone()
            if missing_rate is not None:
                raise ValueError(
                    f"{missing_rate['isin']}: нет курса {missing_rate['currency']} за {as_of_date}"
                )

            connection.execute(
                """
                UPDATE snapshot_batches
                SET status = 'PUBLISHED', published_at = CURRENT_TIMESTAMP
                WHERE id = %s
                """,
                (snapshot_id,),
            )
            created.append((snapshot_id, as_of_date, len(parameters)))

    for snapshot_id, as_of_date, count in created:
        print(f"Создан учебный набор {snapshot_id} за {as_of_date}: параметров {count}.")
    print(f"Добавлено наборов: {len(created)}. Существующие наборы не изменены.")


if __name__ == "__main__":
    initialize_demo_database()
