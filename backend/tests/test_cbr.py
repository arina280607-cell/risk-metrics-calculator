from datetime import date
from decimal import Decimal
from io import BytesIO

from app import cbr
from app.database import get_connection
from app.snapshot_loader import load_instruments, load_snapshot
from app.repositories import get_instrument_parameters_batch


def test_weekend_and_outage(postgres_schema, monkeypatch):
    def weekend(url, timeout):
        assert url.endswith("date_req=13/12/2026")
        return BytesIO(b'<ValCurs Date="12.12.2026"><Valute><CharCode>JPY</CharCode>'
                       b'<Nominal>100</Nominal><Value>51,2654</Value></Valute></ValCurs>')

    def offline(url, timeout):
        raise TimeoutError()

    isin = "RU000A000008"
    params = [(isin, "1000", "95", "2", "5")]
    with get_connection() as db:
        instruments = load_instruments(db, [(isin, "Test", "JPY", "fixed", 2)])
        for day, response in [(13, weekend), (14, offline)]:
            monkeypatch.setattr(cbr, "urlopen", response)
            target = date(2026, 12, day)
            snapshot_id, count = load_snapshot(db, target, None, params, instruments)
            row = get_instrument_parameters_batch(db, snapshot_id, [isin], snapshot_date=target)[isin]
            assert count == 1
            assert row["fx_as_of_date"] == date(2026, 12, 13)
            assert row["fx_to_rub"] == Decimal("0.512654")
