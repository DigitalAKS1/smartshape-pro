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

from fastapi import APIRouter, HTTPException, Request

from auth_utils import get_current_user
from database import db
from rbac import get_team, has_module, sees_all

router = APIRouter()
IST = timezone(timedelta(hours=5, minutes=30))

CATEGORIES = ("Not working / defect", "Damaged in transit", "Wrong item received", "Item missing / short",
              "Poor cutting / quality", "Installation / training", "Spare part needed", "Other")
CHANNELS = ("phone", "whatsapp", "email", "visit", "school_portal", "other")
ITEM_TYPES = ("machine", "die", "product", "other")
PRIORITIES = ("high", "medium", "low")
STATUSES = ("open", "in_progress", "awaiting_customer", "awaiting_return", "in_repair", "resolved", "closed", "rejected")
CLOSED = ("resolved", "closed", "rejected")
RESOLUTIONS = ("repaired_on_site", "repaired_at_factory", "replaced", "spare_part_sent", "refund_credit_note",
               "guidance_training", "no_fault_found", "rejected_out_of_warranty", "other")
SLA_HOURS = {"high": 24, "medium": 72, "low": 168}
DEFAULT_SETTINGS = {"warranty_months": {"machine": 12, "die": 1, "product": 6, "other": 0}}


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
    return {"warranty_months": wm}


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
    await db.settings.update_one({"type": "service_desk"}, {"$set": {"warranty_months": wm}}, upsert=True)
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
        "resolution": {"type": "", "note": ""},
        "timeline": [_event(user, "Complaint registered", b.get("description"))],
        "created_by": user.get("email"), "created_by_name": user.get("name", ""), "created_at": now, "updated_at": now, "closed_at": None,
    }
    if t["assigned_to"]:
        u = await db.users.find_one({"email": t["assigned_to"]}, {"_id": 0, "name": 1})
        t["assigned_name"] = (u or {}).get("name") or t["assigned_to"]
    await db.service_tickets.insert_one(dict(t))
    t.pop("_id", None)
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
    return _view(await _get(tid, user))
