from fastapi import APIRouter, HTTPException, Request, UploadFile, File
from typing import Optional
from datetime import datetime, timezone
import uuid
import os
import smtplib
import re
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart

from database import db
from auth_utils import get_current_user
from rbac import get_team, require_module
from services.tag_scope import resolve_tag_scope

router = APIRouter()

UPLOADS_DIR = os.environ.get("UPLOADS_DIR", "/app/uploads")


def _save_file(path: str, data: bytes) -> None:
    full_path = os.path.join(UPLOADS_DIR, path)
    os.makedirs(os.path.dirname(full_path), exist_ok=True)
    with open(full_path, "wb") as f:
        f.write(data)


# ==================== COMPANY SETTINGS ====================

@router.post("/settings/company")
async def save_company_settings(request: Request):
    user = await get_current_user(request)
    require_module(user, "settings", "read_write")
    body = await request.json()
    await db.settings.update_one(
        {"type": "company"},
        {"$set": {**body, "type": "company", "updated_at": datetime.now(timezone.utc).isoformat()}},
        upsert=True
    )
    return {"message": "Company settings saved"}


@router.get("/settings/company")
async def get_company_settings():
    settings = await db.settings.find_one({"type": "company"}, {"_id": 0})
    defaults = {
        "company_name": "Divine Computers Private Limited",
        "address": "1st Floor 601, Sector 16A Road, Nearby Rama Palace",
        "city": "Faridabad", "state": "Haryana", "pincode": "121002",
        "gst_number": "06AABCD6116E1Z5",
        "logo_url": "", "phone": "", "email": "",
        "pan": "", "website": "", "contact_person": "",
        "industry": "", "bank_details": "", "terms_conditions": ""
    }
    if not settings:
        return defaults
    for k, v in defaults.items():
        settings.setdefault(k, v)
    return settings


@router.post("/settings/company/upload-logo")
async def upload_company_logo(file: UploadFile = File(...), request: Request = None):
    if request:
        user = await get_current_user(request)
        require_module(user, "settings", "read_write")
    from services.storage import save_upload
    ext = file.filename.split(".")[-1] if "." in file.filename else "png"
    path = f"company/logo_{uuid.uuid4().hex[:8]}.{ext}"
    data = await file.read()
    logo_url = await save_upload(path, data, file.content_type or "image/png", legacy="local")
    await db.settings.update_one({"type": "company"}, {"$set": {"logo_url": logo_url}}, upsert=True)
    return {"logo_url": logo_url}


# ==================== EMAIL SETTINGS ====================

@router.post("/settings/email")
async def save_email_settings(request: Request):
    user = await get_current_user(request)
    require_module(user, "settings", "read_write")

    settings = await request.json()
    # Auto-enable if credentials are present so admins don't need a separate toggle
    if settings.get("sender_email") and settings.get("gmail_app_password"):
        settings["enabled"] = True
    await db.settings.update_one(
        {"type": "email"},
        {"$set": {**settings, "updated_at": datetime.now(timezone.utc).isoformat()}},
        upsert=True
    )
    return {"message": "Email settings saved"}


@router.get("/settings/email")
async def get_email_settings(request: Request):
    user = await get_current_user(request)
    # Returns the plaintext app password, so restrict to settings-readers (matches the POST guard).
    require_module(user, "settings", "read")
    settings = await db.settings.find_one({"type": "email"}, {"_id": 0})
    if not settings:
        return {"sender_name": "SmartShape Pro", "sender_email": "", "gmail_app_password": "", "enabled": False}
    return settings


# ==================== WHATSAPP SETTINGS ====================

@router.post("/settings/whatsapp")
async def save_whatsapp_settings(request: Request):
    user = await get_current_user(request)
    require_module(user, "settings", "read_write")
    body = await request.json()
    await db.settings.update_one(
        {"type": "whatsapp"},
        {"$set": {**body, "type": "whatsapp", "updated_at": datetime.now(timezone.utc).isoformat()}},
        upsert=True
    )
    return {"message": "WhatsApp settings saved"}


@router.get("/settings/whatsapp")
async def get_whatsapp_settings(request: Request):
    user = await get_current_user(request)
    # Returns the plaintext WhatsApp gateway password, so restrict to settings-readers.
    require_module(user, "settings", "read")
    settings = await db.settings.find_one({"type": "whatsapp"}, {"_id": 0})
    if not settings:
        return {"username": "", "password": "", "enabled": False}
    return settings


# ==================== SHEETS & NOTIFICATION SETTINGS ====================

@router.post("/settings/sheets")
async def save_sheets_settings(request: Request):
    user = await get_current_user(request)
    require_module(user, "settings", "read_write")

    settings = await request.json()
    await db.settings.update_one(
        {"type": "sheets"},
        {"$set": {**settings, "updated_at": datetime.now(timezone.utc).isoformat()}},
        upsert=True
    )
    return {"message": "Sheets settings saved"}


@router.get("/settings/ai")
async def get_ai_settings(request: Request):
    await get_current_user(request)
    doc = await db.settings.find_one({"type": "ai"}, {"_id": 0}) or {}
    key = doc.get("gemini_api_key", "")
    # Mask the key — show only last 6 chars
    masked = ("*" * (len(key) - 6) + key[-6:]) if len(key) > 6 else ("*" * len(key))
    return {"gemini_api_key_set": bool(key), "gemini_api_key_masked": masked}


@router.post("/settings/ai")
async def save_ai_settings(request: Request):
    user = await get_current_user(request)
    require_module(user, "settings", "read_write")
    body = await request.json()
    key = (body.get("gemini_api_key") or "").strip()
    if not key:
        raise HTTPException(status_code=400, detail="gemini_api_key is required")
    await db.settings.update_one(
        {"type": "ai"},
        {"$set": {"type": "ai", "gemini_api_key": key, "updated_at": datetime.now(timezone.utc).isoformat()}},
        upsert=True,
    )
    return {"message": "AI settings saved"}


# ── AI Dialler ────────────────────────────────────────────────────────────────

_DIALLER_DEFAULT = {
    "enabled": False,
    "vapi_api_key": "",
    "caller_phone": "",
    "modules": {
        "fms":             {"enabled": False, "trigger_minutes": 30,  "escalation_minutes": 120},
        "delegation":      {"enabled": False, "trigger_minutes": 30,  "escalation_minutes": 120, "high_priority_only": False},
        "task_management": {"enabled": False, "trigger_minutes": 60,  "escalation_minutes": 180},
    },
    "customer_calls": {
        "enabled": False,
        "payment_overdue_days": 3,
        "quotation_followup_days": 2,
    },
}

@router.get("/settings/ai-dialler")
async def get_dialler_settings(request: Request):
    await get_current_user(request)
    doc = await db.settings.find_one({"type": "ai_dialler"}, {"_id": 0}) or {}
    result = {**_DIALLER_DEFAULT, **{k: v for k, v in doc.items() if k != "type"}}
    # Mask VAPI key
    key = result.get("vapi_api_key", "")
    result["vapi_key_set"] = bool(key)
    result["vapi_key_masked"] = ("*" * max(0, len(key) - 4) + key[-4:]) if len(key) > 4 else "*" * len(key)
    if key:
        result["vapi_api_key"] = ""   # never send key to frontend
    return result

@router.put("/settings/ai-dialler")
async def save_dialler_settings(request: Request):
    user = await get_current_user(request)
    require_module(user, "settings", "read_write")
    body = await request.json()
    safe = {k: v for k, v in body.items() if k in (
        "enabled", "caller_phone", "modules", "customer_calls"
    )}
    # Only update VAPI key if a new non-empty key is provided
    new_key = (body.get("vapi_api_key") or "").strip()
    if new_key:
        safe["vapi_api_key"] = new_key
    safe["type"] = "ai_dialler"
    safe["updated_at"] = __import__("datetime").datetime.now(__import__("datetime").timezone.utc).isoformat()
    await db.settings.update_one({"type": "ai_dialler"}, {"$set": safe}, upsert=True)
    return {"message": "AI Dialler settings saved"}


@router.post("/settings/notifications")
async def save_notification_settings(request: Request):
    user = await get_current_user(request)
    require_module(user, "settings", "read_write")

    settings = await request.json()
    await db.settings.update_one(
        {"type": "notifications"},
        {"$set": {**settings, "updated_at": datetime.now(timezone.utc).isoformat()}},
        upsert=True
    )
    return {"message": "Notification settings saved"}


@router.get("/settings/sheets")
async def get_sheets_settings(request: Request):
    await get_current_user(request)
    doc = await db.settings.find_one({"type": "sheets"}, {"_id": 0}) or {}
    return {
        "client_id": doc.get("client_id", ""),
        "client_secret": doc.get("client_secret", ""),
        "enabled": bool(doc.get("enabled", False)),
    }


@router.get("/settings/notifications")
async def get_notification_settings(request: Request):
    await get_current_user(request)
    doc = await db.settings.find_one({"type": "notifications"}, {"_id": 0}) or {}
    return {
        "purchase_alerts_enabled":  bool(doc.get("purchase_alerts_enabled", True)),
        "low_stock_enabled":        bool(doc.get("low_stock_enabled", True)),
        "quotation_status_enabled": bool(doc.get("quotation_status_enabled", True)),
        "auto_create_so_on_submit": bool(doc.get("auto_create_so_on_submit", True)),
        "quotation_request_recipients": doc.get("quotation_request_recipients", ""),
    }


# ==================== MENU LAYOUT (one for everyone, admin sets it) ====================
# Section order, sections/screens hidden from the sidebar, and the Quick menu.
# Hiding only tidies the menu — access is still decided by each user's modules.

_MENU_KEYS = ("order", "hiddenSections", "hiddenItems", "pinned")


def _clean_menu_list(v) -> list:
    if not isinstance(v, list):
        return []
    out = []
    for x in v[:200]:
        if isinstance(x, str) and 0 < len(x.strip()) <= 120 and x.strip() not in out:
            out.append(x.strip())
    return out


@router.get("/settings/menu-layout")
async def get_menu_layout(request: Request):
    await get_current_user(request)
    doc = await db.settings.find_one({"type": "menu_layout"}, {"_id": 0}) or {}
    return {**{k: _clean_menu_list(doc.get(k)) for k in _MENU_KEYS},
            "updated_at": doc.get("updated_at"), "updated_by": doc.get("updated_by")}


MY_QUICK_MAX = 12


@router.get("/settings/my-quick-menu")
async def get_my_quick_menu(request: Request):
    """The signed-in person's own Quick menu (screen paths, in their order)."""
    user = await get_current_user(request)
    doc = await db.user_prefs.find_one({"email": user.get("email")}, {"_id": 0, "quick_menu": 1}) or {}
    return {"pinned": _clean_menu_list(doc.get("quick_menu"))[:MY_QUICK_MAX]}


@router.put("/settings/my-quick-menu")
async def save_my_quick_menu(request: Request):
    """Anyone may arrange their OWN Quick menu. It only lists screens — what a
    person can open is still decided by their access rights."""
    user = await get_current_user(request)
    body = await request.json()
    pinned = [p for p in _clean_menu_list((body or {}).get("pinned")) if p.startswith("/")]
    if len(pinned) > MY_QUICK_MAX:
        raise HTTPException(status_code=400, detail=f"Your Quick menu holds {MY_QUICK_MAX} screens")
    await db.user_prefs.update_one({"email": user.get("email")},
                                   {"$set": {"quick_menu": pinned, "updated_at": datetime.now(timezone.utc).isoformat()}},
                                   upsert=True)
    return {"pinned": pinned}


@router.put("/settings/menu-layout")
async def save_menu_layout(request: Request):
    user = await get_current_user(request)
    if user.get("role") != "admin":
        raise HTTPException(status_code=403, detail="Only an admin can change the menu for everyone")
    body = await request.json()
    doc = {k: _clean_menu_list(body.get(k)) for k in _MENU_KEYS}
    doc["pinned"] = doc["pinned"][:12]
    doc.update({"type": "menu_layout", "updated_at": datetime.now(timezone.utc).isoformat(),
                "updated_by": user.get("name") or user.get("email")})
    await db.settings.update_one({"type": "menu_layout"}, {"$set": doc}, upsert=True)
    doc.pop("type", None)
    return doc


# ==================== CLOUDINARY SETTINGS ====================

@router.post("/settings/cloudinary")
async def save_cloudinary_settings(request: Request):
    user = await get_current_user(request)
    require_module(user, "settings", "read_write")
    body = await request.json()
    update = {"type": "cloudinary", "updated_at": datetime.now(timezone.utc).isoformat()}
    if (body.get("cloud_name") or "").strip():
        update["cloud_name"] = body["cloud_name"].strip()
    if (body.get("api_key") or "").strip():
        update["api_key"] = body["api_key"].strip()
    # only overwrite the secret when a new non-masked value is provided
    sec = (body.get("api_secret") or "").strip()
    if sec and sec != "***":
        update["api_secret"] = sec
    await db.settings.update_one({"type": "cloudinary"}, {"$set": update}, upsert=True)
    return {"message": "Cloudinary settings saved"}


@router.get("/settings/cloudinary")
async def get_cloudinary_settings(request: Request):
    user = await get_current_user(request)
    require_module(user, "settings", "read")
    cfg = await db.settings.find_one({"type": "cloudinary"}, {"_id": 0}) or {}
    return {
        "cloud_name": cfg.get("cloud_name", ""),
        "api_key": cfg.get("api_key", ""),
        "api_secret_set": bool((cfg.get("api_secret") or "").strip()),
    }


# ==================== SCHOOL PORTAL SETTINGS ====================

@router.post("/settings/school-portal")
async def save_school_portal_settings(request: Request):
    user = await get_current_user(request)
    require_module(user, "settings", "read_write")
    body = await request.json()
    update = {"type": "school_portal", "updated_at": datetime.now(timezone.utc).isoformat()}
    for k in ("email_link_enabled", "magic_link_enabled", "google_enabled", "notify_whatsapp"):
        if k in body:
            update[k] = bool(body[k])
    if (body.get("google_client_id") or "").strip():
        update["google_client_id"] = body["google_client_id"].strip()
    sec = (body.get("google_client_secret") or "").strip()
    if sec and sec != "***":
        update["google_client_secret"] = sec
    await db.settings.update_one({"type": "school_portal"}, {"$set": update}, upsert=True)
    return {"message": "School portal settings saved"}


@router.get("/settings/school-portal")
async def get_school_portal_settings(request: Request):
    user = await get_current_user(request)
    require_module(user, "settings", "read")
    cfg = await db.settings.find_one({"type": "school_portal"}, {"_id": 0}) or {}
    return {
        "email_link_enabled": bool(cfg.get("email_link_enabled", False)),
        "magic_link_enabled": bool(cfg.get("magic_link_enabled", False)),
        "google_enabled": bool(cfg.get("google_enabled", False)),
        "google_client_id": cfg.get("google_client_id", ""),
        "google_client_secret_set": bool((cfg.get("google_client_secret") or "").strip()),
        "notify_whatsapp": bool(cfg.get("notify_whatsapp", False)),
    }


# ==================== TELEPHONY (BONVOICE) SETTINGS ====================

import secrets as _secrets


def _telephony_webhook_url(secret: str) -> str:
    base = os.environ.get("PUBLIC_BASE", "https://app.smartshape.in").rstrip("/")
    return f"{base}/api/telephony/bonvoice/webhook?secret={secret}"


@router.get("/settings/telephony")
async def get_telephony_settings(request: Request):
    user = await get_current_user(request)
    # Never returns the password/token — settings-read is enough.
    require_module(user, "settings", "read")
    cfg = await db.settings.find_one({"type": "telephony"}, {"_id": 0}) or {}
    secret = cfg.get("webhook_secret", "")
    return {
        "provider": "bonvoice",
        "enabled": bool(cfg.get("enabled", False)),
        "username": cfg.get("username", ""),
        "password_set": bool((cfg.get("password") or "").strip()),
        "caller_id_did": cfg.get("caller_id_did", ""),
        "token_set": bool((cfg.get("token") or "").strip()),
        "webhook_secret": secret,
        "webhook_url": _telephony_webhook_url(secret) if secret else "",
    }


@router.put("/settings/telephony")
async def save_telephony_settings(request: Request):
    user = await get_current_user(request)
    require_module(user, "settings", "read_write")
    body = await request.json()
    update = {"type": "telephony", "provider": "bonvoice",
              "updated_at": datetime.now(timezone.utc).isoformat()}
    if "enabled" in body:
        update["enabled"] = bool(body["enabled"])
    for k in ("username", "caller_id_did"):
        if (body.get(k) or "").strip():
            update[k] = body[k].strip()
    pwd = (body.get("password") or "").strip()
    if pwd and pwd != "***":
        update["password"] = pwd
        update["token"] = ""   # creds changed -> force re-auth on next call
    # generate a webhook secret on first save if none exists yet
    existing = await db.settings.find_one({"type": "telephony"}, {"_id": 0}) or {}
    if not existing.get("webhook_secret"):
        update["webhook_secret"] = _secrets.token_urlsafe(24)
    await db.settings.update_one({"type": "telephony"}, {"$set": update}, upsert=True)
    return {"message": "Telephony settings saved"}


@router.post("/settings/telephony/rotate-secret")
async def rotate_telephony_secret(request: Request):
    user = await get_current_user(request)
    require_module(user, "settings", "read_write")
    new = _secrets.token_urlsafe(24)
    await db.settings.update_one(
        {"type": "telephony"},
        {"$set": {"webhook_secret": new, "updated_at": datetime.now(timezone.utc).isoformat()}},
        upsert=True)
    return {"webhook_secret": new, "webhook_url": _telephony_webhook_url(new)}


@router.post("/settings/integrations/telephony/test")
async def test_telephony(request: Request):
    user = await get_current_user(request)
    require_module(user, "settings", "read_write")
    from services import telephony_service
    cfg = await telephony_service.get_config()
    if not (cfg.get("username") and cfg.get("password")):
        return {"ok": False, "detail": "Bonvoice not configured"}
    try:
        import httpx
        from services.providers import bonvoice
        async with httpx.AsyncClient(timeout=15) as http:
            token = await bonvoice.get_token(cfg, http)
        return {"ok": bool(token), "detail": "Token acquired" if token else "No token returned"}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "detail": str(e)[:200]}


# ==================== INTEGRATION STATUS + TEST ====================

@router.get("/settings/integrations/status")
async def integrations_status(request: Request):
    user = await get_current_user(request)
    require_module(user, "settings", "read")

    def _has(doc, *fields):
        return bool(doc) and all((doc.get(f) or "").strip() for f in fields)

    email = await db.settings.find_one({"type": "email"}, {"_id": 0})
    wa = await db.settings.find_one({"type": "whatsapp"}, {"_id": 0})
    zoom = await db.settings.find_one({"type": "zoom"}, {"_id": 0})
    cloud = await db.settings.find_one({"type": "cloudinary"}, {"_id": 0})
    ai = await db.settings.find_one({"type": "ai"}, {"_id": 0})
    sheets = await db.settings.find_one({"type": "sheets"}, {"_id": 0})
    sp = await db.settings.find_one({"type": "school_portal"}, {"_id": 0})
    tel = await db.settings.find_one({"type": "telephony"}, {"_id": 0})

    return {
        "gmail":      {"configured": _has(email, "sender_email", "gmail_app_password")},
        "whatsapp":   {"configured": bool(await db.wa_instances.find_one({"kind": "company", "state": "connected"}, {"_id": 1}))
                       or _has(wa, "username", "password")},
        "zoom":       {"configured": _has(zoom, "account_id", "client_id", "client_secret")},
        "cloudinary": {"configured": _has(cloud, "cloud_name", "api_key", "api_secret")},
        "ai":         {"configured": bool(ai and (ai.get("gemini_api_key") or "").strip())},
        "sheets":     {"configured": _has(sheets, "client_id", "client_secret")},
        "school_portal": {"configured": bool(sp and (sp.get("email_link_enabled") or sp.get("magic_link_enabled") or sp.get("google_enabled")))},
        "telephony":  {"configured": _has(tel, "username", "password")},
    }


@router.post("/settings/integrations/cloudinary/test")
async def test_cloudinary(request: Request):
    user = await get_current_user(request)
    require_module(user, "settings", "read_write")
    from services.storage import _cloudinary_config
    cfg = await _cloudinary_config()
    if not cfg:
        return {"ok": False, "detail": "Cloudinary not configured"}
    try:
        import cloudinary, cloudinary.api
        cloudinary.config(cloud_name=cfg["cloud_name"], api_key=cfg["api_key"],
                          api_secret=cfg["api_secret"], secure=True)
        cloudinary.api.ping()
        return {"ok": True, "detail": "Connected"}
    except Exception as e:
        return {"ok": False, "detail": str(e)[:200]}


@router.post("/settings/integrations/gmail/test")
async def test_gmail(request: Request):
    user = await get_current_user(request)
    require_module(user, "settings", "read_write")
    cfg = await db.settings.find_one({"type": "email"}, {"_id": 0}) or {}
    sender = (cfg.get("sender_email") or "").strip()
    pwd = (cfg.get("gmail_app_password") or "").strip()
    if not (sender and pwd):
        return {"ok": False, "detail": "Gmail not configured"}
    try:
        server = smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=15)
        server.login(sender, pwd)
        server.quit()
        return {"ok": True, "detail": "SMTP login OK"}
    except Exception as e:
        return {"ok": False, "detail": str(e)[:200]}


@router.post("/settings/integrations/zoom/test")
async def test_zoom(request: Request):
    user = await get_current_user(request)
    require_module(user, "settings", "read_write")
    import zoom_service
    if not await zoom_service.is_configured():
        return {"ok": False, "detail": "Zoom not configured"}
    try:
        await zoom_service._get_access_token(force=True)
        return {"ok": True, "detail": "OAuth token acquired"}
    except Exception as e:
        return {"ok": False, "detail": str(e)[:200]}


# ==================== ZOOM MEETING CREATION ====================

@router.post("/zoom/meetings")
async def create_zoom_meeting(request: Request):
    user = await get_current_user(request)
    require_module(user, "sales_portal", "read_write")
    import zoom_service
    if not await zoom_service.is_configured():
        raise HTTPException(status_code=400, detail="Zoom is not configured")
    body = await request.json()
    topic = (body.get("topic") or "").strip()
    start_time = (body.get("start_time") or "").strip()
    if not topic or not start_time:
        raise HTTPException(status_code=400, detail="topic and start_time are required")
    try:
        return await zoom_service.create_meeting(
            topic=topic, start_time=start_time,
            duration=int(body.get("duration") or 60),
            timezone_str=body.get("timezone") or "Asia/Kolkata",
            agenda=body.get("agenda") or "",
        )
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e)[:200])


# ==================== WHATSAPP SEND ====================

@router.post("/whatsapp/send")
async def send_whatsapp_message(request: Request):
    """A one-off message typed in the app (Settings -> test message), from the company number."""
    user = await get_current_user(request)
    body = await request.json()
    phone, message = body.get("phone", ""), body.get("message", "")
    if not phone or not message:
        raise HTTPException(status_code=400, detail="phone and message required")
    from services.wa_send import send_whatsapp
    res = await send_whatsapp(db, to=phone, text=message, kind="chat", channel="company", typed_by=user["email"])
    return {"success": res["status"] in ("sent", "queued"), **res,
            "error": "" if res["status"] in ("sent", "queued") else res["reason"]}


_WA_IMAGE_EXT = ("jpg", "jpeg", "png", "webp", "gif")
_WA_VIDEO_EXT = ("mp4", "mov", "webm")


@router.post("/whatsapp/send-file")
async def send_whatsapp_file(request: Request):
    user = await get_current_user(request)
    body = await request.json()
    phone, message, file_url = body.get("phone", ""), body.get("message", ""), body.get("file_url", "")
    if not phone:
        raise HTTPException(status_code=400, detail="phone required")
    media = None
    if file_url:
        ext = file_url.rsplit(".", 1)[-1].lower() if "." in file_url else ""
        media = {"type": "image" if ext in _WA_IMAGE_EXT else "video" if ext in _WA_VIDEO_EXT else "document",
                 "url": file_url, "filename": file_url.rsplit("/", 1)[-1]}
    from services.wa_send import send_whatsapp
    res = await send_whatsapp(db, to=phone, text=message, media=media, kind="chat", channel="company",
                              typed_by=user["email"])
    return {"success": res["status"] in ("sent", "queued"), **res,
            "error": "" if res["status"] in ("sent", "queued") else res["reason"]}


# ==================== WHATSAPP TEMPLATE MASTER (FMS Phase 4) ====================

WA_TEMPLATE_MODULES = ["lead", "contact", "school", "visit", "order", "dispatch", "quotation", "general"]
WA_TEMPLATE_CATEGORIES = ["thankyou", "reminder", "followup", "marketing", "intro", "custom"]

DEFAULT_WA_TEMPLATES = [
    {"name": "Thank You - Call", "module": "lead", "category": "thankyou",
     "body": "Hi {contact_name}, thank you for your time on the call today. As discussed, we offer SmartShape solutions for {school_name}. I'll share the catalogue shortly.\n\nRegards,\n{my_name}"},
    {"name": "Visit Follow-up", "module": "visit", "category": "followup",
     "body": "Hi {contact_name}, it was great meeting you at {school_name} today. Sharing our catalogue & quotation as discussed. Please reach me on {my_phone} for any clarification.\n\nRegards,\n{my_name}"},
    {"name": "Quotation Sent", "module": "quotation", "category": "followup",
     "body": "Dear {contact_name}, please find attached our quotation for {school_name}. Looking forward to your review.\n\nRegards,\n{my_name}"},
    {"name": "Demo Reminder", "module": "lead", "category": "reminder",
     "body": "Hi {contact_name}, just a quick reminder of our scheduled demo. Looking forward to showing you the SmartShape advantage.\n\nRegards,\n{my_name}"},
    {"name": "Order Confirmed", "module": "order", "category": "thankyou",
     "body": "Dear {contact_name}, your order has been confirmed. We'll keep you updated on dispatch.\n\nRegards,\n{my_name}"},
    {"name": "Dispatch Update", "module": "dispatch", "category": "reminder",
     "body": "Hi {contact_name}, your shipment for {school_name} is on its way. Tracking details will be shared shortly.\n\nRegards,\n{my_name}"},
]


async def _ensure_default_wa_templates():
    count = await db.whatsapp_templates.count_documents({})
    if count > 0:
        return
    now_iso = datetime.now(timezone.utc).isoformat()
    docs = []
    for t in DEFAULT_WA_TEMPLATES:
        docs.append({
            "template_id": f"wat_{uuid.uuid4().hex[:10]}",
            "name": t["name"],
            "module": t["module"],
            "category": t["category"],
            "body": t["body"],
            "is_active": True,
            "is_default": True,
            "created_by": "system",
            "created_at": now_iso,
            "updated_at": now_iso,
        })
    await db.whatsapp_templates.insert_many(docs)


@router.get("/whatsapp-templates")
async def list_wa_templates(request: Request, module: Optional[str] = None, category: Optional[str] = None):
    await get_current_user(request)
    await _ensure_default_wa_templates()
    query = {"is_active": True}
    if module:
        query["module"] = module
    if category:
        query["category"] = category
    templates = await db.whatsapp_templates.find(query, {"_id": 0}).sort("name", 1).to_list(500)
    return templates


@router.post("/whatsapp-templates")
async def create_wa_template(request: Request):
    user = await get_current_user(request)
    body = await request.json()
    name = (body.get("name") or "").strip()
    if not name or not body.get("body"):
        raise HTTPException(status_code=400, detail="Name and body are required")
    module = body.get("module", "general")
    if module not in WA_TEMPLATE_MODULES:
        module = "general"
    category = body.get("category", "custom")
    if category not in WA_TEMPLATE_CATEGORIES:
        category = "custom"
    tpl_id = f"wat_{uuid.uuid4().hex[:10]}"
    now_iso = datetime.now(timezone.utc).isoformat()
    doc = {
        "template_id": tpl_id,
        "name": name,
        "module": module,
        "category": category,
        "body": body["body"],
        "is_active": True,
        "is_default": False,
        "created_by": user["email"],
        "created_at": now_iso,
        "updated_at": now_iso,
    }
    await db.whatsapp_templates.insert_one(doc)
    return await db.whatsapp_templates.find_one({"template_id": tpl_id}, {"_id": 0})


@router.put("/whatsapp-templates/{template_id}")
async def update_wa_template(template_id: str, request: Request):
    await get_current_user(request)
    body = await request.json()
    allowed = {}
    for k in ("name", "module", "category", "body", "is_active"):
        if k in body:
            allowed[k] = body[k]
    if "module" in allowed and allowed["module"] not in WA_TEMPLATE_MODULES:
        allowed["module"] = "general"
    if "category" in allowed and allowed["category"] not in WA_TEMPLATE_CATEGORIES:
        allowed["category"] = "custom"
    allowed["updated_at"] = datetime.now(timezone.utc).isoformat()
    await db.whatsapp_templates.update_one({"template_id": template_id}, {"$set": allowed})
    return await db.whatsapp_templates.find_one({"template_id": template_id}, {"_id": 0})


@router.delete("/whatsapp-templates/{template_id}")
async def delete_wa_template(template_id: str, request: Request):
    user = await get_current_user(request)
    if user.get("role") != "admin":
        raise HTTPException(status_code=403, detail="Admin only")
    await db.whatsapp_templates.delete_one({"template_id": template_id})
    return {"message": "Template deleted"}


def _interpolate_template(body_text: str, ctx: dict) -> str:
    """Replace {var} placeholders in template body with values from ctx (missing vars become blank)."""
    def _sub(m):
        key = m.group(1).strip()
        return str(ctx.get(key, ""))
    return re.sub(r"\{(\w+)\}", _sub, body_text or "")


@router.post("/whatsapp/render-template")
async def render_template(request: Request):
    """Resolve a template with context (lead/contact/school/order ids) and return preview body + phone."""
    user = await get_current_user(request)
    body = await request.json()
    tpl_id = body.get("template_id")
    custom_body = body.get("body", "")
    if tpl_id:
        tpl = await db.whatsapp_templates.find_one({"template_id": tpl_id}, {"_id": 0})
        if not tpl:
            raise HTTPException(status_code=404, detail="Template not found")
        text = tpl["body"]
    else:
        text = custom_body

    ctx = {"my_name": user.get("name", ""), "my_phone": ""}
    sp = await db.salespersons.find_one({"email": user["email"]}, {"_id": 0})
    if sp:
        ctx["my_phone"] = sp.get("phone", "")

    phone = body.get("phone") or ""
    contact_id = body.get("contact_id")
    lead_id = body.get("lead_id")
    school_id = body.get("school_id")
    order_id = body.get("order_id")

    if contact_id:
        c = await db.contacts.find_one({"contact_id": contact_id}, {"_id": 0})
        if c:
            ctx.update({"contact_name": c.get("name", ""), "school_name": c.get("company", "")})
            phone = phone or c.get("phone", "")
    if lead_id:
        ld = await db.leads.find_one({"lead_id": lead_id}, {"_id": 0})
        if ld:
            ctx.update({"contact_name": ld.get("contact_name", "")})
            phone = phone or ld.get("contact_phone", "")
            sid = ld.get("school_id") or school_id
            if sid:
                school_id = sid
    if school_id:
        s = await db.schools.find_one({"school_id": school_id}, {"_id": 0})
        if s:
            ctx.setdefault("school_name", s.get("school_name", ""))
            ctx.update({"school_city": s.get("city", "")})
            phone = phone or s.get("phone", "")
    if order_id:
        o = await db.orders.find_one({"order_id": order_id}, {"_id": 0})
        if o:
            ctx.setdefault("school_name", o.get("school_name", ""))
            ctx["order_id"] = o.get("order_id", "")

    rendered = _interpolate_template(text, ctx)
    return {"body": rendered, "phone": phone, "context": ctx}


@router.post("/whatsapp/send-via-template")
async def send_via_template(request: Request):
    """Send a WhatsApp message via API (if configured) and log it.
    Body: {template_id?, body, phone, lead_id?, contact_id?, school_id?, order_id?, send_mode='api'|'manual'}
    send_mode='manual' just logs (used after user shares via wa.me link)."""
    user = await get_current_user(request)
    body = await request.json()
    phone = (body.get("phone") or "").strip()
    msg = (body.get("body") or "").strip()
    if not phone or not msg:
        raise HTTPException(status_code=400, detail="phone and body required")
    send_mode = body.get("send_mode", "api")
    log_id = f"wal_{uuid.uuid4().hex[:10]}"
    log_doc = {
        "log_id": log_id,
        "template_id": body.get("template_id"),
        "phone": phone,
        "body": msg,
        "lead_id": body.get("lead_id"),
        "contact_id": body.get("contact_id"),
        "school_id": body.get("school_id"),
        "order_id": body.get("order_id"),
        "send_mode": send_mode,
        "status": "pending",
        "response": None,
        "sent_by": user["email"],
        "sent_at": datetime.now(timezone.utc).isoformat(),
    }

    if send_mode == "manual":
        log_doc["status"] = "manual_sent"
    else:
        from services.wa_send import send_whatsapp
        res = await send_whatsapp(
            db, to=phone, text=msg, kind="chat", owner_email=user["email"], typed_by=user["email"],
            lead_id=body.get("lead_id") or "", contact_id=body.get("contact_id") or "",
            school_id=body.get("school_id") or "",
            ref={"template_id": body.get("template_id"), "order_id": body.get("order_id")})
        log_doc["status"] = res["status"] if res["status"] != "skipped" else f"skipped:{res['reason']}"
        log_doc["response"] = res["reason"] or None
        log_doc["wa_message_id"] = res["message_id"]
        log_doc["instance_name"] = res["instance_name"]

    await db.whatsapp_logs.insert_one(log_doc)

    # Cascade last_activity to related entity
    now_iso = datetime.now(timezone.utc).isoformat()
    if body.get("lead_id"):
        await db.leads.update_one({"lead_id": body["lead_id"]}, {"$set": {"last_activity_date": now_iso}})
    if body.get("contact_id"):
        await db.contacts.update_one({"contact_id": body["contact_id"]}, {"$set": {"last_activity_date": now_iso}})
    if body.get("school_id"):
        await db.schools.update_one({"school_id": body["school_id"]}, {"$set": {"last_activity_date": now_iso}})

    await db.activity_logs.insert_one({
        "log_id": f"act_{uuid.uuid4().hex[:10]}",
        "user_email": user["email"],
        "action": "whatsapp_sent",
        "entity_type": "whatsapp_log",
        "entity_id": log_id,
        "details": f"{send_mode} -> {phone} | {msg[:60]}",
        "created_at": datetime.now(timezone.utc).isoformat(),
    })
    return await db.whatsapp_logs.find_one({"log_id": log_id}, {"_id": 0})


@router.get("/whatsapp/logs")
async def list_wa_logs(request: Request, lead_id: Optional[str] = None, contact_id: Optional[str] = None,
                      school_id: Optional[str] = None, limit: int = 100):
    await get_current_user(request)
    q = {}
    if lead_id: q["lead_id"] = lead_id
    if contact_id: q["contact_id"] = contact_id
    if school_id: q["school_id"] = school_id
    logs = await db.whatsapp_logs.find(q, {"_id": 0}).sort("sent_at", -1).to_list(limit)
    return logs


# ==================== WHATSAPP SCHEDULER ====================

@router.post("/whatsapp/schedule")
async def create_scheduled_wa(request: Request):
    user = await get_current_user(request)
    body = await request.json()
    phone = body.get("phone", "").strip()
    message = body.get("message", "").strip()
    scheduled_at = body.get("scheduled_at", "")
    if not phone or not message or not scheduled_at:
        raise HTTPException(status_code=400, detail="phone, message, and scheduled_at are required")
    schedule_id = f"wsch_{uuid.uuid4().hex[:8]}"
    now_iso = datetime.now(timezone.utc).isoformat()
    doc = {
        "schedule_id": schedule_id,
        "phone": phone,
        "lead_id": body.get("lead_id"),
        "contact_name": body.get("contact_name", ""),
        "message": message,
        "template_id": body.get("template_id"),
        "scheduled_at": scheduled_at,
        "status": "pending",
        "sent_at": None,
        "created_by": user["email"],
        "created_at": now_iso,
    }
    await db.whatsapp_scheduled.insert_one(doc)
    return await db.whatsapp_scheduled.find_one({"schedule_id": schedule_id}, {"_id": 0})


@router.get("/whatsapp/schedule")
async def list_scheduled_wa(request: Request, status: Optional[str] = None):
    user = await get_current_user(request)
    q = {}
    if status:
        q["status"] = status
    if get_team(user) != "admin":
        q["created_by"] = user["email"]
    items = await db.whatsapp_scheduled.find(q, {"_id": 0}).sort("scheduled_at", 1).to_list(500)
    return items


@router.delete("/whatsapp/schedule/{schedule_id}")
async def cancel_scheduled_wa(schedule_id: str, request: Request):
    await get_current_user(request)
    item = await db.whatsapp_scheduled.find_one({"schedule_id": schedule_id}, {"_id": 0})
    if not item:
        raise HTTPException(status_code=404, detail="Scheduled message not found")
    if item.get("status") != "pending":
        raise HTTPException(status_code=400, detail="Can only cancel pending messages")
    await db.whatsapp_scheduled.update_one(
        {"schedule_id": schedule_id},
        {"$set": {"status": "cancelled"}}
    )
    return {"message": "Cancelled"}


# ==================== WHATSAPP BROADCAST BY TAG ====================

# Most people one broadcast will message. The send is synchronous — one HTTP call
# per person inside the request — so an unbounded list would time the request
# out half-way through. The cap is stated, never silent: the preview and the
# response both carry `capped_at` / `over_cap`, and the screen shows them.
BROADCAST_MAX_RECIPIENTS = 5000


async def _tag_broadcast_audience(tag_id: str) -> dict:
    """Who a WhatsApp broadcast for this tag would message. Shared by the
    preview and the send, so the number on the confirm box is the number sent.

    The deals are the tag roll-up's LEAD set (D3): a deal tagged itself, or any
    live deal at a school the tag reaches (tagged itself, or holding a tagged
    contact or deal). Every STAGE counts, won and lost included — the broadcast
    has never filtered by stage, and the roll-up does not change that.

    Deals are merged into PEOPLE by normalised phone (digits, last 10 — the CRM's
    own `_norm_phone`): three deals at one school with one principal's number are
    one message, not three. A deal whose phone has fewer than 10 digits is
    skipped, like one with no phone at all.
    """
    from routes.crm_routes import _norm_phone   # lazy: crm_routes is the heavy module

    lead_ids = list((await resolve_tag_scope(db, tag_id))["lead_ids"])
    deals = []
    if lead_ids:
        deals = await db.leads.find(
            {"lead_id": {"$in": lead_ids}, "is_deleted": {"$ne": True}},
            {"_id": 0, "lead_id": 1, "contact_phone": 1, "contact_name": 1,
             "company_name": 1, "school_name": 1, "created_at": 1, "assigned_to": 1, "school_id": 1},
        ).to_list(None)
    # Oldest deal first, so the name a merged message is personalised with is
    # stable from one preview to the send.
    deals.sort(key=lambda d: (str(d.get("created_at") or ""), str(d.get("lead_id") or "")))

    people, skipped_no_phone = {}, 0
    for d in deals:
        raw = str(d.get("contact_phone") or "").strip()
        key = _norm_phone(raw)
        if len(key) != 10:
            skipped_no_phone += 1
            continue
        person = people.get(key)
        if person is None:
            people[key] = {"phone": raw, "lead": d, "lead_ids": [d.get("lead_id")]}
        else:
            person["lead_ids"].append(d.get("lead_id"))

    recipients = list(people.values())
    over_cap = max(0, len(recipients) - BROADCAST_MAX_RECIPIENTS)
    return {
        "recipients": recipients[:BROADCAST_MAX_RECIPIENTS],
        "deals": len(deals),
        "unique_recipients": len(recipients),
        "skipped_no_phone": skipped_no_phone,
        "capped_at": BROADCAST_MAX_RECIPIENTS if over_cap else None,
        "over_cap": over_cap,
    }


def _audience_counts(aud: dict) -> dict:
    return {k: aud[k] for k in ("deals", "unique_recipients", "skipped_no_phone", "capped_at", "over_cap")}


async def _count_without_consent(recipients: list) -> int:
    """How many of these people have no WhatsApp consent on record (lead, else contact, else
    school - services.wa_send.consent_ok). A broadcast is NOT consent-gated (only drips and
    greetings are, D10); the preview just says how many would be messaged without it."""
    from services.wa_send import consent_ok
    n = 0
    for person in recipients:
        lead = person["lead"]
        if not await consent_ok(db, lead_id=lead.get("lead_id") or "", school_id=lead.get("school_id") or ""):
            n += 1
    return n


@router.get("/whatsapp/broadcast-by-tag/preview")
async def whatsapp_broadcast_by_tag_preview(request: Request, tag_id: str = ""):
    """Exactly who POST /whatsapp/broadcast-by-tag would message. Sends nothing
    and needs no WhatsApp account, so it works before one is configured."""
    user = await get_current_user(request)
    if get_team(user) != "admin":
        raise HTTPException(status_code=403, detail="Admin only")
    if not (tag_id or "").strip():
        raise HTTPException(status_code=400, detail="tag_id is required")
    aud = await _tag_broadcast_audience(tag_id.strip())
    return {**_audience_counts(aud), "no_consent": await _count_without_consent(aud["recipients"])}


@router.post("/whatsapp/broadcast-by-tag")
async def whatsapp_broadcast_by_tag(request: Request):
    user = await get_current_user(request)
    if get_team(user) != "admin":
        raise HTTPException(status_code=403, detail="Admin only")
    body = await request.json()
    tag_id = body.get("tag_id", "")
    template_id = body.get("template_id")
    if not tag_id or not isinstance(tag_id, str):
        raise HTTPException(status_code=400, detail="tag_id is required")

    from services.wa_send import send_whatsapp, wa_available
    if not await wa_available(db):
        raise HTTPException(status_code=400, detail="WhatsApp is not connected — link the company number in Settings → WhatsApp")

    # Get template body if provided
    template_body = body.get("message", "")
    if template_id and not template_body:
        tmpl = await db.whatsapp_templates.find_one({"template_id": template_id}, {"_id": 0})
        if tmpl:
            template_body = tmpl.get("body", "")

    if not template_body:
        raise HTTPException(status_code=400, detail="message or template_id with body is required")

    # The tag roll-up's deals, merged into one message per person by phone —
    # see _tag_broadcast_audience, which the preview shares.
    aud = await _tag_broadcast_audience(tag_id)
    # Each person goes through send_whatsapp (W1, D3): from the deal owner's number (a number
    # still warming up -> the company's), with opt-out, hours and caps enforced there. Outside
    # hours / over a cap it is QUEUED and the drainer sends it later - never waited on here.
    counts = {"sent": 0, "queued": 0, "skipped": 0, "failed": 0}
    now_iso = datetime.now(timezone.utc).isoformat()
    for person in aud["recipients"]:
        lead = person["lead"]
        phone = person["phone"]
        school = lead.get("company_name") or lead.get("school_name") or ""
        msg = template_body.replace("{contact_name}", lead.get("contact_name") or "").replace("{school_name}", school)
        try:
            res = await send_whatsapp(
                db, to=phone, text=msg, kind="broadcast", owner_email=lead.get("assigned_to") or None,
                lead_id=lead.get("lead_id") or "", school_id=lead.get("school_id") or "", typed_by=user["email"],
                ref={"tag_id": tag_id, "lead_ids": person["lead_ids"], "template_id": template_id})
        except Exception as exc:
            res = {"status": "failed", "message_id": "", "reason": str(exc)[:200]}
        counts[res["status"]] = counts.get(res["status"], 0) + 1
        await db.whatsapp_logs.insert_one({
            "log_id": f"wal_{uuid.uuid4().hex[:10]}", "template_id": template_id, "phone": phone, "body": msg,
            "lead_id": lead.get("lead_id"), "lead_ids": person["lead_ids"], "send_mode": "broadcast_tag",
            "status": res["status"], "wa_message_id": res.get("message_id", ""), "reason": res.get("reason", ""),
            "sent_by": user["email"], "sent_at": now_iso})
    # `skipped` and `total` keep their old meanings for older callers: deals with no usable phone,
    # and deals considered. `skipped_policy` = refused by opt-out / not on WhatsApp / no sender.
    return {"sent": counts["sent"], "queued": counts["queued"], "skipped_policy": counts["skipped"],
            "failed": counts["failed"], "skipped": aud["skipped_no_phone"], "total": aud["deals"],
            **_audience_counts(aud)}


# ==================== EMAIL BROADCAST BY TAG ====================

# NOTE: POST /email/broadcast-by-tag was removed. It opened a fresh SMTP
# connection per recipient inside the send loop (Gmail throttles that hard), ran
# synchronously with no queue so any real list would time out the request, sent
# no List-Unsubscribe header, and reached leads only. Mass email by tag is
# Marketing -> Email campaign: the audience builder already filters by tag, the
# send is queued, and the scheduler adds the unsubscribe headers. It had no UI
# and no caller, so nothing depended on it.


# ==================== EMAIL SEND ====================

@router.post("/email/send")
async def send_email_via_gmail(request: Request):
    user = await get_current_user(request)
    body = await request.json()
    email_settings = await db.settings.find_one({"type": "email"}, {"_id": 0})
    if not email_settings or not email_settings.get("sender_email") or not email_settings.get("gmail_app_password"):
        raise HTTPException(status_code=400, detail="Gmail not configured. Ask admin to set SMTP in App Settings.")
    to_email = body.get("to", "")
    subject = body.get("subject", "")
    html_body = body.get("body", "")
    if not to_email or not subject:
        raise HTTPException(status_code=400, detail="to and subject required")
    sender_email = email_settings["sender_email"]
    # Auto-CC the logged-in user (so their Sent folder effectively reflects what was sent on their behalf)
    cc_list = []
    if user.get("email") and user["email"].lower() not in (sender_email.lower(), to_email.lower()):
        cc_list.append(user["email"])
    # Caller-provided additional CCs
    for e in (body.get("cc") or []):
        if e and e.lower() not in (sender_email.lower(), to_email.lower()) and e not in cc_list:
            cc_list.append(e)
    try:
        msg = MIMEMultipart()
        msg["From"] = f"{email_settings.get('sender_name', 'SmartShape Pro')} <{sender_email}>"
        msg["To"] = to_email
        if cc_list:
            msg["Cc"] = ", ".join(cc_list)
        msg["Subject"] = subject
        msg.attach(MIMEText(html_body, "html"))
        recipients = [to_email] + cc_list
        with smtplib.SMTP_SSL("smtp.gmail.com", 465) as server:
            server.login(sender_email, email_settings["gmail_app_password"])
            server.sendmail(sender_email, recipients, msg.as_string())
        return {"success": True, "message": f"Email sent to {to_email}", "cc": cc_list}
    except Exception as e:
        return {"success": False, "error": str(e)}


# ==================== CURRENCY RATES (quotation currency system) ====================
# One list of currencies a quotation can be made in, each with the INR value of
# 1 unit. Any currency can be added (QAR, RUB, …) right from the quotation form;
# rates are typed by hand (no live feed), and a quote may still override its own.

DEFAULT_CURRENCIES = [
    {"code": "USD", "symbol": "$", "name": "US Dollar", "rate": 84.0},
    {"code": "EUR", "symbol": "€", "name": "Euro", "rate": 90.0},
    {"code": "GBP", "symbol": "£", "name": "British Pound", "rate": 106.0},
    {"code": "AED", "symbol": "د.إ", "name": "UAE Dirham", "rate": 23.0},
    {"code": "SGD", "symbol": "S$", "name": "Singapore Dollar", "rate": 62.0},
    {"code": "AUD", "symbol": "A$", "name": "Australian Dollar", "rate": 55.0},
]


async def _currency_doc() -> dict:
    doc = await db.settings.find_one({"type": "currency_rates"}, {"_id": 0})
    if not doc or not doc.get("currencies"):
        doc = {"type": "currency_rates", "currencies": [dict(c) for c in DEFAULT_CURRENCIES],
               "updated_at": None, "updated_by": None}
    return doc


@router.get("/settings/currency-rates")
async def get_currency_rates(request: Request):
    await get_current_user(request)
    doc = await _currency_doc()
    doc.pop("type", None)
    return doc


@router.post("/settings/currency-rates")
async def upsert_currency(request: Request):
    """Add a currency or update its rate/symbol/name. Body {code, rate, symbol?, name?}."""
    user = await get_current_user(request)
    from rbac import has_module
    if get_team(user) != "admin" and not has_module(user, "quotations", "read_write"):
        raise HTTPException(status_code=403, detail="You need quotation edit access to change currency rates")
    body = await request.json()
    code = str(body.get("code") or "").strip().upper()
    if not (len(code) == 3 and code.isalpha()) or code == "INR":
        raise HTTPException(status_code=400, detail="Use a 3-letter currency code like USD, QAR, RUB (not INR)")
    try:
        rate = round(float(body.get("rate")), 4)
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="Rate must be a number (₹ for 1 unit)")
    if not 0 < rate < 100000:
        raise HTTPException(status_code=400, detail="Rate must be more than 0")
    doc = await _currency_doc()
    cur = next((c for c in doc["currencies"] if c["code"] == code), None)
    symbol = str(body.get("symbol") or "").strip()[:6]
    name = str(body.get("name") or "").strip()[:40]
    if cur is None:
        if not symbol:
            raise HTTPException(status_code=400, detail="Give the new currency a symbol (e.g. ر.ق, ₽)")
        cur = {"code": code, "symbol": symbol, "name": name or code, "rate": rate}
        doc["currencies"].append(cur)
    else:
        cur["rate"] = rate
        if symbol:
            cur["symbol"] = symbol
        if name:
            cur["name"] = name
    now = datetime.now(timezone.utc).isoformat()
    await db.settings.update_one({"type": "currency_rates"}, {"$set": {
        "currencies": doc["currencies"], "updated_at": now, "updated_by": user["email"]}}, upsert=True)
    return {"currencies": doc["currencies"], "updated_at": now, "updated_by": user["email"]}
