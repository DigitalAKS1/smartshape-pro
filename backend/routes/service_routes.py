"""Service Desk — complaints about machines, dies and other products, and the
items customers send back (returns / RMA).

One ticket per complaint. It carries everything a service team needs in one
place: who complained and through which channel, which order and item, whether
the item is still under warranty, the SLA clock, the return of the item (pickup →
received → inspected), what happened to it in stock, a replacement if one was
sent, the resolution, and a timeline of every step.

Stock rules (all once-only, recorded in stock_movements):
  * a returned item inspected GOOD goes back into saleable stock (+qty);
  * a DEFECTIVE one is held in the repair bin (not saleable) until it is
    repaired (then +qty) or scrapped (no stock);
  * a REPLACEMENT sent takes stock out (−qty) and is refused if stock is short.

Goods WE lend out (demo / exhibition machines) are tracked by the existing
returnable challans in procurement — not here.
"""
import re
import uuid
from datetime import datetime, timedelta, timezone

from typing import List

from fastapi import APIRouter, File, HTTPException, Request, UploadFile

from auth_utils import get_current_user
from database import db
from rbac import get_team, has_module, sees_all

router = APIRouter()
IST = timezone(timedelta(hours=5, minutes=30))

CATEGORIES = ("Not working / defect", "Damaged in transit", "Wrong item received", "Item missing / short",
              "Poor cutting / quality", "Installation / training", "Spare part needed", "Other")
CHANNELS = ("phone", "whatsapp", "email", "visit", "web_link", "other")
ITEM_TYPES = ("machine", "die", "product", "other")
PRIORITIES = ("high", "medium", "low")
STATUSES = ("open", "in_progress", "awaiting_customer", "awaiting_return", "in_repair", "resolved", "closed", "rejected")
CLOSED = ("resolved", "closed", "rejected")
RESOLUTIONS = ("repaired_on_site", "repaired_at_factory", "replaced", "spare_part_sent", "refund_credit_note",
               "guidance_training", "no_fault_found", "rejected_out_of_warranty", "other")
SLA_HOURS = {"high": 24, "medium": 72, "low": 168}
DEFAULT_SETTINGS = {"warranty_months": {"machine": 12, "die": 1, "product": 6, "other": 0}, "notify_customer": True}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _wide(user: dict) -> bool:
    """Sees every ticket: admin, store/inventory team, or an all-scope CRM grant."""
    return (user.get("role") == "admin" or get_team(user) in ("admin", "store")
            or has_module(user, "store") or has_module(user, "inventory") or sees_all(user, "leads"))


def _allowed(user: dict, write: bool = False) -> bool:
    level = "read_write" if write else "read"
    return (user.get("role") == "admin" or get_team(user) in ("admin", "store", "sales")
            or any(has_module(user, m, level) for m in ("store", "inventory", "leads", "quotations")))


def _scope(user: dict) -> dict:
    if _wide(user):
        return {}
    e = user.get("email", "")
    return {"$or": [{"created_by": e}, {"assigned_to": e}, {"school_owner": e}]}


async def settings() -> dict:
    s = await db.settings.find_one({"type": "service_desk"}, {"_id": 0}) or {}
    wm = {**DEFAULT_SETTINGS["warranty_months"], **(s.get("warranty_months") or {})}
    return {"warranty_months": wm, "notify_customer": s.get("notify_customer", True) is not False}


def _parse(ts):
    try:
        d = datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
        return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    except Exception:
        return None


def _add_months(d: datetime, months: int) -> datetime:
    m = d.month - 1 + months
    y, m = d.year + m // 12, m % 12 + 1
    day = min(d.day, [31, 29 if y % 4 == 0 and (y % 100 or y % 400 == 0) else 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31][m - 1])
    return d.replace(year=y, month=m, day=day)


def warranty_for(order: dict, item_type: str, cfg: dict, on: datetime = None) -> dict:
    """In / out of warranty from the order's dispatch date (else order date)."""
    if not order:
        return {"status": "unknown", "until": None, "from": None, "note": "No order linked — check the bill"}
    start = _parse(order.get("dispatch_date")) or _parse(order.get("created_at"))
    months = int((cfg.get("warranty_months") or {}).get(item_type, 0) or 0)
    if not start:
        return {"status": "unknown", "until": None, "from": None, "note": "Order has no date"}
    if months <= 0:
        return {"status": "none", "until": None, "from": start.date().isoformat(), "note": f"No warranty set for {item_type}"}
    until = _add_months(start, months)
    on = on or datetime.now(timezone.utc)
    return {"status": "in" if on <= until else "out", "until": until.date().isoformat(), "from": start.date().isoformat(),
            "note": f"{months} month(s) from {'dispatch' if order.get('dispatch_date') else 'order date'}"}


async def _next_no() -> str:
    d = datetime.now(IST)
    fy = d.year if d.month >= 4 else d.year - 1
    label = f"{fy}-{str(fy + 1)[-2:]}"
    c = await db.counters.find_one_and_update({"_id": f"service_ticket_{label}"}, {"$inc": {"seq": 1}},
                                              upsert=True, return_document=True)
    return f"SR-{label}-{int((c or {}).get('seq', 1)):04d}"


def _event(user: dict, action: str, note: str = "") -> dict:
    return {"at": _now(), "by": user.get("email", ""), "by_name": user.get("name") or user.get("email", ""),
            "action": action, "note": str(note or "")[:2000]}


async def _stock(die_id: str, qty: int, direction: int, note: str, ref: str, user: dict, kind: str):
    """Move saleable stock once; refuses to go below zero."""
    if not die_id or qty <= 0:
        return
    q = {"die_id": die_id}
    if direction < 0:
        q["stock_qty"] = {"$gte": qty}
    res = await db.dies.update_one(q, {"$inc": {"stock_qty": direction * qty}})
    if not res.modified_count:
        die = await db.dies.find_one({"die_id": die_id}, {"_id": 0, "code": 1, "stock_qty": 1}) or {}
        raise HTTPException(409, f"Only {int(die.get('stock_qty') or 0)} of {die.get('code', die_id)} in stock — can't send {qty}")
    die = await db.dies.find_one({"die_id": die_id}, {"_id": 0, "code": 1, "name": 1}) or {}
    await db.stock_movements.insert_one({
        "movement_id": f"mov_{uuid.uuid4().hex[:12]}", "die_id": die_id, "die_code": die.get("code"), "die_name": die.get("name"),
        "movement_type": kind, "quantity": qty, "sales_person_id": None, "sales_person_name": None, "notes": note,
        "movement_date": _now(), "reference_number": ref, "created_by": user.get("email"), "created_by_name": user.get("name", "")})


def _sla_due(priority: str, created: str) -> str:
    return (_parse(created) + timedelta(hours=SLA_HOURS.get(priority, 72))).isoformat()


def _view(t: dict) -> dict:
    """Add the computed bits the screen needs (overdue, age)."""
    now = datetime.now(timezone.utc)
    open_ = t.get("status") not in CLOSED
    due = _parse(t.get("sla_due"))
    t["overdue"] = bool(open_ and due and now > due)
    end = _parse(t.get("closed_at")) if not open_ else now
    start = _parse(t.get("created_at"))
    t["age_days"] = round((end - start).total_seconds() / 86400, 1) if end and start else None
    return t


async def _get(tid: str, user: dict) -> dict:
    t = await db.service_tickets.find_one({"ticket_id": tid, **_scope(user)}, {"_id": 0})
    if not t:
        raise HTTPException(404, "Ticket not found")
    return t


# ───────────────────────────── routes ─────────────────────────────
@router.get("/service/meta")
async def meta(request: Request):
    user = await get_current_user(request)
    if not _allowed(user):
        raise HTTPException(403, "No access to the service desk")
    staff = [{"email": u["email"], "name": u.get("name") or u["email"]}
             async for u in db.users.find({"is_active": {"$ne": False}}, {"_id": 0, "email": 1, "name": 1}).sort("name", 1)]
    return {"categories": CATEGORIES, "channels": CHANNELS, "item_types": ITEM_TYPES, "priorities": PRIORITIES,
            "statuses": STATUSES, "resolutions": RESOLUTIONS, "sla_hours": SLA_HOURS, "staff": staff,
            "settings": await settings(), "can_write": _allowed(user, True), "is_admin": user.get("role") == "admin"}


@router.put("/service/settings")
async def put_settings(request: Request):
    user = await get_current_user(request)
    if user.get("role") != "admin":
        raise HTTPException(403, "Only the admin can change warranty periods")
    body = await request.json()
    wm = {k: max(0, min(120, int((body.get("warranty_months") or {}).get(k, v) or 0)))
          for k, v in DEFAULT_SETTINGS["warranty_months"].items()}
    await db.settings.update_one({"type": "service_desk"},
                                 {"$set": {"warranty_months": wm, "notify_customer": body.get("notify_customer", True) is not False}}, upsert=True)
    return await settings()


@router.get("/service/school-orders/{school_id}")
async def school_orders(school_id: str, request: Request):
    """Orders of a school to link a complaint to (drives the warranty check)."""
    user = await get_current_user(request)
    if not _allowed(user):
        raise HTTPException(403, "No access")
    out = []
    async for o in db.orders.find({"school_id": school_id, "order_status": {"$ne": "cancelled"}},
                                  {"_id": 0, "order_id": 1, "order_number": 1, "created_at": 1, "dispatch_date": 1,
                                   "package_name": 1, "grand_total": 1}).sort("created_at", -1):
        out.append({**o, "date": str(o.get("created_at") or "")[:10], "dispatched": str(o.get("dispatch_date") or "")[:10]})
    return out


@router.get("/service/tickets")
async def list_tickets(request: Request, status: str = "", q: str = "", school_id: str = "", view: str = "open"):
    user = await get_current_user(request)
    if not _allowed(user):
        raise HTTPException(403, "No access to the service desk")
    query = {**_scope(user)}
    if school_id:
        query["school_id"] = school_id
    if status:
        query["status"] = {"$in": [s for s in status.split(",") if s in STATUSES]}
    elif view == "open":
        query["status"] = {"$nin": list(CLOSED)}
    elif view == "returns":
        query["return.required"] = True
        query["return.status"] = {"$nin": ["inspected", "not_required"]}
    q = (q or "").strip()
    if q:
        rx = {"$regex": re.escape(q), "$options": "i"}
        query = {"$and": [query, {"$or": [{"ticket_no": rx}, {"school_name": rx}, {"item_name": rx}, {"item_code": rx},
                                           {"serial_no": rx}, {"contact_name": rx}, {"contact_phone": rx}]}]}
    rows = await db.service_tickets.find(query, {"_id": 0, "timeline": 0}).sort("created_at", -1).to_list(1000)
    rows = [_view(t) for t in rows]
    if view == "overdue":
        rows = [t for t in rows if t["overdue"]]
    return rows


@router.get("/service/summary")
async def summary(request: Request):
    user = await get_current_user(request)
    if not _allowed(user):
        raise HTTPException(403, "No access")
    rows = [_view(t) async for t in db.service_tickets.find(_scope(user), {"_id": 0, "timeline": 0})]
    open_ = [t for t in rows if t.get("status") not in CLOSED]
    month = datetime.now(IST).strftime("%Y-%m")
    closed_month = [t for t in rows if t.get("status") in CLOSED and str(t.get("closed_at") or "")[:7] == month]
    return {"open": len(open_), "overdue": sum(1 for t in open_ if t["overdue"]),
            "awaiting_return": sum(1 for t in rows if (t.get("return") or {}).get("required") and (t.get("return") or {}).get("status") in ("awaiting", "in_transit")),
            "in_repair_bin": sum(1 for t in rows if (t.get("return") or {}).get("stock_action") == "repair_bin"),
            "closed_this_month": len(closed_month),
            "avg_days_to_close": round(sum(t["age_days"] or 0 for t in closed_month) / len(closed_month), 1) if closed_month else 0,
            "in_warranty_open": sum(1 for t in open_ if (t.get("warranty") or {}).get("status") == "in")}


@router.get("/service/tickets/{tid}")
async def get_ticket(tid: str, request: Request):
    user = await get_current_user(request)
    if not _allowed(user):
        raise HTTPException(403, "No access")
    return _view(await _get(tid, user))


@router.post("/service/tickets")
async def create_ticket(request: Request):
    user = await get_current_user(request)
    if not _allowed(user, True):
        raise HTTPException(403, "You cannot raise complaints")
    b = await request.json()
    school = await db.schools.find_one({"school_id": b.get("school_id"), "is_deleted": {"$ne": True}}, {"_id": 0}) if b.get("school_id") else None
    if not school and not str(b.get("school_name") or "").strip():
        raise HTTPException(400, "Pick the school (or type the customer's name)")
    if not str(b.get("description") or "").strip():
        raise HTTPException(400, "Describe the problem")
    item_type = b.get("item_type") if b.get("item_type") in ITEM_TYPES else "other"
    priority = b.get("priority") if b.get("priority") in PRIORITIES else "medium"
    die = await db.dies.find_one({"die_id": b.get("die_id")}, {"_id": 0, "die_id": 1, "code": 1, "name": 1}) if b.get("die_id") else None
    order = await db.orders.find_one({"order_id": b.get("order_id")}, {"_id": 0}) if b.get("order_id") else None
    now = _now()
    ret_req = bool(b.get("return_required"))
    t = {
        "ticket_id": f"srv_{uuid.uuid4().hex[:12]}", "ticket_no": await _next_no(),
        "school_id": (school or {}).get("school_id", ""), "school_name": (school or {}).get("school_name") or str(b.get("school_name")).strip(),
        "school_owner": (school or {}).get("assigned_to", ""), "city": (school or {}).get("city", ""),
        "contact_name": str(b.get("contact_name") or "").strip(), "contact_phone": str(b.get("contact_phone") or "").strip(),
        "channel": b.get("channel") if b.get("channel") in CHANNELS else "phone",
        "order_id": (order or {}).get("order_id", ""), "order_number": (order or {}).get("order_number", ""),
        "item_type": item_type, "die_id": (die or {}).get("die_id", ""),
        "item_code": (die or {}).get("code") or str(b.get("item_code") or "").strip(),
        "item_name": (die or {}).get("name") or str(b.get("item_name") or "").strip(),
        "serial_no": str(b.get("serial_no") or "").strip(), "qty": max(1, int(b.get("qty") or 1)),
        "category": b.get("category") if b.get("category") in CATEGORIES else "Other",
        "description": str(b.get("description")).strip()[:4000], "priority": priority, "status": "open",
        "assigned_to": str(b.get("assigned_to") or ""), "assigned_name": "",
        "sla_due": _sla_due(priority, now),
        "warranty": warranty_for(order, item_type, await settings()),
        "return": {"required": ret_req, "status": "awaiting" if ret_req else "not_required", "courier": "", "tracking": "",
                   "received_at": None, "condition": "", "stock_action": ""},
        "replacement": {"sent": False, "die_id": "", "qty": 0, "courier": "", "tracking": "", "sent_at": None},
        "resolution": {"type": "", "note": ""}, "track_token": uuid.uuid4().hex[:24],
        "timeline": [_event(user, "Complaint registered", b.get("description"))],
        "created_by": user.get("email"), "created_by_name": user.get("name", ""), "created_at": now, "updated_at": now, "closed_at": None,
    }
    if t["assigned_to"]:
        u = await db.users.find_one({"email": t["assigned_to"]}, {"_id": 0, "name": 1})
        t["assigned_name"] = (u or {}).get("name") or t["assigned_to"]
    if b.get("contact_email"):
        t["contact_email"] = str(b.get("contact_email")).strip()[:200]
    await db.service_tickets.insert_one(dict(t))
    t.pop("_id", None)
    told = await _notify_customer(t, "registered") if b.get("notify_customer", True) is not False else ""
    if told:
        ev = _event(user, told)
        await db.service_tickets.update_one({"ticket_id": t["ticket_id"]}, {"$push": {"timeline": ev}})
        t["timeline"].append(ev)
    return _view(t)


@router.post("/service/tickets/{tid}/action")
async def act(tid: str, request: Request):
    """One door for every step: note, status, assign, priority, return, inspect,
    restock_repaired, scrap, replacement, resolve, close, reopen."""
    user = await get_current_user(request)
    if not _allowed(user, True):
        raise HTTPException(403, "You cannot update complaints")
    t = await _get(tid, user)
    b = await request.json()
    a = b.get("action")
    note = str(b.get("note") or "").strip()
    st, ev = {}, None
    ret, rep = dict(t.get("return") or {}), dict(t.get("replacement") or {})
    if a == "note":
        if not note:
            raise HTTPException(400, "Write the note")
        ev = _event(user, "Note", note)
    elif a == "status":
        s = b.get("status")
        if s not in STATUSES or s in CLOSED:
            raise HTTPException(400, "Use Resolve / Reject / Close for a final status")
        st["status"], ev = s, _event(user, f"Status → {s.replace('_', ' ')}", note)
    elif a == "assign":
        u = await db.users.find_one({"email": b.get("assigned_to")}, {"_id": 0, "email": 1, "name": 1})
        if not u:
            raise HTTPException(400, "Pick a person")
        st.update(assigned_to=u["email"], assigned_name=u.get("name") or u["email"])
        if t.get("status") == "open":
            st["status"] = "in_progress"
        ev = _event(user, f"Assigned to {st['assigned_name']}", note)
    elif a == "priority":
        p = b.get("priority")
        if p not in PRIORITIES:
            raise HTTPException(400, "Bad priority")
        st.update(priority=p, sla_due=_sla_due(p, t["created_at"]))
        ev = _event(user, f"Priority → {p}", note)
    elif a == "return":                       # ask for / track the item coming back
        rs = b.get("return_status")
        if rs not in ("awaiting", "in_transit", "received"):
            raise HTTPException(400, "Bad return status")
        if ret.get("status") == "inspected":
            raise HTTPException(400, "The returned item is already inspected")
        ret.update(required=True, status=rs, courier=str(b.get("courier") or ret.get("courier") or ""),
                   tracking=str(b.get("tracking") or ret.get("tracking") or ""))
        if rs == "received":
            ret["received_at"] = _now()
        st["return"] = ret
        if t.get("status") in ("open", "in_progress", "awaiting_customer"):
            st["status"] = "awaiting_return" if rs != "received" else "in_progress"
        ev = _event(user, {"awaiting": "Return requested", "in_transit": "Item on its way back",
                           "received": "Returned item received"}[rs],
                    " · ".join(x for x in (note, ret["courier"], ret["tracking"]) if x))
    elif a == "inspect":                      # what the returned item is actually like
        cond = b.get("condition")
        if cond not in ("good", "defective", "scrap"):
            raise HTTPException(400, "Condition must be good, defective or scrap")
        if ret.get("status") != "received":
            raise HTTPException(400, "Mark the item received first")
        action = {"good": "restocked", "defective": "repair_bin", "scrap": "scrapped"}[cond]
        if cond == "good" and t.get("die_id"):
            await _stock(t["die_id"], int(t.get("qty") or 1), +1, f"Customer return {t['ticket_no']} — good condition",
                         t["ticket_no"], user, "customer_return_in")
        ret.update(status="inspected", condition=cond, stock_action=action)
        st["return"] = ret
        if cond == "defective":
            st["status"] = "in_repair"
        ev = _event(user, {"good": "Inspected: good — put back in stock", "defective": "Inspected: defective — held in repair bin",
                           "scrap": "Inspected: scrap — not usable"}[cond]
                    + ("" if t.get("die_id") or cond != "good" else " (no product linked, stock not changed)"), note)
    elif a in ("restock_repaired", "scrap"):
        if ret.get("stock_action") != "repair_bin":
            raise HTTPException(400, "Only an item in the repair bin can be restocked or scrapped")
        if a == "restock_repaired" and t.get("die_id"):
            await _stock(t["die_id"], int(t.get("qty") or 1), +1, f"Repaired item back to stock {t['ticket_no']}",
                         t["ticket_no"], user, "repaired_in")
        ret["stock_action"] = "restocked" if a == "restock_repaired" else "scrapped"
        st["return"] = ret
        ev = _event(user, "Repaired — put back in stock" if a == "restock_repaired" else "Scrapped after repair attempt", note)
    elif a == "replacement":
        if rep.get("sent"):
            raise HTTPException(400, "A replacement was already sent for this complaint")
        die_id = b.get("die_id") or t.get("die_id")
        qty = max(1, int(b.get("qty") or t.get("qty") or 1))
        die = await db.dies.find_one({"die_id": die_id}, {"_id": 0, "code": 1, "name": 1}) if die_id else None
        if die_id and not die:
            raise HTTPException(400, "Unknown product")
        if die_id:
            await _stock(die_id, qty, -1, f"Replacement sent {t['ticket_no']}", t["ticket_no"], user, "replacement_out")
        rep.update(sent=True, die_id=die_id or "", qty=qty, courier=str(b.get("courier") or ""),
                   tracking=str(b.get("tracking") or ""), sent_at=_now())
        st["replacement"] = rep
        ev = _event(user, f"Replacement sent: {qty} × {(die or {}).get('code') or t.get('item_name') or 'item'}",
                    " · ".join(x for x in (note, rep["courier"], rep["tracking"]) if x))
    elif a in ("resolve", "reject"):
        r = b.get("resolution") if a == "resolve" else "rejected_out_of_warranty"
        if a == "resolve" and r not in RESOLUTIONS:
            raise HTTPException(400, "Choose how it was resolved")
        if not note:
            raise HTTPException(400, "Write what was done (the customer may ask later)")
        if ret.get("required") and ret.get("status") in ("awaiting", "in_transit") and not b.get("force"):
            raise HTTPException(409, "The item has not come back yet — mark it received, or close anyway")
        st.update(status="resolved" if a == "resolve" else "rejected", resolution={"type": r, "note": note}, closed_at=_now())
        ev = _event(user, f"{'Resolved' if a == 'resolve' else 'Rejected'}: {r.replace('_', ' ')}", note)
    elif a == "close":
        if t.get("status") not in ("resolved", "rejected"):
            raise HTTPException(400, "Resolve or reject it first")
        st.update(status="closed", closed_at=t.get("closed_at") or _now())
        ev = _event(user, "Closed — customer confirmed", note)
    elif a == "reopen":
        if t.get("status") not in CLOSED:
            raise HTTPException(400, "It is not closed")
        st.update(status="in_progress", closed_at=None)
        ev = _event(user, "Reopened", note)
    else:
        raise HTTPException(400, "Unknown action")
    st["updated_at"] = _now()
    await db.service_tickets.update_one({"ticket_id": tid}, {"$set": st, "$push": {"timeline": ev}})
    event = ({"return": "return" if b.get("return_status") == "awaiting" else "", "replacement": "replacement",
              "resolve": "resolved", "reject": "rejected"}).get(a, "")
    if event and b.get("notify_customer", True) is not False:
        told = await _notify_customer({**t, **st}, event, st)
        if told:
            await db.service_tickets.update_one({"ticket_id": tid}, {"$push": {"timeline": _event(user, told)}})
    return _view(await _get(tid, user))


# ═════════════════════ customer link — no login, no school portal ═════════════════════
# /complaint            anyone with the link (school typed by the customer)
# /complaint/<token>    a link made for ONE school (the school is already filled in)
# /complaint/status/<t> the customer follows their own complaint
# A public submit never trusts what is typed: the school is linked only through a
# school link or an exact name (+ city) match, notes and staff names are never
# shown back, and submits are rate-limited per IP and capped per day.
PUBLIC_DAILY_CAP = 100
PUBLIC_ITEM_TYPES = ("machine", "die", "product", "other")
CUSTOMER_STEP = {   # timeline action prefix → what the customer is told
    "Complaint registered": "We received your complaint",
    "Assigned to": "An engineer is looking into it",
    "Status → in progress": "We are working on it",
    "Status → awaiting customer": "We are waiting for a reply from you",
    "Return requested": "Please send the item back to us",
    "Item on its way back": "Your item is on its way to us",
    "Returned item received": "We received your item",
    "Inspected": "Your item has been inspected",
    "Repaired": "Your item has been repaired",
    "Replacement sent": "A replacement has been sent",
    "Resolved": "Your complaint is resolved",
    "Rejected": "Your complaint was closed — please call us for details",
    "Closed": "Complaint closed",
    "Reopened": "Your complaint was reopened",
}
STATUS_FOR_CUSTOMER = {"open": "Received", "in_progress": "Being worked on", "awaiting_customer": "Waiting for you",
                       "awaiting_return": "Waiting for the item", "in_repair": "In repair", "resolved": "Resolved",
                       "closed": "Closed", "rejected": "Closed"}


def _base_url() -> str:
    import os
    return (os.environ.get("FRONTEND_URL") or "https://app.smartshape.in").rstrip("/")


async def _school_by_token(token: str):
    if not token or not re.fullmatch(r"[a-f0-9]{24}", token):
        return None
    return await db.schools.find_one({"complaint_token": token, "is_deleted": {"$ne": True}}, {"_id": 0})


async def _ensure_track(t: dict) -> str:
    tok = t.get("track_token")
    if not tok:
        tok = uuid.uuid4().hex[:24]
        await db.service_tickets.update_one({"ticket_id": t["ticket_id"]}, {"$set": {"track_token": tok}})
    return tok


@router.get("/service/links")
async def share_links(request: Request, school_id: str = ""):
    """Staff: the general complaint link, and (optionally) one made for a school."""
    user = await get_current_user(request)
    if not _allowed(user):
        raise HTTPException(403, "No access")
    out = {"general": f"{_base_url()}/complaint"}
    if school_id:
        s = await db.schools.find_one({"school_id": school_id, "is_deleted": {"$ne": True}}, {"_id": 0, "complaint_token": 1, "school_name": 1})
        if not s:
            raise HTTPException(404, "School not found")
        tok = s.get("complaint_token")
        if not tok:
            tok = uuid.uuid4().hex[:24]
            await db.schools.update_one({"school_id": school_id}, {"$set": {"complaint_token": tok}})
        out.update(school=f"{_base_url()}/complaint/{tok}", school_name=s.get("school_name", ""))
    return out


@router.get("/service/tickets/{tid}/status-link")
async def status_link(tid: str, request: Request):
    user = await get_current_user(request)
    if not _allowed(user):
        raise HTTPException(403, "No access")
    t = await _get(tid, user)
    return {"url": f"{_base_url()}/complaint/status/{await _ensure_track(t)}", "phone": t.get("contact_phone", "")}


@router.get("/public/complaint/form")
async def public_form(s: str = ""):
    school = await _school_by_token(s)
    company = await db.settings.find_one({"type": "company"}, {"_id": 0, "company_name": 1, "phone": 1, "email": 1}) or {}
    return {"school_name": (school or {}).get("school_name", ""), "city": (school or {}).get("city", ""),
            "school_locked": bool(school), "categories": CATEGORIES, "item_types": PUBLIC_ITEM_TYPES,
            "company": {"name": company.get("company_name", ""), "phone": company.get("phone", ""), "email": company.get("email", "")}}


@router.post("/public/complaint")
async def public_submit(request: Request):
    import routes.quotation_request_routes as qr
    try:
        b = await request.json()
    except Exception:
        b = None
    if not isinstance(b, dict):
        raise HTTPException(400, "Invalid request")
    if qr._clean(b.get("website")):                                    # honeypot
        return {"ok": True, "ticket_no": "SR-0", "track_url": ""}
    if not qr._rate_ok(qr._client_ip(request)):
        raise HTTPException(429, "Too many complaints from here — please try again in a few minutes")
    today = datetime.now(timezone.utc).date().isoformat()
    if await db.service_tickets.count_documents({"source": "public_link", "created_at": {"$gte": today}}) >= PUBLIC_DAILY_CAP:
        raise HTTPException(429, "We are receiving many complaints today — please call us directly")
    school = await _school_by_token(qr._clean(b.get("s"), 40))
    f = {k: qr._clean(b.get(k), 200) for k in ("school_name", "city", "contact_name", "contact_phone", "contact_email",
                                                "item_name", "serial_no", "order_ref")}
    f["description"] = qr._clean_multiline(b.get("description"), 3000)
    if not school and not f["school_name"]:
        raise HTTPException(400, "School name is required")
    if not f["contact_name"]:
        raise HTTPException(400, "Your name is required")
    digits = re.sub(r"\D", "", f["contact_phone"])
    if not (10 <= len(digits) <= 13):
        raise HTTPException(400, "Enter a mobile number we can call (10 digits)")
    if f["contact_email"] and not qr._EMAIL_RE.match(f["contact_email"]):
        raise HTTPException(400, "Enter a valid e-mail address, or leave it empty")
    if len(f["description"]) < 10:
        raise HTTPException(400, "Please describe the problem (a few words at least)")
    if not school:                                                     # exact name (+ city) only — never a guess
        import import_engine as ie
        m = await ie.resolve_school(db, {"school_name": f["school_name"], "city": f["city"]})
        if m.get("action") == "update" and m.get("school_id"):
            school = await db.schools.find_one({"school_id": m["school_id"]}, {"_id": 0})
    item_type = b.get("item_type") if b.get("item_type") in PUBLIC_ITEM_TYPES else "other"
    category = b.get("category") if b.get("category") in CATEGORIES else "Other"
    order = None
    if school and f["order_ref"]:
        order = await db.orders.find_one({"school_id": school["school_id"], "order_number": {"$regex": f"^{re.escape(f['order_ref'])}$", "$options": "i"}}, {"_id": 0})
    now = _now()
    priority = "high" if category in ("Not working / defect", "Damaged in transit") else "medium"
    track = uuid.uuid4().hex[:24]
    who = {"email": "customer", "name": f["contact_name"] or "Customer"}
    t = {
        "ticket_id": f"srv_{uuid.uuid4().hex[:12]}", "ticket_no": await _next_no(),
        "school_id": (school or {}).get("school_id", ""), "school_name": (school or {}).get("school_name") or f["school_name"],
        "school_owner": (school or {}).get("assigned_to", ""), "city": (school or {}).get("city") or f["city"],
        "contact_name": f["contact_name"], "contact_phone": f["contact_phone"], "contact_email": f["contact_email"],
        "channel": "web_link", "source": "public_link",
        "order_id": (order or {}).get("order_id", ""), "order_number": (order or {}).get("order_number", "") or f["order_ref"],
        "item_type": item_type, "die_id": "", "item_code": "", "item_name": f["item_name"], "serial_no": f["serial_no"],
        "qty": max(1, min(500, int(b.get("qty") or 1))) if str(b.get("qty") or "1").isdigit() else 1,
        "category": category, "description": f["description"], "priority": priority, "status": "open",
        "assigned_to": (school or {}).get("assigned_to", ""), "assigned_name": (school or {}).get("assigned_name", ""),
        "sla_due": _sla_due(priority, now), "warranty": warranty_for(order, item_type, await settings()),
        "return": {"required": False, "status": "not_required", "courier": "", "tracking": "", "received_at": None, "condition": "", "stock_action": ""},
        "replacement": {"sent": False, "die_id": "", "qty": 0, "courier": "", "tracking": "", "sent_at": None},
        "resolution": {"type": "", "note": ""}, "track_token": track,
        "timeline": [_event(who, "Complaint registered", "Sent by the customer through the complaint link")],
        "created_by": "customer", "created_by_name": f["contact_name"], "created_at": now, "updated_at": now, "closed_at": None,
    }
    await db.service_tickets.insert_one(dict(t))
    # tell the team: e-mail + the bell of the school's owner (else the admin)
    import html as _h
    e = _h.escape
    link = f"{_base_url()}/service-desk?ticket={t['ticket_id']}"
    body = (f"<div style='font-family:Arial,sans-serif;font-size:14px'><h2 style='color:#e94560'>New complaint {e(t['ticket_no'])}</h2>"
            f"<p><b>School:</b> {e(t['school_name'])}{(', ' + e(t['city'])) if t['city'] else ''}"
            f"{'' if school else ' <i>(not matched to a school in the CRM — check the name)</i>'}<br>"
            f"<b>Contact:</b> {e(t['contact_name'])} · {e(t['contact_phone'])}{(' · ' + e(t['contact_email'])) if t['contact_email'] else ''}<br>"
            f"<b>Item:</b> {e(item_type.title())} {e(t['item_name'])}{(' · S/N ' + e(t['serial_no'])) if t['serial_no'] else ''}"
            f"{(' · Order ' + e(t['order_number'])) if t['order_number'] else ''}<br><b>Problem:</b> {e(category)} · {priority} priority</p>"
            f"<p style='white-space:pre-line'>{e(t['description'])}</p><p><a href='{link}' style='color:#e94560'>Open in SmartShape → Complaints &amp; Returns</a></p></div>")
    try:
        for to in await qr._recipients():
            await qr._send_email(to, f"Complaint {t['ticket_no']}: {t['school_name']} — {category}", body)
    except Exception:
        pass
    try:
        from notify import notify_user
        target = t["school_owner"] or ((await db.users.find_one({"role": "admin"}, {"_id": 0, "email": 1})) or {}).get("email")
        if target:
            await notify_user(target, type="service_ticket", title=f"New complaint {t['ticket_no']} — {t['school_name']}",
                              body=f"{category}: {t['description'][:140]}", ref_type="service_ticket", ref_id=t["ticket_id"],
                              from_name=t["contact_name"])
    except Exception:
        pass
    return {"ok": True, "ticket_no": t["ticket_no"], "track": track, "track_url": f"{_base_url()}/complaint/status/{track}"}


@router.get("/public/complaint/status/{track}")
async def public_status(track: str):
    if not re.fullmatch(r"[a-f0-9]{24}", track or ""):
        raise HTTPException(404, "Not found")
    t = await db.service_tickets.find_one({"track_token": track}, {"_id": 0})
    if not t:
        raise HTTPException(404, "Not found")
    steps = []
    for ev in t.get("timeline") or []:
        a = str(ev.get("action") or "")
        label = next((v for k, v in CUSTOMER_STEP.items() if a.startswith(k)), None)
        if label and (not steps or steps[-1]["label"] != label):
            steps.append({"label": label, "at": str(ev.get("at") or "")[:10]})
    rep, ret = t.get("replacement") or {}, t.get("return") or {}
    company = await db.settings.find_one({"type": "company"}, {"_id": 0, "company_name": 1, "phone": 1, "email": 1}) or {}
    return {"ticket_no": t["ticket_no"], "school_name": t.get("school_name", ""), "category": t.get("category", ""),
            "item": " ".join(x for x in (t.get("item_type", "").title(), t.get("item_code"), t.get("item_name")) if x),
            "registered": str(t.get("created_at") or "")[:10], "status": STATUS_FOR_CUSTOMER.get(t.get("status"), "Received"),
            "done": t.get("status") in CLOSED, "steps": steps,
            "send_back": bool(ret.get("required") and ret.get("status") == "awaiting"),
            "replacement": {"courier": rep.get("courier", ""), "tracking": rep.get("tracking", ""), "sent": str(rep.get("sent_at") or "")[:10]} if rep.get("sent") else None,
            "company": {"name": company.get("company_name", ""), "phone": company.get("phone", ""), "email": company.get("email", "")}}



# ═════════════════════ photos ═════════════════════
# Every photo is opened and re-saved as a JPEG (max 1600 px): that proves it is an
# image, shrinks phone photos ~10x and drops EXIF (incl. GPS). Stored under
# uploads/service/<ticket>/ and served only to logged-in staff.
PHOTO_MAX_BYTES = 10 * 1024 * 1024
PHOTOS_PER_TICKET = 12
PUBLIC_PHOTOS = 5
PUBLIC_PHOTO_WINDOW_MIN = 60


def _jpeg(data: bytes) -> bytes:
    import io
    from PIL import Image, ImageOps
    if not data or len(data) > PHOTO_MAX_BYTES:
        raise HTTPException(400, "Each photo must be under 10 MB")
    try:
        im = Image.open(io.BytesIO(data))
        im = ImageOps.exif_transpose(im)
        im = im.convert("RGB")
    except Exception:
        raise HTTPException(400, "That file is not a photo (use JPG or PNG)")
    im.thumbnail((1600, 1600))
    out = io.BytesIO()
    im.save(out, "JPEG", quality=80, optimize=True)
    return out.getvalue()


async def _store_photos(t: dict, files: list, by: str, limit: int) -> list:
    from routes.inventory_routes import save_file
    have = len(t.get("photos") or [])
    if have + len(files) > limit:
        raise HTTPException(400, f"Up to {limit} photos per complaint")
    added = []
    for f in files:
        data = _jpeg(await f.read())
        path = save_file(f"service/{t['ticket_id']}/{uuid.uuid4().hex[:16]}.jpg", data)
        added.append({"url": f"/api/files/{path}", "by": by, "at": _now(), "kb": len(data) // 1024})
    if added:
        await db.service_tickets.update_one({"ticket_id": t["ticket_id"]},
                                            {"$push": {"photos": {"$each": added}, "timeline": _event({"email": by, "name": by}, f"{len(added)} photo(s) added")},
                                             "$set": {"updated_at": _now()}})
    return added


@router.post("/service/tickets/{tid}/photos")
async def staff_photos(tid: str, request: Request, files: List[UploadFile] = File(...)):
    user = await get_current_user(request)
    if not _allowed(user, True):
        raise HTTPException(403, "You cannot update complaints")
    t = await _get(tid, user)
    await _store_photos(t, files, user.get("name") or user.get("email"), PHOTOS_PER_TICKET)
    return _view(await _get(tid, user))


@router.post("/public/complaint/{track}/photos")
async def public_photos(track: str, files: List[UploadFile] = File(...)):
    """The customer adds photos right after sending the complaint (same page)."""
    if not re.fullmatch(r"[a-f0-9]{24}", track or ""):
        raise HTTPException(404, "Not found")
    t = await db.service_tickets.find_one({"track_token": track, "source": "public_link"}, {"_id": 0})
    if not t:
        raise HTTPException(404, "Not found")
    if datetime.now(timezone.utc) - _parse(t["created_at"]) > timedelta(minutes=PUBLIC_PHOTO_WINDOW_MIN):
        raise HTTPException(400, "Photos can be added only while sending the complaint — please WhatsApp them to us")
    if sum(1 for p in t.get("photos") or [] if p.get("by") == "customer") + len(files) > PUBLIC_PHOTOS:
        raise HTTPException(400, f"Up to {PUBLIC_PHOTOS} photos")
    added = await _store_photos(t, files, "customer", PHOTOS_PER_TICKET)
    return {"ok": True, "added": len(added)}



# ═════════════════════ telling the customer ═════════════════════
# A short message at the moments the customer must act or wants to know:
# registered (when staff registered it), item to send back, replacement on its way,
# resolved / closed. WhatsApp to the complaint's mobile (a reply about their own
# complaint — not marketing, so no marketing consent gate) and e-mail when given.
# Admin can switch it off (settings.service_desk.notify_customer).
CUSTOMER_MSG = {
    "registered": "We have registered your complaint {no} about {what}. Our team will contact you soon.",
    "return": "For complaint {no}: please send the item back to us. Our team will share the address and packing details.",
    "replacement": "For complaint {no}: a replacement has been sent{courier}.",
    "resolved": "Your complaint {no} is resolved. If anything is still wrong, just reply to this message.",
    "rejected": "Your complaint {no} has been closed. Please call us if you would like to discuss it.",
}


async def _notify_customer(t: dict, event: str, extra: dict = None) -> str:
    """Send one update; returns a short line for the timeline ('' when nothing went)."""
    cfg = await db.settings.find_one({"type": "service_desk"}, {"_id": 0, "notify_customer": 1}) or {}
    if cfg.get("notify_customer") is False or event not in CUSTOMER_MSG:
        return ""
    rep = (extra or {}).get("replacement") or t.get("replacement") or {}
    courier = (f" by {rep['courier']}" if rep.get("courier") else "") + (f", tracking no. {rep['tracking']}" if rep.get("tracking") else "")
    what = " ".join(x for x in (t.get("item_code"), t.get("item_name")) if x) or (t.get("item_type") or "your item")
    text = CUSTOMER_MSG[event].format(no=t.get("ticket_no", ""), what=what, courier=courier)
    link = f"{_base_url()}/complaint/status/{await _ensure_track(t)}"
    company = (await db.settings.find_one({"type": "company"}, {"_id": 0, "company_name": 1}) or {}).get("company_name") or "SmartShape"
    body = f"{text}\nFollow it here: {link}\n— {company}"
    sent = []
    if t.get("contact_phone"):
        try:
            from services.wa_send import send_whatsapp
            r = await send_whatsapp(db, to=t["contact_phone"], text=body, kind="service", school_id=t.get("school_id", ""),
                                    ref={"type": "service_ticket", "id": t.get("ticket_id"), "event": event}, enforce_consent=False)
            if (r or {}).get("status") not in ("skipped", "failed", "blocked"):
                sent.append("WhatsApp")
        except Exception:
            pass
    if t.get("contact_email"):
        try:
            import html as _h
            import routes.quotation_request_routes as qr
            ok = await qr._send_email(t["contact_email"], f"Complaint {t.get('ticket_no')} — {company}",
                                      f"<div style='font-family:Arial,sans-serif;font-size:14px'><p>{_h.escape(text)}</p>"
                                      f"<p><a href='{link}'>Follow your complaint</a></p><p>— {_h.escape(company)}</p></div>")
            if ok:
                sent.append("e-mail")
        except Exception:
            pass
    return f"Customer informed by {' and '.join(sent)}" if sent else ""



# ═════════════════════ daily escalation ═════════════════════
async def escalate_overdue(today: str = None) -> dict:
    """Once a day: every open complaint past its reply time rings the bell of the
    person who has it (or the school's owner), and the admin gets one summary.
    A complaint that is still not assigned after its reply time goes to the admin."""
    from notify import notify_user
    today = today or datetime.now(IST).date().isoformat()
    now = datetime.now(timezone.utc)
    admin = ((await db.users.find_one({"role": "admin", "is_active": {"$ne": False}}, {"_id": 0, "email": 1})) or {}).get("email", "")
    late = []
    async for t in db.service_tickets.find({"status": {"$nin": list(CLOSED)}}, {"_id": 0, "timeline": 0, "photos": 0}):
        due = _parse(t.get("sla_due"))
        if due and now > due:
            late.append(t)
    per = {}
    for t in late:
        who = t.get("assigned_to") or t.get("school_owner") or admin
        if who:
            per.setdefault(who, []).append(t)
    for who, items in per.items():
        items.sort(key=lambda x: x.get("sla_due") or "")
        await notify_user(who, type="service_overdue", title=f"{len(items)} complaint(s) past reply time",
                          body="; ".join(f"{x['ticket_no']} {x.get('school_name', '')}" for x in items[:6]),
                          ref_type="service_ticket", ref_id=items[0]["ticket_id"], dedup_key=f"svc-overdue:{who}:{today}")
    if admin and late:
        await notify_user(admin, type="service_overdue", title=f"Service desk: {len(late)} complaint(s) overdue",
                          body=", ".join(sorted({(x.get('assigned_name') or 'not assigned') for x in late}))[:300],
                          ref_type="service_ticket", ref_id=late[0]["ticket_id"], dedup_key=f"svc-overdue-admin:{today}")
    return {"overdue": len(late), "people": len(per)}
