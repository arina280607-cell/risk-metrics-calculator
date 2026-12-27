"""Ежедневная загрузка курсов в отдельном контейнере Compose."""

import subprocess
import sys
import time
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo


MOSCOW = ZoneInfo("Europe/Moscow")


def next_run(now, last_run):
    scheduled = now.replace(hour=2, minute=0, second=0, microsecond=0)
    if last_run == now.date():
        scheduled += timedelta(days=1)
    return scheduled


def load_day(day):
    for attempt in range(1, 7):
        try:
            subprocess.run(
                [sys.executable, "-m", "app.cbr", day.isoformat()],
                check=True, timeout=120,
            )
            return
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
            print(f"Не удалось загрузить курсы за {day}, попытка {attempt} из 6")
            if attempt < 6:
                time.sleep(300)
    print(f"Курсы за {day} не загружены. Следующий запуск завтра.")


def main():
    last_run = None
    while True:
        now = datetime.now(MOSCOW)
        scheduled = next_run(now, last_run)
        if now < scheduled:
            print(f"Следующая загрузка в {scheduled.isoformat()}")
            time.sleep((scheduled - now).total_seconds())
            continue

        # При старте после 02:00 сразу обновляем вчерашние курсы.
        load_day(now.date() - timedelta(days=1))
        last_run = now.date()


if __name__ == "__main__":
    main()
