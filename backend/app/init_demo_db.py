from datetime import date

from app.database import get_connection
from app.demo_market_data import MARKET_INSTRUMENTS, MARKET_SNAPSHOTS
from app.snapshot_loader import load_instruments, load_snapshot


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
    created = []
    with get_connection() as connection, connection.transaction():
        instruments = load_instruments(connection, INSTRUMENTS)
        snapshots = [*HISTORICAL_SNAPSHOTS, (DEMO_DATE, FX_RATES, PARAMETERS)]
        for as_of_date, rates, parameters in snapshots:
            result = load_snapshot(connection, as_of_date, rates, parameters, instruments)
            if result is not None:
                snapshot_id, count = result
                created.append((snapshot_id, as_of_date, count))

    for snapshot_id, as_of_date, count in created:
        print(f"Создан учебный набор {snapshot_id} за {as_of_date}: параметров {count}.")
    print(f"Добавлено наборов: {len(created)}. Существующие наборы не изменены.")


if __name__ == "__main__":
    initialize_demo_database()
