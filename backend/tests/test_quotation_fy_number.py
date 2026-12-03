"""Quotation number follows the financial year; download name = School_QuoteNo."""
import asyncio
import os
from datetime import datetime, timezone

os.environ.setdefault("MONGO_URL", "mongodb://localhost:27017")
os.environ.setdefault("DB_NAME", "smartshape_test")

from mongomock_motor import AsyncMongoMockClient

import routes.quotation_routes as q


def _dt(y, m, d, h=12):
    return datetime(y, m, d, h, tzinfo=timezone.utc)


def test_financial_year_boundaries_in_ist():
    assert q.financial_year(_dt(2026, 12, 3)) == (2026, "2026-27")
    assert q.financial_year(_dt(2027, 1, 15)) == (2026, "2026-27")          # no reset on 1 January
    assert q.financial_year(_dt(2027, 3, 31, 12)) == (2026, "2026-27")
    assert q.financial_year(_dt(2027, 3, 31, 19)) == (2027, "2027-28")      # 00:30 IST on 1 April
    assert q.financial_year(_dt(2027, 4, 1)) == (2027, "2027-28")


def test_number_continues_old_series_then_restarts_on_1_april(monkeypatch):
    d = AsyncMongoMockClient()["t"]
    monkeypatch.setattr(q, "db", d)
    run = asyncio.run
    run(d.quotations.insert_many([{"quote_number": n} for n in
                                  ("Q-2026-358", "Q-2026-099", "Q-2025-900", "Q-2026-1000x", "Q-2026-9")]))
    assert run(q.generate_quote_number(_dt(2026, 12, 3))) == "Q-2026-27-359"
    run(d.quotations.insert_one({"quote_number": "Q-2026-27-359"}))
    assert run(q.generate_quote_number(_dt(2027, 2, 1))) == "Q-2026-27-360"   # Jan–Mar: same series
    assert run(q.generate_quote_number(_dt(2027, 4, 2))) == "Q-2027-28-001"   # new financial year
    run(d.quotations.insert_many([{"quote_number": "Q-2027-28-999"}, {"quote_number": "Q-2027-28-1000"}]))
    assert run(q.generate_quote_number(_dt(2027, 6, 1))) == "Q-2027-28-1001"  # numeric, not text, order


def test_download_file_name():
    f = q.quotation_filename
    assert f({"school_name": "Delhi Public School", "quote_number": "Q-2026-27-359"}) == "Delhi Public School_Q-2026-27-359.pdf"
    assert f({"school_name": 'St. Xavier\'s / "High": School?', "quote_number": "Q-1"}) == "St. Xavier's High School_Q-1.pdf"
    assert f({"school_name": "", "quote_number": "Q-1"}) == "Quotation_Q-1.pdf"
    assert f({}, "quot_abc") == "Quotation_quot_abc.pdf"
