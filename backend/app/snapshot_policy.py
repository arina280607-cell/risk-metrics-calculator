from datetime import date, datetime, timezone


MAX_SNAPSHOT_AGE_DAYS = 3


def get_snapshot_warning(as_of_date: date, *, today: date | None = None) -> str | None:
    if today is None:
        today = datetime.now(timezone.utc).date()

    age_days = (today - as_of_date).days
    if age_days < 0:
        return "Дата рыночных данных находится в будущем. Проверьте источник данных."
    if age_days > MAX_SNAPSHOT_AGE_DAYS:
        return (
            f"Рыночные данные могут быть устаревшими: {age_days} календ. дн. "
            "Использован последний опубликованный набор."
        )
    return None
