"""School form people → real contacts; phone formats; nightly sync."""
import asyncio
import os

os.environ.setdefault("MONGO_URL", "mongodb://localhost:27017")
os.environ.setdefault("DB_NAME", "smartshape_test")

import pytest
from mongomock_motor import AsyncMongoMockClient

import rbac
import routes.crm_routes as crm
import services.school_contacts as sc

ADMIN = {"email": "boss@x.in", "name": "Boss", "role": "admin"}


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
    monkeypatch.setattr(crm, "db", d)
    monkeypatch.setattr(rbac, "MODULE_RBAC_MODE", "enforce", raising=False)

    async def _me(_r):
        return ADMIN
    monkeypatch.setattr(crm, "get_current_user", _me)
    return d


def test_phone_formats_people_really_type():
    for ok in ("9876543210", "09876543210", "919876543210", "+91 98765 43210", "+91-9876543210"):
        assert sc.phone_ok(ok), ok
        assert sc.d10(ok) == "9876543210"
    assert not sc.phone_ok("98765") and not sc.phone_ok("")
    for ll in ("011-23456789", "0120 421 3000", "22-2345-6789", "23456789"):
        assert sc.phone_ok(ll, landline=True), ll
    assert not sc.phone_ok("1234", landline=True)


def test_add_school_with_landline_and_many_contacts(db):
    s = _run(crm.create_school(Req({
        "school_name": "Green Field School", "phone": "+91 98765 43210", "landline": "011-23456789",
        "contacts": [{"name": "Mrs Rao", "designation": "Principal", "phone": "9876543210"},
                     {"name": "Mr Das", "designation": "Admin", "phone": "09000000001", "email": "das@gf.in"},
                     {"name": "", "phone": ""}, {"name": "Mrs Rao", "phone": "98765 43210"}]})))
    assert s["landline"] == "011-23456789" and s["primary_contact_name"] == "Mrs Rao" and s["designation"] == "Principal"
    people = _run(db.contacts.find({"school_id": s["school_id"]}).sort("name", 1).to_list(10))
    assert [(c["name"], c["designation"]) for c in people] == [("Mr Das", "Admin"), ("Mrs Rao", "Principal")]
    assert people[0]["email"] == "das@gf.in" and people[1]["company"] == "Green Field School" and people[1]["phone_norm"]


def test_contact_name_on_the_school_becomes_a_contact_and_edit_keeps_in_step(db):
    s = _run(crm.create_school(Req({"school_name": "Lotus", "primary_contact_name": "Mr Khan", "designation": "Trustee"})))
    c = _run(db.contacts.find({"school_id": s["school_id"]}).to_list(5))
    assert [(x["name"], x["designation"], x["source"]) for x in c] == [("Mr Khan", "Trustee", "school_form")]
    _run(crm.update_school(s["school_id"], Req({"primary_contact_name": "Mr Khan", "designation": "Trustee"})))
    assert _run(db.contacts.count_documents({"school_id": s["school_id"]})) == 1          # same person: no duplicate
    _run(crm.update_school(s["school_id"], Req({"primary_contact_name": "Mrs Iyer", "designation": "Principal"})))
    assert sorted(x["name"] for x in _run(db.contacts.find({"school_id": s["school_id"]}).to_list(5))) == ["Mr Khan", "Mrs Iyer"]


def test_existing_contact_only_gets_blanks_filled(db):
    _run(db.schools.insert_one({"school_id": "s1", "school_name": "A"}))
    _run(db.contacts.insert_one({"contact_id": "c1", "school_id": "s1", "name": "Mrs Rao", "phone": "9876543210", "designation": "Head"}))
    r = _run(sc.sync_people(db, {"school_id": "s1", "school_name": "A"},
                            [{"name": "Rao", "designation": "Principal", "phone": "+919876543210", "email": "rao@a.in"}], "t"))
    c = _run(db.contacts.find_one({"contact_id": "c1"}))
    assert r == {"created": 0, "updated": 1} and c["designation"] == "Head" and c["email"] == "rao@a.in" and c["name"] == "Mrs Rao"


def test_nightly_sync_creates_only_what_is_missing(db):
    _run(db.schools.insert_many([
        {"school_id": "s1", "school_name": "A", "primary_contact_name": "Mr One", "designation": "Principal", "phone": "9876500001", "assigned_to": "rep@x.in"},
        {"school_id": "s2", "school_name": "B", "primary_contact_name": "Mrs Two", "phone": "011-2345678"},
        {"school_id": "s3", "school_name": "C", "primary_contact_name": "Dr. Three"},
        {"school_id": "s4", "school_name": "D"}]))
    _run(db.contacts.insert_one({"contact_id": "c3", "school_id": "s3", "name": "Three"}))
    assert _run(sc.sync_all(db)) == {"schools": 2, "created": 2, "updated": 0}
    one = _run(db.contacts.find_one({"school_id": "s1"}))
    assert (one["name"], one["phone"], one["assigned_to"], one["source"]) == ("Mr One", "9876500001", "rep@x.in", "school_sync")
    assert _run(db.contacts.find_one({"school_id": "s2"}))["phone"] == ""          # a landline is the school's, not the person's
    assert _run(db.contacts.count_documents({"school_id": "s3"})) == 1 and _run(sc.sync_all(db))["created"] == 0
