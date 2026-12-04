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



# ───────────── customer link ─────────────
class PubReq(Req):
    def __init__(self, body=None, ip="1.2.3.4"):
        super().__init__(body)
        self.headers = {}
        self.client = type("C", (), {"host": ip})()


def _pub(monkeypatch, sent, **kw):
    import routes.quotation_request_routes as qr
    monkeypatch.setattr(qr, "db", sv.db)

    async def _mail(to, subject, html):
        sent.append((to, subject))
        return True
    monkeypatch.setattr(qr, "_send_email", _mail)
    qr._RATE.clear()
    if not _run(sv.db.settings.find_one({"type": "email"})):
        _run(sv.db.settings.insert_one({"type": "email", "sender_email": "team@x.in", "gmail_app_password": "p"}))
    body = {"school_name": "DPS", "city": "Noida", "contact_name": "Mr Shah", "contact_phone": "+91 98765 43210",
            "item_type": "machine", "item_name": "Big machine", "serial_no": "SN-1", "order_ref": "ord-1",
            "category": "Not working / defect", "description": "Motor does not start since Monday", **kw}
    return _run(sv.public_submit(PubReq(body)))


def test_public_link_creates_a_matched_ticket_and_status_page(db, monkeypatch):
    sent = []
    out = _pub(monkeypatch, sent)
    assert out["ok"] and out["ticket_no"].startswith("SR-") and "/complaint/status/" in out["track_url"]
    t = _run(db.service_tickets.find_one({"ticket_no": out["ticket_no"]}))
    assert (t["school_id"], t["order_id"], t["priority"], t["channel"]) == ("s1", "o1", "high", "web_link")
    assert t["warranty"]["status"] == "in" and t["assigned_to"] == "rep@x.in" and sent
    track = out["track_url"].rsplit("/", 1)[1]
    st = _run(sv.public_status(track))
    assert st["status"] == "Received" and st["steps"][0]["label"] == "We received your complaint"
    # staff steps show as customer words, never staff notes
    _as(ADMIN, monkeypatch)
    _run(sv.act(t["ticket_id"], Req({"action": "note", "note": "INTERNAL: customer was rude"})))
    _run(sv.act(t["ticket_id"], Req({"action": "return", "return_status": "awaiting"})))
    st = _run(sv.public_status(track))
    assert st["send_back"] is True and "INTERNAL" not in str(st) and st["steps"][-1]["label"] == "Please send the item back to us"


def test_public_link_validation_school_token_and_honeypot(db, monkeypatch):
    sent = []
    with pytest.raises(HTTPException):
        _pub(monkeypatch, sent, contact_phone="123")
    with pytest.raises(HTTPException):
        _pub(monkeypatch, sent, description="bad")
    assert _pub(monkeypatch, sent, website="spam")["ticket_no"] == "SR-0"
    unknown = _pub(monkeypatch, sent, school_name="Some New School", city="")
    assert _run(db.service_tickets.find_one({"ticket_no": unknown["ticket_no"]}))["school_id"] == ""
    _as(ADMIN, monkeypatch)
    links = _run(sv.share_links(Req(), school_id="s1"))
    tok = links["school"].rsplit("/", 1)[1]
    assert _run(sv.public_form(tok))["school_name"] == "DPS" and _run(sv.public_form("nope"))["school_locked"] is False
    via = _pub(monkeypatch, sent, s=tok, school_name="")
    assert _run(db.service_tickets.find_one({"ticket_no": via["ticket_no"]}))["school_id"] == "s1"
    with pytest.raises(HTTPException):
        _run(sv.public_status("0" * 24))



# ───────────── photos ─────────────
class _Up:
    def __init__(self, data, name="p.png"):
        self._d, self.filename = data, name

    async def read(self):
        return self._d


def _png(w=2400, h=1200):
    import io
    from PIL import Image
    b = io.BytesIO()
    Image.new("RGB", (w, h), (200, 30, 60)).save(b, "PNG")
    return b.getvalue()


def test_photos_are_reencoded_limited_and_private(db, monkeypatch, tmp_path):
    import routes.inventory_routes as inv
    monkeypatch.setattr(inv, "UPLOADS_DIR", str(tmp_path))
    t = _new(monkeypatch)
    out = _run(sv.staff_photos(t["ticket_id"], Req(), [_Up(_png())]))
    p = out["photos"][0]
    assert p["url"].startswith(f"/api/files/service/{t['ticket_id']}/") and p["url"].endswith(".jpg")
    from PIL import Image
    saved = Image.open(tmp_path / p["url"].split("/api/files/", 1)[1])
    assert saved.format == "JPEG" and max(saved.size) == 1600
    with pytest.raises(HTTPException):
        _run(sv.staff_photos(t["ticket_id"], Req(), [_Up(b"%PDF-1.4 not an image", "x.pdf")]))
    assert inv.is_private_service_media("service/x/y.jpg") and inv.is_private_service_media("./service//x.jpg")
    assert not inv.is_private_service_media("dies/a.jpg")


def test_customer_photos_only_on_their_own_fresh_ticket(db, monkeypatch, tmp_path):
    import routes.inventory_routes as inv
    monkeypatch.setattr(inv, "UPLOADS_DIR", str(tmp_path))
    out = _pub(monkeypatch, [])
    assert _run(sv.public_photos(out["track"], [_Up(_png(300, 300))] * 2))["added"] == 2
    with pytest.raises(HTTPException):
        _run(sv.public_photos(out["track"], [_Up(_png(300, 300))] * 4))         # 5 max from the customer
    staff_made = _new(monkeypatch)
    with pytest.raises(HTTPException):
        _run(sv.public_photos(staff_made["track_token"], [_Up(_png(300, 300))]))  # only public-link tickets
    _run(db.service_tickets.update_one({"track_token": out["track"]}, {"$set": {"created_at": "2020-01-01T00:00:00+00:00"}}))
    with pytest.raises(HTTPException):
        _run(sv.public_photos(out["track"], [_Up(_png(300, 300))]))              # window closed



# ───────────── customer updates ─────────────
def test_customer_is_told_at_the_right_moments(db, monkeypatch):
    import services.wa_send as wa
    import routes.quotation_request_routes as qr
    wa_out, mail_out = [], []

    async def fake_wa(_db, **kw):
        wa_out.append(kw)
        return {"status": "queued"}

    async def fake_mail(to, subject, html):
        mail_out.append((to, subject, html))
        return True
    monkeypatch.setattr(wa, "send_whatsapp", fake_wa)
    monkeypatch.setattr(qr, "_send_email", fake_mail)
    t = _new(monkeypatch, contact_email="rao@dps.in")
    assert len(wa_out) == 1 and wa_out[0]["kind"] == "service" and wa_out[0]["enforce_consent"] is False
    assert t["ticket_no"] in wa_out[0]["text"] and "/complaint/status/" in wa_out[0]["text"] and mail_out[0][0] == "rao@dps.in"
    assert t["timeline"][-1]["action"] == "Customer informed by WhatsApp and e-mail"
    act = lambda **b: _run(sv.act(t["ticket_id"], Req(b)))
    act(action="note", note="internal")                                        # not told
    act(action="return", return_status="awaiting")                             # told: send it back
    act(action="return", return_status="received")                             # not told
    act(action="replacement", qty=1, courier="DTDC", tracking="D9")           # told, with courier
    act(action="resolve", resolution="replaced", note="done")                 # told
    texts = [w["text"] for w in wa_out]
    assert len(texts) == 4 and "send the item back" in texts[1] and "by DTDC, tracking no. D9" in texts[2] and "resolved" in texts[3]
    assert "internal" not in " ".join(texts)
    # admin switch-off
    _run(db.settings.update_one({"type": "service_desk"}, {"$set": {"notify_customer": False}}, upsert=True))
    _new(monkeypatch)
    assert len(wa_out) == 4



def test_daily_escalation_rings_the_right_people_once(db, monkeypatch):
    import notify
    rung = []

    async def fake_notify(email, **kw):
        rung.append((email, kw["dedup_key"]))
        return "n"
    monkeypatch.setattr(notify, "notify_user", fake_notify)
    _run(db.users.update_one({"email": "boss@x.in"}, {"$set": {"role": "admin"}}))
    late = _new(monkeypatch)                                                       # school owner = rep
    _run(db.service_tickets.update_one({"ticket_id": late["ticket_id"]}, {"$set": {"sla_due": "2000-01-01T00:00:00+00:00"}}))
    _new(monkeypatch)                                                              # not late
    out = _run(sv.escalate_overdue("2026-12-05"))
    assert out == {"overdue": 1, "people": 1}
    assert ("rep@x.in", "svc-overdue:rep@x.in:2026-12-05") in rung and ("boss@x.in", "svc-overdue-admin:2026-12-05") in rung
