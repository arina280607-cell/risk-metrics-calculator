"""Загрузка снапшотов с пропуском ошибочных инструментов."""

import logging
import re
from datetime import date
from decimal import Decimal, DecimalException

from psycopg import Connection, DataError, IntegrityError

from app.cbr import snapshot_rates
from app.calculator import calculate_dv01
from app.validators import is_valid_isin


logger = logging.getLogger(__name__)
ROW_ERRORS = (DataError, IntegrityError)


class EmptySnapshotError(ValueError):
    pass


def log_rejected(row, stage: str, reason: Exception, as_of_date: date | None = None):
    isin = row[0] if isinstance(row, (tuple, list)) and row else "неизвестен"
    logger.warning("Пропущен ISIN %s; дата=%s; этап=%s; причина=%s",
                   isin, as_of_date, stage, reason)


def write_instrument_rows(connection: Connection, query: str, rows: list,
                          stage: str, as_of_date: date | None = None) -> list:
    """Сначала пакет; при ошибке данных — откат пакета и savepoint на строку.

    Вызывается внутри общей транзакции. Ошибки соединения и SQL-кода
    не перехватываются и отменяют общую загрузку.
    """
    if not rows:
        return []
    try:
        with connection.transaction():
            with connection.cursor() as cursor:
                cursor.executemany(query, rows)
        return rows
    except ROW_ERRORS:
        saved = []
        for row in rows:
            try:
                with connection.transaction():
                    connection.execute(query, row)
            except ROW_ERRORS as exc:
                # В строках параметров первым полем идёт snapshot_id.
                item = row[1:] if stage == "параметры" else row
                log_rejected(item, stage, exc, as_of_date)
            else:
                saved.append(row)
        return saved


def validate_instrument(row) -> tuple:
    if not isinstance(row, (tuple, list)) or len(row) != 5:
        raise ValueError("Ожидаются ISIN, название, валюта и условия купона")
    isin, name, currency, coupon_type, frequency = row
    if not isinstance(isin, str) or not is_valid_isin(isin):
        raise ValueError("Некорректный ISIN")
    if not isinstance(name, str) or not name.strip():
        raise ValueError("Не указано название инструмента")
    if currency is not None and (not isinstance(currency, str) or not re.fullmatch(r"[A-Z]{3}", currency)):
        raise ValueError("Некорректный код валюты")
    if coupon_type not in (None, "fixed", "floating"):
        raise ValueError("Неизвестный тип купона")
    if frequency is not None and (type(frequency) is not int or frequency <= 0):
        raise ValueError("Некорректная частота купона")
    return tuple(row)


def load_instruments(connection: Connection, rows: list) -> dict[str, dict]:
    expected = {}
    for row in rows:
        try:
            item = validate_instrument(row)
            if item[0] in expected:
                raise ValueError("Повторный ISIN в справочнике загрузки")
        except (ValueError, TypeError) as exc:
            log_rejected(row, "справочник", exc)
        else:
            expected[item[0]] = item

    saved = write_instrument_rows(connection, """
        INSERT INTO instruments (isin, name, currency, coupon_type, coupon_payments_per_year)
        VALUES (%s, %s, %s, %s, %s)
        ON CONFLICT (isin) DO NOTHING
        """, list(expected.values()), "справочник")
    if not saved:
        return {}
    stored = connection.execute("""
        SELECT isin, currency, coupon_type, coupon_payments_per_year
        FROM instruments WHERE isin = ANY(%s)
        """, ([row[0] for row in saved],)).fetchall()
    accepted = {}
    for instrument in stored:
        isin = instrument["isin"]
        actual = (instrument["currency"], instrument["coupon_type"], instrument["coupon_payments_per_year"])
        if actual != expected[isin][2:]:
            log_rejected(expected[isin], "справочник", ValueError("Параметры выпуска отличаются от учебных"))
        else:
            accepted[isin] = instrument
    return accepted


def read_number(field: str, value) -> Decimal:
    if value is None:
        raise ValueError(f"Отсутствует параметр: {field}")
    try:
        number = Decimal(str(value))
    except (DecimalException, ValueError, TypeError):
        raise ValueError(f"Некорректный параметр: {field}") from None
    if not number.is_finite():
        raise ValueError(f"Параметр должен быть конечным числом: {field}")
    return number


def validate_parameters(row, instruments: dict, rates: dict) -> tuple:
    if not isinstance(row, (tuple, list)) or len(row) != 5:
        raise ValueError("Неверный набор параметров облигации")
    isin, nominal, quote, duration, convexity = row
    if not isinstance(isin, str) or isin not in instruments:
        raise ValueError("Нет корректных условий выпуска в справочнике загрузки")
    instrument = instruments[isin]
    currency = instrument["currency"]
    if currency not in rates:
        raise ValueError(f"Нет курса {currency} на дату снапшота или предшествующую")
    coupon_type = instrument["coupon_type"]
    if coupon_type not in ("fixed", "floating"):
        raise ValueError("Не указан корректный тип купона")
    floating = coupon_type == "floating"
    values = (
        read_number("nominal", nominal), read_number("dirty_quote_percent", quote),
        None if floating else read_number("modified_duration", duration),
        None if floating else read_number("convexity", convexity),
    )
    calculate_dv01(
        quantity=Decimal("1"), nominal=values[0], dirty_quote_percent=values[1],
        modified_duration=values[2], convexity=values[3], fx=rates[currency],
        is_floating=floating, coupon_payments_per_year=instrument["coupon_payments_per_year"],
    )
    return isin, *values


def save_rates(connection, as_of_date, rates, *, update=False):
    rate_rows = []
    for currency, rate in rates:
        value = read_number("rub_per_unit", rate)
        if value <= 0 or currency == "RUB" and value != 1:
            raise ValueError(f"Некорректный валютный курс {currency}")
        rate_rows.append((as_of_date, currency, value))
    with connection.cursor() as cursor:
        action = "DO UPDATE SET rub_per_unit = EXCLUDED.rub_per_unit" if update else "DO NOTHING"
        cursor.executemany(f"""
            INSERT INTO fx_rates (as_of_date, currency, rub_per_unit)
            VALUES (%s, %s, %s) ON CONFLICT (as_of_date, currency) {action}
            """, rate_rows)
        return cursor.rowcount


def load_snapshot(connection: Connection, as_of_date: date, rates: list | None,
                  parameters: list, instruments: dict) -> tuple[int, int] | None:
    # Учебные наборы передают свои курсы, для реальных запрашиваем ЦБ.
    use_cbr = rates is None
    if use_cbr:
        rates = snapshot_rates(as_of_date)
    try:
        with connection.transaction():
            snapshot = connection.execute("""
                INSERT INTO snapshot_batches (as_of_date, status)
                VALUES (%s, 'LOADING') ON CONFLICT (as_of_date) DO NOTHING RETURNING id
                """, (as_of_date,)).fetchone()
            if snapshot is None:
                return None
            snapshot_id = snapshot["id"]
            # Валютные данные общие для набора: ошибка их записи отменяет загрузку.
            save_rates(connection, as_of_date, rates, update=use_cbr)
            available_rates = {
                row["currency"]: row["rub_per_unit"]
                for row in connection.execute("""
                    SELECT DISTINCT ON (currency) currency, rub_per_unit
                    FROM fx_rates WHERE as_of_date <= %s
                    ORDER BY currency, as_of_date DESC
                    """, (as_of_date,)).fetchall()
            }
            valid = []
            for row in parameters:
                try:
                    valid.append((snapshot_id, *validate_parameters(row, instruments, available_rates)))
                except (ValueError, TypeError, DecimalException) as exc:
                    log_rejected(row, "проверка параметров", exc, as_of_date)
            saved = write_instrument_rows(connection, """
                INSERT INTO instrument_parameters (
                    snapshot_id, isin, nominal, dirty_quote_percent, modified_duration, convexity
                ) VALUES (%s, %s, %s, %s, %s, %s)
                """, valid, "параметры", as_of_date)
            if not saved:
                raise EmptySnapshotError("Не осталось корректных облигаций")
            connection.execute("""
                UPDATE snapshot_batches SET status = 'PUBLISHED', published_at = CURRENT_TIMESTAMP
                WHERE id = %s
                """, (snapshot_id,))
            return snapshot_id, len(saved)
    except EmptySnapshotError as exc:
        logger.warning("Снапшот за %s не создан: %s", as_of_date, exc)
        return None
