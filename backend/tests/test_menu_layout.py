"""Company menu layout: everyone reads it, only an admin saves it, input is cleaned."""
import asyncio

import pytest
from fastapi import HTTPException
from mongomock_motor import AsyncMongoMockClient

import routes.settings_routes as sr


class Req:
    def __init__(self, body=None):
        self._body = body or {}

    async def json(self):
        return self._body


def _run(c):
    return asyncio.run(c)


@pytest.fixture()
def env(monkeypatch):
    d = AsyncMongoMockClient()["t"]
    monkeypatch.setattr(sr, "db", d)
    who = {"u": {"role": "admin", "name": "Boss"}}

    async def _me(request):
        return who["u"]
    monkeypatch.setattr(sr, "get_current_user", _me)
    return who


def test_admin_saves_and_everyone_reads(env):
    body = {"order": ["Reports", "Reports", 5], "hiddenSections": ["Finance & People"],
            "hiddenItems": ["/payroll"], "pinned": [f"/p{i}" for i in range(20)], "evil": "x"}
    saved = _run(sr.save_menu_layout(Req(body)))
    assert saved["order"] == ["Reports"]
    assert len(saved["pinned"]) == 12
    assert saved["updated_by"] == "Boss"
    env["u"] = {"role": "sales", "name": "Rep"}
    got = _run(sr.get_menu_layout(Req()))
    assert got["hiddenItems"] == ["/payroll"] and "evil" not in got


def test_non_admin_cannot_save(env):
    env["u"] = {"role": "sales"}
    with pytest.raises(HTTPException) as e:
        _run(sr.save_menu_layout(Req({"pinned": ["/leads"]})))
    assert e.value.status_code == 403


def test_empty_when_never_set(env):
    got = _run(sr.get_menu_layout(Req()))
    assert got["order"] == [] and got["pinned"] == []
