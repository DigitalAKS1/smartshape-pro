"""Each person keeps their own Quick menu."""
import asyncio
import os

os.environ.setdefault("MONGO_URL", "mongodb://localhost:27017")
os.environ.setdefault("DB_NAME", "smartshape_test")

import pytest
from fastapi import HTTPException
from mongomock_motor import AsyncMongoMockClient

import routes.settings_routes as sr


class Req:
    def __init__(self, body=None):
        self._b = body

    async def json(self):
        return self._b


def _run(c):
    return asyncio.run(c)


def test_quick_menu_is_per_person_clean_and_capped(monkeypatch):
    d = AsyncMongoMockClient()["t"]
    monkeypatch.setattr(sr, "db", d)
    me = {"email": "rep@x.in"}

    async def _me(_r):
        return me
    monkeypatch.setattr(sr, "get_current_user", _me)
    assert _run(sr.get_my_quick_menu(Req())) == {"pinned": []}
    out = _run(sr.save_my_quick_menu(Req({"pinned": ["/leads", "/leads", "javascript:x", "/mis-reports", 5]})))
    assert out == {"pinned": ["/leads", "/mis-reports"]}
    me = {"email": "amy@x.in"}
    assert _run(sr.get_my_quick_menu(Req())) == {"pinned": []}            # someone else's is separate
    with pytest.raises(HTTPException):
        _run(sr.save_my_quick_menu(Req({"pinned": [f"/p{i}" for i in range(13)]})))
