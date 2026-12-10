"""Воспроизводимый синтетический рынок; эмитенты, ISIN и котировки учебные."""

import logging
from dataclasses import dataclass
from datetime import date, timedelta
from math import cos, sin


logger = logging.getLogger(__name__)


# Название, валюта третьего выпуска, условный кредитный спред.
ISSUERS = (
    ("Северная Энергия", "USD", 0.009),
    ("Волга Лизинг", "RUB", 0.025),
    ("Городской Капитал", "CNY", 0.012),
    ("Магистраль Транс", "USD", 0.018),
    ("Атлас Телеком", "EUR", 0.015),
    ("Промышленный Контур", "CNY", 0.022),
    ("Регион Девелопмент", "RUB", 0.038),
    ("Меридиан Ритейл", "USD", 0.028),
    ("Сибирские Ресурсы", "CNY", 0.016),
    ("Новая Генерация", "USD", 0.011),
    ("Фактор Финанс", "RUB", 0.032),
    ("Логистический Альянс", "CNY", 0.021),
    ("Баланс Технологии", "USD", 0.026),
    ("Медика Фарм", "EUR", 0.017),
    ("Агро Перспектива", "CNY", 0.024),
    ("Портовый Терминал", "USD", 0.014),
    ("Индустрия Машин", "RUB", 0.030),
    ("Столичная Инфраструктура", "USD", 0.010),
    ("Лесной Экспорт", "CNY", 0.027),
    ("Спектр Холдинг", "USD", 0.034),
)

BASE_YIELDS = {"RUB": 0.145, "USD": 0.060, "CNY": 0.038, "EUR": 0.035}
MARKET_DATES = tuple(
    day for offset in range(26)
    if (day := date(2026, 11, 9) + timedelta(days=offset)).weekday() < 5
)


@dataclass(frozen=True)
class DemoIssue:
    isin: str
    name: str
    currency: str
    coupon_type: str
    frequency: int
    coupon_rate: float
    credit_spread: float
    maturity: date
    amortization_date: date | None


def make_isin(serial: int) -> str:
    # Контрольная цифра Luhn; это идентификатор теста, а не реестр выпусков.
    stem = f"RU000A9{serial:04d}"
    expanded = "".join(str(ord(c) - 55) if c.isalpha() else c for c in stem)
    digits = [int(c) for c in expanded + "0"]
    total = sum(
        (digit * 2 // 10 + digit * 2 % 10) if index % 2 else digit
        for index, digit in enumerate(reversed(digits))
    )
    return stem + str((-total) % 10)


def make_issues() -> tuple[DemoIssue, ...]:
    issues = []
    for issuer_index, (name, foreign_currency, spread) in enumerate(ISSUERS):
        for series in range(1, 4):
            serial = 1000 + issuer_index * 3 + series
            currency = foreign_currency if series == 3 else "RUB"
            floating = series == 2
            amortizing = series == 1 and issuer_index % 5 == 0
            frequency = 12 if amortizing or floating and issuer_index % 2 == 0 else (
                4 if floating or series == 3 and currency == "RUB" else 2
            )
            maturity = date(2027 + (issuer_index + series) % 7, 11, 23)
            issues.append(DemoIssue(
                isin=make_isin(serial),
                name=f"{name} БО-{series:02d} {maturity.year}",
                currency=currency,
                coupon_type="floating" if floating else "fixed",
                frequency=frequency,
                coupon_rate=BASE_YIELDS[currency] + spread
                + ((issuer_index + series) % 5 - 2) * 0.0075,
                credit_spread=spread,
                maturity=maturity,
                amortization_date=date(2026, 11, 23) if amortizing else None,
            ))
    return tuple(issues)


def coupon_dates(issue: DemoIssue, as_of_date: date) -> tuple[date, list[date]]:
    """Календарные купоны с шагом в месяцах, считая назад от погашения."""
    payments = []
    payment = issue.maturity
    while payment > as_of_date:
        payments.append(payment)
        month_index = payment.year * 12 + payment.month - 1 - 12 // issue.frequency
        year, month = divmod(month_index, 12)
        payment = date(year, month + 1, 23)
    return payment, list(reversed(payments))


def issue_parameters(issue: DemoIssue, as_of_date: date, day_index: int) -> tuple:
    amortized = issue.amortization_date is not None and as_of_date >= issue.amortization_date
    nominal = 800 if amortized else 1000
    last_coupon, payments = coupon_dates(issue, as_of_date)
    if issue.coupon_type == "floating":
        # Около номинала плюс накопленный купон и небольшое изменение спреда.
        accrued = issue.coupon_rate * 100 * (as_of_date - last_coupon).days / 365
        quote = 100 + accrued + 0.18 * sin(day_index * 0.6 + issue.credit_spread * 100)
        return issue.isin, str(nominal), f"{quote:.4f}", None, None

    annual_yield = (
        BASE_YIELDS[issue.currency] + issue.credit_spread
        - day_index * 0.00006 + 0.0004 * sin(day_index * 0.7 + issue.credit_spread * 100)
    )
    discount_base = 1 + annual_yield / issue.frequency
    balance = nominal
    price = duration_value = convexity_value = 0.0
    for payment in payments:
        cashflow = balance * issue.coupon_rate / issue.frequency
        if payment == issue.amortization_date:
            cashflow += 200
            balance -= 200
        if payment == issue.maturity:
            cashflow += balance
        years = (payment - as_of_date).days / 365
        present_value = cashflow / discount_base ** (years * issue.frequency)
        price += present_value
        duration_value += present_value * years / discount_base
        convexity_value += present_value * years * (years + 1 / issue.frequency) / discount_base ** 2
    return (
        issue.isin, str(nominal), f"{price / nominal * 100:.4f}",
        f"{duration_value / price:.4f}", f"{convexity_value / price:.4f}",
    )


def fx_rates(day_index: int) -> list[tuple[str, str]]:
    return [
        ("RUB", "1"),
        ("USD", f"{89.35 + day_index * 0.035 + 0.20 * sin(day_index * 0.5):.4f}"),
        ("CNY", f"{12.55 + day_index * 0.004 + 0.035 * sin(day_index * 0.45):.4f}"),
        ("EUR", f"{97.8 + day_index * 0.025 + 0.32 * cos(day_index * 0.4):.4f}"),
    ]


def generate_parameters(issues, as_of_date: date, day_index: int) -> list[tuple]:
    parameters = []
    for issue in issues:
        try:
            row = issue_parameters(issue, as_of_date, day_index)
            if not isinstance(row, (tuple, list)) or len(row) != 5 or row[0] != issue.isin:
                raise ValueError("Генератор вернул неверный набор параметров")
        except (ValueError, TypeError, ArithmeticError, LookupError) as exc:
            logger.warning("Пропущен ISIN %s; дата=%s; этап=генерация; причина=%s",
                           issue.isin, as_of_date, exc)
        else:
            parameters.append(tuple(row))
    return parameters


MARKET_ISSUES = make_issues()
MARKET_INSTRUMENTS = [
    (issue.isin, issue.name, issue.currency, issue.coupon_type, issue.frequency)
    for issue in MARKET_ISSUES
]
MARKET_SNAPSHOTS = [
    (day, fx_rates(day_index), generate_parameters(MARKET_ISSUES, day, day_index))
    for day_index, day in enumerate(MARKET_DATES)
]
