from decimal import Decimal

from app.database import get_connection
from app.init_demo_db import INSTRUMENTS
from app.repositories import (
    get_instrument_parameters_batch,
    get_latest_snapshot,
)


def main() -> None:
    with get_connection() as connection:
        snapshot = get_latest_snapshot(connection)

        if snapshot is None:
            raise RuntimeError("Нет опубликованного снапшота")

        history = connection.execute(
            """
            SELECT s.as_of_date, s.status,
                   (SELECT count(*) FROM instrument_parameters p
                    WHERE p.snapshot_id = s.id) AS parameter_count,
                   (SELECT count(*) FROM fx_rates f
                    WHERE f.as_of_date = s.as_of_date) AS rate_count
            FROM snapshot_batches s
            ORDER BY s.as_of_date
            """
        ).fetchall()
        print("История наборов:")
        for row in history:
            print(row["as_of_date"], row["status"],
                  "параметров:", row["parameter_count"], "курсов:", row["rate_count"])

        print(
            "Последний опубликованный снапшот:",
            snapshot["id"],
            snapshot["as_of_date"],
            snapshot["published_at"],
        )

        parameters_by_isin = get_instrument_parameters_batch(
            connection, snapshot["id"], [isin for isin, *_ in INSTRUMENTS],
            snapshot_date=snapshot["as_of_date"],
        )
        for isin, name, *_ in INSTRUMENTS:
            parameters = parameters_by_isin.get(isin)

            print(f"\n{isin} — {name}")
            print("Инструмент существует:", parameters is not None)

            if parameters is None or parameters["parameter_snapshot_id"] is None:
                print("Параметры отсутствуют")
                continue

            print("Тип купона:", parameters["coupon_type"])
            print("Валюта:", parameters["currency"])
            print("Курс к рублю:", parameters["fx_to_rub"])
            print("Дата курса:", parameters["fx_as_of_date"])
            print("Номинал:", Decimal(parameters["nominal"]))
            print(
                "Котировка с НКД, %:",
                Decimal(parameters["dirty_quote_percent"]),
            )


if __name__ == "__main__":
    main()
