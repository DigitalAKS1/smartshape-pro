"""MIS reports — one engine, many reports.

Every report is a coroutine `fn(db, f) -> dict` registered in REPORTS, where `f`
is {"date_from", "date_to", "agent"} (dates are IST calendar days, inclusive) and
the result is:
    {"columns": [{"key", "label", "type"}],        # type: text|num|money|pct|date
     "rows": [ {...} ],
     "summary": [{"label", "value", "type"}],      # headline tiles
     "chart": {"type": "bar"|"line"|"pie", "x": key, "series": [{"key","label"}], "data": [...]} | None,
     "note": str}
The same dict feeds the screen, the Excel file and the PDF, so the three can never
disagree. Reports only READ.
"""
import collections
from datetime import date, datetime, timedelta, timezone

IST = timezone(timedelta(hours=5, minutes=30))
OPEN_STAGES = ("new", "contacted", "demo", "quoted", "negotiation")
STAGE_LABEL = {"new": "New", "contacted": "Contacted", "demo": "Demo", "quoted": "Quoted",
               "negotiation": "Negotiation", "won": "Won", "lost": "Lost"}


def _day(ts) -> str:
    """IST calendar day (YYYY-MM-DD) of an ISO timestamp / date string; '' if unusable."""
    s = str(ts or "").strip()
    if not s or s == "None":
        return ""
    if len(s) <= 10:
        return s[:10]
    try:
        d = datetime.fromisoformat(s.replace("Z", "+00:00").replace(" ", "T"))
        if d.tzinfo is None:
            d = d.replace(tzinfo=timezone.utc)
        return d.astimezone(IST).date().isoformat()
    except Exception:
        return s[:10]


def _window(f: dict) -> dict:
    """Mongo pre-filter on an ISO-string timestamp (one day of slack each side for
    the UTC→IST shift); rows are then kept exactly with `_inside`."""
    lo = (date.fromisoformat(f["date_from"]) - timedelta(days=1)).isoformat()
    hi = (date.fromisoformat(f["date_to"]) + timedelta(days=2)).isoformat()
    return {"$gte": lo, "$lt": hi}


def _inside(ts, f: dict) -> bool:
    d = _day(ts)
    return bool(d) and f["date_from"] <= d <= f["date_to"]


def _num(v) -> float:
    try:
        return float(v or 0)
    except Exception:
        return 0.0


def _pct(a, b) -> float:
    return round(100.0 * a / b, 1) if b else 0.0


def _col(key, label, type_="text"):
    return {"key": key, "label": label, "type": type_}


async def _people(db) -> dict:
    """email → display name for every user (active or not, so old rows still get a name)."""
    out = {}
    async for u in db.users.find({}, {"_id": 0, "email": 1, "name": 1}):
        if u.get("email"):
            out[u["email"]] = u.get("name") or u["email"]
    return out


def _who(email, people):
    if email in ("system", "drip", "import"):
        return "System (automatic)"
    return people.get(email) or (email or "Unassigned")


def _agent_ok(email, f):
    return not f.get("agent") or email == f["agent"]


# ───────────────────────────── 1. Agent performance ─────────────────────────────
async def agent_performance(db, f):
    people = await _people(db)
    A = collections.defaultdict(lambda: collections.Counter())
    async for l in db.leads.find({"is_deleted": {"$ne": True}}, {"_id": 0, "assigned_to": 1, "created_at": 1, "stage": 1, "next_followup_date": 1}):
        e = l.get("assigned_to") or ""
        if l.get("stage") in OPEN_STAGES:
            A[e]["open_leads"] += 1
            fu = str(l.get("next_followup_date") or "")[:10]
            if fu and fu < f["date_to"]:
                A[e]["overdue_followups"] += 1
        if _inside(l.get("created_at"), f):
            A[e]["new_leads"] += 1
    async for n in db.call_notes.find({"created_at": _window(f)}, {"_id": 0, "created_by": 1, "created_at": 1, "outcome": 1, "type": 1}):
        if _inside(n.get("created_at"), f) and (n.get("type") or "call") == "call":
            A[n.get("created_by") or ""]["calls"] += 1
            if str(n.get("outcome") or "").lower() in ("connected", "answered", "interested", "spoke"):
                A[n.get("created_by") or ""]["connected"] += 1
    async for v in db.visit_plans.find({}, {"_id": 0, "assigned_to": 1, "visit_date": 1, "status": 1}):
        if _inside(v.get("visit_date"), f) and v.get("status") in ("completed", "visited", "in_progress"):
            A[v.get("assigned_to") or ""]["visits"] += 1
    async for q in db.quotations.find({"created_at": _window(f)}, {"_id": 0, "sales_person_email": 1, "created_by": 1, "created_at": 1, "grand_total": 1}):
        if _inside(q.get("created_at"), f):
            e = q.get("sales_person_email") or q.get("created_by") or ""
            A[e]["quotes"] += 1
            A[e]["quote_value"] += _num(q.get("grand_total"))
    async for o in db.orders.find({"created_at": _window(f)}, {"_id": 0, "sales_person_email": 1, "created_by": 1, "created_at": 1, "grand_total": 1, "order_status": 1, "payment_received": 1, "total_paid": 1}):
        if _inside(o.get("created_at"), f) and o.get("order_status") != "cancelled":
            e = o.get("sales_person_email") or o.get("created_by") or ""
            A[e]["orders"] += 1
            A[e]["order_value"] += _num(o.get("grand_total"))
            A[e]["collected"] += _num(o.get("total_paid") or o.get("payment_received"))
    rows = []
    for e, c in A.items():
        if not e or not _agent_ok(e, f) or not (c["new_leads"] or c["calls"] or c["visits"] or c["quotes"] or c["orders"] or c["open_leads"]):
            continue
        rows.append({"agent": _who(e, people), "new_leads": c["new_leads"], "open_leads": c["open_leads"],
                     "calls": c["calls"], "connected": c["connected"], "visits": c["visits"],
                     "quotes": c["quotes"], "quote_value": round(c["quote_value"]),
                     "orders": c["orders"], "order_value": round(c["order_value"]),
                     "conversion": _pct(c["orders"], c["quotes"]), "collected": round(c["collected"]),
                     "overdue_followups": c["overdue_followups"]})
    rows.sort(key=lambda r: (-r["order_value"], -r["quote_value"], -r["calls"]))
    return {
        "columns": [_col("agent", "Agent"), _col("new_leads", "New Leads", "num"), _col("open_leads", "Open Leads", "num"),
                    _col("calls", "Calls", "num"), _col("connected", "Connected", "num"), _col("visits", "Visits", "num"),
                    _col("quotes", "Quotations", "num"), _col("quote_value", "Quoted Value", "money"),
                    _col("orders", "Orders", "num"), _col("order_value", "Order Value", "money"),
                    _col("conversion", "Quote→Order %", "pct"), _col("collected", "Collected", "money"),
                    _col("overdue_followups", "Overdue Follow-ups", "num")],
        "rows": rows,
        "summary": [{"label": "Agents", "value": len(rows), "type": "num"},
                    {"label": "Calls", "value": sum(r["calls"] for r in rows), "type": "num"},
                    {"label": "Quoted", "value": sum(r["quote_value"] for r in rows), "type": "money"},
                    {"label": "Orders", "value": sum(r["order_value"] for r in rows), "type": "money"},
                    {"label": "Overdue follow-ups", "value": sum(r["overdue_followups"] for r in rows), "type": "num"}],
        "chart": {"type": "bar", "x": "agent", "data": rows[:12],
                  "series": [{"key": "quote_value", "label": "Quoted Value"}, {"key": "order_value", "label": "Order Value"}]},
        "note": "Open leads and overdue follow-ups are as of today; everything else is for the chosen dates.",
    }


# ───────────────────────────── 2. Call report ─────────────────────────────
async def call_report(db, f):
    people = await _people(db)
    notes = [n async for n in db.call_notes.find({"created_at": _window(f)}, {"_id": 0})]
    notes = [n for n in notes if _inside(n.get("created_at"), f) and (n.get("type") or "call") == "call"
             and _agent_ok(n.get("created_by"), f)]
    cids = list({n.get("contact_id") for n in notes if n.get("contact_id")})
    contacts = {c["contact_id"]: c async for c in db.contacts.find({"contact_id": {"$in": cids}}, {"_id": 0, "contact_id": 1, "name": 1, "phone": 1, "school_id": 1, "company": 1})}
    sids = list({c.get("school_id") for c in contacts.values() if c.get("school_id")})
    schools = {s["school_id"]: s.get("school_name", "") async for s in db.schools.find({"school_id": {"$in": sids}}, {"_id": 0, "school_id": 1, "school_name": 1})}
    rows, per_day = [], collections.Counter()
    for n in sorted(notes, key=lambda x: str(x.get("created_at")), reverse=True):
        c = contacts.get(n.get("contact_id")) or {}
        d = _day(n.get("created_at"))
        per_day[d] += 1
        rows.append({"date": d, "agent": n.get("created_by_name") or _who(n.get("created_by"), people),
                     "contact": c.get("name", ""), "phone": str(c.get("phone") or ""),
                     "school": schools.get(c.get("school_id")) or c.get("company", ""),
                     "outcome": (n.get("outcome") or "not recorded").replace("_", " ").title(),
                     "note": str(n.get("content") or "")[:300]})
    by_out = collections.Counter(r["outcome"] for r in rows)
    connected = sum(v for k, v in by_out.items() if k.lower() in ("connected", "answered", "interested", "spoke"))
    return {
        "columns": [_col("date", "Date", "date"), _col("agent", "Agent"), _col("contact", "Contact"), _col("phone", "Phone"),
                    _col("school", "School"), _col("outcome", "Outcome"), _col("note", "Note")],
        "rows": rows,
        "summary": [{"label": "Calls", "value": len(rows), "type": "num"},
                    {"label": "Connected", "value": connected, "type": "num"},
                    {"label": "Connect rate", "value": _pct(connected, len(rows)), "type": "pct"},
                    {"label": "Agents calling", "value": len({r["agent"] for r in rows}), "type": "num"}],
        "chart": {"type": "line", "x": "date", "series": [{"key": "calls", "label": "Calls"}],
                  "data": [{"date": d, "calls": per_day[d]} for d in sorted(per_day)]},
        "note": "Calls logged by the team in the app (Call Log / contact notes).",
    }


# ───────────────────────────── 3. Sales report ─────────────────────────────
async def sales_report(db, f):
    people = await _people(db)
    rows, by_month = [], collections.Counter()
    async for o in db.orders.find({"created_at": _window(f)}, {"_id": 0}).sort("created_at", -1):
        e = o.get("sales_person_email") or o.get("created_by") or ""
        if not _inside(o.get("created_at"), f) or not _agent_ok(e, f):
            continue
        total, paid = _num(o.get("grand_total")), _num(o.get("total_paid") or o.get("payment_received"))
        d = _day(o.get("created_at"))
        if o.get("order_status") != "cancelled":
            by_month[d[:7]] += total
        rows.append({"date": d, "order_no": o.get("order_number", ""), "quote_no": o.get("quote_number", ""),
                     "school": o.get("school_name", ""), "agent": _who(e, people), "package": o.get("package_name", ""),
                     "value": round(total), "paid": round(paid), "balance": round(max(total - paid, 0)),
                     "status": str(o.get("order_status") or "").replace("_", " ").title(),
                     "stage": str(o.get("production_stage") or "").replace("_", " ").title()})
    live = [r for r in rows if r["status"] != "Cancelled"]
    return {
        "columns": [_col("date", "Date", "date"), _col("order_no", "Order No."), _col("quote_no", "Quote No."),
                    _col("school", "School"), _col("agent", "Sales Person"), _col("package", "Package"),
                    _col("value", "Order Value", "money"), _col("paid", "Received", "money"),
                    _col("balance", "Balance", "money"), _col("status", "Status"), _col("stage", "Stage")],
        "rows": rows,
        "summary": [{"label": "Orders", "value": len(live), "type": "num"},
                    {"label": "Sales value", "value": sum(r["value"] for r in live), "type": "money"},
                    {"label": "Received", "value": sum(r["paid"] for r in live), "type": "money"},
                    {"label": "Balance", "value": sum(r["balance"] for r in live), "type": "money"},
                    {"label": "Average order", "value": round(sum(r["value"] for r in live) / len(live)) if live else 0, "type": "money"}],
        "chart": {"type": "bar", "x": "month", "series": [{"key": "sales", "label": "Sales value"}],
                  "data": [{"month": m, "sales": round(by_month[m])} for m in sorted(by_month)]},
        "note": "Cancelled orders are listed but not counted in the totals.",
    }


# ───────────────────────────── 4. Quotation report ─────────────────────────────
async def quotation_report(db, f):
    people = await _people(db)
    today = datetime.now(IST).date()
    rows = []
    async for q in db.quotations.find({"created_at": _window(f)}, {"_id": 0, "lines": 0}).sort("created_at", -1):
        e = q.get("sales_person_email") or q.get("created_by") or ""
        if not _inside(q.get("created_at"), f) or not _agent_ok(e, f):
            continue
        d = _day(q.get("created_at"))
        status = str(q.get("quotation_status") or "draft")
        rows.append({"date": d, "quote_no": q.get("quote_number", ""), "school": q.get("school_name", ""),
                     "city": q.get("city", ""), "agent": q.get("sales_person_name") or _who(e, people),
                     "package": q.get("package_name", ""), "value": round(_num(q.get("grand_total"))),
                     "currency": q.get("currency") or "INR", "status": status.title(),
                     "age_days": (today - date.fromisoformat(d)).days if status not in ("confirmed", "cancelled") else 0})
    by = collections.Counter(r["status"] for r in rows)
    won = [r for r in rows if r["status"] == "Confirmed"]
    return {
        "columns": [_col("date", "Date", "date"), _col("quote_no", "Quote No."), _col("school", "School"), _col("city", "City"),
                    _col("agent", "Sales Person"), _col("package", "Package"), _col("value", "Value", "money"),
                    _col("currency", "Currency"), _col("status", "Status"), _col("age_days", "Days Open", "num")],
        "rows": rows,
        "summary": [{"label": "Quotations", "value": len(rows), "type": "num"},
                    {"label": "Quoted value", "value": sum(r["value"] for r in rows), "type": "money"},
                    {"label": "Confirmed", "value": len(won), "type": "num"},
                    {"label": "Confirmed value", "value": sum(r["value"] for r in won), "type": "money"},
                    {"label": "Win rate", "value": _pct(len(won), len(rows)), "type": "pct"}],
        "chart": {"type": "pie", "x": "status", "series": [{"key": "count", "label": "Quotations"}],
                  "data": [{"status": k, "count": v} for k, v in by.most_common()]},
        "note": "Values are in each quotation's own currency.",
    }


# ───────────────────────────── 5. Dispatch report ─────────────────────────────
async def dispatch_report(db, f):
    today = datetime.now(IST).date()
    disp = {}
    async for d in db.dispatches.find({}, {"_id": 0}):
        disp[d.get("order_id")] = d
    rows = []
    async for o in db.orders.find({"created_at": _window(f)}, {"_id": 0}).sort("created_at", -1):
        if not _inside(o.get("created_at"), f) or o.get("order_status") == "cancelled":
            continue
        d = disp.get(o.get("order_id")) or {}
        sent = _day(o.get("dispatch_date") or d.get("dispatch_date"))
        od = _day(o.get("created_at"))
        rows.append({"order_date": od, "order_no": o.get("order_number", ""), "school": o.get("school_name", ""),
                     "ship_to": str(o.get("ship_to") or "").replace("\n", ", "),
                     "stage": str(o.get("production_stage") or "").replace("_", " ").title(),
                     "dispatch_date": sent, "courier": d.get("courier_name", ""), "tracking": d.get("tracking_number", ""),
                     "status": "Dispatched" if sent else "Pending",
                     "days": ((date.fromisoformat(sent) if sent else today) - date.fromisoformat(od)).days,
                     "value": round(_num(o.get("grand_total")))})
    pend = [r for r in rows if r["status"] == "Pending"]
    done = [r for r in rows if r["status"] == "Dispatched"]
    return {
        "columns": [_col("order_date", "Order Date", "date"), _col("order_no", "Order No."), _col("school", "School"),
                    _col("ship_to", "Ship To"), _col("stage", "Stage"), _col("status", "Dispatch"),
                    _col("dispatch_date", "Dispatch Date", "date"), _col("days", "Days (order→dispatch / waiting)", "num"),
                    _col("courier", "Courier"), _col("tracking", "Tracking No."), _col("value", "Order Value", "money")],
        "rows": rows,
        "summary": [{"label": "Orders", "value": len(rows), "type": "num"},
                    {"label": "Dispatched", "value": len(done), "type": "num"},
                    {"label": "Pending dispatch", "value": len(pend), "type": "num"},
                    {"label": "Pending value", "value": sum(r["value"] for r in pend), "type": "money"},
                    {"label": "Avg days to dispatch", "value": round(sum(r["days"] for r in done) / len(done), 1) if done else 0, "type": "num"}],
        "chart": {"type": "pie", "x": "status", "series": [{"key": "count", "label": "Orders"}],
                  "data": [{"status": "Dispatched", "count": len(done)}, {"status": "Pending", "count": len(pend)}]},
        "note": "For a pending order, Days = how long it has been waiting since the order date.",
    }


# ───────────────────────────── 6. Purchase report ─────────────────────────────
async def purchase_report(db, f):
    rows, by_vendor = [], collections.Counter()
    async for p in db.purchase_orders.find({"created_at": _window(f)}, {"_id": 0}).sort("created_at", -1):
        if not _inside(p.get("created_at"), f):
            continue
        lines = p.get("lines") or []
        ordered = sum(_num(l.get("qty") or l.get("quantity")) for l in lines)
        received = sum(_num(l.get("received_qty") or l.get("qty_received")) for l in lines)
        total = _num(p.get("grand_total"))
        if p.get("status") != "cancelled":
            by_vendor[p.get("vendor_name") or "—"] += total
        rows.append({"date": _day(p.get("created_at")), "po_no": p.get("po_no", ""), "vendor": p.get("vendor_name", ""),
                     "items": len(lines), "ordered_qty": ordered, "received_qty": received,
                     "pending_qty": max(ordered - received, 0), "subtotal": round(_num(p.get("subtotal"))),
                     "tax": round(_num(p.get("tax_total"))), "total": round(total),
                     "expected": _day(p.get("expected_date")), "status": str(p.get("status") or "").replace("_", " ").title()})
    live = [r for r in rows if r["status"] != "Cancelled"]
    return {
        "columns": [_col("date", "PO Date", "date"), _col("po_no", "PO No."), _col("vendor", "Vendor"), _col("items", "Items", "num"),
                    _col("ordered_qty", "Ordered Qty", "num"), _col("received_qty", "Received Qty", "num"),
                    _col("pending_qty", "Pending Qty", "num"), _col("subtotal", "Subtotal", "money"), _col("tax", "Tax", "money"),
                    _col("total", "PO Value", "money"), _col("expected", "Expected", "date"), _col("status", "Status")],
        "rows": rows,
        "summary": [{"label": "Purchase orders", "value": len(live), "type": "num"},
                    {"label": "Purchase value", "value": sum(r["total"] for r in live), "type": "money"},
                    {"label": "Pending qty", "value": sum(r["pending_qty"] for r in live), "type": "num"},
                    {"label": "Vendors", "value": len({r["vendor"] for r in live}), "type": "num"}],
        "chart": {"type": "bar", "x": "vendor", "series": [{"key": "value", "label": "Purchase value"}],
                  "data": [{"vendor": k, "value": round(v)} for k, v in by_vendor.most_common(12)]},
        "note": "Cancelled purchase orders are listed but not counted in the totals.",
    }


# ───────────────────────────── 7. Lead pipeline ─────────────────────────────
async def lead_pipeline(db, f):
    people = await _people(db)
    today = datetime.now(IST).date()
    P = collections.defaultdict(collections.Counter)
    stages = collections.Counter()
    async for l in db.leads.find({"is_deleted": {"$ne": True}}, {"_id": 0, "assigned_to": 1, "stage": 1, "last_activity_date": 1, "created_at": 1}):
        e = l.get("assigned_to") or ""
        if not _agent_ok(e, f):
            continue
        st = l.get("stage") or "new"
        P[e][st] += 1
        stages[st] += 1
        if st in OPEN_STAGES:
            last = _day(l.get("last_activity_date") or l.get("created_at"))
            if last and (today - date.fromisoformat(last)).days > 14:
                P[e]["stale"] += 1
    order = [s for s in list(OPEN_STAGES) + ["won", "lost"]]
    rows = []
    for e, c in P.items():
        open_n = sum(c[s] for s in OPEN_STAGES)
        rows.append({"agent": _who(e, people), **{s: c[s] for s in order}, "open": open_n,
                     "stale": c["stale"], "win_rate": _pct(c["won"], c["won"] + c["lost"])})
    rows.sort(key=lambda r: -r["open"])
    return {
        "columns": [_col("agent", "Agent")] + [_col(s, STAGE_LABEL[s], "num") for s in order]
                   + [_col("open", "Open Total", "num"), _col("stale", "No activity 14d+", "num"), _col("win_rate", "Win %", "pct")],
        "rows": rows,
        "summary": [{"label": "Open leads", "value": sum(r["open"] for r in rows), "type": "num"},
                    {"label": "Won", "value": stages["won"], "type": "num"},
                    {"label": "Lost", "value": stages["lost"], "type": "num"},
                    {"label": "Going cold (14d+)", "value": sum(r["stale"] for r in rows), "type": "num"}],
        "chart": {"type": "bar", "x": "stage", "series": [{"key": "leads", "label": "Leads"}],
                  "data": [{"stage": STAGE_LABEL[s], "leads": stages[s]} for s in order]},
        "note": "A snapshot of the pipeline as of today (dates are not applied).",
    }


# ───────────────────────────── 8. Missing entry ─────────────────────────────
async def missing_entry(db, f):
    """What each agent has left incomplete — schools, contacts, leads, quotations."""
    people = await _people(db)
    rows = []

    def add(owner, kind, name, missing, ref=""):
        if _agent_ok(owner, f):
            rows.append({"agent": _who(owner, people), "record": kind, "name": name, "missing": ", ".join(missing), "ref": ref})

    with_contact = set(await db.contacts.distinct("school_id", {"is_deleted": {"$ne": True}, "school_id": {"$nin": [None, ""]}}))
    req = (("address", "Address"), ("city", "City"), ("state", "State"), ("pincode", "Pincode"), ("phone", "School Phone"))
    async for s in db.schools.find({"is_deleted": {"$ne": True}}, {"_id": 0, "school_id": 1, "school_name": 1, "assigned_to": 1, "landline": 1, **{k: 1 for k, _ in req}}):
        miss = [lab for k, lab in req if not str(s.get(k) or "").strip()
                and not (k == "phone" and str(s.get("landline") or "").strip())]
        if s.get("school_id") not in with_contact:
            miss.append("Contact person")
        if miss:
            add(s.get("assigned_to") or "", "School", s.get("school_name", ""), miss, s.get("school_id", ""))
    owner_of = {}
    async for s in db.schools.find({"is_deleted": {"$ne": True}}, {"_id": 0, "school_id": 1, "assigned_to": 1}):
        owner_of[s["school_id"]] = s.get("assigned_to") or ""
    async for c in db.contacts.find({"is_deleted": {"$ne": True}}, {"_id": 0, "contact_id": 1, "name": 1, "phone": 1, "email": 1, "designation": 1, "school_id": 1, "assigned_to": 1, "created_by": 1}):
        miss = [lab for k, lab in (("phone", "Mobile"), ("designation", "Designation")) if not str(c.get(k) or "").strip()]
        if not str(c.get("school_id") or "").strip():
            miss.append("School link")
        if miss:
            add(c.get("assigned_to") or owner_of.get(c.get("school_id")) or c.get("created_by") or "", "Contact", c.get("name", ""), miss, c.get("contact_id", ""))
    async for l in db.leads.find({"is_deleted": {"$ne": True}, "stage": {"$in": list(OPEN_STAGES)}}, {"_id": 0, "lead_id": 1, "company_name": 1, "school_name": 1, "assigned_to": 1, "next_followup_date": 1, "contact_phone": 1, "contact_name": 1, "lead_type": 1}):
        miss = [lab for k, lab in (("next_followup_date", "Next follow-up date"), ("contact_phone", "Contact phone"), ("contact_name", "Contact name")) if not str(l.get(k) or "").strip()]
        if miss:
            add(l.get("assigned_to") or "", "Lead", l.get("school_name") or l.get("company_name") or "", miss, l.get("lead_id", ""))
    async for q in db.quotations.find({"created_at": _window(f)}, {"_id": 0, "quote_number": 1, "school_name": 1, "sales_person_email": 1, "created_by": 1, "created_at": 1, "address": 1, "customer_phone": 1, "customer_email": 1, "pincode": 1, "quotation_status": 1}):
        if not _inside(q.get("created_at"), f) or q.get("quotation_status") == "cancelled":
            continue
        miss = [lab for k, lab in (("address", "Billing address"), ("pincode", "Pincode"), ("customer_phone", "Phone"), ("customer_email", "Email")) if not str(q.get(k) or "").strip()]
        if miss:
            add(q.get("sales_person_email") or q.get("created_by") or "", "Quotation", f"{q.get('quote_number', '')} — {q.get('school_name', '')}", miss, q.get("quote_number", ""))
    per = collections.defaultdict(collections.Counter)
    for r in rows:
        per[r["agent"]][r["record"]] += 1
    chart = sorted(({"agent": a, **{k: c[k] for k in ("School", "Contact", "Lead", "Quotation")}, "total": sum(c.values())} for a, c in per.items()), key=lambda x: -x["total"])
    rows.sort(key=lambda r: (r["agent"], r["record"], r["name"]))
    kinds = collections.Counter(r["record"] for r in rows)
    return {
        "columns": [_col("agent", "Agent"), _col("record", "Record"), _col("name", "Name"), _col("missing", "Missing Information"), _col("ref", "ID")],
        "rows": rows,
        "summary": [{"label": "Incomplete records", "value": len(rows), "type": "num"},
                    {"label": "Schools", "value": kinds["School"], "type": "num"},
                    {"label": "Contacts", "value": kinds["Contact"], "type": "num"},
                    {"label": "Open leads", "value": kinds["Lead"], "type": "num"},
                    {"label": "Quotations", "value": kinds["Quotation"], "type": "num"}],
        "chart": {"type": "bar", "x": "agent", "data": chart[:12], "stacked": True,
                  "series": [{"key": "School", "label": "Schools"}, {"key": "Contact", "label": "Contacts"},
                             {"key": "Lead", "label": "Leads"}, {"key": "Quotation", "label": "Quotations"}]},
        "note": "Schools, contacts and open leads are as of today; quotations are for the chosen dates. 'Unassigned' = no owner.",
    }


# ───────────────────────────── 9. Stock report ─────────────────────────────
async def stock_report(db, f):
    rows = []
    async for d in db.dies.find({"is_active": {"$ne": False}}, {"_id": 0, "code": 1, "name": 1, "type": 1, "product_type": 1, "stock_qty": 1, "reserved_qty": 1, "min_level": 1, "is_archived": 1}):
        if d.get("is_archived"):
            continue
        stock, res, mn = _num(d.get("stock_qty")), _num(d.get("reserved_qty")), _num(d.get("min_level"))
        avail = stock - res
        rows.append({"code": d.get("code", ""), "name": d.get("name", ""), "type": d.get("product_type") or d.get("type", ""),
                     "stock": stock, "reserved": res, "available": avail, "min_level": mn,
                     "to_buy": max(mn - avail, 0),
                     "status": "Out of stock" if avail <= 0 else "Low" if avail < mn else "OK"})
    rank = {"Out of stock": 0, "Low": 1, "OK": 2}
    rows.sort(key=lambda r: (rank[r["status"]], r["code"]))
    by = collections.Counter(r["status"] for r in rows)
    return {
        "columns": [_col("code", "Code"), _col("name", "Item"), _col("type", "Type"), _col("stock", "In Stock", "num"),
                    _col("reserved", "Reserved", "num"), _col("available", "Available", "num"), _col("min_level", "Min Level", "num"),
                    _col("to_buy", "To Buy", "num"), _col("status", "Status")],
        "rows": rows,
        "summary": [{"label": "Items", "value": len(rows), "type": "num"},
                    {"label": "Units in stock", "value": sum(r["stock"] for r in rows), "type": "num"},
                    {"label": "Reserved", "value": sum(r["reserved"] for r in rows), "type": "num"},
                    {"label": "Low", "value": by["Low"], "type": "num"},
                    {"label": "Out of stock", "value": by["Out of stock"], "type": "num"}],
        "chart": {"type": "pie", "x": "status", "series": [{"key": "count", "label": "Items"}],
                  "data": [{"status": k, "count": by[k]} for k in ("OK", "Low", "Out of stock") if by[k]]},
        "note": "Stock as of now (dates are not applied). Available = In Stock − Reserved.",
    }


# ───────────────────────────── 10. Collection report ─────────────────────────────
async def collection_report(db, f):
    people = await _people(db)
    today = datetime.now(IST).date()
    rows, buckets = [], collections.Counter()
    async for o in db.orders.find({"order_status": {"$ne": "cancelled"}}, {"_id": 0}).sort("created_at", 1):
        e = o.get("sales_person_email") or o.get("created_by") or ""
        total, paid = _num(o.get("grand_total")), _num(o.get("total_paid") or o.get("payment_received"))
        bal = round(total - paid)
        if bal <= 0 or not _agent_ok(e, f):
            continue
        d = _day(o.get("created_at"))
        age = (today - date.fromisoformat(d)).days if d else 0
        b = "0–30 days" if age <= 30 else "31–60 days" if age <= 60 else "61–90 days" if age <= 90 else "90+ days"
        buckets[b] += bal
        rows.append({"order_date": d, "order_no": o.get("order_number", ""), "school": o.get("school_name", ""),
                     "agent": _who(e, people), "value": round(total), "paid": round(paid), "balance": bal,
                     "paid_pct": _pct(paid, total), "age_days": age, "bucket": b})
    rows.sort(key=lambda r: -r["age_days"])
    return {
        "columns": [_col("order_date", "Order Date", "date"), _col("order_no", "Order No."), _col("school", "School"),
                    _col("agent", "Sales Person"), _col("value", "Order Value", "money"), _col("paid", "Received", "money"),
                    _col("balance", "Balance Due", "money"), _col("paid_pct", "Paid %", "pct"),
                    _col("age_days", "Age (days)", "num"), _col("bucket", "Ageing")],
        "rows": rows,
        "summary": [{"label": "Orders with balance", "value": len(rows), "type": "num"},
                    {"label": "Total due", "value": sum(r["balance"] for r in rows), "type": "money"},
                    {"label": "Due 90+ days", "value": buckets["90+ days"], "type": "money"}],
        "chart": {"type": "bar", "x": "bucket", "series": [{"key": "due", "label": "Balance due"}],
                  "data": [{"bucket": b, "due": buckets[b]} for b in ("0–30 days", "31–60 days", "61–90 days", "90+ days")]},
        "note": "Every order with money still to collect, oldest first (dates are not applied).",
    }


# ───────────────────────────── 11. Visit report ─────────────────────────────
async def visit_report(db, f):
    rows = []
    async for v in db.visit_plans.find({}, {"_id": 0, "photos": 0}).sort("visit_date", -1):
        if not _inside(v.get("visit_date"), f) or not _agent_ok(v.get("assigned_to"), f):
            continue
        rows.append({"date": _day(v.get("visit_date")), "agent": v.get("assigned_name") or v.get("assigned_to", ""),
                     "school": v.get("school_name") or v.get("lead_name", ""), "purpose": v.get("purpose", ""),
                     "status": str(v.get("status") or "planned").replace("_", " ").title(),
                     "check_in": str(v.get("check_in_time") or "")[11:16], "check_out": str(v.get("check_out_time") or "")[11:16]
                     if v.get("check_out_time") else "", "place": v.get("check_in_address") or v.get("planned_address", ""),
                     "outcome": v.get("outcome", ""), "notes": str(v.get("visit_notes") or "")[:200]})
    by = collections.Counter(r["agent"] for r in rows)
    done = sum(1 for r in rows if r["status"] in ("Completed", "Visited"))
    return {
        "columns": [_col("date", "Visit Date", "date"), _col("agent", "Agent"), _col("school", "School"), _col("purpose", "Purpose"),
                    _col("status", "Status"), _col("check_in", "Check-in (UTC)"), _col("check_out", "Check-out (UTC)"),
                    _col("place", "Place"), _col("outcome", "Outcome"), _col("notes", "Notes")],
        "rows": rows,
        "summary": [{"label": "Visits planned", "value": len(rows), "type": "num"},
                    {"label": "Completed", "value": done, "type": "num"},
                    {"label": "Completion", "value": _pct(done, len(rows)), "type": "pct"}],
        "chart": {"type": "bar", "x": "agent", "series": [{"key": "visits", "label": "Visits"}],
                  "data": [{"agent": k, "visits": v} for k, v in by.most_common(12)]},
        "note": "",
    }


# ───────────────────────────── 12. Task report ─────────────────────────────
async def task_report(db, f):
    today = datetime.now(IST).date().isoformat()
    E = collections.defaultdict(collections.Counter)
    async for t in db.del_task_instances.find({}, {"_id": 0, "emp_name": 1, "due_date": 1, "status": 1, "completed_at": 1}):
        n = t.get("emp_name") or "—"
        st = t.get("status") or "pending"
        if st in ("completed", "verified", "done"):
            if _inside(t.get("completed_at") or t.get("due_date"), f):
                E[n]["completed"] += 1
                if _day(t.get("completed_at")) and _day(t.get("completed_at")) <= str(t.get("due_date") or "")[:10]:
                    E[n]["on_time"] += 1
        else:
            E[n]["pending"] += 1
            if str(t.get("due_date") or "")[:10] < today:
                E[n]["overdue"] += 1
    rows = [{"employee": n, "completed": c["completed"], "on_time": c["on_time"], "on_time_pct": _pct(c["on_time"], c["completed"]),
             "pending": c["pending"], "overdue": c["overdue"]} for n, c in E.items()]
    rows.sort(key=lambda r: (-r["overdue"], -r["pending"]))
    return {
        "columns": [_col("employee", "Employee"), _col("completed", "Completed", "num"), _col("on_time", "On Time", "num"),
                    _col("on_time_pct", "On-time %", "pct"), _col("pending", "Pending", "num"), _col("overdue", "Overdue", "num")],
        "rows": rows,
        "summary": [{"label": "Completed", "value": sum(r["completed"] for r in rows), "type": "num"},
                    {"label": "Pending", "value": sum(r["pending"] for r in rows), "type": "num"},
                    {"label": "Overdue", "value": sum(r["overdue"] for r in rows), "type": "num"}],
        "chart": {"type": "bar", "x": "employee", "data": rows[:12],
                  "series": [{"key": "completed", "label": "Completed"}, {"key": "pending", "label": "Pending"}, {"key": "overdue", "label": "Overdue"}]},
        "note": "Completed = finished in the chosen dates; Pending and Overdue are as of today.",
    }


# ───────────────────────────── 0. Business summary ─────────────────────────────
def previous_period(f: dict) -> dict:
    """The period of the same length that ends the day before this one starts."""
    d1, d2 = date.fromisoformat(f["date_from"]), date.fromisoformat(f["date_to"])
    span = (d2 - d1).days + 1
    return {**f, "date_from": (d1 - timedelta(days=span)).isoformat(), "date_to": (d1 - timedelta(days=1)).isoformat()}


async def _kpis(db, f: dict) -> dict:
    k = collections.Counter()
    async for l in db.leads.find({"is_deleted": {"$ne": True}, "created_at": _window(f)}, {"_id": 0, "assigned_to": 1, "created_at": 1}):
        if _inside(l.get("created_at"), f) and _agent_ok(l.get("assigned_to"), f):
            k["leads"] += 1
    async for n in db.call_notes.find({"created_at": _window(f)}, {"_id": 0, "created_by": 1, "created_at": 1, "outcome": 1, "type": 1}):
        if _inside(n.get("created_at"), f) and (n.get("type") or "call") == "call" and _agent_ok(n.get("created_by"), f):
            k["calls"] += 1
            if str(n.get("outcome") or "").lower() in ("connected", "answered", "interested", "spoke"):
                k["connected"] += 1
    async for v in db.visit_plans.find({}, {"_id": 0, "assigned_to": 1, "visit_date": 1, "status": 1}):
        if _inside(v.get("visit_date"), f) and v.get("status") in ("completed", "visited", "in_progress") and _agent_ok(v.get("assigned_to"), f):
            k["visits"] += 1
    async for q in db.quotations.find({"created_at": _window(f)}, {"_id": 0, "sales_person_email": 1, "created_by": 1, "created_at": 1, "grand_total": 1}):
        if _inside(q.get("created_at"), f) and _agent_ok(q.get("sales_person_email") or q.get("created_by"), f):
            k["quotes"] += 1
            k["quote_value"] += _num(q.get("grand_total"))
    order_owner = {}
    async for o in db.orders.find({}, {"_id": 0, "order_id": 1, "sales_person_email": 1, "created_by": 1, "created_at": 1, "grand_total": 1, "order_status": 1, "dispatch_date": 1}):
        e = o.get("sales_person_email") or o.get("created_by") or ""
        order_owner[o.get("order_id")] = e
        if o.get("order_status") == "cancelled" or not _agent_ok(e, f):
            continue
        if _inside(o.get("created_at"), f):
            k["orders"] += 1
            k["order_value"] += _num(o.get("grand_total"))
        if _inside(o.get("dispatch_date"), f):
            k["dispatched"] += 1
    async for p in db.payments.find({}, {"_id": 0, "order_id": 1, "amount": 1, "payment_date": 1, "created_at": 1}):
        if _inside(p.get("payment_date") or p.get("created_at"), f) and _agent_ok(order_owner.get(p.get("order_id"), ""), f):
            k["received"] += _num(p.get("amount"))
    if not f.get("agent"):
        async for s in db.schools.find({"is_deleted": {"$ne": True}, "created_at": _window(f)}, {"_id": 0, "created_at": 1}):
            if _inside(s.get("created_at"), f):
                k["schools"] += 1
        async for c in db.contacts.find({"is_deleted": {"$ne": True}, "created_at": _window(f)}, {"_id": 0, "created_at": 1}):
            if _inside(c.get("created_at"), f):
                k["contacts"] += 1
    return k


SUMMARY_METRICS = (("leads", "New leads", "num"), ("calls", "Calls logged", "num"), ("connected", "Calls connected", "num"),
                   ("visits", "Visits done", "num"), ("quotes", "Quotations made", "num"), ("quote_value", "Quoted value", "money"),
                   ("orders", "Orders won", "num"), ("order_value", "Order value", "money"), ("received", "Money received", "money"),
                   ("dispatched", "Orders dispatched", "num"), ("schools", "Schools added", "num"), ("contacts", "Contacts added", "num"))


async def business_summary(db, f):
    """One page for the owner: every headline number for the period, next to the
    period before it, with the change."""
    prev = previous_period(f)
    now, was = await _kpis(db, f), await _kpis(db, prev)
    rows = []
    for key, label, type_ in SUMMARY_METRICS:
        if f.get("agent") and key in ("schools", "contacts"):
            continue
        a, b = round(now[key]), round(was[key])
        rows.append({"metric": label, "current": a, "previous": b, "change": a - b,
                     "change_pct": round(100.0 * (a - b) / b, 1) if b else (100.0 if a else 0.0),
                     "trend": "▲ up" if a > b else "▼ down" if a < b else "— same", "_type": type_})
    today = datetime.now(IST).date().isoformat()
    overdue = pending = 0
    async for l in db.leads.find({"is_deleted": {"$ne": True}, "stage": {"$in": list(OPEN_STAGES)}}, {"_id": 0, "assigned_to": 1, "next_followup_date": 1}):
        fu = str(l.get("next_followup_date") or "")[:10]
        if fu and fu < today and _agent_ok(l.get("assigned_to"), f):
            overdue += 1
    async for o in db.orders.find({"order_status": {"$ne": "cancelled"}}, {"_id": 0, "dispatch_date": 1, "sales_person_email": 1, "created_by": 1}):
        if not _day(o.get("dispatch_date")) and _agent_ok(o.get("sales_person_email") or o.get("created_by"), f):
            pending += 1
    counts = [r for r in rows if r["_type"] == "num"]
    for r in rows:
        r.pop("_type")
    return {
        "columns": [_col("metric", "Metric"), _col("current", "This Period", "num"), _col("previous", "Previous Period", "num"),
                    _col("change", "Change", "num"), _col("change_pct", "Change %", "pct"), _col("trend", "Trend")],
        "rows": rows,
        "summary": [{"label": "Order value", "value": round(now["order_value"]), "type": "money"},
                    {"label": "Quoted value", "value": round(now["quote_value"]), "type": "money"},
                    {"label": "Money received", "value": round(now["received"]), "type": "money"},
                    {"label": "Overdue follow-ups (today)", "value": overdue, "type": "num"},
                    {"label": "Orders awaiting dispatch (today)", "value": pending, "type": "num"}],
        "chart": {"type": "bar", "x": "metric", "data": [{"metric": r["metric"], "current": r["current"], "previous": r["previous"]} for r in counts],
                  "series": [{"key": "current", "label": "This period"}, {"key": "previous", "label": "Previous period"}]},
        "note": f"Previous period = {prev['date_from']} to {prev['date_to']} (same number of days, just before).",
    }


# ═════════════════════ reports added for the full MIS structure ═════════════════════
async def monthly_trend(db, f):
    """Month by month across the chosen dates: is the business growing?"""
    M = collections.defaultdict(collections.Counter)

    def bump(ts, key, amount=1):
        d = _day(ts)
        if d and f["date_from"] <= d <= f["date_to"]:
            M[d[:7]][key] += amount

    async for l in db.leads.find({"is_deleted": {"$ne": True}, "created_at": _window(f)}, {"_id": 0, "created_at": 1, "assigned_to": 1}):
        if _agent_ok(l.get("assigned_to"), f):
            bump(l.get("created_at"), "leads")
    async for n in db.call_notes.find({"created_at": _window(f)}, {"_id": 0, "created_at": 1, "created_by": 1, "type": 1}):
        if (n.get("type") or "call") == "call" and _agent_ok(n.get("created_by"), f):
            bump(n.get("created_at"), "calls")
    async for q in db.quotations.find({"created_at": _window(f)}, {"_id": 0, "created_at": 1, "grand_total": 1, "sales_person_email": 1, "created_by": 1}):
        if _agent_ok(q.get("sales_person_email") or q.get("created_by"), f):
            bump(q.get("created_at"), "quotes")
            bump(q.get("created_at"), "quote_value", _num(q.get("grand_total")))
    owner = {}
    async for o in db.orders.find({}, {"_id": 0, "order_id": 1, "created_at": 1, "grand_total": 1, "order_status": 1, "sales_person_email": 1, "created_by": 1}):
        e = o.get("sales_person_email") or o.get("created_by") or ""
        owner[o.get("order_id")] = e
        if o.get("order_status") != "cancelled" and _agent_ok(e, f):
            bump(o.get("created_at"), "orders")
            bump(o.get("created_at"), "order_value", _num(o.get("grand_total")))
    async for pay in db.payments.find({}, {"_id": 0, "order_id": 1, "amount": 1, "payment_date": 1, "created_at": 1}):
        if _agent_ok(owner.get(pay.get("order_id"), ""), f):
            bump(pay.get("payment_date") or pay.get("created_at"), "received", _num(pay.get("amount")))
    rows = []
    for m in sorted(M):
        c = M[m]
        rows.append({"month": m, "leads": c["leads"], "calls": c["calls"], "quotes": c["quotes"],
                     "quote_value": round(c["quote_value"]), "orders": c["orders"], "order_value": round(c["order_value"]),
                     "received": round(c["received"]), "conversion": _pct(c["orders"], c["quotes"])})
    best = max(rows, key=lambda r: r["order_value"], default=None)
    return {
        "columns": [_col("month", "Month"), _col("leads", "New Leads", "num"), _col("calls", "Calls", "num"),
                    _col("quotes", "Quotations", "num"), _col("quote_value", "Quoted Value", "money"),
                    _col("orders", "Orders", "num"), _col("order_value", "Order Value", "money"),
                    _col("received", "Money Received", "money"), _col("conversion", "Quote→Order %", "pct")],
        "rows": rows,
        "summary": [{"label": "Months", "value": len(rows), "type": "num"},
                    {"label": "Total order value", "value": sum(r["order_value"] for r in rows), "type": "money"},
                    {"label": "Average per month", "value": round(sum(r["order_value"] for r in rows) / len(rows)) if rows else 0, "type": "money"},
                    {"label": "Best month", "value": best["month"] if best else "—", "type": "text"}],
        "chart": {"type": "line", "x": "month", "data": rows,
                  "series": [{"key": "quote_value", "label": "Quoted value"}, {"key": "order_value", "label": "Order value"}]},
        "note": "Choose 'This financial year' or 'Last financial year' to see the full trend.",
    }


async def sales_funnel(db, f):
    """Lead → quotation → order, per agent: where do deals drop off?"""
    people = await _people(db)
    A = collections.defaultdict(collections.Counter)
    lead_owner = {}
    async for l in db.leads.find({"is_deleted": {"$ne": True}}, {"_id": 0, "lead_id": 1, "assigned_to": 1, "created_at": 1, "stage": 1}):
        lead_owner[l.get("lead_id")] = l.get("assigned_to") or ""
        if _inside(l.get("created_at"), f):
            e = l.get("assigned_to") or ""
            A[e]["leads"] += 1
            if l.get("stage") not in (None, "", "new"):
                A[e]["contacted"] += 1
            if l.get("stage") == "lost":
                A[e]["lost"] += 1
    async for q in db.quotations.find({"created_at": _window(f)}, {"_id": 0, "created_at": 1, "sales_person_email": 1, "created_by": 1, "grand_total": 1}):
        if _inside(q.get("created_at"), f):
            e = q.get("sales_person_email") or q.get("created_by") or ""
            A[e]["quotes"] += 1
            A[e]["quote_value"] += _num(q.get("grand_total"))
    async for o in db.orders.find({"created_at": _window(f)}, {"_id": 0, "created_at": 1, "sales_person_email": 1, "created_by": 1, "grand_total": 1, "order_status": 1}):
        if _inside(o.get("created_at"), f) and o.get("order_status") != "cancelled":
            e = o.get("sales_person_email") or o.get("created_by") or ""
            A[e]["orders"] += 1
            A[e]["order_value"] += _num(o.get("grand_total"))
    rows = []
    for e, c in A.items():
        if not e or not _agent_ok(e, f):
            continue
        rows.append({"agent": _who(e, people), "leads": c["leads"], "contacted": c["contacted"], "quotes": c["quotes"],
                     "orders": c["orders"], "lost": c["lost"], "lead_to_quote": _pct(c["quotes"], c["leads"]),
                     "quote_to_order": _pct(c["orders"], c["quotes"]), "quote_value": round(c["quote_value"]),
                     "order_value": round(c["order_value"]),
                     "avg_order": round(c["order_value"] / c["orders"]) if c["orders"] else 0})
    rows.sort(key=lambda r: (-r["orders"], -r["quotes"]))
    tot = {k: sum(r[k] for r in rows) for k in ("leads", "contacted", "quotes", "orders")}
    return {
        "columns": [_col("agent", "Agent"), _col("leads", "New Leads", "num"), _col("contacted", "Worked On", "num"),
                    _col("quotes", "Quotations", "num"), _col("orders", "Orders", "num"), _col("lost", "Lost", "num"),
                    _col("lead_to_quote", "Quotes per 100 Leads", "pct"), _col("quote_to_order", "Quote→Order %", "pct"),
                    _col("quote_value", "Quoted Value", "money"), _col("order_value", "Order Value", "money"),
                    _col("avg_order", "Average Order", "money")],
        "rows": rows,
        "summary": [{"label": "New leads", "value": tot["leads"], "type": "num"},
                    {"label": "Quotations", "value": tot["quotes"], "type": "num"},
                    {"label": "Orders", "value": tot["orders"], "type": "num"},
                    {"label": "Quote→Order", "value": _pct(tot["orders"], tot["quotes"]), "type": "pct"}],
        "chart": {"type": "bar", "x": "step", "series": [{"key": "count", "label": "Count"}],
                  "data": [{"step": "New leads", "count": tot["leads"]}, {"step": "Worked on", "count": tot["contacted"]},
                           {"step": "Quotations", "count": tot["quotes"]}, {"step": "Orders", "count": tot["orders"]}]},
        "note": "'Worked On' = new leads that moved beyond the New stage. Quotations and orders are counted by their own date, not the lead's.",
    }


async def _school_place(db) -> dict:
    return {s["school_id"]: s async for s in db.schools.find({}, {"_id": 0, "school_id": 1, "state": 1, "city": 1, "school_name": 1, "assigned_to": 1})}


async def region_sales(db, f):
    """State and city wise: where does the business come from?"""
    place = await _school_place(db)
    R = collections.defaultdict(collections.Counter)

    def where(doc):
        sch = place.get(doc.get("school_id")) or {}
        return (str(doc.get("state") or sch.get("state") or "").strip() or "(state not filled)",
                str(doc.get("city") or sch.get("city") or "").strip() or "(city not filled)")

    async for q in db.quotations.find({"created_at": _window(f)}, {"_id": 0, "created_at": 1, "grand_total": 1, "state": 1, "city": 1, "school_id": 1, "sales_person_email": 1, "created_by": 1}):
        if _inside(q.get("created_at"), f) and _agent_ok(q.get("sales_person_email") or q.get("created_by"), f):
            k = where(q)
            R[k]["quotes"] += 1
            R[k]["quote_value"] += _num(q.get("grand_total"))
    async for o in db.orders.find({"created_at": _window(f)}, {"_id": 0, "created_at": 1, "grand_total": 1, "school_id": 1, "order_status": 1, "sales_person_email": 1, "created_by": 1}):
        if _inside(o.get("created_at"), f) and o.get("order_status") != "cancelled" and _agent_ok(o.get("sales_person_email") or o.get("created_by"), f):
            k = where(o)
            R[k]["orders"] += 1
            R[k]["order_value"] += _num(o.get("grand_total"))
    rows = [{"state": st, "city": ct, "quotes": c["quotes"], "quote_value": round(c["quote_value"]), "orders": c["orders"],
             "order_value": round(c["order_value"]), "conversion": _pct(c["orders"], c["quotes"])} for (st, ct), c in R.items()]
    rows.sort(key=lambda r: (-r["order_value"], -r["quote_value"]))
    by_state = collections.Counter()
    for r in rows:
        by_state[r["state"]] += r["order_value"] or 0
    quoted_state = collections.Counter()
    for r in rows:
        quoted_state[r["state"]] += r["quote_value"]
    top = [k for k, _ in quoted_state.most_common(10)]
    return {
        "columns": [_col("state", "State"), _col("city", "City"), _col("quotes", "Quotations", "num"),
                    _col("quote_value", "Quoted Value", "money"), _col("orders", "Orders", "num"),
                    _col("order_value", "Order Value", "money"), _col("conversion", "Quote→Order %", "pct")],
        "rows": rows,
        "summary": [{"label": "States", "value": len({r["state"] for r in rows}), "type": "num"},
                    {"label": "Cities", "value": len(rows), "type": "num"},
                    {"label": "Quoted value", "value": sum(r["quote_value"] for r in rows), "type": "money"},
                    {"label": "Order value", "value": sum(r["order_value"] for r in rows), "type": "money"}],
        "chart": {"type": "bar", "x": "state", "series": [{"key": "quote_value", "label": "Quoted value"}, {"key": "order_value", "label": "Order value"}],
                  "data": [{"state": st, "quote_value": round(quoted_state[st]), "order_value": round(by_state[st])} for st in top]},
        "note": "Place comes from the quotation; if blank there, from the school record.",
    }


async def package_mix(db, f):
    """Which package is quoted, and which one actually sells?"""
    P = collections.defaultdict(collections.Counter)
    async for q in db.quotations.find({"created_at": _window(f)}, {"_id": 0, "created_at": 1, "grand_total": 1, "package_name": 1, "sales_person_email": 1, "created_by": 1}):
        if _inside(q.get("created_at"), f) and _agent_ok(q.get("sales_person_email") or q.get("created_by"), f):
            k = str(q.get("package_name") or "").strip() or "(no package)"
            P[k]["quotes"] += 1
            P[k]["quote_value"] += _num(q.get("grand_total"))
    async for o in db.orders.find({"created_at": _window(f)}, {"_id": 0, "created_at": 1, "grand_total": 1, "package_name": 1, "order_status": 1, "sales_person_email": 1, "created_by": 1}):
        if _inside(o.get("created_at"), f) and o.get("order_status") != "cancelled" and _agent_ok(o.get("sales_person_email") or o.get("created_by"), f):
            k = str(o.get("package_name") or "").strip() or "(no package)"
            P[k]["orders"] += 1
            P[k]["order_value"] += _num(o.get("grand_total"))
    total = sum(c["order_value"] for c in P.values()) or 0
    rows = [{"package": k, "quotes": c["quotes"], "quote_value": round(c["quote_value"]), "orders": c["orders"],
             "order_value": round(c["order_value"]), "win_rate": _pct(c["orders"], c["quotes"]),
             "share": _pct(c["order_value"], total), "avg_order": round(c["order_value"] / c["orders"]) if c["orders"] else 0}
            for k, c in P.items()]
    rows.sort(key=lambda r: (-r["order_value"], -r["quotes"]))
    return {
        "columns": [_col("package", "Package"), _col("quotes", "Quotations", "num"), _col("quote_value", "Quoted Value", "money"),
                    _col("orders", "Orders", "num"), _col("order_value", "Order Value", "money"), _col("win_rate", "Win %", "pct"),
                    _col("share", "Share of Sales %", "pct"), _col("avg_order", "Average Order", "money")],
        "rows": rows,
        "summary": [{"label": "Packages", "value": len(rows), "type": "num"},
                    {"label": "Best seller", "value": rows[0]["package"] if rows and rows[0]["orders"] else "—", "type": "text"},
                    {"label": "Order value", "value": sum(r["order_value"] for r in rows), "type": "money"}],
        "chart": {"type": "bar", "x": "package", "data": rows[:10],
                  "series": [{"key": "quotes", "label": "Quotations"}, {"key": "orders", "label": "Orders"}]},
        "note": "",
    }


async def school_sales(db, f):
    """Customer-wise: every school that was quoted or ordered, with value and balance."""
    people = await _people(db)
    place = await _school_place(db)
    S = collections.defaultdict(collections.Counter)
    last = {}
    names = {}

    def key(doc):
        k = doc.get("school_id") or f"name:{doc.get('school_name', '')}"
        names.setdefault(k, doc.get("school_name") or (place.get(k) or {}).get("school_name", ""))
        return k

    async for q in db.quotations.find({"created_at": _window(f)}, {"_id": 0, "created_at": 1, "grand_total": 1, "school_id": 1, "school_name": 1, "sales_person_email": 1, "created_by": 1}):
        if _inside(q.get("created_at"), f) and _agent_ok(q.get("sales_person_email") or q.get("created_by"), f):
            k = key(q)
            S[k]["quotes"] += 1
            S[k]["quote_value"] += _num(q.get("grand_total"))
    async for o in db.orders.find({"created_at": _window(f)}, {"_id": 0, "created_at": 1, "grand_total": 1, "school_id": 1, "school_name": 1, "order_status": 1, "total_paid": 1, "payment_received": 1, "sales_person_email": 1, "created_by": 1}):
        if _inside(o.get("created_at"), f) and o.get("order_status") != "cancelled" and _agent_ok(o.get("sales_person_email") or o.get("created_by"), f):
            k = key(o)
            S[k]["orders"] += 1
            S[k]["order_value"] += _num(o.get("grand_total"))
            S[k]["paid"] += _num(o.get("total_paid") or o.get("payment_received"))
            last[k] = max(last.get(k, ""), _day(o.get("created_at")))
    rows = []
    for k, c in S.items():
        sch = place.get(k) or {}
        rows.append({"school": names.get(k, ""), "city": sch.get("city", ""), "state": sch.get("state", ""),
                     "owner": _who(sch.get("assigned_to"), people) if sch.get("assigned_to") else "",
                     "quotes": c["quotes"], "quote_value": round(c["quote_value"]), "orders": c["orders"],
                     "order_value": round(c["order_value"]), "paid": round(c["paid"]),
                     "balance": round(max(c["order_value"] - c["paid"], 0)), "last_order": last.get(k, ""),
                     "kind": "Customer" if c["orders"] else "Quoted only"})
    rows.sort(key=lambda r: (-r["order_value"], -r["quote_value"]))
    buyers = [r for r in rows if r["orders"]]
    return {
        "columns": [_col("school", "School"), _col("city", "City"), _col("state", "State"), _col("owner", "Owner"),
                    _col("kind", "Type"), _col("quotes", "Quotations", "num"), _col("quote_value", "Quoted Value", "money"),
                    _col("orders", "Orders", "num"), _col("order_value", "Order Value", "money"),
                    _col("paid", "Received", "money"), _col("balance", "Balance", "money"), _col("last_order", "Last Order", "date")],
        "rows": rows,
        "summary": [{"label": "Schools quoted", "value": len(rows), "type": "num"},
                    {"label": "Schools that ordered", "value": len(buyers), "type": "num"},
                    {"label": "Order value", "value": sum(r["order_value"] for r in buyers), "type": "money"},
                    {"label": "Balance due", "value": sum(r["balance"] for r in buyers), "type": "money"}],
        "chart": {"type": "bar", "x": "school", "series": [{"key": "order_value", "label": "Order value"}],
                  "data": [{"school": r["school"][:22], "order_value": r["order_value"]} for r in buyers[:10]]},
        "note": "The chart shows the ten biggest customers of the period.",
    }


async def followup_compliance(db, f):
    """Is every open lead given a next step — and is the team keeping to it?"""
    people = await _people(db)
    today = datetime.now(IST).date().isoformat()
    A = collections.defaultdict(collections.Counter)
    async for l in db.leads.find({"is_deleted": {"$ne": True}, "stage": {"$in": list(OPEN_STAGES)}}, {"_id": 0, "assigned_to": 1, "next_followup_date": 1, "last_activity_date": 1, "created_at": 1}):
        e = l.get("assigned_to") or ""
        if not _agent_ok(e, f):
            continue
        A[e]["open"] += 1
        fu = str(l.get("next_followup_date") or "")[:10]
        if not fu:
            A[e]["none"] += 1
        elif fu < today:
            A[e]["overdue"] += 1
        elif fu == today:
            A[e]["today"] += 1
        else:
            A[e]["planned"] += 1
        la = _day(l.get("last_activity_date") or l.get("created_at"))
        if la and (date.fromisoformat(today) - date.fromisoformat(la)).days > 30:
            A[e]["dead30"] += 1
    rows = [{"agent": _who(e, people), "open": c["open"], "planned": c["planned"], "today": c["today"], "overdue": c["overdue"],
             "none": c["none"], "dead30": c["dead30"], "compliance": _pct(c["planned"] + c["today"], c["open"])} for e, c in A.items()]
    rows.sort(key=lambda r: (r["compliance"], -r["open"]))
    tot = {k: sum(r[k] for r in rows) for k in ("open", "planned", "today", "overdue", "none")}
    return {
        "columns": [_col("agent", "Agent"), _col("open", "Open Leads", "num"), _col("planned", "Follow-up Planned", "num"),
                    _col("today", "Due Today", "num"), _col("overdue", "Overdue", "num"), _col("none", "No Follow-up Date", "num"),
                    _col("dead30", "No Activity 30d+", "num"), _col("compliance", "On Track %", "pct")],
        "rows": rows,
        "summary": [{"label": "Open leads", "value": tot["open"], "type": "num"},
                    {"label": "On track", "value": _pct(tot["planned"] + tot["today"], tot["open"]), "type": "pct"},
                    {"label": "Overdue", "value": tot["overdue"], "type": "num"},
                    {"label": "No follow-up date", "value": tot["none"], "type": "num"}],
        "chart": {"type": "bar", "x": "agent", "data": rows[:12], "stacked": True,
                  "series": [{"key": "planned", "label": "Planned"}, {"key": "today", "label": "Due today"},
                             {"key": "overdue", "label": "Overdue"}, {"key": "none", "label": "No date"}]},
        "note": "A snapshot as of today (dates are not applied). On Track = open leads with a follow-up planned for today or later.",
    }


async def payment_register(db, f):
    """Every payment received in the period."""
    people = await _people(db)
    orders = {o["order_id"]: o async for o in db.orders.find({}, {"_id": 0, "order_id": 1, "order_number": 1, "school_name": 1, "sales_person_email": 1, "created_by": 1})}
    rows, by = [], collections.Counter()
    async for pmt in db.payments.find({}, {"_id": 0}).sort("payment_date", -1):
        o = orders.get(pmt.get("order_id")) or {}
        e = o.get("sales_person_email") or o.get("created_by") or ""
        when = pmt.get("payment_date") or pmt.get("created_at")
        if not _inside(when, f) or not _agent_ok(e, f):
            continue
        mode = str(pmt.get("method") or "not recorded").upper()
        by[mode] += _num(pmt.get("amount"))
        rows.append({"date": _day(when), "order_no": o.get("order_number", ""), "school": o.get("school_name", ""),
                     "agent": _who(e, people) if e else "", "amount": round(_num(pmt.get("amount"))), "mode": mode,
                     "reference": str(pmt.get("reference") or ""), "recorded_by": _who(pmt.get("recorded_by"), people) if pmt.get("recorded_by") else "",
                     "note": str(pmt.get("notes") or "")[:160]})
    return {
        "columns": [_col("date", "Date", "date"), _col("order_no", "Order No."), _col("school", "School"), _col("agent", "Sales Person"),
                    _col("amount", "Amount", "money"), _col("mode", "Mode"), _col("reference", "Reference"),
                    _col("recorded_by", "Recorded By"), _col("note", "Note")],
        "rows": rows,
        "summary": [{"label": "Payments", "value": len(rows), "type": "num"},
                    {"label": "Money received", "value": sum(r["amount"] for r in rows), "type": "money"},
                    {"label": "Biggest payment", "value": max((r["amount"] for r in rows), default=0), "type": "money"}],
        "chart": {"type": "pie", "x": "mode", "series": [{"key": "amount", "label": "Amount"}],
                  "data": [{"mode": k, "amount": round(v)} for k, v in by.most_common()]},
        "note": "Payments entered against orders in Orders → Record Payment.",
    }


async def stock_movement(db, f):
    """What came in, what went out and what was corrected."""
    rows, by = [], collections.Counter()
    async for m in db.stock_movements.find({"movement_date": _window(f)}, {"_id": 0}).sort("movement_date", -1):
        if not _inside(m.get("movement_date"), f):
            continue
        t = str(m.get("movement_type") or "").replace("_", " ").title()
        qty = _num(m.get("quantity"))
        by[t] += abs(qty)
        rows.append({"date": _day(m.get("movement_date")), "code": m.get("die_code", ""), "item": m.get("die_name", ""),
                     "type": t, "qty": qty, "reference": str(m.get("reference_number") or ""),
                     "person": str(m.get("sales_person_name") or "") if m.get("sales_person_name") not in (None, "None") else "",
                     "note": str(m.get("notes") or "")[:160]})
    return {
        "columns": [_col("date", "Date", "date"), _col("code", "Code"), _col("item", "Item"), _col("type", "Movement"),
                    _col("qty", "Quantity", "num"), _col("reference", "Reference"), _col("person", "Person"), _col("note", "Note")],
        "rows": rows,
        "summary": [{"label": "Movements", "value": len(rows), "type": "num"},
                    {"label": "Items touched", "value": len({r["code"] for r in rows}), "type": "num"},
                    {"label": "Units moved", "value": sum(abs(r["qty"]) for r in rows), "type": "num"}],
        "chart": {"type": "bar", "x": "type", "series": [{"key": "units", "label": "Units"}],
                  "data": [{"type": k, "units": v} for k, v in by.most_common()]},
        "note": "",
    }


async def service_report(db, f):
    """Complaints & returns raised in the period — what fails, how fast it is fixed."""
    now = datetime.now(timezone.utc)
    rows, by_cat = [], collections.Counter()
    async for t in db.service_tickets.find({"created_at": _window(f)}, {"_id": 0, "timeline": 0}).sort("created_at", -1):
        if not _inside(t.get("created_at"), f) or not _agent_ok(t.get("assigned_to") or t.get("created_by"), f):
            continue
        closed = t.get("status") in ("resolved", "closed", "rejected")
        start = datetime.fromisoformat(str(t["created_at"]).replace("Z", "+00:00"))
        end = datetime.fromisoformat(str(t["closed_at"]).replace("Z", "+00:00")) if closed and t.get("closed_at") else now
        due = str(t.get("sla_due") or "")
        overdue = (not closed) and due and now.isoformat() > due
        ret = t.get("return") or {}
        by_cat[t.get("category") or "Other"] += 1
        rows.append({"date": _day(t.get("created_at")), "ticket": t.get("ticket_no", ""), "school": t.get("school_name", ""),
                     "item_type": str(t.get("item_type") or "").title(), "item": " ".join(x for x in (t.get("item_code"), t.get("item_name")) if x),
                     "category": t.get("category", ""), "priority": str(t.get("priority") or "").title(),
                     "warranty": {"in": "In warranty", "out": "Out of warranty", "none": "No warranty"}.get((t.get("warranty") or {}).get("status"), "Unknown"),
                     "status": str(t.get("status") or "").replace("_", " ").title(),
                     "assigned": t.get("assigned_name") or "", "days": round((end - start).total_seconds() / 86400, 1),
                     "sla": "Overdue" if overdue else ("Met" if closed and due and str(t.get("closed_at") or "") <= due else ("Missed" if closed else "Within")),
                     "returned": {"restocked": "Back in stock", "repair_bin": "In repair bin", "scrapped": "Scrapped"}.get(ret.get("stock_action"), "Awaiting" if ret.get("required") else "—"),
                     "replacement": "Yes" if (t.get("replacement") or {}).get("sent") else "",
                     "resolution": str((t.get("resolution") or {}).get("type") or "").replace("_", " ")})
    closed_rows = [r for r in rows if r["status"] in ("Resolved", "Closed", "Rejected")]
    sla_done = [r for r in closed_rows if r["sla"] in ("Met", "Missed")]
    return {
        "columns": [_col("date", "Date", "date"), _col("ticket", "Ticket"), _col("school", "School"), _col("item_type", "Item Type"),
                    _col("item", "Item"), _col("category", "Complaint"), _col("priority", "Priority"), _col("warranty", "Warranty"),
                    _col("status", "Status"), _col("assigned", "Assigned To"), _col("days", "Days Open / Taken", "num"),
                    _col("sla", "SLA"), _col("returned", "Returned Item"), _col("replacement", "Replacement"), _col("resolution", "Resolution")],
        "rows": rows,
        "summary": [{"label": "Complaints", "value": len(rows), "type": "num"},
                    {"label": "Still open", "value": len(rows) - len(closed_rows), "type": "num"},
                    {"label": "Overdue", "value": sum(1 for r in rows if r["sla"] == "Overdue"), "type": "num"},
                    {"label": "SLA met", "value": _pct(sum(1 for r in sla_done if r["sla"] == "Met"), len(sla_done)), "type": "pct"},
                    {"label": "Avg days to close", "value": round(sum(r["days"] for r in closed_rows) / len(closed_rows), 1) if closed_rows else 0, "type": "num"}],
        "chart": {"type": "bar", "x": "category", "series": [{"key": "count", "label": "Complaints"}],
                  "data": [{"category": k, "count": v} for k, v in by_cat.most_common()]},
        "note": "SLA: high 24 h, medium 72 h, low 7 days from registration.",
    }


async def product_quality(db, f):
    """Which item fails most — complaints per item, how many in warranty, what it cost us."""
    I = collections.defaultdict(collections.Counter)
    cats = collections.defaultdict(collections.Counter)
    serials = collections.defaultdict(set)
    names = {}
    async for t in db.service_tickets.find({"created_at": _window(f)}, {"_id": 0, "timeline": 0, "photos": 0}):
        if not _inside(t.get("created_at"), f):
            continue
        key = t.get("item_code") or (t.get("item_name") or "").strip().lower() or f"({t.get('item_type') or 'other'})"
        names.setdefault(key, (t.get("item_code") or "", t.get("item_name") or "", str(t.get("item_type") or "").title()))
        c = I[key]
        c["complaints"] += 1
        c["qty"] += int(t.get("qty") or 1)
        c["in_warranty"] += 1 if (t.get("warranty") or {}).get("status") == "in" else 0
        c["replaced"] += int((t.get("replacement") or {}).get("qty") or 0) if (t.get("replacement") or {}).get("sent") else 0
        c["scrapped"] += 1 if (t.get("return") or {}).get("stock_action") == "scrapped" else 0
        c["open"] += 1 if t.get("status") not in ("resolved", "closed", "rejected") else 0
        cats[key][t.get("category") or "Other"] += 1
        if t.get("serial_no"):
            serials[key].add(t["serial_no"])
    rows = []
    for k, c in I.items():
        code, name, typ = names[k]
        rows.append({"item": code or name or k, "name": name if code else "", "type": typ, "complaints": c["complaints"],
                     "qty": c["qty"], "in_warranty": c["in_warranty"], "replaced": c["replaced"], "scrapped": c["scrapped"],
                     "open": c["open"], "main_problem": cats[k].most_common(1)[0][0],
                     "machines": len(serials[k]) or ""})
    rows.sort(key=lambda r: (-r["complaints"], -r["replaced"]))
    return {
        "columns": [_col("item", "Item"), _col("name", "Name"), _col("type", "Type"), _col("complaints", "Complaints", "num"),
                    _col("qty", "Pieces", "num"), _col("main_problem", "Main Problem"), _col("in_warranty", "In Warranty", "num"),
                    _col("replaced", "Replaced (pcs)", "num"), _col("scrapped", "Scrapped", "num"), _col("open", "Still Open", "num"),
                    _col("machines", "Different Machines (serial)", "num")],
        "rows": rows,
        "summary": [{"label": "Items with complaints", "value": len(rows), "type": "num"},
                    {"label": "Complaints", "value": sum(r["complaints"] for r in rows), "type": "num"},
                    {"label": "Pieces replaced", "value": sum(r["replaced"] for r in rows), "type": "num"},
                    {"label": "Worst item", "value": rows[0]["item"] if rows else "—", "type": "text"}],
        "chart": {"type": "bar", "x": "item", "series": [{"key": "complaints", "label": "Complaints"}, {"key": "replaced", "label": "Replaced"}],
                  "data": rows[:12]},
        "note": "Use it with the vendor: an item that keeps failing is a design or supplier problem, not bad luck.",
    }


# ══════════════════════════ THE MIS STRUCTURE ══════════════════════════
# Six sections, top-down — the order a business is reviewed in:
#   1 Owner's View  → is the business healthy, and which way is it moving?
#   2 Sales         → where do deals come from, who closes them, what sells, where?
#   3 Team Activity → is the team doing the work that produces sales?
#   4 Money         → what came in, and what is still owed?
#   5 Operations    → can we deliver: dispatch, purchase, stock?
#   6 Data Quality  → can the numbers above be trusted?
# key → (title, section, the question it answers, module that may open it, uses dates?, uses agent?, fn)
REPORTS = {
    "business_summary": ("Business Summary", "1 · Owner's View", "Every headline number for the period next to the period before it — the daily, weekly or monthly review on one page.", "analytics", True, True, business_summary),
    "monthly_trend": ("Monthly Trend", "1 · Owner's View", "Month by month: leads, calls, quotations, orders and money received. Is the business growing?", "analytics", True, True, monthly_trend),

    "sales_funnel": ("Sales Funnel", "2 · Sales", "Lead → quotation → order for each agent. Where do deals drop off?", "leads", True, True, sales_funnel),
    "agent_performance": ("Agent Performance", "2 · Sales", "Leads, calls, visits, quotations, orders and conversion per sales person.", "analytics", True, True, agent_performance),
    "lead_pipeline": ("Lead Pipeline", "2 · Sales", "Open leads by stage for each agent, win rate and leads going cold.", "leads", False, True, lead_pipeline),
    "quotation_report": ("Quotation Register", "2 · Sales", "Every quotation with status, value and how long it has been open.", "quotations", True, True, quotation_report),
    "sales_report": ("Sales (Order) Register", "2 · Sales", "Every order with value, money received and balance; sales by month.", "quotations", True, True, sales_report),
    "package_mix": ("Package / Product Mix", "2 · Sales", "Which package is quoted most, and which one actually sells?", "quotations", True, True, package_mix),
    "region_sales": ("Region-wise Sales", "2 · Sales", "State and city wise quotations and orders. Where does the business come from?", "quotations", True, True, region_sales),
    "school_sales": ("School-wise Sales", "2 · Sales", "Customer-wise: every school quoted or ordered, with value, balance and last order.", "quotations", True, True, school_sales),

    "call_report": ("Call Register", "3 · Team Activity", "Every call logged, by agent, with outcome — and calls per day.", "leads", True, True, call_report),
    "visit_report": ("Visit Register", "3 · Team Activity", "Field visits planned and completed, with check-in details.", "field_sales", True, True, visit_report),
    "followup_compliance": ("Follow-up Discipline", "3 · Team Activity", "Does every open lead have a next step, and is the team keeping to it?", "leads", False, True, followup_compliance),
    "task_report": ("Task Completion", "3 · Team Activity", "Delegation tasks completed, pending and overdue per employee.", "delegation", True, False, task_report),

    "collection_report": ("Outstanding / Ageing", "4 · Money", "Orders with balance still to collect, by how old they are.", "accounts", False, True, collection_report),
    "payment_register": ("Payment Register", "4 · Money", "Every payment received in the period, with mode and reference.", "accounts", True, True, payment_register),

    "dispatch_report": ("Dispatch Status", "5 · Operations", "Orders dispatched and pending, days taken, courier and tracking.", "quotations", True, False, dispatch_report),
    "purchase_report": ("Purchase Register", "5 · Operations", "Purchase orders by vendor with ordered, received and pending quantity.", "procurement", True, False, purchase_report),
    "stock_report": ("Stock Position", "5 · Operations", "Stock, reserved, available and what to buy for every item.", "inventory", False, False, stock_report),
    "stock_movement": ("Stock Movement", "5 · Operations", "What came in, went out and was corrected, item by item.", "inventory", True, False, stock_movement),
    "product_quality": ("Product Quality (faults by item)", "5 · Operations", "Which machine, die or product gets the most complaints, replacements and scrap.", "store", True, False, product_quality),
    "service_report": ("Complaints & Returns", "5 · Operations", "Machine, die and product complaints: warranty, SLA, returned items, replacements and resolution.", "store", True, True, service_report),

    "missing_entry": ("Missing Entry Report", "6 · Data Quality", "What each agent left incomplete: schools, contacts, leads and quotations with the missing fields.", "leads", True, True, missing_entry),
}


# ───────────────────────────── column filters (every report) ─────────────────────────────
FACET_MAX = 60          # a column with more distinct values than this is not offered as a filter
_NO_FACET = {"note", "notes", "missing", "name", "ref", "contact", "phone", "tracking", "ship_to", "place",
             "order_no", "quote_no", "po_no", "metric", "trend", "code"}


def facets_of(report: dict) -> tuple:
    """(choice filters, number filters) a report offers — worked out from its own
    rows, so a new report gets filters without writing any. A text column becomes
    a tick-list when its values repeat (Vendor, Status, Agent, City…); every money /
    number column gets a from–to range."""
    rows, cols = report.get("rows") or [], report.get("columns") or []
    choice, number = [], []
    for c in cols:
        if c["type"] in ("money", "num", "pct"):
            number.append({"key": c["key"], "label": c["label"], "type": c["type"]})
            continue
        if c["type"] != "text" or c["key"] in _NO_FACET or not rows:
            continue
        cnt = collections.Counter(str(r.get(c["key"]) or "(blank)") for r in rows)
        if 1 < len(cnt) <= FACET_MAX and (len(cnt) <= 12 or len(cnt) < len(rows)):   # short lists always; long ones only if they repeat
            choice.append({"key": c["key"], "label": c["label"],
                           "options": [{"value": v, "count": n} for v, n in sorted(cnt.items(), key=lambda x: (-x[1], x[0]))]})
    return choice, number


def apply_filters(report: dict, flt: dict) -> dict:
    """Keep only the rows matching `flt` = {"sel": {col: [values]}, "num": {col: [min, max]}}
    and re-work the headline numbers and the chart from the rows that remain, so the
    screen, the Excel and the PDF all show the filtered picture."""
    sel = {k: set(map(str, v)) for k, v in (flt.get("sel") or {}).items() if v}
    num = {k: v for k, v in (flt.get("num") or {}).items() if isinstance(v, (list, tuple)) and len(v) == 2 and (v[0] not in (None, "") or v[1] not in (None, ""))}
    cols = {c["key"]: c for c in report["columns"]}
    sel = {k: v for k, v in sel.items() if k in cols}
    num = {k: v for k, v in num.items() if k in cols}
    if not sel and not num:
        return report

    def keep(r):
        for k, vals in sel.items():
            if str(r.get(k) or "(blank)") not in vals:
                return False
        for k, (lo, hi) in num.items():
            x = _num(r.get(k))
            if (lo not in (None, "") and x < _num(lo)) or (hi not in (None, "") and x > _num(hi)):
                return False
        return True

    rows = [r for r in report["rows"] if keep(r)]
    summary = [{"label": "Rows (filtered)", "value": len(rows), "type": "num"}]
    for c in report["columns"]:
        if c["type"] == "money" or (c["type"] == "num" and len(summary) < 5):
            summary.append({"label": f"Total {c['label']}", "value": round(sum(_num(r.get(c["key"])) for r in rows), 1), "type": c["type"]})
    chart = report.get("chart")
    if chart:
        x = chart.get("x")
        series = [s for s in chart.get("series") or [] if s["key"] in cols and cols[s["key"]]["type"] in ("money", "num")]
        if x in cols:                      # e.g. by vendor / agent: add up the same columns again
            agg = collections.OrderedDict()
            for r in rows:
                d = agg.setdefault(str(r.get(x) or "(blank)"), collections.Counter())
                d["_count"] += 1
                for s in series:
                    d[s["key"]] += _num(r.get(s["key"]))
            use = series or [{"key": "_count", "label": "Rows"}]
            data = [{x: k, **{s["key"]: round(v[s["key"]], 1) for s in use}} for k, v in agg.items()]
            data.sort(key=lambda d: -d[use[0]["key"]])
            chart = {**chart, "series": use, "data": data[:14]}
        else:                              # the original chart is by month / date: redraw by the first filter used
            by = next(iter(sel), None) or next((c["key"] for c in report["columns"] if c["type"] == "text"), None)
            cnt = collections.Counter(str(r.get(by) or "(blank)") for r in rows) if by else {}
            chart = {"type": "bar", "x": by, "series": [{"key": "rows", "label": "Rows"}],
                     "data": [{by: k, "rows": v} for k, v in cnt.most_common(14)]} if cnt else None
    parts = [f"{cols[k]['label']}: {', '.join(sorted(v))}" for k, v in sel.items()]
    parts += [f"{cols[k]['label']}: {v[0] if v[0] not in (None, '') else '…'} to {v[1] if v[1] not in (None, '') else '…'}" for k, v in num.items()]
    return {**report, "rows": rows, "summary": summary, "chart": chart, "filtered": "; ".join(parts),
            "note": ("Filtered — " + "; ".join(parts) + ". Totals are re-added from the rows shown. " + (report.get("note") or "")).strip()}


async def run(db, key: str, f: dict) -> dict:
    title, category, desc, _mod, uses_dates, uses_agent, fn = REPORTS[key]
    out = await fn(db, f)
    out["facets"], out["number_filters"] = facets_of(out)        # from ALL rows, so choices never vanish
    out["total_rows"] = len(out["rows"])
    if f.get("flt"):
        out = apply_filters(out, f["flt"])
    out.update(key=key, title=title, category=category, description=desc,
               uses_dates=uses_dates, uses_agent=uses_agent, filters=f,
               generated_at=datetime.now(IST).strftime("%d %b %Y, %I:%M %p"))
    return out
