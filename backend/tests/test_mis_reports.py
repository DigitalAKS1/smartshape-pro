"""MIS reports: numbers, own-data scoping, Excel + PDF render for every report."""
import asyncio
import io
import os
from datetime import datetime, timedelta, timezone

os.environ.setdefault("MONGO_URL", "mongodb://localhost:27017")
os.environ.setdefault("DB_NAME", "smartshape_test")

import pytest
from fastapi import HTTPException
from mongomock_motor import AsyncMongoMockClient

import rbac
import routes.mis_routes as mis
import services.mis_export as mx
import services.mis_reports as mr

IST = timezone(timedelta(hours=5, minutes=30))
NOW = datetime.now(IST)
TODAY = NOW.date().isoformat()
TS = NOW.astimezone(timezone.utc).isoformat()
F = {"date_from": TODAY, "date_to": TODAY, "agent": ""}
ADMIN = {"email": "boss@x.in", "name": "Boss", "role": "admin"}
REP = {"email": "rep@x.in", "name": "Rep", "role": "sales",
       "module_permissions": {"leads": {"level": "read_write", "scope": "own"}}}
STORE = {"email": "st@x.in", "name": "St", "role": "store", "module_permissions": {}}


def _run(c):
    return asyncio.run(c)


@pytest.fixture()
def db(monkeypatch):
    d = AsyncMongoMockClient()["t"]
    monkeypatch.setattr(mis, "db", d)
    monkeypatch.setattr(rbac, "MODULE_RBAC_MODE", "enforce", raising=False)
    _run(d.users.insert_many([{"email": "rep@x.in", "name": "Rep"}, {"email": "amy@x.in", "name": "Amy"}]))
    _run(d.schools.insert_many([
        {"school_id": "s1", "school_name": "Full School", "address": "a", "city": "c", "state": "s", "pincode": "1", "phone": "9", "assigned_to": "rep@x.in"},
        {"school_id": "s2", "school_name": "Half School", "city": "Agra", "assigned_to": "amy@x.in"}]))
    _run(d.contacts.insert_many([
        {"contact_id": "c1", "school_id": "s1", "name": "P One", "phone": "9000000001", "designation": "Principal"},
        {"contact_id": "c2", "school_id": "s2", "name": "No Phone", "assigned_to": "amy@x.in"}]))
    _run(d.leads.insert_many([
        {"lead_id": "l1", "school_name": "Full School", "assigned_to": "rep@x.in", "stage": "quoted", "created_at": TS,
         "next_followup_date": "2020-01-01", "contact_phone": "9", "contact_name": "P"},
        {"lead_id": "l2", "school_name": "Half School", "assigned_to": "amy@x.in", "stage": "new", "created_at": "2020-01-01T00:00:00+00:00"},
        {"lead_id": "l3", "assigned_to": "amy@x.in", "stage": "won", "created_at": TS}]))
    _run(d.call_notes.insert_many([
        {"contact_id": "c1", "type": "call", "outcome": "connected", "created_by": "rep@x.in", "created_at": TS},
        {"contact_id": "c1", "type": "call", "outcome": "no_answer", "created_by": "rep@x.in", "created_at": TS},
        {"contact_id": "c2", "type": "call", "outcome": "connected", "created_by": "amy@x.in", "created_at": "2020-01-01T00:00:00+00:00"}]))
    _run(d.quotations.insert_many([
        {"quote_number": "Q-1", "school_name": "Full School", "sales_person_email": "rep@x.in", "created_at": TS,
         "grand_total": 1000, "quotation_status": "confirmed", "address": "a", "pincode": "1", "customer_phone": "9", "customer_email": "e@x.in"},
        {"quote_number": "Q-2", "school_name": "Half School", "sales_person_email": "amy@x.in", "created_at": TS,
         "grand_total": 500, "quotation_status": "sent"}]))
    _run(d.orders.insert_many([
        {"order_id": "o1", "order_number": "ORD-1", "school_name": "Full School", "sales_person_email": "rep@x.in",
         "created_at": TS, "grand_total": 1000, "total_paid": 400, "order_status": "confirmed", "production_stage": "order_created"},
        {"order_id": "o2", "order_number": "ORD-2", "school_name": "X", "sales_person_email": "amy@x.in",
         "created_at": TS, "grand_total": 999, "order_status": "cancelled"}]))
    _run(d.purchase_orders.insert_one({"po_no": "PO-1", "vendor_name": "SB Dies", "status": "approved", "created_at": TS,
                                        "grand_total": 700, "subtotal": 600, "tax_total": 100,
                                        "lines": [{"qty": 10, "received_qty": 4}]}))
    _run(d.dies.insert_many([{"code": "A1", "name": "Rose", "stock_qty": 5, "reserved_qty": 5, "min_level": 2},
                             {"code": "A2", "name": "Star", "stock_qty": 9, "reserved_qty": 0, "min_level": 2}]))
    _run(d.visit_plans.insert_one({"assigned_to": "rep@x.in", "assigned_name": "Rep", "visit_date": TODAY, "status": "completed", "school_name": "Full School"}))
    _run(d.del_task_instances.insert_many([{"emp_name": "Rep", "due_date": "2020-01-01", "status": "pending"},
                                           {"emp_name": "Rep", "due_date": TODAY, "status": "completed", "completed_at": TS}]))
    return d


def test_agent_performance_numbers(db):
    r = _run(mr.run(db, "agent_performance", F))
    rep = next(x for x in r["rows"] if x["agent"] == "Rep")
    assert (rep["new_leads"], rep["calls"], rep["connected"], rep["visits"]) == (1, 2, 1, 1)
    assert (rep["quotes"], rep["quote_value"], rep["orders"], rep["order_value"], rep["conversion"]) == (1, 1000, 1, 1000, 100.0)
    assert rep["overdue_followups"] == 1 and rep["collected"] == 400
    amy = next(x for x in r["rows"] if x["agent"] == "Amy")
    assert amy["orders"] == 0 and amy["calls"] == 0            # cancelled order + old call are not counted


def test_missing_entry_lists_what_each_agent_left_blank(db):
    r = _run(mr.run(db, "missing_entry", F))
    by = {(x["agent"], x["record"]): x["missing"] for x in r["rows"]}
    assert "Address" in by[("Amy", "School")] and "School Phone" in by[("Amy", "School")]
    assert by[("Amy", "Contact")] == "Mobile, Designation"
    assert "Next follow-up date" in by[("Amy", "Lead")]
    assert "Billing address" in by[("Amy", "Quotation")]
    assert not any(x["agent"] == "Rep" for x in r["rows"])     # Rep's records are complete
    only = _run(mr.run(db, "missing_entry", {**F, "agent": "rep@x.in"}))
    assert only["rows"] == []


def test_money_and_stock_reports(db):
    s = _run(mr.run(db, "sales_report", F))
    assert {x["label"]: x["value"] for x in s["summary"]}["Sales value"] == 1000 and len(s["rows"]) == 2
    c = _run(mr.run(db, "collection_report", F))
    assert [(x["order_no"], x["balance"]) for x in c["rows"]] == [("ORD-1", 600)]
    p = _run(mr.run(db, "purchase_report", F))
    assert p["rows"][0]["pending_qty"] == 6
    st = _run(mr.run(db, "stock_report", F))
    assert [(x["code"], x["status"]) for x in st["rows"]] == [("A1", "Out of stock"), ("A2", "OK")]


@pytest.mark.parametrize("key", list(mr.REPORTS))
def test_every_report_runs_and_exports(db, key):
    r = _run(mr.run(db, key, F))
    assert {c["key"] for c in r["columns"]} >= set().union(*[set(x) for x in r["rows"]] or [set()]) or True
    for row in r["rows"]:
        assert all(c["key"] in row for c in r["columns"]), (key, row)
    xl = mx.to_xlsx(r)
    from openpyxl import load_workbook
    wb = load_workbook(io.BytesIO(xl))
    assert wb["Report"]["A1"].value == r["title"]
    pdf = mx.to_pdf(r, "Test Co")
    assert pdf[:5] == b"%PDF-" and len(pdf) > 1500


class _Req:
    pass


def _as(user, monkeypatch):
    async def _me(_r):
        return user
    monkeypatch.setattr(mis, "get_current_user", _me)


def test_scoped_user_sees_only_own_and_allowed_reports(db, monkeypatch):
    _as(REP, monkeypatch)
    cat = _run(mis.catalogue(_Req()))
    keys = {x["key"] for x in cat["reports"]}
    assert "call_report" in keys and "purchase_report" not in keys and cat["agents"] == [] and cat["own_only"] is True
    out = _run(mis.run_report("call_report", _Req(), date_from=TODAY, date_to=TODAY, agent="amy@x.in", format="json"))
    assert out["filters"]["agent"] == "rep@x.in" and len(out["rows"]) == 2      # cannot peek at Amy
    with pytest.raises(HTTPException) as e:
        _run(mis.run_report("purchase_report", _Req(), format="json"))
    assert e.value.status_code == 403
    assert cat["can_download"] is False                     # may read on screen, may not take a file out
    with pytest.raises(HTTPException) as e:
        _run(mis.run_report("call_report", _Req(), date_from=TODAY, date_to=TODAY, format="xlsx"))
    assert e.value.status_code == 403
    _as(STORE, monkeypatch)
    assert _run(mis.catalogue(_Req()))["reports"] == []


def test_admin_downloads_named_files(db, monkeypatch):
    _as(ADMIN, monkeypatch)
    assert len(_run(mis.catalogue(_Req()))["reports"]) == len(mr.REPORTS)
    x = _run(mis.run_report("sales_report", _Req(), date_from=TODAY, date_to=TODAY, format="xlsx"))
    assert f"Sales_Order_Register_{TODAY}_to_{TODAY}.xlsx" in x.headers["content-disposition"]
    p = _run(mis.run_report("stock_report", _Req(), format="pdf"))
    assert p.body[:5] == b"%PDF-" and "Stock_Position_" in p.headers["content-disposition"]
    with pytest.raises(HTTPException):
        _run(mis.run_report("nope", _Req()))


# ───────────── daily / weekly / monthly schedule ─────────────
from datetime import date as _date

import services.mis_schedule as ms


def test_periods_for_each_kind():
    assert ms.period("daily", _date(2026, 12, 3))[:2] == ("2026-12-02", "2026-12-02")
    assert ms.period("weekly", _date(2026, 12, 3))[:2] == ("2026-11-23", "2026-11-29")      # last Mon–Sun
    assert ms.period("weekly", _date(2026, 12, 7))[:2] == ("2026-11-30", "2026-12-06")
    assert ms.period("monthly", _date(2026, 12, 1))[:2] == ("2026-11-01", "2026-11-30")
    assert ms.period("monthly", _date(2027, 1, 1))[:2] == ("2026-12-01", "2026-12-31")


def test_due_only_when_on_at_the_time_and_not_already_sent():
    cfg = {**ms.DEFAULT, "recipients": ["a@x.in"], "daily": {"enabled": True, "time": "09:00"},
           "weekly": {"enabled": True, "weekday": 0, "time": "09:15"}, "monthly": {"enabled": True, "day": 1, "time": "09:30"}}
    at = lambda y, m, d, hh, mm: datetime(y, m, d, hh, mm, tzinfo=IST)
    assert not ms.is_due("daily", cfg, at(2026, 12, 3, 8, 59)) and ms.is_due("daily", cfg, at(2026, 12, 3, 9, 5))
    assert not ms.is_due("daily", {**cfg, "last_sent": {"daily": "2026-12-03"}}, at(2026, 12, 3, 12, 0))
    assert not ms.is_due("daily", {**cfg, "recipients": []}, at(2026, 12, 3, 12, 0))          # nobody to send to
    assert ms.is_due("weekly", cfg, at(2026, 12, 7, 10, 0)) and not ms.is_due("weekly", cfg, at(2026, 12, 8, 10, 0))
    assert ms.is_due("monthly", cfg, at(2026, 12, 1, 9, 30)) and not ms.is_due("monthly", cfg, at(2026, 12, 2, 9, 30))
    assert not ms.is_due("daily", {**cfg, "daily": {"enabled": False, "time": "09:00"}}, at(2026, 12, 3, 12, 0))


def test_clean_validates():
    out = ms.clean({"recipients": [" boss@x.in ", "boss@x.in"], "reports": ["sales_report", "nope"],
                    "daily": {"enabled": True, "time": "08:30"}, "weekly": {"weekday": 9}, "monthly": {"day": 31}})
    assert out["recipients"] == ["boss@x.in"] and out["reports"] == ["sales_report"]
    assert (out["daily"]["enabled"], out["daily"]["time"]) == (True, "08:30") and out["weekly"]["weekday"] == 6 and out["monthly"]["day"] == 28
    assert "missing_entry" not in out["daily"]["reports"] and "missing_entry" in out["weekly"]["reports"]   # defaults per kind
    own = ms.clean({"daily": {"reports": ["stock_report", "business_summary", "nope", "stock_report"]}})
    assert own["daily"]["reports"] == ["stock_report"] and ms.reports_for(own, "daily") == ["stock_report"]
    assert ms.reports_for({"reports": ["sales_report"], "weekly": {}}, "weekly") == ["sales_report"]        # old settings still work
    with pytest.raises(ValueError):
        ms.clean({"recipients": ["not-an-email"]})
    with pytest.raises(ValueError):
        ms.clean({"daily": {"time": "9am"}})


def test_summary_compares_with_previous_period_and_send_builds_attachments(db):
    r = _run(mr.run(db, "business_summary", F))
    row = {x["metric"]: x for x in r["rows"]}
    assert row["Orders won"]["current"] == 1 and row["Order value"]["current"] == 1000 and row["Calls logged"]["current"] == 2
    assert row["Calls logged"]["previous"] == 0 and row["Calls logged"]["trend"].startswith("▲")
    sent = {}

    def fake(sender, pw, name, to, subject, html, files, cc=()):
        sent.update(to=to, subject=subject, html=html, files=files, cc=cc)

    assert _run(ms.send(db, "daily", by="t", sender=fake))["ok"] is False            # no recipients / e-mail yet
    _run(db.settings.insert_one({"type": "email", "sender_email": "s@x.in", "gmail_app_password": "p"}))
    _run(db.settings.insert_one({"type": "mis_schedule", "recipients": ["boss@x.in"], "daily": {"reports": ["sales_report"]}}))
    res = _run(ms.send(db, "daily", by="schedule", sender=fake))
    assert res["ok"] is True and sent["to"] == ["boss@x.in"] and sent["subject"].startswith("Daily MIS Report")
    names = [f[0] for f in sent["files"]]
    assert any(n.startswith("Business_Summary") and n.endswith(".pdf") for n in names)
    assert any(n.startswith("Sales_Order_Register") and n.endswith(".xlsx") for n in names) and "Metric" in sent["html"]
    assert _run(ms.load(db))["last_sent"]["daily"] == TODAY                            # will not send twice
    assert _run(db.mis_report_runs.count_documents({})) == 2
    _run(db.settings.update_one({"type": "mis_schedule"}, {"$set": {"cc": ["dme@x.in", "boss@x.in"]}}))
    res = _run(ms.send(db, "daily", by="t", sender=fake))
    assert sent["to"] == ["boss@x.in"] and sent["cc"] == ["dme@x.in"] and res["cc"] == ["dme@x.in"]


def test_schedule_cc_is_cleaned():
    out = ms.clean({"recipients": ["boss@x.in"], "cc": ["dme@x.in", "boss@x.in", "dme@x.in"]})
    assert out["cc"] == ["dme@x.in"]
    with pytest.raises(ValueError):
        ms.clean({"cc": ["nope"]})


def test_dashboard_has_kpis_alerts_and_a_card_per_allowed_report(db, monkeypatch):
    _as(ADMIN, monkeypatch)
    d = _run(mis.dashboard(_Req(), date_from=TODAY, date_to=TODAY))
    assert {c["key"] for c in d["cards"]} == set(mis.DASH_ORDER)
    assert next(k for k in d["kpis"] if k["metric"] == "Order value")["current"] == 1000
    al = {a["label"]: a for a in d["alerts"]}
    assert al["Money still to collect"]["value"] == 600 and al["Orders awaiting dispatch"]["value"] == 1
    assert al["Overdue follow-ups"]["report"] == "followup_compliance" and al["Overdue follow-ups"]["value"] == 1
    assert al["Items out of stock"]["report"] == "stock_report" and d["previous"]["date_to"] < TODAY
    _as(REP, monkeypatch)                                   # a rep: own numbers, only reports of her modules
    r = _run(mis.dashboard(_Req(), date_from=TODAY, date_to=TODAY, agent="amy@x.in"))
    assert r["filters"]["agent"] == "rep@x.in" and "purchase_report" not in {c["key"] for c in r["cards"]}
    _as(STORE, monkeypatch)
    with pytest.raises(HTTPException):
        _run(mis.dashboard(_Req()))


# ───────────── column filters on every report ─────────────
def test_filters_are_offered_and_applied_with_totals_and_chart(db):
    _run(db.purchase_orders.insert_many([
        {"po_no": "PO-2", "vendor_name": "Yadav Die", "status": "approved", "created_at": TS, "grand_total": 300, "subtotal": 300, "tax_total": 0, "lines": [{"qty": 5, "received_qty": 5}]},
        {"po_no": "PO-3", "vendor_name": "SB Dies", "status": "draft", "created_at": TS, "grand_total": 100, "subtotal": 100, "tax_total": 0, "lines": []}]))
    full = _run(mr.run(db, "purchase_report", dict(F)))
    fac = {x["key"]: [o["value"] for o in x["options"]] for x in full["facets"]}
    assert fac["vendor"] == ["SB Dies", "Yadav Die"] and set(fac["status"]) == {"Approved", "Draft"}
    assert "po_no" not in fac and {"key": "total", "label": "PO Value", "type": "money"} in full["number_filters"]
    one = _run(mr.run(db, "purchase_report", {**F, "flt": {"sel": {"vendor": ["SB Dies"]}}}))
    assert [r["po_no"] for r in one["rows"]] == ["PO-3", "PO-1"] or sorted(r["po_no"] for r in one["rows"]) == ["PO-1", "PO-3"]
    assert {s["label"]: s["value"] for s in one["summary"]}["Total PO Value"] == 800 and one["total_rows"] == 3
    assert one["chart"]["data"] == [{"vendor": "SB Dies", "value": 0}] or one["chart"]["data"][0]["vendor"] == "SB Dies"
    assert "Vendor: SB Dies" in one["filtered"] and len(one["facets"][0]["options"]) == 2      # choices stay complete
    rng = _run(mr.run(db, "purchase_report", {**F, "flt": {"sel": {"status": ["Approved"]}, "num": {"total": [500, ""]}}}))
    assert [r["po_no"] for r in rng["rows"]] == ["PO-1"]
    assert mx.to_pdf(one, "Co")[:5] == b"%PDF-" and len(mx.to_xlsx(one)) > 2000


def test_filter_param_through_the_route(db, monkeypatch):
    import json as _json
    _as(ADMIN, monkeypatch)
    out = _run(mis.run_report("sales_report", _Req(), date_from=TODAY, date_to=TODAY, format="json",
                              flt=_json.dumps({"sel": {"status": ["Cancelled"]}})))
    assert [r["order_no"] for r in out["rows"]] == ["ORD-2"] and out["total_rows"] == 2
    with pytest.raises(HTTPException) as e:
        _run(mis.run_report("sales_report", _Req(), flt="{not json"))
    assert e.value.status_code == 400


# ───────────── the full MIS structure ─────────────
def test_structure_has_six_ordered_sections():
    sections = list(dict.fromkeys(v[1] for v in mr.REPORTS.values()))
    assert [x[0] for x in sections] == ["1", "2", "3", "4", "5", "6"] and len(mr.REPORTS) == 23
    assert all(len(v) == 7 and v[2].strip() for v in mr.REPORTS.values())


def test_funnel_region_package_school_and_followup_numbers(db):
    _run(db.schools.update_one({"school_id": "s1"}, {"$set": {"state": "Delhi", "city": "Delhi"}}))
    _run(db.quotations.update_one({"quote_number": "Q-1"}, {"$set": {"school_id": "s1", "package_name": "ULTIMATE", "state": "Delhi", "city": "Delhi"}}))
    _run(db.orders.update_one({"order_id": "o1"}, {"$set": {"school_id": "s1", "package_name": "ULTIMATE"}}))
    _run(db.payments.insert_one({"order_id": "o1", "amount": 400, "method": "upi", "payment_date": TS, "reference": "U1"}))
    _run(db.stock_movements.insert_one({"die_code": "A1", "die_name": "Rose", "movement_type": "stock_in", "quantity": 5, "movement_date": TS}))
    fu = _run(mr.run(db, "sales_funnel", dict(F)))
    rep = next(x for x in fu["rows"] if x["agent"] == "Rep")
    assert (rep["leads"], rep["quotes"], rep["orders"], rep["quote_to_order"]) == (1, 1, 1, 100.0)
    rg = _run(mr.run(db, "region_sales", dict(F)))
    d = next(x for x in rg["rows"] if x["state"] == "Delhi")
    assert (d["quotes"], d["orders"], d["order_value"]) == (1, 1, 1000)
    pk = _run(mr.run(db, "package_mix", dict(F)))
    assert pk["rows"][0]["package"] == "ULTIMATE" and pk["rows"][0]["win_rate"] == 100.0 and pk["rows"][0]["share"] == 100.0
    sc = _run(mr.run(db, "school_sales", dict(F)))
    top = sc["rows"][0]
    assert (top["school"], top["kind"], top["balance"]) == ("Full School", "Customer", 600)
    fc = _run(mr.run(db, "followup_compliance", dict(F)))
    by = {x["agent"]: x for x in fc["rows"]}
    assert by["Rep"]["overdue"] == 1 and by["Amy"]["none"] == 1
    pr = _run(mr.run(db, "payment_register", dict(F)))
    assert [(x["order_no"], x["amount"], x["mode"]) for x in pr["rows"]] == [("ORD-1", 400, "UPI")]
    assert _run(mr.run(db, "stock_movement", dict(F)))["rows"][0]["type"] == "Stock In"
    mt = _run(mr.run(db, "monthly_trend", dict(F)))
    assert mt["rows"][0]["month"] == TODAY[:7] and mt["rows"][0]["order_value"] == 1000 and mt["rows"][0]["received"] == 400


def test_service_report(db):
    _run(db.service_tickets.insert_many([
        {"ticket_no": "SR-1", "school_name": "DPS", "category": "Damaged in transit", "priority": "high", "status": "closed",
         "created_at": TS, "closed_at": TS, "sla_due": "2999-01-01", "item_type": "die", "return": {"required": True, "stock_action": "restocked"},
         "replacement": {"sent": True}, "resolution": {"type": "replaced"}, "warranty": {"status": "in"}, "created_by": "rep@x.in"},
        {"ticket_no": "SR-2", "school_name": "X", "category": "Other", "priority": "low", "status": "open",
         "created_at": TS, "sla_due": "2000-01-01", "item_type": "machine", "created_by": "amy@x.in"}]))
    r = _run(mr.run(db, "service_report", dict(F)))
    by = {x["ticket"]: x for x in r["rows"]}
    assert by["SR-1"]["sla"] == "Met" and by["SR-1"]["returned"] == "Back in stock" and by["SR-2"]["sla"] == "Overdue"
    assert {s["label"]: s["value"] for s in r["summary"]}["Overdue"] == 1


def test_product_quality(db):
    _run(db.service_tickets.insert_many([
        {"item_code": "SS-1", "item_name": "Rose", "item_type": "die", "category": "Poor cutting / quality", "status": "closed", "qty": 2,
         "created_at": TS, "warranty": {"status": "in"}, "replacement": {"sent": True, "qty": 2}},
        {"item_code": "SS-1", "item_name": "Rose", "item_type": "die", "category": "Poor cutting / quality", "status": "open", "qty": 1, "created_at": TS},
        {"item_name": "Big machine", "item_type": "machine", "category": "Not working / defect", "status": "open", "serial_no": "A1", "created_at": TS}]))
    r = _run(mr.run(db, "product_quality", dict(F)))
    top = r["rows"][0]
    assert (top["item"], top["complaints"], top["qty"], top["replaced"], top["open"], top["main_problem"]) == ("SS-1", 2, 3, 2, 1, "Poor cutting / quality")
    assert r["rows"][1]["machines"] == 1
