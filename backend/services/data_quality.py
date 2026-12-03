"""Incomplete school data → ONE weekly Delegation task per owner.

A school is incomplete when a basic field is blank (address, city, state,
pincode, phone) or it has no contact person. Every week each owner gets a
single task listing their incomplete schools; while last week's task is still
pending it is refreshed in place instead of a second one being created.
Unassigned schools go to the admin.
"""
import time
import uuid
from datetime import date, datetime, timedelta, timezone

from services.data_clean import build_ctx, clean_school

REQUIRED = (("address", "Address"), ("city", "City"), ("state", "State"),
            ("pincode", "Pincode"), ("phone", "School Phone"))
LINK_TYPE = "data_quality"
LIST_MAX = 40


def _blank(field: str) -> dict:
    return {"$or": [{field: {"$exists": False}}, {field: None}, {field: ""}]}


async def incomplete_query(db) -> dict:
    """Mongo filter matching every incomplete (non-deleted) school."""
    with_contact = await db.contacts.distinct(
        "school_id", {"is_deleted": {"$ne": True}, "school_id": {"$nin": [None, ""]}})
    need = [_blank(f) for f, _ in REQUIRED if f != "phone"]
    no_phone = {"$and": [_blank("phone"), _blank("landline")]}          # a landline counts as the school's phone
    return {"$or": [*need, no_phone, {"school_id": {"$nin": with_contact}}]}


def missing_fields(school: dict, has_contact: bool) -> list:
    out = [label for f, label in REQUIRED if not str(school.get(f) or "").strip()
           and not (f == "phone" and str(school.get("landline") or "").strip())]
    if not has_contact:
        out.append("Contact person")
    return out


async def incomplete_schools(db, extra: dict = None, limit: int = 5000) -> list:
    """[{school_id, school_name, city, assigned_to, missing: [...]}] sorted by name."""
    with_contact = set(await db.contacts.distinct(
        "school_id", {"is_deleted": {"$ne": True}, "school_id": {"$nin": [None, ""]}}))
    q = {"is_deleted": {"$ne": True}, "school_id": {"$exists": True, "$nin": [None, ""]},
         "$and": [await incomplete_query(db), extra or {}]}
    fields = {"_id": 0, "school_id": 1, "school_name": 1, "assigned_to": 1, "landline": 1,
              **{f: 1 for f, _ in REQUIRED}}
    out = []
    async for s in db.schools.find(q, fields).sort("school_name", 1).limit(limit):
        miss = missing_fields(s, s["school_id"] in with_contact)
        if miss:
            out.append({"school_id": s["school_id"], "school_name": s.get("school_name", ""),
                        "city": s.get("city", ""), "assigned_to": s.get("assigned_to") or "",
                        "missing": miss})
    return out


def _describe(rows: list, base_url: str) -> str:
    lines = [f"{len(rows)} school(s) have incomplete data. Open the sheet, fill the blank cells and Save:",
             f"{base_url}/data-entry?incomplete=1", ""]
    for i, r in enumerate(rows[:LIST_MAX], 1):
        place = f" ({r['city']})" if r["city"] else ""
        lines.append(f"{i}. {r['school_name']}{place} — missing: {', '.join(r['missing'])}")
    if len(rows) > LIST_MAX:
        lines.append(f"…and {len(rows) - LIST_MAX} more (all are in the sheet).")
    return "\n".join(lines)


async def create_weekly_tasks(db, base_url: str = "https://app.smartshape.in", today: date = None) -> dict:
    """Create/refresh one 'Complete school data' task per owner. Idempotent per week."""
    today = today or date.today()
    week = f"{today.isocalendar()[0]}-W{today.isocalendar()[1]:02d}"
    due = (today + timedelta(days=5)).isoformat()
    now = datetime.now(timezone.utc).isoformat()

    admin = await db.users.find_one({"role": "admin", "is_active": {"$ne": False}}, {"_id": 0, "email": 1})
    admin_email = (admin or {}).get("email", "")
    by_owner = {}
    for r in await incomplete_schools(db):
        by_owner.setdefault(r["assigned_to"] or admin_email, []).append(r)

    res = {"week": week, "created": 0, "refreshed": 0, "skipped_no_employee": [], "schools": 0}
    for email, rows in by_owner.items():
        emp = await db.del_employees.find_one(
            {"email": email, "is_active": {"$ne": False}},
            {"_id": 0, "emp_id": 1, "name": 1, "department_id": 1, "department_name": 1}) if email else None
        if not emp:
            res["skipped_no_employee"].append(email or "(unassigned, no admin)")
            continue
        res["schools"] += len(rows)
        title = f"Complete school data — {len(rows)} school{'s' if len(rows) != 1 else ''}"
        desc = _describe(rows, base_url)
        open_inst = await db.del_task_instances.find_one(
            {"emp_id": emp["emp_id"], "linked_entity_type": LINK_TYPE, "status": "pending"})
        if open_inst:        # still pending from an earlier week → keep it ONE task
            await db.del_task_instances.update_one(
                {"instance_id": open_inst["instance_id"]},
                {"$set": {"task_title": title, "due_date": due, "linked_entity_id": week}})
            await db.del_tasks.update_one(
                {"task_id": open_inst["task_id"]},
                {"$set": {"title": title, "description": desc, "target_date": due, "updated_at": now}})
            res["refreshed"] += 1
            continue
        if await db.del_tasks.find_one({"auto_key": f"dq:{email}:{week}"}):
            continue             # already done this week
        task_id = f"task_{uuid.uuid4().hex[:12]}"
        number = f"TASK-{uuid.uuid4().hex[:6].upper()}"
        await db.del_tasks.insert_one({
            "task_id": task_id, "task_number": number, "title": title, "description": desc,
            "task_type": "onetime", "frequency": "onetime", "target_date": due,
            "start_date": None, "end_date": None, "due_time": "", "priority": "medium",
            "assignee_ids": [emp["emp_id"]], "assignees": [emp],
            "buddy_emp_id": "", "buddy_name": "", "delegator_id": "", "delegator_name": "System",
            "department_ids": [], "score": 0, "require_verification": False,
            "status": "active", "is_active": True, "instance_count": 1,
            "auto_key": f"dq:{email}:{week}", "created_at": now, "created_by": "system"})
        await db.del_task_instances.insert_one({
            "instance_id": f"inst_{uuid.uuid4().hex[:12]}",
            "task_id": task_id, "task_title": title, "task_number": number,
            "emp_id": emp["emp_id"], "emp_name": emp["name"],
            "department_id": emp.get("department_id", ""),
            "department_name": emp.get("department_name", ""),
            "delegator_id": "", "delegator_name": "System",
            "buddy_emp_id": "", "buddy_name": "",
            "due_date": due, "due_time": "", "frequency": "onetime",
            "priority": "medium", "score": 0, "require_verification": False,
            "requires_image": False, "linked_entity_id": week, "linked_entity_type": LINK_TYPE,
            "status": "pending", "completed_at": None, "verified_at": None, "verified_by": None,
            "completed_by": "", "completion_note": "", "completion_image_url": None,
            "last_outcome": None, "submissions": [], "reassignment_count": 0, "created_at": now})
        res["created"] += 1
    return res


# ───────────── automatic clean-up (rules live in services/data_clean.py) ─────────────
_CTX = {"at": 0.0, "ctx": None}
_CTX_FIELDS = {"_id": 0, "city": 1, "state": 1, "pincode": 1}
_CLEAN_FIELDS = {"_id": 0, "school_id": 1, "school_name": 1, "address": 1, "city": 1,
                 "state": 1, "pincode": 1}


async def _ctx(db, fresh: bool = False) -> dict:
    """City spellings / city→state / pincode→city learnt from all schools; cached 10 min."""
    if fresh or not _CTX["ctx"] or time.time() - _CTX["at"] > 600:
        docs = [s async for s in db.schools.find({"is_deleted": {"$ne": True}}, _CTX_FIELDS)]
        _CTX.update(at=time.time(), ctx=build_ctx(docs))
    return _CTX["ctx"]


async def _apply(db, school: dict, ctx: dict, run_id: str, now: str) -> bool:
    ch = clean_school(school, ctx)
    if not ch:
        return False
    why = ch.pop("_why")
    await db.audit_backup.insert_one({
        "kind": "school_pre_cleanup", "run_id": run_id, "school_id": school["school_id"],
        "before": {f: school.get(f) for f in ch}, "after": dict(ch), "why": why, "at": now})
    await db.schools.update_one({"school_id": school["school_id"]},
                                {"$set": {**ch, "data_cleaned_at": now}})
    return True


async def clean_one(db, school_id: str) -> bool:
    """Tidy one school right after it is saved (pincode/city/state from its address…)."""
    s = await db.schools.find_one({"school_id": school_id, "is_deleted": {"$ne": True}}, _CLEAN_FIELDS)
    if not s:
        return False
    return await _apply(db, s, await _ctx(db), "entry", datetime.now(timezone.utc).isoformat())


async def clean_all(db) -> dict:
    """Sweep every school (weekly, before the incomplete-data tasks). Every change
    is backed up in audit_backup under one run_id."""
    ctx = await _ctx(db, fresh=True)
    now = datetime.now(timezone.utc).isoformat()
    run_id = "clean_" + now[:19].replace("-", "").replace(":", "")
    changed = 0
    async for s in db.schools.find({"is_deleted": {"$ne": True}, "school_id": {"$nin": [None, ""]}}, _CLEAN_FIELDS):
        changed += await _apply(db, s, ctx, run_id, now)
    return {"run_id": run_id, "changed": changed}
