"""A school's people live in ONE place — the contacts collection.

The Add/Edit School form has a "Contact Name / Designation" (and now a list of
contacts). Those used to be saved only as text on the school, so the person never
appeared under the school's Contacts, could not be called, tagged or put in a
drip. `sync_people` turns them into real contacts (or fills the blanks of the
contact that is already there); `sync_all` does the same every night for schools
that got a contact name by any other route (import, API, old data).
"""
import re
import uuid
from datetime import datetime, timezone

import import_engine as ie

MOBILE_RE = re.compile(r"^[6-9]\d{9}$")


def digits(v) -> str:
    return re.sub(r"\D", "", str(v or ""))


def d10(v) -> str:
    """Last 10 digits — the same person whether typed 98765 43210, 09876543210 or +91 9876543210."""
    d = digits(v)
    return d[-10:] if len(d) >= 10 else ""


def phone_ok(v, landline: bool = False) -> bool:
    """A usable Indian number as people really type it.
    Mobile: 10 digits, or 11 with a leading 0, or 12–13 with 91 / +91 (and foreign
    numbers up to 15). Landline: 8–13 digits with its STD code."""
    n = len(digits(v))
    return (8 <= n <= 13) if landline else (10 <= n <= 15)


def _nk(v) -> str:
    return re.sub(r"[^a-z]", "", re.sub(r"\b(mr|mrs|ms|dr|sir|madam|mam|shri|smt)\b\.?", "", str(v or "").lower()))


def clean_people(raw) -> list:
    """[{name, designation, phone, email}] from a request body — blanks dropped, repeats merged."""
    out, seen = [], set()
    for p in raw if isinstance(raw, list) else []:
        if not isinstance(p, dict):
            continue
        row = {k: str(p.get(k) or "").strip() for k in ("name", "designation", "phone", "email")}
        if not row["name"] and not row["phone"] and not row["email"]:
            continue
        key = d10(row["phone"]) or row["email"].lower() or _nk(row["name"])
        if key in seen:
            continue
        seen.add(key)
        out.append(row)
    return out[:25]


async def sync_people(db, school: dict, people: list, by: str, source: str = "school_form") -> dict:
    """Make sure each person exists as a contact of this school. An existing contact
    (same mobile, e-mail or name) only gets its BLANK fields filled — nothing typed
    by a person is ever overwritten."""
    sid = school.get("school_id")
    res = {"created": 0, "updated": 0}
    if not sid or not people:
        return res
    now = datetime.now(timezone.utc).isoformat()
    existing = [c async for c in db.contacts.find({"school_id": sid, "is_deleted": {"$ne": True}}, {"_id": 0})]
    for p in people:
        ph, em, nm = d10(p.get("phone")), (p.get("email") or "").lower(), _nk(p.get("name"))
        hit = next((c for c in existing if (ph and d10(c.get("phone")) == ph)
                    or (em and str(c.get("email") or "").lower() == em)
                    or (nm and _nk(c.get("name")) == nm)), None)
        if hit:
            fill = {k: p[k] for k in ("name", "designation", "phone", "email") if p.get(k) and not str(hit.get(k) or "").strip()}
            if fill.get("phone"):
                fill["phone_norm"] = ie.normalize_phone(fill["phone"])
            if fill:
                await db.contacts.update_one({"contact_id": hit["contact_id"]}, {"$set": {**fill, "updated_at": now}})
                hit.update(fill)
                res["updated"] += 1
            continue
        doc = {
            "contact_id": f"con_{uuid.uuid4().hex[:12]}",
            "name": p.get("name") or "", "phone": p.get("phone") or "",
            "phone_norm": ie.normalize_phone(p.get("phone")) if p.get("phone") else "",
            "email": p.get("email") or "", "company": school.get("school_name", ""), "school_id": sid,
            "designation": p.get("designation") or "", "contact_role_id": "", "source": source, "source_id": "",
            "notes": "", "birthday": "",
            "assigned_to": school.get("assigned_to") or "", "assigned_name": school.get("assigned_name") or "",
            "status": "active", "converted_to_lead": False, "lead_id": None, "previous_schools": [],
            "last_activity_date": now, "created_by": by, "created_at": now,
        }
        await db.contacts.insert_one(dict(doc))
        existing.append(doc)
        res["created"] += 1
    return res


def primary_of(school: dict, only_contact: bool = False) -> list:
    """The person written on the school record itself. When the school has no
    contact at all, its phone goes with that person if it is a mobile — otherwise
    the new contact would be unreachable."""
    name = str(school.get("primary_contact_name") or "").strip()
    if not name:
        return []
    phone = str(school.get("phone") or "") if only_contact and MOBILE_RE.match(d10(school.get("phone"))) else ""
    return [{"name": name, "designation": str(school.get("designation") or "").strip(), "phone": phone, "email": ""}]


async def sync_all(db) -> dict:
    """Nightly: every school whose written contact name is not among its contacts gets it."""
    have = {}
    async for c in db.contacts.find({"is_deleted": {"$ne": True}, "school_id": {"$nin": [None, ""]}}, {"_id": 0, "school_id": 1, "name": 1}):
        have.setdefault(c["school_id"], set()).add(_nk(c.get("name")))
    out = {"schools": 0, "created": 0, "updated": 0}
    async for s in db.schools.find({"is_deleted": {"$ne": True}, "primary_contact_name": {"$nin": [None, ""]}},
                                   {"_id": 0, "school_id": 1, "school_name": 1, "primary_contact_name": 1, "designation": 1,
                                    "phone": 1, "assigned_to": 1, "assigned_name": 1}):
        names = have.get(s.get("school_id"), set())
        if not _nk(s.get("primary_contact_name")) or _nk(s.get("primary_contact_name")) in names:
            continue
        r = await sync_people(db, s, primary_of(s, only_contact=not names), "system:sync", source="school_sync")
        out["schools"] += 1
        out["created"] += r["created"]
        out["updated"] += r["updated"]
    return out
