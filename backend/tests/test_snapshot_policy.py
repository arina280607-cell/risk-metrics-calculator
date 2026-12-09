from datetime import date, timedelta

import pytest

from app.snapshot_policy import get_snapshot_warning


@pytest.mark.parametrize("age", [0, 1, 2, 3])
def test_recent_snapshot_has_no_warning(age):
    today = date(2026, 12, 9)
    assert get_snapshot_warning(today - timedelta(days=age), today=today) is None


@pytest.mark.parametrize("age", [4, 30, 365])
def test_old_snapshot_warns(age):
    today = date(2026, 12, 9)
    warning = get_snapshot_warning(today - timedelta(days=age), today=today)
    assert warning is not None
    assert str(age) in warning


def test_future_snapshot_warns():
    today = date(2026, 12, 9)
    assert "в будущем" in get_snapshot_warning(today + timedelta(days=1), today=today)
