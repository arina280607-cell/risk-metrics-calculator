"""Загрузка официальных курсов на выбранный день."""

import argparse
import logging
from datetime import date, datetime, timedelta
from decimal import Decimal, DecimalException
from http.client import HTTPException
from urllib.request import urlopen
from xml.etree import ElementTree as ET
from zoneinfo import ZoneInfo


def fetch_rates(day: date) -> list:
    url = f"https://www.cbr.ru/scripts/XML_daily.asp?date_req={day:%d/%m/%Y}"
    with urlopen(url, timeout=15) as response:
        root = ET.fromstring(response.read())

    # В выходные дата начала действия курса может быть раньше запрошенной.
    if root.tag != "ValCurs" or not root.findall("Valute"):
        raise ValueError("ЦБ не вернул список валют")
    if datetime.strptime(root.get("Date", ""), "%d.%m.%Y").date() > day:
        raise ValueError("Курсы ЦБ ещё не действовали на запрошенную дату")

    rates = {"RUB": Decimal(1)}
    for item in root.findall("Valute"):
        code = item.findtext("CharCode", "").strip()
        nominal = int(item.findtext("Nominal", ""))
        value = Decimal(item.findtext("Value", "").replace(",", "."))
        if len(code) != 3 or code in rates or nominal <= 0 or not value.is_finite() or value <= 0:
            raise ValueError(f"Некорректный курс ЦБ для {code}")
        rates[code] = value / nominal
    return list(rates.items())


def snapshot_rates(day: date) -> list:
    try:
        return fetch_rates(day)
    except (OSError, HTTPException, ET.ParseError, ValueError, DecimalException) as exc:
        logging.warning("ЦБ за %s недоступен, используем сохранённые курсы: %s", day, exc)
        return [("RUB", Decimal(1))]


def main():
    parser = argparse.ArgumentParser(description="Загрузить курсы ЦБ за вчера по Москве или указанную дату")
    yesterday = datetime.now(ZoneInfo("Europe/Moscow")).date() - timedelta(days=1)
    parser.add_argument("day", nargs="?", type=date.fromisoformat, default=yesterday)
    parser.add_argument("--preview", action="store_true", help="Показать курсы без записи в БД")
    args = parser.parse_args()
    rates = fetch_rates(args.day)
    if args.preview:
        for code, rate in rates:
            print(args.day, code, rate)
        return

    from app.database import get_connection
    from app.snapshot_loader import save_rates

    with get_connection() as connection:
        count = save_rates(connection, args.day, rates, update=True)
    print(f"За {args.day} записано курсов: {count}")


if __name__ == "__main__":
    main()
