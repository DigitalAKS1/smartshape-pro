"""MIS Reports — catalogue + run + download (Excel / PDF with chart).

Who sees what: a report is offered when the user is an admin or holds the module
the report belongs to. A user whose CRM scope is "own" is always filtered to their
own records — the Agent filter cannot be used to look at a colleague's numbers.
"""
import asyncio
import json
import re
from datetime import date, datetime, timedelta, timezone
from urllib.parse import quote as _q

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response

from auth_utils import get_current_user
from database import db
from rbac import get_team, has_module, sees_all
import services.mis_export as mx
import services.mis_reports as mr
import services.mis_schedule as ms

router = APIRouter()
IST = timezone(timedelta(hours=5, minutes=30))


def _is_admin(user: dict) -> bool:
    return user.get("role") == "admin" or get_team(user) == "admin"


def _allowed(user: dict, key: str) -> bool:
    return _is_admin(user) or has_module(user, mr.REPORTS[key][3]) or has_module(user, "analytics")


def _own_only(user: dict) -> bool:
    return not _is_admin(user) and not sees_all(user, "leads")


@router.get("/mis/reports")
async def catalogue(request: Request):
    user = await get_current_user(request)
    reports = [{"key": k, "title": v[0], "category": v[1], "description": v[2],
                "uses_dates": v[4], "uses_agent": v[5]}
               for k, v in mr.REPORTS.items() if _allowed(user, k)]
    agents = []
    if not _own_only(user):
        async for u in db.users.find({"is_active": {"$ne": False}}, {"_id": 0, "email": 1, "name": 1}).sort("name", 1):
            agents.append({"email": u["email"], "name": u.get("name") or u["email"]})
    return {"reports": reports, "agents": agents, "own_only": _own_only(user),
            "can_download": _is_admin(user)}


def _dates(date_from: str, date_to: str) -> tuple:
    today = datetime.now(IST).date()
    try:
        d1 = date.fromisoformat(date_from) if date_from else today.replace(day=1)
        d2 = date.fromisoformat(date_to) if date_to else today
    except ValueError:
        raise HTTPException(400, "Dates must be YYYY-MM-DD")
    if d1 > d2:
        d1, d2 = d2, d1
    if (d2 - d1).days > 800:
        raise HTTPException(400, "Choose a period of up to 2 years")
    return d1.isoformat(), d2.isoformat()


@router.get("/mis/reports/{key}")
async def run_report(key: str, request: Request, date_from: str = "", date_to: str = "",
                     agent: str = "", format: str = "json", flt: str = ""):
    user = await get_current_user(request)
    if key not in mr.REPORTS:
        raise HTTPException(404, "Unknown report")
    if not _allowed(user, key):
        raise HTTPException(403, "You do not have access to this report")
    d1, d2 = _dates(date_from, date_to)
    if _own_only(user):
        agent = user.get("email", "")
    f = {"date_from": d1, "date_to": d2, "agent": (agent or "").strip()}
    if f["agent"]:
        u = await db.users.find_one({"email": f["agent"]}, {"_id": 0, "name": 1})
        f["agent_name"] = (u or {}).get("name") or f["agent"]
    if flt:                       # column filters: {"sel": {col: [values]}, "num": {col: [min, max]}}
        try:
            parsed = json.loads(flt)
            if not isinstance(parsed, dict):
                raise ValueError
            f["flt"] = parsed
        except ValueError:
            raise HTTPException(400, "Bad filter")
    report = await mr.run(db, key, f)
    if format == "json":
        return report
    if not _is_admin(user):          # taking data out of the CRM as a file is the admin's right only
        raise HTTPException(403, "Only the admin can download reports")
    stem = re.sub(r"[^A-Za-z0-9]+", "_", report["title"]).strip("_")
    stem += f"_{d1}_to_{d2}" if report["uses_dates"] else f"_{datetime.now(IST).date().isoformat()}"
    if format == "xlsx":
        body, mime, name = mx.to_xlsx(report), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", stem + ".xlsx"
    elif format == "pdf":
        company = await db.settings.find_one({"type": "company"}, {"_id": 0, "company_name": 1}) or {}
        body, mime, name = mx.to_pdf(report, company.get("company_name", "")), "application/pdf", stem + ".pdf"
    else:
        raise HTTPException(400, "format must be json, xlsx or pdf")
    return Response(content=body, media_type=mime, headers={
        "Content-Disposition": f"attachment; filename=\"{name}\"; filename*=UTF-8''{_q(name)}"})


# ───────────── Daily / Weekly / Monthly e-mail schedule (admin) ─────────────
@router.get("/mis/schedule")
async def get_schedule(request: Request):
    user = await get_current_user(request)
    if not _is_admin(user):
        raise HTTPException(403, "Only the admin can manage scheduled reports")
    cfg = await ms.load(db)
    today = datetime.now(IST).date()
    runs = await db.mis_report_runs.find({}, {"_id": 0}).sort("at", -1).to_list(15)
    email = await db.settings.find_one({"type": "email"}, {"_id": 0, "sender_email": 1, "gmail_app_password": 1}) or {}
    return {"schedule": cfg, "runs": runs,
            "email_ready": bool(email.get("sender_email") and email.get("gmail_app_password")),
            "next_period": {k: ms.period(k, today)[2] for k in ms.KINDS},
            "reports": [{"key": k, "title": v[0]} for k, v in mr.REPORTS.items()]}


@router.put("/mis/schedule")
async def put_schedule(request: Request):
    user = await get_current_user(request)
    if not _is_admin(user):
        raise HTTPException(403, "Only the admin can manage scheduled reports")
    try:
        cfg = ms.clean(await request.json())
    except (ValueError, TypeError) as e:
        raise HTTPException(400, str(e))
    await db.settings.update_one({"type": "mis_schedule"},
                                 {"$set": {**cfg, "updated_by": user.get("email"), "updated_at": datetime.now(IST).isoformat()}},
                                 upsert=True)
    return {"schedule": await ms.load(db)}


@router.post("/mis/schedule/send-now")
async def send_now(request: Request):
    """Admin: e-mail one run right now to the saved recipients (does not change the schedule)."""
    user = await get_current_user(request)
    if not _is_admin(user):
        raise HTTPException(403, "Only the admin can send scheduled reports")
    kind = ((await request.json()) or {}).get("kind")
    if kind not in ms.KINDS:
        raise HTTPException(400, "kind must be daily, weekly or monthly")
    res = await ms.send(db, kind, by=user.get("email", "admin"))
    if not res.get("ok"):
        raise HTTPException(400, res.get("error") or "Could not send")
    res.pop("_id", None)
    return res


# ───────────── the single dashboard ─────────────
# The dashboard follows the same top-down structure as the report list.
DASH_ORDER = ("monthly_trend", "sales_funnel", "agent_performance", "lead_pipeline", "package_mix", "region_sales",
              "sales_report", "quotation_report", "followup_compliance", "call_report", "collection_report",
              "dispatch_report", "service_report", "product_quality", "stock_report", "purchase_report", "missing_entry", "task_report")


def _pick(report: dict, label: str):
    return next((s["value"] for s in report.get("summary") or [] if s["label"] == label), 0)


@router.get("/mis/dashboard")
async def dashboard(request: Request, date_from: str = "", date_to: str = "", agent: str = ""):
    """Everything on one screen: headline numbers against the previous period,
    what needs attention today, and one chart per report the user may open."""
    user = await get_current_user(request)
    d1, d2 = _dates(date_from, date_to)
    if _own_only(user):
        agent = user.get("email", "")
    f = {"date_from": d1, "date_to": d2, "agent": (agent or "").strip()}
    keys = [k for k in DASH_ORDER if _allowed(user, k)]
    if not keys:
        raise HTTPException(403, "You do not have access to the reports")
    summary, *reports = await asyncio.gather(mr.run(db, "business_summary", dict(f)),
                                             *[mr.run(db, k, dict(f)) for k in keys])
    by = dict(zip(keys, reports))
    alerts = []
    for k, label, src, type_ in (("followup_compliance", "Overdue follow-ups", "Overdue", "num"),
                                 ("dispatch_report", "Orders awaiting dispatch", "Pending dispatch", "num"),
                                 ("collection_report", "Money still to collect", "Total due", "money"),
                                 ("missing_entry", "Incomplete records", "Incomplete records", "num"),
                                 ("stock_report", "Items out of stock", "Out of stock", "num"),
                                 ("service_report", "Complaints overdue", "Overdue", "num"),
                                 ("task_report", "Tasks overdue", "Overdue", "num")):
        if k in by:
            alerts.append({"label": label, "value": _pick(by[k], src), "type": type_, "report": k})
    cards = []
    for k in keys:
        r = by[k]
        ch = r.get("chart")
        if ch:
            ch = {**ch, "data": (ch.get("data") or [])[:10]}
        cards.append({"key": k, "title": r["title"], "summary": r.get("summary") or [], "chart": ch})
    return {"filters": f, "previous": mr.previous_period(f), "kpis": summary["rows"], "alerts": alerts,
            "cards": cards, "generated_at": summary["generated_at"]}
