"""Excel-style Data Entry sheet: staff type schools + contacts row by row (or paste
from Excel) and the app mints School ID / Contact ID.

Every row goes through import_engine.commit_row — the same upsert the CSV import
uses — so dedupe (school by name+city / phone, contact by phone/email), phone
normalising and audit snapshots are identical. A scoped (own-records) user may
add a contact to an EXISTING school only if they can see that school, and never
edits its fields or owner; new schools they create are assigned to them.
"""
import re
import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException, Request

from auth_utils import get_current_user
from database import db, reader
from rbac import require_admin, require_module, sees_all
import services.data_quality as dq
import import_engine as ie
import routes.crm_routes as crm

router = APIRouter()

MAX_ROWS = 200
SCHOOL_KEYS = ("school_name", "school_category", "address", "city", "state", "pincode",
               "school_phone", "school_email")
CONTACT_KEYS = ("name", "designation", "phone", "email")
EXTRA_KEYS = ("status", "tags")          # applied here, never sent to commit_row
STAGES = ("new", "contacted", "demo", "quoted", "negotiation")


def _clean(row: dict) -> dict:
    out = {k: str(row.get(k) or "").strip() for k in SCHOOL_KEYS + CONTACT_KEYS + EXTRA_KEYS}
    # ids come back from an already-saved row being corrected in the sheet
    for k in ("school_id", "contact_id"):
        v = str(row.get(k) or "").strip()
        out[k] = v if ie.valid_supplied_id(v) else ""
    return out


async def _apply_tags_status(user: dict, row: dict, sid: str, cid):
    """Tags are ADDED (never removed) to the school and its contact; Lead Status
    moves the school's lead (creating one if the school has none) with the same
    pipeline_history entry the CRM's bulk-stage writes. Returns an error or None."""
    names = ie.parse_tag_cell(row["tags"])
    if names:
        ids = await crm.resolve_tags(db, names, user.get("email", ""))
        if ids:
            add = {"$addToSet": {"tag_ids": {"$each": ids}}}
            await db.schools.update_one({"school_id": sid}, add)
            if cid:
                await db.contacts.update_one({"contact_id": cid}, add)
    stage = row["status"].lower()
    if not stage:
        return None
    if stage not in STAGES:
        return f"Lead Status must be one of: {', '.join(s.title() for s in STAGES)}"
    now = datetime.now(timezone.utc).isoformat()
    lead = await db.leads.find_one({"school_id": sid, "is_deleted": {"$ne": True}})
    if lead:
        if lead.get("stage") != stage:
            await db.leads.update_one({"lead_id": lead["lead_id"]}, {
                "$set": {"stage": stage, "updated_at": now, "last_activity_date": now},
                "$push": {"pipeline_history": {
                    "from_stage": lead.get("stage"), "to_stage": stage, "at": now,
                    "by_email": user.get("email"), "by_name": user.get("name", user.get("email"))}}})
        return None
    school = await db.schools.find_one({"school_id": sid}, {"_id": 0}) or {}
    await db.leads.insert_one({
        "lead_id": f"lead_{uuid.uuid4().hex[:12]}", "school_id": sid, "contact_id": cid,
        "company_name": school.get("school_name", row["school_name"]), "stage": stage,
        "assigned_to": school.get("assigned_to") or user.get("email"),
        "assigned_name": school.get("assigned_name") or user.get("name"),
        "source": "data_entry", "created_by": user.get("email"),
        "created_at": now, "updated_at": now, "is_deleted": False})
    return None


@router.post("/data-entry/rows")
async def save_rows(request: Request):
    user = await get_current_user(request)
    require_module(user, "leads", "read_write")
    all_access = sees_all(user, "leads")
    body = await request.json()
    rows = body.get("rows") or []
    if not isinstance(rows, list) or not rows:
        raise HTTPException(400, "No rows to save")
    if len(rows) > MAX_ROWS:
        raise HTTPException(400, f"Save at most {MAX_ROWS} rows at a time")

    async def _authorize_contact(existing: dict) -> bool:
        return all_access or await crm._user_can_mutate_contact(user, existing)

    out = []
    for i, raw in enumerate(rows):
        row = _clean(raw if isinstance(raw, dict) else {})
        res = {"row": i, "school_id": None, "contact_id": None,
               "school_status": None, "contact_status": None, "error": None}
        if not row["school_name"]:
            if any(row[k] for k in SCHOOL_KEYS + CONTACT_KEYS):
                res["error"] = "School Name is required"
            out.append(res)
            continue
        try:
            match = await ie.resolve_school(db, {k: row[k] for k in ("school_id", "school_name", "city", "school_phone")})
            if match["action"] == "needs_review":
                res["error"] = f"{match['candidates']} schools with this name — add City to pick one"
                out.append(res)
                continue
            keyed = {k: v for k, v in row.items() if v and k not in EXTRA_KEYS}
            if match["action"] == "update":
                school = await db.schools.find_one({"school_id": match["school_id"]}, {"_id": 0})
                if not all_access:
                    if not await crm._user_can_access_school(user, school or {}):
                        res["error"] = "This school already exists and belongs to another rep"
                        out.append(res)
                        continue
                    if not row["school_id"]:
                        # matched by name only: link the contact, never overwrite the school
                        keyed = {k: v for k, v in keyed.items() if k in CONTACT_KEYS + ("contact_id",)}
                keyed["school_id"] = match["school_id"]
            elif not all_access:
                keyed["assigned_to"] = user.get("email")
            if not keyed.get("name"):
                # school-only row: drop contact keys so no blank contact is made
                keyed = {k: v for k, v in keyed.items() if k not in CONTACT_KEYS + ("contact_id",)}
            r = await ie.commit_row(db, keyed, user, create_leads=False,
                                    authorize_contact=_authorize_contact)
            if match["action"] == "create" and not all_access and r.get("school_id"):
                # scoped user owns what they create (owner lookup can miss)
                await db.schools.update_one(
                    {"school_id": r["school_id"], "assigned_to": {"$in": [None, ""]}},
                    {"$set": {"assigned_to": user.get("email"), "assigned_name": user.get("name")}})
            if r.get("action") == "needs_review":
                res["error"] = "Ambiguous school match — add City"
            elif r.get("contact_action") == "forbidden":
                res.update(school_id=r.get("school_id"),
                           error="Contact exists and belongs to another rep")
            else:
                res.update(school_id=r.get("school_id"), contact_id=r.get("contact_id"),
                           school_status="new" if match["action"] == "create" else "existing",
                           contact_status={"create": "new", "update": "existing"}.get(r.get("contact_action")))
            if not res["error"] and res["school_id"]:
                try:      # pincode / city / state out of the address, official spellings
                    await dq.clean_one(db, res["school_id"])
                except Exception:
                    pass
            if not res["error"] and res["school_id"] and (row["tags"] or row["status"]):
                res["error"] = await _apply_tags_status(user, row, res["school_id"], res["contact_id"])
        except HTTPException:
            raise
        except Exception as e:   # one bad row never sinks the batch
            res["error"] = f"Could not save: {e}"
        out.append(res)

    saved = sum(1 for r in out if r["school_id"] and not r["error"])
    return {"results": out, "saved": saved, "errors": sum(1 for r in out if r["error"])}


@router.get("/data-entry/existing")
async def existing_rows(request: Request, q: str = "", limit: int = 100, incomplete: bool = False):
    """Existing schools as sheet rows (one row per contact; a school with no
    contact gets one row) so they can be corrected Excel-style and saved back by
    ID. A scoped user only ever gets the schools they own."""
    user = await get_current_user(request)
    require_module(user, "leads", "read_write")
    rdb = reader(db)
    limit = max(1, min(int(limit or 100), 300))
    query = {"is_deleted": {"$ne": True}, "school_id": {"$exists": True, "$ne": None}}
    ands = []
    if not sees_all(user, "leads"):
        ands.append(crm._owner_clause(user.get("email", "")))
    q = (q or "").strip()
    if q:
        rx = {"$regex": re.escape(q), "$options": "i"}
        ands.append({"$or": [{"school_name": rx}, {"city": rx}, {"school_id": q}]})
    if incomplete:
        ands.append(await dq.incomplete_query(rdb))
    if ands:
        query["$and"] = ands
    schools = await rdb.schools.find(query, {"_id": 0}).sort("school_name", 1).to_list(limit)
    sids = [s["school_id"] for s in schools]
    contacts = await rdb.contacts.find(
        {"school_id": {"$in": sids}, "is_deleted": {"$ne": True}}, {"_id": 0}).to_list(limit * 5)
    leads = await rdb.leads.find(
        {"school_id": {"$in": sids}, "is_deleted": {"$ne": True}},
        {"_id": 0, "school_id": 1, "stage": 1}).to_list(limit * 5)
    stage = {}
    for l in leads:
        stage.setdefault(l["school_id"], l.get("stage") or "")
    tag_name = {t["tag_id"]: t.get("name", "") async for t in rdb.tags.find({}, {"_id": 0, "tag_id": 1, "name": 1})}
    by_school = {}
    for c in contacts:
        by_school.setdefault(c["school_id"], []).append(c)

    def _tags(*docs):
        seen = []
        for d in docs:
            for tid in (d or {}).get("tag_ids") or []:
                n = tag_name.get(tid)
                if n and n not in seen:
                    seen.append(n)
        return ", ".join(seen)

    rows = []
    for s in schools:
        base = {"school_id": s["school_id"], "school_name": s.get("school_name", ""),
                "school_category": s.get("school_category", ""), "address": s.get("address", ""),
                "city": s.get("city", ""), "state": s.get("state", ""),
                "pincode": str(s.get("pincode") or ""), "school_phone": str(s.get("phone") or ""),
                "school_email": s.get("email", ""),
                "status": stage.get(s["school_id"], "") if stage.get(s["school_id"]) in STAGES else ""}
        people = by_school.get(s["school_id"]) or [None]
        base["missing"] = ", ".join(dq.missing_fields(s, bool(by_school.get(s["school_id"]))))
        base["recheck"] = ", ".join(sorted((s.get("auto_filled") or {}))) if s.get("needs_recheck") else ""
        for c in people:
            rows.append({**base, "contact_id": (c or {}).get("contact_id", ""),
                         "name": (c or {}).get("name", ""), "designation": (c or {}).get("designation", ""),
                         "phone": str((c or {}).get("phone") or ""), "email": (c or {}).get("email", ""),
                         "tags": _tags(s, c)})
    return {"rows": rows[:limit * 3], "schools": len(schools), "more": len(schools) >= limit}


@router.get("/data-entry/incomplete/summary")
async def incomplete_summary(request: Request):
    """How many schools are incomplete (mine, or everyone's for an all-access user)."""
    user = await get_current_user(request)
    require_module(user, "leads", "read")
    extra = {} if sees_all(user, "leads") else crm._owner_clause(user.get("email", ""))
    rows = await dq.incomplete_schools(reader(db), extra)
    by_owner = {}
    for r in rows:
        k = r["assigned_to"] or "Unassigned"
        by_owner[k] = by_owner.get(k, 0) + 1
    return {"total": len(rows), "by_owner": by_owner}


@router.post("/data-entry/incomplete/create-tasks")
async def incomplete_create_tasks(request: Request):
    """Admin: run the weekly 'Complete school data' task creation right now."""
    user = await get_current_user(request)
    require_admin(user)
    return await dq.create_weekly_tasks(db)


@router.post("/data-entry/schools/{school_id}/verified")
async def mark_school_verified(school_id: str, request: Request):
    """A person has rechecked the automatically filled details of this school."""
    user = await get_current_user(request)
    require_module(user, "leads", "read_write")
    school = await db.schools.find_one({"school_id": school_id, "is_deleted": {"$ne": True}}, {"_id": 0})
    if not school:
        raise HTTPException(404, "School not found")
    if not sees_all(user, "leads") and not await crm._user_can_access_school(user, school):
        raise HTTPException(403, "This school belongs to another rep")
    await db.schools.update_one({"school_id": school_id}, {"$set": {
        "needs_recheck": False, "verified_by": user.get("email"),
        "verified_at": datetime.now(timezone.utc).isoformat()}})
    return {"ok": True}
