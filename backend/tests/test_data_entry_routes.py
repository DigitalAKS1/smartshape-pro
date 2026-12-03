"""Excel-style Data Entry sheet: rows → schools + contacts with auto IDs."""
import asyncio
import json
import os

os.environ.setdefault("MONGO_URL", "mongodb://localhost:27017")
os.environ.setdefault("DB_NAME", "smartshape_test")

import pytest
from fastapi import HTTPException
from mongomock_motor import AsyncMongoMockClient

import rbac
import routes.crm_routes as crm
import routes.data_entry_routes as de

ADMIN = {"email": "info@smartshape.in", "name": "Owner", "role": "admin"}
REP = {"email": "rep@smartshape.in", "name": "Rep", "role": "sales",
       "module_permissions": {"leads": {"level": "read_write", "scope": "own"}}}
STORE = {"email": "x@smartshape.in", "name": "X", "role": "store", "module_permissions": {}}


class FakeRequest:
    def __init__(self, body):
        self._body = body

    async def json(self):
        return self._body


def _run(c):
    return asyncio.run(c)


@pytest.fixture()
def db(monkeypatch):
    d = AsyncMongoMockClient()["smartshape_test"]
    monkeypatch.setattr(crm, "db", d)
    monkeypatch.setattr(de, "db", d)
    monkeypatch.setattr(rbac, "MODULE_RBAC_MODE", "enforce", raising=False)
    _run(d.schools.insert_one({"school_id": "s_other", "school_name": "Other School",
                               "city": "Pune", "assigned_to": "someone@x.in"}))
    return d


def _save(user, rows, monkeypatch):
    async def _me(_r):
        return user
    monkeypatch.setattr(de, "get_current_user", _me)
    return _run(de.save_rows(FakeRequest({"rows": rows})))


def test_new_school_and_contact_get_ids(db, monkeypatch):
    out = _save(ADMIN, [{"school_name": "Delhi Public School", "city": "Delhi", "address": "Sec 5",
                         "name": "Mrs Rao", "designation": "Principal", "phone": "9876543210"}], monkeypatch)
    r = out["results"][0]
    assert r["error"] is None and r["school_id"] and r["contact_id"]
    assert r["school_status"] == "new" and r["contact_status"] == "new"
    s = _run(db.schools.find_one({"school_id": r["school_id"]}))
    assert s["address"] == "Sec 5"
    c = _run(db.contacts.find_one({"contact_id": r["contact_id"]}))
    assert c["school_id"] == r["school_id"]


def test_same_name_city_links_existing_school(db, monkeypatch):
    a = _save(ADMIN, [{"school_name": "DPS", "city": "Delhi"}], monkeypatch)["results"][0]
    b = _save(ADMIN, [{"school_name": "dps", "city": "Delhi", "name": "Mr K", "phone": "9000000001"}],
              monkeypatch)["results"][0]
    assert b["school_id"] == a["school_id"] and b["school_status"] == "existing"
    assert a["contact_id"] is None
    assert _run(db.schools.count_documents({})) == 2


def test_missing_name_is_row_error_and_blank_rows_ignored(db, monkeypatch):
    out = _save(ADMIN, [{"city": "Delhi"}, {}], monkeypatch)
    assert out["results"][0]["error"] == "School Name is required"
    assert out["results"][1]["error"] is None and out["saved"] == 0


def test_rep_cannot_touch_others_school_and_owns_new(db, monkeypatch):
    out = _save(REP, [{"school_name": "Other School", "city": "Pune", "name": "A"},
                      {"school_name": "Rep New School", "city": "Agra"}], monkeypatch)
    assert "another rep" in out["results"][0]["error"]
    s = _run(db.schools.find_one({"school_id": out["results"][1]["school_id"]}))
    assert s["assigned_to"] == REP["email"]


def test_no_leads_write_is_403(db, monkeypatch):
    with pytest.raises(HTTPException) as e:
        _save(STORE, [{"school_name": "X"}], monkeypatch)
    assert e.value.status_code == 403


def test_saved_row_can_be_corrected_in_place(db, monkeypatch):
    row = {"school_name": "Sunrise School", "city": "Agra", "name": "Mr A", "phone": "9000000002"}
    a = _save(REP, [row], monkeypatch)["results"][0]
    b = _save(REP, [{**row, "school_name": "Sunrise Public School", "address": "MG Road",
                     "designation": "Principal", "school_id": a["school_id"],
                     "contact_id": a["contact_id"]}], monkeypatch)["results"][0]
    assert b["error"] is None
    assert (b["school_id"], b["contact_id"]) == (a["school_id"], a["contact_id"])
    s = _run(db.schools.find_one({"school_id": a["school_id"]}))
    assert s["school_name"] == "Sunrise Public School" and s["address"] == "MG Road"
    assert s["assigned_to"] == REP["email"]
    assert _run(db.contacts.count_documents({})) == 1
    assert _run(db.contacts.find_one({"contact_id": a["contact_id"]}))["designation"] == "Principal"


def test_tags_added_and_lead_status_moves(db, monkeypatch):
    row = {"school_name": "Tag School", "city": "Kota", "name": "Mr T", "phone": "9000000003",
           "tags": "Hot, GSLC 2026", "status": "Contacted"}
    a = _save(ADMIN, [row], monkeypatch)["results"][0]
    assert a["error"] is None
    s = _run(db.schools.find_one({"school_id": a["school_id"]}))
    c = _run(db.contacts.find_one({"contact_id": a["contact_id"]}))
    assert len(s["tag_ids"]) == 2 and sorted(c["tag_ids"]) == sorted(s["tag_ids"])
    lead = _run(db.leads.find_one({"school_id": a["school_id"]}))
    assert lead["stage"] == "contacted"
    # correct the row: one more tag, new status → tags union, same lead moves with history
    b = _save(ADMIN, [{**row, "tags": "VIP", "status": "demo", "school_id": a["school_id"],
                       "contact_id": a["contact_id"]}], monkeypatch)["results"][0]
    assert b["error"] is None
    assert len(_run(db.schools.find_one({"school_id": a["school_id"]}))["tag_ids"]) == 3
    assert _run(db.leads.count_documents({})) == 1
    lead = _run(db.leads.find_one({"school_id": a["school_id"]}))
    assert lead["stage"] == "demo" and lead["pipeline_history"][-1]["from_stage"] == "contacted"


def test_unknown_status_is_row_error(db, monkeypatch):
    r = _save(ADMIN, [{"school_name": "S9", "status": "banana"}], monkeypatch)["results"][0]
    assert "Lead Status" in r["error"]


def _existing(user, monkeypatch, q=""):
    async def _me(_r):
        return user
    monkeypatch.setattr(de, "get_current_user", _me)
    return _run(de.existing_rows(FakeRequest({}), q=q, limit=100))


def test_existing_rows_load_scoped_and_round_trip(db, monkeypatch):
    a = _save(REP, [{"school_name": "Lotus School", "city": "Agra", "name": "Mr L",
                     "phone": "9000000004", "tags": "Hot", "status": "demo"}], monkeypatch)["results"][0]
    mine = _existing(REP, monkeypatch)["rows"]
    assert [r["school_name"] for r in mine] == ["Lotus School"]          # not "Other School"
    r = mine[0]
    assert (r["school_id"], r["contact_id"]) == (a["school_id"], a["contact_id"])
    assert r["status"] == "demo" and r["tags"] == "Hot" and r["name"] == "Mr L"
    assert len(_existing(ADMIN, monkeypatch)["rows"]) == 2
    assert [x["school_name"] for x in _existing(ADMIN, monkeypatch, q="lotus")["rows"]] == ["Lotus School"]
    # edit the loaded row and save back: same records, no duplicates
    b = _save(REP, [{**r, "city": "Agra", "address": "New Road"}], monkeypatch)["results"][0]
    assert b["error"] is None and b["school_id"] == a["school_id"]
    assert _run(db.schools.count_documents({})) == 2 and _run(db.contacts.count_documents({})) == 1


def test_weekly_incomplete_task_one_per_owner_and_refreshes(db, monkeypatch):
    import services.data_quality as dq
    from datetime import date
    _run(db.users.insert_one({"email": ADMIN["email"], "role": "admin"}))
    _run(db.del_employees.insert_many([
        {"emp_id": "e_rep", "name": "Rep", "email": REP["email"], "is_active": True},
        {"emp_id": "e_adm", "name": "Owner", "email": ADMIN["email"], "is_active": True}]))
    _run(db.schools.insert_many([
        {"school_id": "c1", "school_name": "Complete", "address": "a", "city": "c", "state": "s",
         "pincode": "1", "phone": "9", "assigned_to": REP["email"]},
        {"school_id": "i1", "school_name": "Half", "city": "Agra", "assigned_to": REP["email"]},
        {"school_id": "i2", "school_name": "Orphan"}]))            # unassigned → admin
    _run(db.contacts.insert_one({"contact_id": "k1", "school_id": "c1", "name": "P"}))
    r1 = _run(dq.create_weekly_tasks(db, today=date(2026, 12, 7)))
    # "Other School" (fixture, owner has no employee record) is skipped, not lost silently
    assert r1["created"] == 2 and r1["skipped_no_employee"] == ["someone@x.in"]
    inst = _run(db.del_task_instances.find_one({"emp_id": "e_rep"}))
    task = _run(db.del_tasks.find_one({"task_id": inst["task_id"]}))
    assert inst["task_title"] == "Complete school data — 1 school" and inst["status"] == "pending"
    assert "Half (Agra)" in task["description"] and "Complete (" not in task["description"]
    assert "Address" in task["description"] and "Contact person" in task["description"]
    # same week again → nothing new; next week while still pending → refreshed, still ONE
    assert _run(dq.create_weekly_tasks(db, today=date(2026, 12, 8)))["created"] == 0
    _run(db.schools.insert_one({"school_id": "i3", "school_name": "New Half", "assigned_to": REP["email"]}))
    r3 = _run(dq.create_weekly_tasks(db, today=date(2026, 12, 14)))
    assert r3["created"] == 0 and r3["refreshed"] == 2
    assert _run(db.del_task_instances.count_documents({"emp_id": "e_rep"})) == 1
    assert _run(db.del_task_instances.find_one({"emp_id": "e_rep"}))["task_title"].endswith("2 schools")
    # sheet can load only the incomplete ones, with what is missing
    async def _me(_r):
        return REP
    monkeypatch.setattr(de, "get_current_user", _me)
    rows = _run(de.existing_rows(FakeRequest({}), q="", limit=100, incomplete=True))["rows"]
    assert sorted(x["school_name"] for x in rows) == ["Half", "New Half"]
    assert "Pincode" in rows[0]["missing"]


def test_saved_row_is_cleaned_and_backed_up(db, monkeypatch):
    import services.data_quality as dq
    dq._CTX.update(at=0.0, ctx=None)
    a = _save(ADMIN, [{"school_name": "GREEN VALLEY SCHOOL",
                       "address": "Sector 62, Noida, UP - 201 301,"}], monkeypatch)["results"][0]
    s = _run(db.schools.find_one({"school_id": a["school_id"]}))
    assert (s["city"], s["state"], s["pincode"]) == ("Noida", "Uttar Pradesh", "201301")
    assert s["school_name"] == "Green Valley School"
    b = _run(db.audit_backup.find_one({"kind": "school_pre_cleanup", "school_id": a["school_id"]}))
    assert b["before"]["school_name"] == "GREEN VALLEY SCHOOL" and b["run_id"] == "entry"
    # weekly sweep: tidies what other screens wrote, and a second run changes nothing
    _run(db.schools.insert_one({"school_id": "w1", "school_name": "W School", "city": "LUCKNOW", "state": "up"}))
    assert _run(dq.clean_all(db))["changed"] >= 1
    assert _run(db.schools.find_one({"school_id": "w1"}))["state"] == "Uttar Pradesh"
    assert _run(dq.clean_all(db))["changed"] == 0


def test_mark_verified_clears_recheck_and_is_scoped(db, monkeypatch):
    _run(db.schools.insert_one({"school_id": "rc1", "school_name": "Auto", "assigned_to": REP["email"],
                                "needs_recheck": True, "auto_filled": {"phone": "contact (Mr A)"}}))
    async def _as_rep(_r):
        return REP
    monkeypatch.setattr(de, "get_current_user", _as_rep)
    rows = _run(de.existing_rows(FakeRequest({}), q="Auto", limit=10))["rows"]
    assert rows[0]["recheck"] == "phone"
    assert _run(de.mark_school_verified("rc1", FakeRequest({})))["ok"] is True
    s = _run(db.schools.find_one({"school_id": "rc1"}))
    assert s["needs_recheck"] is False and s["verified_by"] == REP["email"]
    with pytest.raises(HTTPException) as e:
        _run(de.mark_school_verified("s_other", FakeRequest({})))
    assert e.value.status_code == 403


def test_check_rows_flags_existing_mobile_and_school(db, monkeypatch):
    _save(ADMIN, [{"school_name": "Rose Valley School", "city": "Agra", "name": "Mr R", "phone": "98765 43210"}], monkeypatch)
    out = _run(de.check_rows(FakeRequest({"rows": [
        {"school_name": "rose valley school", "city": "Agra", "phone": "+91 9876543210"},
        {"school_name": "Rose Valley School", "city": "Delhi", "phone": "9000000099"},
        {"school_name": "Brand New School", "phone": ""}, {}]})))["results"]
    assert out[0]["school"] is True and out[0]["contact"].startswith("Mr R @ Rose Valley")
    assert out[1] == {"contact": "", "school": False}            # same name, another city, new number
    assert out[2] == {"contact": "", "school": False} and out[3] == {"contact": "", "school": False}


def test_landline_is_saved_and_counts_as_the_school_phone(db, monkeypatch):
    import services.data_quality as dq
    a = _save(ADMIN, [{"school_name": "Landline School", "city": "Agra", "state": "Uttar Pradesh", "address": "MG Road",
                       "pincode": "282001", "landline": "0562-2345678", "name": "Mr L", "phone": "9000000055"}], monkeypatch)["results"][0]
    s = _run(db.schools.find_one({"school_id": a["school_id"]}))
    assert s["landline"] == "0562-2345678" and not s.get("phone")
    assert dq.missing_fields(s, True) == []                                       # landline = reachable
    assert "School Phone" in dq.missing_fields({**s, "landline": ""}, True)
    assert a["school_id"] not in {x["school_id"] for x in _run(dq.incomplete_schools(db))}
    async def _me(_r):
        return ADMIN
    monkeypatch.setattr(de, "get_current_user", _me)
    row = _run(de.existing_rows(FakeRequest({}), q="Landline School", limit=5))["rows"][0]
    assert row["landline"] == "0562-2345678"
