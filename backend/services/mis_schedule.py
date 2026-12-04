"""Daily / Weekly / Monthly MIS e-mail.

settings {type: "mis_schedule"}:
  recipients: [email],  reports: [report keys to attach],
  daily:   {enabled, time}            → yesterday, sent the next morning
  weekly:  {enabled, weekday, time}   → last Monday–Sunday
  monthly: {enabled, day, time}       → last calendar month
  last_sent: {daily: "YYYY-MM-DD", weekly: "YYYY-Www", monthly: "YYYY-MM"}
Nothing is sent until an admin switches a schedule on AND adds a recipient.
"""
import asyncio
import re
import smtplib
from datetime import date, datetime, timedelta, timezone
from email import encoders
from email.mime.base import MIMEBase
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText

import services.mis_export as mx
import services.mis_reports as mr

IST = timezone(timedelta(hours=5, minutes=30))
KINDS = ("daily", "weekly", "monthly")
DEFAULT = {
    "recipients": [],
    "cc": [],                       # copied on every mail (Cc header)
    "reports": ["business_summary", "agent_performance", "sales_report", "missing_entry"],   # legacy: one list for all
    # A daily mail should be short; the long lists belong in the weekly / monthly review.
    "daily": {"enabled": False, "time": "09:00", "reports": ["agent_performance", "sales_report", "call_report"]},
    "weekly": {"enabled": False, "weekday": 0, "time": "09:15",
               "reports": ["agent_performance", "sales_report", "lead_pipeline", "missing_entry", "collection_report"]},
    "monthly": {"enabled": False, "day": 1, "time": "09:30",
                "reports": ["agent_performance", "sales_report", "quotation_report", "collection_report",
                            "missing_entry", "purchase_report", "stock_report"]},
    "last_sent": {},
}
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def period(kind: str, today: date) -> tuple:
    """(date_from, date_to, label, marker) of the period a run on `today` reports on."""
    if kind == "daily":
        d = today - timedelta(days=1)
        return d.isoformat(), d.isoformat(), d.strftime("%d %b %Y"), today.isoformat()
    if kind == "weekly":
        mon = today - timedelta(days=today.weekday() + 7)
        sun = mon + timedelta(days=6)
        iso = today.isocalendar()
        return mon.isoformat(), sun.isoformat(), f"{mon.strftime('%d %b')} – {sun.strftime('%d %b %Y')}", f"{iso[0]}-W{iso[1]:02d}"
    first = today.replace(day=1)
    last = first - timedelta(days=1)
    return last.replace(day=1).isoformat(), last.isoformat(), last.strftime("%B %Y"), first.strftime("%Y-%m")


def is_due(kind: str, cfg: dict, now: datetime) -> bool:
    """Due when switched on, the moment has come, and this period was not sent yet.
    'The moment has come' is >= the set time on the right day, so a restart at 9:00
    still sends at 9:05 — and never twice (the marker)."""
    c = cfg.get(kind) or {}
    if not c.get("enabled") or not cfg.get("recipients"):
        return False
    if now.strftime("%H:%M") < str(c.get("time") or "09:00"):
        return False
    if kind == "weekly" and now.weekday() != int(c.get("weekday", 0)):
        return False
    if kind == "monthly" and now.day != int(c.get("day", 1)):
        return False
    return (cfg.get("last_sent") or {}).get(kind) != period(kind, now.date())[3]


async def load(db) -> dict:
    doc = await db.settings.find_one({"type": "mis_schedule"}, {"_id": 0}) or {}
    out = {**DEFAULT, **{k: v for k, v in doc.items() if k != "type"}}
    for k in KINDS:
        out[k] = {**DEFAULT[k], **(doc.get(k) or {})}
    return out


def reports_for(cfg: dict, kind: str) -> list:
    """The reports attached to one kind of mail (its own list; never the summary twice)."""
    own = (cfg.get(kind) or {}).get("reports")
    keys = own if isinstance(own, list) else (cfg.get("reports") or [])
    return [k for k in dict.fromkeys(keys) if k in mr.REPORTS and k != "business_summary"]


def clean(body: dict) -> dict:
    """Validated settings from a request body (raises ValueError with a readable reason)."""
    rec = [str(x).strip() for x in (body.get("recipients") or []) if str(x).strip()]
    cc = [str(x).strip() for x in (body.get("cc") or []) if str(x).strip()]
    bad = [x for x in rec + cc if not EMAIL_RE.match(x)]
    if bad:
        raise ValueError(f"Not an e-mail address: {', '.join(bad)}")
    reports = [k for k in (body.get("reports") or []) if k in mr.REPORTS] or DEFAULT["reports"]
    rec = list(dict.fromkeys(rec))[:20]
    out = {"recipients": rec, "cc": [x for x in dict.fromkeys(cc) if x not in rec][:20], "reports": reports[:8]}
    for k in KINDS:
        c = body.get(k) or {}
        t = str(c.get("time") or DEFAULT[k]["time"])
        if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", t):
            raise ValueError(f"{k} time must be HH:MM")
        picked = c.get("reports")
        picked = picked if isinstance(picked, list) else DEFAULT[k]["reports"]
        out[k] = {"enabled": bool(c.get("enabled")), "time": t,
                  "reports": [x for x in dict.fromkeys(picked) if x in mr.REPORTS and x != "business_summary"][:8]}
    out["weekly"]["weekday"] = max(0, min(6, int((body.get("weekly") or {}).get("weekday", 0))))
    out["monthly"]["day"] = max(1, min(28, int((body.get("monthly") or {}).get("day", 1))))
    return out


def _html(kind, label, summary) -> str:
    fmt = lambda r, k: (f"₹{r[k]:,.0f}" if "value" in r["metric"].lower() or "money" in r["metric"].lower() else f"{r[k]:,.0f}")
    rows = "".join(
        f"<tr><td style='padding:6px 10px;border-bottom:1px solid #eee'>{r['metric']}</td>"
        f"<td style='padding:6px 10px;border-bottom:1px solid #eee;text-align:right'><b>{fmt(r, 'current')}</b></td>"
        f"<td style='padding:6px 10px;border-bottom:1px solid #eee;text-align:right;color:#777'>{fmt(r, 'previous')}</td>"
        f"<td style='padding:6px 10px;border-bottom:1px solid #eee;color:{'#059669' if r['change'] > 0 else '#dc2626' if r['change'] < 0 else '#777'}'>{r['trend']}</td></tr>"
        for r in summary["rows"])
    tiles = "".join(f"<td style='padding:8px 12px;background:#f7f8fa;border:1px solid #e5e7eb'><div style='font-size:11px;color:#666'>{s['label']}</div>"
                    f"<div style='font-size:17px;font-weight:700;color:#e94560'>{mx._fmt(s['value'], s.get('type'))}</div></td>" for s in summary["summary"])
    return (f"<div style='font-family:Arial,sans-serif;color:#1a1a2e;max-width:720px'>"
            f"<h2 style='margin:0 0 4px'>{kind.title()} MIS Report</h2><div style='color:#666;font-size:13px;margin-bottom:12px'>{label}</div>"
            f"<table cellspacing='0' cellpadding='0' style='border-collapse:collapse;margin-bottom:14px'><tr>{tiles}</tr></table>"
            f"<table cellspacing='0' cellpadding='0' style='border-collapse:collapse;font-size:13px;width:100%'>"
            f"<tr style='background:#1a1a2e;color:#fff'><th style='padding:6px 10px;text-align:left'>Metric</th>"
            f"<th style='padding:6px 10px;text-align:right'>This period</th><th style='padding:6px 10px;text-align:right'>Previous</th><th style='padding:6px 10px;text-align:left'>Trend</th></tr>{rows}</table>"
            f"<p style='color:#666;font-size:12px'>{summary.get('note', '')}<br>The full reports are attached (PDF to read, Excel to work on). Sent automatically by SmartShape Pro.</p></div>")


async def build(db, kind: str, cfg: dict, today: date = None) -> dict:
    """Everything one run sends: subject, html body, attachments [(name, mime, bytes)]."""
    today = today or datetime.now(IST).date()
    d1, d2, label, marker = period(kind, today)
    f = {"date_from": d1, "date_to": d2, "agent": ""}
    company = (await db.settings.find_one({"type": "company"}, {"_id": 0, "company_name": 1}) or {}).get("company_name", "")
    summary = await mr.run(db, "business_summary", f)
    files = []
    for key in ["business_summary"] + reports_for(cfg, kind):
        rep = summary if key == "business_summary" else await mr.run(db, key, f)
        stem = re.sub(r"[^A-Za-z0-9]+", "_", rep["title"]).strip("_") + f"_{d1}_to_{d2}"
        files.append((stem + ".pdf", "pdf", mx.to_pdf(rep, company)))
        if key != "business_summary":
            files.append((stem + ".xlsx", "vnd.openxmlformats-officedocument.spreadsheetml.sheet", mx.to_xlsx(rep)))
    return {"subject": f"{kind.title()} MIS Report — {label}", "html": _html(kind, label, summary),
            "files": files, "marker": marker, "label": label, "period": [d1, d2]}


def _smtp(sender, password, sender_name, to: list, subject, html, files, cc: list = ()):
    msg = MIMEMultipart()
    msg["From"], msg["To"], msg["Subject"] = f"{sender_name} <{sender}>", ", ".join(to), subject
    if cc:
        msg["Cc"] = ", ".join(cc)
    msg.attach(MIMEText(html, "html", "utf-8"))
    for name, sub, data in files:
        part = MIMEBase("application", sub)
        part.set_payload(data)
        encoders.encode_base64(part)
        part.add_header("Content-Disposition", f'attachment; filename="{name}"')
        msg.attach(part)
    with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=45) as smtp:
        smtp.login(sender, password)
        smtp.sendmail(sender, list(to) + list(cc), msg.as_string())


async def send(db, kind: str, by: str = "schedule", today: date = None, sender=_smtp) -> dict:
    """Build and e-mail one run; always writes a line to mis_report_runs."""
    cfg = await load(db)
    to = cfg.get("recipients") or []
    cc = [x for x in (cfg.get("cc") or []) if x not in to]
    now = datetime.now(IST)
    log = {"kind": kind, "by": by, "at": now.isoformat(), "recipients": to, "cc": cc}
    try:
        if not to:
            raise ValueError("Add at least one recipient first")
        email = await db.settings.find_one({"type": "email"}, {"_id": 0}) or {}
        if not email.get("sender_email") or not email.get("gmail_app_password"):
            raise ValueError("E-mail sending is not set up (App Settings → Email)")
        pack = await build(db, kind, cfg, today)
        await asyncio.to_thread(sender, email["sender_email"], email["gmail_app_password"],
                                email.get("sender_name", "SmartShape"), to, pack["subject"], pack["html"], pack["files"],
                                **({"cc": cc} if cc else {}))
        log.update(ok=True, subject=pack["subject"], files=[f[0] for f in pack["files"]], period=pack["period"])
        if by == "schedule":
            await db.settings.update_one({"type": "mis_schedule"}, {"$set": {f"last_sent.{kind}": pack["marker"]}}, upsert=True)
    except Exception as e:
        log.update(ok=False, error=str(e)[:300])
    await db.mis_report_runs.insert_one(dict(log))
    return log
