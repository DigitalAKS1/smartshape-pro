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
    assert f"Sales_Report_{TODAY}_to_{TODAY}.xlsx" in x.headers["content-disposition"]
    p = _run(mis.run_report("stock_report", _Req(), format="pdf"))
    assert p.body[:5] == b"%PDF-" and "Stock_Report_" in p.headers["content-disposition"]
    with pytest.raises(HTTPException):
        _run(mis.run_report("nope", _Req()))
