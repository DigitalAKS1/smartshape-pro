"""GET requests read from the secondary handle; everything else from the primary."""
import asyncio
import os

os.environ.setdefault("MONGO_URL", "mongodb://localhost:27017")
os.environ.setdefault("DB_NAME", "smartshape_test")

import database as d


class _H:
    def __init__(self, name):
        self.name_ = name
        self.schools = f"{name}.schools"

    def __getitem__(self, k):
        return f"{self.name_}[{k}]"


def _swap(monkeypatch):
    monkeypatch.setattr(d, "_primary_db", _H("primary"))
    monkeypatch.setattr(d, "read_db", _H("secondary"))
    monkeypatch.setattr(d, "SECONDARY_READS_ENABLED", True)
    return d._RoutedDB()


def _run(method, path, monkeypatch):
    r = _swap(monkeypatch)
    seen = {}

    async def app(scope, receive, send):
        seen["attr"], seen["item"] = r.schools, r["leads"]

    asyncio.run(d.SecondaryReadsMiddleware(app)({"type": "http", "method": method, "path": path}, None, None))
    seen["after"] = r.schools                  # the mark never leaks out of the request
    return seen


def test_get_reads_secondary_and_does_not_leak(monkeypatch):
    s = _run("GET", "/api/schools", monkeypatch)
    assert s == {"attr": "secondary.schools", "item": "secondary[leads]", "after": "primary.schools"}


def test_writes_and_auth_stay_on_primary(monkeypatch):
    for method, path in (("POST", "/api/schools"), ("PUT", "/api/schools/x"), ("DELETE", "/api/x"),
                         ("GET", "/api/auth/me"), ("GET", "/api/health")):
        assert _run(method, path, monkeypatch)["attr"] == "primary.schools", (method, path)


def test_kill_switch_and_background_default(monkeypatch):
    r = _swap(monkeypatch)
    assert r.schools == "primary.schools"                       # no request context = primary (schedulers)
    monkeypatch.setattr(d, "SECONDARY_READS_ENABLED", False)

    async def app(scope, receive, send):
        assert r.schools == "primary.schools"

    asyncio.run(d.SecondaryReadsMiddleware(app)({"type": "http", "method": "GET", "path": "/api/x"}, None, None))


def test_reader_still_returns_real_secondary_for_the_module_db(monkeypatch):
    monkeypatch.setattr(d, "read_db", "SEC")
    assert d.reader(d.db) == "SEC" and d.reader("mock") == "mock"
