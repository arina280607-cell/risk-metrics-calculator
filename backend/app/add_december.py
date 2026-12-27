"""Учебные снапшоты за 26 и 27 декабря 2026. Запуск: python -m app.add_december."""
from datetime import date

from app.database import get_connection
from app.demo_market_data import (
    ISSUERS, MARKET_DATES, MARKET_ISSUES, DemoIssue, generate_parameters, make_isin,
)
from app.init_demo_db import BASELINE_PARAMETERS, INSTRUMENTS
from app.snapshot_loader import load_instruments, load_snapshot


DAYS = (date(2026, 12, 26), date(2026, 12, 27))

# По два обычных рублёвых выпуска на каждого учебного эмитента.
EXTRA = [
    DemoIssue(
        isin=make_isin(2001 + 2 * index + series),
        name=f"{name} БО-0{4 + series} {year}",
        currency="RUB", coupon_type="fixed", frequency=2,
        coupon_rate=0.14 + spread + series * 0.01,
        credit_spread=spread,
        maturity=date(year, 11, 23), amortization_date=None,
    )
    for index, (name, _, spread) in enumerate(ISSUERS)
    for series, year in enumerate((2029, 2032))
]


def main():
    issues = [*MARKET_ISSUES, *EXTRA]
    extra_rows = [(i.isin, i.name, i.currency, i.coupon_type, i.frequency) for i in EXTRA]
    # Сохраняем четыре рабочих примера. Для ошибочных ISIN параметров по-прежнему нет.
    examples = [row for row in BASELINE_PARAMETERS if row[0] in {
        "RU000A000008", "RU000A000016", "RU000A000032", "RU000A000040",
    }]
    created = []
    with get_connection() as connection:
        instruments = load_instruments(connection, [*INSTRUMENTS, *extra_rows])
        for index, day in enumerate(DAYS, start=len(MARKET_DATES)):
            parameters = examples + generate_parameters(issues, day, index)
            # Курсы загружает cbr. Пустой список оставляет fx_rates без изменений.
            result = load_snapshot(connection, day, [], parameters, instruments)
            if result is None:
                existing = connection.execute(
                    "SELECT status FROM snapshot_batches WHERE as_of_date = %s", (day,)
                ).fetchone()
                if existing and existing["status"] == "PUBLISHED":
                    print(f"{day}: уже опубликован, пропускаем.")
                    continue
            if not result or result[1] != len(issues) + len(examples):
                raise RuntimeError(f"{day}: неполный набор. Проверьте курсы и параметры.")
            created.append((day, result[1]))

    for day, count in created:
        print(f"{day}: опубликовано облигаций — {count}.")


if __name__ == "__main__":
    main()
