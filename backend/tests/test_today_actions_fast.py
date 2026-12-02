"""/today/actions reads only due rows (was: every lead/visit/activity) — same cards."""
import asyncio
import os
from datetime import date, timedelta

os.environ.setdefault("MONGO_URL", "mongodb://localhost:27017")
os.environ.setdefault("DB_NAME", "smartshape_test")

from mongomock_motor import AsyncMongoMockClient

import routes.admin_routes as ar

T = date.today().isoformat()
Y = (date.today() - timedelta(days=1)).isoformat()
F = (date.today() + timedelta(days=1)).isoformat()
ADMIN = {"email": "info@smartshape.in", "name": "Owner", "role": "admin"}
REP = {"email": "rep@x.in", "name": "Rep", "role": "sales"}


def _call(user, monkeypatch, d):
    async def _me(_r):
        return user
    monkeypatch.setattr(ar, "db", d)
    monkeypatch.setattr(ar, "get_current_user", _me)
    return asyncio.run(ar.today_actions(None))


def test_only_due_rows_and_linked_lead(monkeypatch):
    d = AsyncMongoMockClient()["t"]
    asyncio.run(d.leads.insert_many([
        {"lead_id": "l1", "school_name": "A", "next_followup_date": T, "assigned_to": "rep@x.in"},
        {"lead_id": "l2", "school_name": "B", "next_followup_date": Y, "assigned_to": "other@x.in"},
        {"lead_id": "l3", "school_name": "C", "next_followup_date": F, "assigned_to": "rep@x.in",
         "contact_name": "Mr C", "lead_type": "hot"},
        {"lead_id": "l4", "school_name": "D", "assigned_to": "rep@x.in"},
    ]))
    asyncio.run(d.visit_plans.insert_many([
        {"plan_id": "v1", "lead_id": "l3", "visit_date": T, "status": "planned", "assigned_to": "rep@x.in"},
        {"plan_id": "v2", "visit_date": Y, "status": "completed", "assigned_to": "rep@x.in"},
        {"plan_id": "v3", "visit_date": F, "status": "planned", "assigned_to": "rep@x.in"},
    ]))
    asyncio.run(d.crm_activities.insert_many([
        {"activity_id": "a1", "due_date": Y, "status": "planned", "assigned_to": "rep@x.in"},
        {"activity_id": "a2", "due_date": T, "status": "done", "assigned_to": "rep@x.in"},
        {"activity_id": "a3", "due_date": F, "status": "planned", "assigned_to": "rep@x.in"},
        {"activity_id": "a4", "status": "planned", "assigned_to": "rep@x.in"},
    ]))
    out = _call(ADMIN, monkeypatch, d)
    assert [c["lead_id"] for c in out["calls_today"]] == ["l1"]
    assert [c["lead_id"] for c in out["overdue"]] == ["l2"]
    v = out["visits_today"][0]
    assert v["plan_id"] == "v1" and v["contact_name"] == "Mr C" and v["is_hot"] is True
    assert [c["activity_id"] for c in out["touches_overdue"]] == ["a1"] and out["touches_today"] == []
    assert out["counts"]["total"] == 4
    rep = _call(REP, monkeypatch, d)
    assert rep["overdue"] == [] and rep["counts"]["total"] == 3
