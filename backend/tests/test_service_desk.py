"""Service desk: complaints, warranty, returns, stock and replacement."""
import asyncio
import os
from datetime import datetime, timedelta, timezone

os.environ.setdefault("MONGO_URL", "mongodb://localhost:27017")
os.environ.setdefault("DB_NAME", "smartshape_test")

import pytest
from fastapi import HTTPException
from mongomock_motor import AsyncMongoMockClient

import rbac
import routes.service_routes as sv

ADMIN = {"email": "boss@x.in", "name": "Boss", "role": "admin"}
REP = {"email": "rep@x.in", "name": "Rep", "role": "sales",
       "module_permissions": {"leads": {"level": "read_write", "scope": "own"}}}
OTHER = {"email": "amy@x.in", "name": "Amy", "role": "sales",
         "module_permissions": {"leads": {"level": "read_write", "scope": "own"}}}
NOBODY = {"email": "n@x.in", "name": "N", "role": "accounts", "module_permissions": {}}
NOW = datetime.now(timezone.utc)


class Req:
    def __init__(self, body=None):
        self._b = body or {}

    async def json(self):
        return self._b


def _run(c):
    return asyncio.run(c)


@pytest.fixture()
def db(monkeypatch):
    d = AsyncMongoMockClient()["t"]
    monkeypatch.setattr(sv, "db", d)
    monkeypatch.setattr(rbac, "MODULE_RBAC_MODE", "enforce", raising=False)
    _run(d.users.insert_many([{"email": "boss@x.in", "name": "Boss"}, {"email": "rep@x.in", "name": "Rep"}]))
    _run(d.schools.insert_one({"school_id": "s1", "school_name": "DPS", "city": "Noida", "assigned_to": "rep@x.in"}))
    _run(d.dies.insert_many([{"die_id": "d1", "code": "SS-1", "name": "Rose", "stock_qty": 2},
                             {"die_id": "m1", "code": "MC-1", "name": "Big Machine", "stock_qty": 0}]))
    _run(d.orders.insert_many([
        {"order_id": "o1", "order_number": "ORD-1", "school_id": "s1", "created_at": (NOW - timedelta(days=60)).isoformat(),
         "dispatch_date": (NOW - timedelta(days=50)).isoformat()},
        {"order_id": "o2", "order_number": "ORD-2", "school_id": "s1", "created_at": (NOW - timedelta(days=500)).isoformat()}]))
    return d


def _as(user, monkeypatch):
    async def _me(_r):
        return user
    monkeypatch.setattr(sv, "get_current_user", _me)


def _new(monkeypatch, user=ADMIN, **kw):
    _as(user, monkeypatch)
    body = {"school_id": "s1", "contact_name": "Mrs Rao", "contact_phone": "9876543210", "item_type": "die", "die_id": "d1",
            "qty": 1, "category": "Damaged in transit", "description": "Blade bent on arrival", "priority": "high", **kw}
    return _run(sv.create_ticket(Req(body)))


def test_warranty_rules():
    cfg = {"warranty_months": {"machine": 12, "die": 1}}
    o = {"dispatch_date": "2026-01-15T00:00:00+00:00"}
    assert sv.warranty_for(o, "machine", cfg, datetime(2026, 12, 1, tzinfo=timezone.utc))["status"] == "in"
    assert sv.warranty_for(o, "machine", cfg, datetime(2027, 2, 1, tzinfo=timezone.utc))["until"] == "2027-01-15"
    assert sv.warranty_for(o, "die", cfg, datetime(2026, 3, 1, tzinfo=timezone.utc))["status"] == "out"
    assert sv.warranty_for(None, "die", cfg)["status"] == "unknown"
    assert sv.warranty_for(o, "other", cfg)["status"] == "none"


def test_create_numbers_sla_and_warranty(db, monkeypatch):
    t = _new(monkeypatch, order_id="o1", item_type="machine", die_id="m1", serial_no="SN-9")
    assert t["ticket_no"].startswith("SR-") and t["ticket_no"].endswith("-0001") and t["status"] == "open"
    assert t["warranty"]["status"] == "in" and t["item_code"] == "MC-1" and t["school_owner"] == "rep@x.in"
    assert (sv._parse(t["sla_due"]) - sv._parse(t["created_at"])).total_seconds() == 24 * 3600
    t2 = _new(monkeypatch, order_id="o2", item_type="die")
    assert t2["ticket_no"].endswith("-0002") and t2["warranty"]["status"] == "out"
    with pytest.raises(HTTPException):
        _new(monkeypatch, description="  ")


def test_return_inspect_good_restocks_once(db, monkeypatch):
    t = _new(monkeypatch, return_required=True)
    assert t["return"]["status"] == "awaiting"
    act = lambda **b: _run(sv.act(t["ticket_id"], Req(b)))
    with pytest.raises(HTTPException):
        act(action="inspect", condition="good")                       # not received yet
    assert act(action="return", return_status="in_transit", courier="DTDC", tracking="X1")["status"] == "awaiting_return"
    act(action="return", return_status="received")
    out = act(action="inspect", condition="good")
    assert out["return"]["stock_action"] == "restocked"
    assert _run(db.dies.find_one({"die_id": "d1"}))["stock_qty"] == 3
    with pytest.raises(HTTPException):
        act(action="inspect", condition="good")                       # no second restock
    assert _run(db.stock_movements.count_documents({"movement_type": "customer_return_in"})) == 1


def test_defective_goes_to_repair_bin_then_restock(db, monkeypatch):
    t = _new(monkeypatch, return_required=True)
    act = lambda **b: _run(sv.act(t["ticket_id"], Req(b)))
    act(action="return", return_status="received")
    out = act(action="inspect", condition="defective")
    assert out["status"] == "in_repair" and _run(db.dies.find_one({"die_id": "d1"}))["stock_qty"] == 2
    act(action="restock_repaired", note="re-sharpened")
    assert _run(db.dies.find_one({"die_id": "d1"}))["stock_qty"] == 3
    with pytest.raises(HTTPException):
        act(action="scrap")


def test_replacement_takes_stock_once_and_refuses_shortage(db, monkeypatch):
    t = _new(monkeypatch)
    act = lambda **b: _run(sv.act(t["ticket_id"], Req(b)))
    act(action="replacement", qty=2, courier="BlueDart", tracking="B1")
    assert _run(db.dies.find_one({"die_id": "d1"}))["stock_qty"] == 0
    with pytest.raises(HTTPException):
        act(action="replacement", qty=1)
    t2 = _new(monkeypatch)
    with pytest.raises(HTTPException) as e:
        _run(sv.act(t2["ticket_id"], Req({"action": "replacement", "qty": 1})))
    assert e.value.status_code == 409


def test_resolve_needs_note_and_returned_item_then_close_reopen(db, monkeypatch):
    t = _new(monkeypatch, return_required=True)
    act = lambda **b: _run(sv.act(t["ticket_id"], Req(b)))
    with pytest.raises(HTTPException):
        act(action="resolve", resolution="replaced")                 # no note
    with pytest.raises(HTTPException) as e:
        act(action="resolve", resolution="replaced", note="sent new die")
    assert e.value.status_code == 409                                 # item still with customer
    out = act(action="resolve", resolution="replaced", note="sent new die", force=True)
    assert out["status"] == "resolved" and out["closed_at"]
    assert act(action="close")["status"] == "closed"
    assert act(action="reopen")["status"] == "in_progress"
    full = _run(sv.get_ticket(t["ticket_id"], Req()))
    assert [e["action"].split(":")[0] for e in full["timeline"]][:2] == ["Complaint registered", "Resolved"]


def test_scope_and_access(db, monkeypatch):
    t = _new(monkeypatch)                                             # school owned by rep
    _as(REP, monkeypatch)
    assert [x["ticket_id"] for x in _run(sv.list_tickets(Req()))] == [t["ticket_id"]]
    _as(OTHER, monkeypatch)
    assert _run(sv.list_tickets(Req())) == []
    with pytest.raises(HTTPException):
        _run(sv.get_ticket(t["ticket_id"], Req()))
    _as(NOBODY, monkeypatch)
    with pytest.raises(HTTPException):
        _run(sv.list_tickets(Req()))
    _as(ADMIN, monkeypatch)
    s = _run(sv.summary(Req()))
    assert s["open"] == 1 and s["overdue"] == 0
