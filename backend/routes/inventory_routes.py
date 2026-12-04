from fastapi import APIRouter, HTTPException, Request, UploadFile, File
from fastapi.responses import Response as FastAPIResponse, FileResponse
from pydantic import BaseModel
from typing import Optional, List, Dict, Any
import uuid
import csv
import io
import os
import posixpath
import re
import mimetypes

from database import db
from auth_utils import get_current_user
from rbac import get_team, require_teams, require_module, has_module
from audit_backup import snapshot_and_delete
from media_utils import youtube_id, normalize_images, MAX_DIE_IMAGES
from routes.lookup_routes import canonical_name, get_values as lookup_values

router = APIRouter()

UPLOADS_DIR = os.environ.get("UPLOADS_DIR", "/app/uploads")


def save_file(path: str, data: bytes) -> str:
    """Save bytes to local uploads directory, return relative path."""
    full_path = os.path.join(UPLOADS_DIR, path)
    os.makedirs(os.path.dirname(full_path), exist_ok=True)
    with open(full_path, "wb") as f:
        f.write(data)
    return path


# ==================== MODELS ====================

class DieCreate(BaseModel):
    code: str
    name: str
    type: str
    category: Optional[str] = "decorative"
    min_level: int = 5
    description: Optional[str] = None
    stock_qty: int = 0
    video_url: Optional[str] = None
    show_video: bool = False
    show_description: bool = False
    product_type_id: Optional[str] = None
    machine_category: Optional[str] = None


class StockMovementCreate(BaseModel):
    die_id: str
    movement_type: str
    quantity: int
    sales_person_id: Optional[str] = None
    notes: Optional[str] = None
    # physical_adjustment: the actual counted quantity (system stock is set to this)
    counted_qty: Optional[int] = None
    session_date: Optional[str] = None
    session_notes: Optional[str] = None
    reference_number: Optional[str] = None


# ==================== DIE ENDPOINTS ====================

def clean_die_code(raw: str) -> str:
    """Display code: trim, strip stray quotes, collapse internal whitespace to one space."""
    return re.sub(r"\s+", " ", (raw or "").strip().strip('"').strip())


def norm_die_code(raw: str) -> str:
    """Match key used to detect duplicates: no whitespace, no quotes, uppercase.
    So 'SSSD-07', 'SSSD-07 ' and '\"SSSD-07\"' all collide."""
    return re.sub(r"\s+", "", (raw or "").strip().strip('"').strip()).upper()


async def _resolve_product_type(product_type_id: Optional[str]) -> tuple:
    """Return (product_type_id, name) for a die. Defaults to the built-in Dies type.
    Raises 400 if an explicit id is unknown/inactive."""
    if not product_type_id:
        return ("ptype_dies", "Dies")
    pt = await db.product_types.find_one({"product_type_id": product_type_id}, {"_id": 0})
    if not pt or pt.get("is_active") is False:
        raise HTTPException(status_code=400, detail="Unknown or inactive product type")
    return (product_type_id, pt.get("name", ""))


async def _code_in_use(norm: str, exclude_die_id: str = None) -> bool:
    """True if any existing die has the same normalized code."""
    q = {"die_id": {"$ne": exclude_die_id}} if exclude_die_id else {}
    async for d in db.dies.find(q, {"code": 1, "_id": 0}):
        if norm_die_code(d.get("code", "")) == norm:
            return True
    return False


@router.get("/dies")
async def get_dies(request: Request, include_archived: bool = False):
    await get_current_user(request)
    query = {} if include_archived else {"is_active": {"$ne": False}}
    dies = await db.dies.find(query, {"_id": 0}).to_list(1000)
    for d in dies:
        d["images"] = normalize_images(d)
    return dies


@router.post("/dies")
async def create_die(die_input: DieCreate, request: Request):
    user = await get_current_user(request)
    require_module(user, "inventory", "read_write")
    die_id = f"die_{uuid.uuid4().hex[:12]}"
    data = die_input.model_dump()
    if data.get("video_url") and not youtube_id(data["video_url"]):
        raise HTTPException(status_code=400, detail="Video link must be a valid YouTube URL")
    pt_id, pt_name = await _resolve_product_type(data.pop("product_type_id", None))
    data["product_type_id"] = pt_id
    data["product_type"] = pt_name
    data["code"] = clean_die_code(data.get("code", ""))
    if data.get("name"):
        data["name"] = data["name"].strip()
    if not data["code"]:
        raise HTTPException(status_code=400, detail="Code is required")
    if await _code_in_use(norm_die_code(data["code"])):
        raise HTTPException(status_code=409, detail=f"A die with code '{data['code']}' already exists")
    initial_qty = data.pop("stock_qty", 0)
    die_doc = {
        "die_id": die_id,
        **data,
        "stock_qty": max(0, initial_qty),
        "reserved_qty": 0,
        "image_url": None,
        "images": [],
        "video_url": data.get("video_url"),
        "show_video": bool(data.get("show_video", False)),
        "show_description": bool(data.get("show_description", False)),
        "is_active": True,
    }
    await db.dies.insert_one(die_doc)
    return await db.dies.find_one({"die_id": die_id}, {"_id": 0})


@router.put("/dies/{die_id}")
async def update_die(die_id: str, request: Request):
    user = await get_current_user(request)
    require_module(user, "inventory", "read_write")
    updates = await request.json()
    safe = {k: v for k, v in updates.items() if k not in ("die_id", "_id")}
    safe.pop("images", None)          # images are managed only via the image endpoints
    safe.pop("image_url", None)       # primary is derived from images[]
    if "video_url" in safe and safe["video_url"]:
        if not youtube_id(safe["video_url"]):
            raise HTTPException(status_code=400, detail="Video link must be a valid YouTube URL")
    if "show_video" in safe:
        safe["show_video"] = bool(safe["show_video"])
    if "show_description" in safe:
        safe["show_description"] = bool(safe["show_description"])
    if "product_type_id" in safe:
        pt_id, pt_name = await _resolve_product_type(safe["product_type_id"])
        safe["product_type_id"] = pt_id
        safe["product_type"] = pt_name
    if "code" in safe:
        safe["code"] = clean_die_code(safe["code"])
        if not safe["code"]:
            raise HTTPException(status_code=400, detail="Code is required")
        if await _code_in_use(norm_die_code(safe["code"]), exclude_die_id=die_id):
            raise HTTPException(status_code=409, detail=f"A die with code '{safe['code']}' already exists")
    if isinstance(safe.get("name"), str):
        safe["name"] = safe["name"].strip()
    if safe:
        await db.dies.update_one({"die_id": die_id}, {"$set": safe})
    return await db.dies.find_one({"die_id": die_id}, {"_id": 0})


@router.put("/dies/{die_id}/archive")
async def archive_die(die_id: str, request: Request):
    user = await get_current_user(request)
    require_module(user, "inventory", "read_write")
    die = await db.dies.find_one({"die_id": die_id}, {"_id": 0})
    if not die:
        raise HTTPException(status_code=404, detail="Die not found")
    new_status = not die.get("is_active", True)
    await db.dies.update_one({"die_id": die_id}, {"$set": {"is_active": new_status}})
    updated = await db.dies.find_one({"die_id": die_id}, {"_id": 0})
    return updated


@router.delete("/dies/{die_id}")
async def delete_die(die_id: str, request: Request):
    user = await get_current_user(request)
    require_module(user, "inventory", "read_write_delete")  # only admin can hard-delete
    die = await db.dies.find_one({"die_id": die_id})
    if not die:
        raise HTTPException(status_code=404, detail="Die not found")
    await db.dies.delete_one({"die_id": die_id})
    return {"message": "Die deleted successfully"}


class BulkDeleteInput(BaseModel):
    die_ids: List[str]


@router.post("/dies/bulk-delete")
async def bulk_delete_dies(payload: BulkDeleteInput, request: Request):
    user = await get_current_user(request)
    require_module(user, "inventory", "read_write_delete")  # only admin can hard-delete
    ids = [i for i in (payload.die_ids or []) if i]
    if not ids:
        raise HTTPException(status_code=400, detail="No items selected")
    if len(ids) > 500:
        raise HTTPException(status_code=400, detail="Too many items in one request (max 500)")
    result = await db.dies.delete_many({"die_id": {"$in": ids}})
    return {"deleted": result.deleted_count, "requested": len(ids)}


async def _set_images(die_id: str, images: list) -> dict:
    """Persist the capped gallery and mirror the primary into image_url."""
    images = [u for u in images if u][:MAX_DIE_IMAGES]
    primary = images[0] if images else None
    await db.dies.update_one(
        {"die_id": die_id},
        {"$set": {"images": images, "image_url": primary}},
    )
    return await db.dies.find_one({"die_id": die_id}, {"_id": 0})


@router.post("/dies/{die_id}/upload-image")
async def upload_die_image(die_id: str, request: Request, file: UploadFile = File(...)):
    user = await get_current_user(request)
    require_module(user, "inventory", "read_write")
    die = await db.dies.find_one({"die_id": die_id}, {"_id": 0})
    if not die:
        raise HTTPException(status_code=404, detail="Die not found")
    current = normalize_images(die)
    if len(current) >= MAX_DIE_IMAGES:
        raise HTTPException(status_code=400, detail=f"A product can have at most {MAX_DIE_IMAGES} photos")
    ext = file.filename.split(".")[-1] if "." in file.filename else "bin"
    path = f"dies/{die_id}/{uuid.uuid4()}.{ext}"
    save_file(path, await file.read())
    image_url = f"/api/files/{path}"
    updated = await _set_images(die_id, current + [image_url])
    return {"image_url": image_url, "images": updated.get("images", [])}


@router.post("/dies/{die_id}/images")
async def add_die_images(die_id: str, request: Request, files: List[UploadFile] = File(...)):
    user = await get_current_user(request)
    require_module(user, "inventory", "read_write")
    die = await db.dies.find_one({"die_id": die_id}, {"_id": 0})
    if not die:
        raise HTTPException(status_code=404, detail="Die not found")
    current = normalize_images(die)
    if len(current) + len(files) > MAX_DIE_IMAGES:
        raise HTTPException(
            status_code=400,
            detail=f"A product can have at most {MAX_DIE_IMAGES} photos (have {len(current)}, adding {len(files)})",
        )
    added = []
    for f in files:
        ext = f.filename.split(".")[-1] if "." in f.filename else "bin"
        path = f"dies/{die_id}/{uuid.uuid4()}.{ext}"
        save_file(path, await f.read())
        added.append(f"/api/files/{path}")
    updated = await _set_images(die_id, current + added)
    return {"images": updated.get("images", [])}


@router.delete("/dies/{die_id}/images")
async def delete_die_image(die_id: str, url: str, request: Request):
    user = await get_current_user(request)
    require_module(user, "inventory", "read_write")
    die = await db.dies.find_one({"die_id": die_id}, {"_id": 0})
    if not die:
        raise HTTPException(status_code=404, detail="Die not found")
    current = normalize_images(die)
    if url not in current:
        raise HTTPException(status_code=404, detail="Photo not found on this product")
    remaining = [u for u in current if u != url]
    updated = await _set_images(die_id, remaining)
    # Best-effort local file cleanup (url form: /api/files/<path>)
    try:
        if url.startswith("/api/files/"):
            rel = url[len("/api/files/"):]
            fp = os.path.realpath(os.path.join(UPLOADS_DIR, rel))
            if fp.startswith(os.path.realpath(UPLOADS_DIR)) and os.path.isfile(fp):
                os.remove(fp)
    except OSError:
        pass
    return {"images": updated.get("images", [])}


class ReorderImagesInput(BaseModel):
    urls: List[str]


@router.put("/dies/{die_id}/images/reorder")
async def reorder_die_images(die_id: str, payload: ReorderImagesInput, request: Request):
    user = await get_current_user(request)
    require_module(user, "inventory", "read_write")
    die = await db.dies.find_one({"die_id": die_id}, {"_id": 0})
    if not die:
        raise HTTPException(status_code=404, detail="Die not found")
    current = normalize_images(die)
    if sorted(payload.urls) != sorted(current):
        raise HTTPException(status_code=400, detail="Reorder list must contain exactly the product's current photos")
    updated = await _set_images(die_id, payload.urls)
    return {"images": updated.get("images", [])}


@router.post("/dies/import")
async def import_dies_csv(file: UploadFile = File(...), request: Request = None):
    if request:
        user = await get_current_user(request)
        require_module(user, "inventory", "read_write")
    content = await file.read()
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError:
        try:
            text = content.decode("cp1252")
        except UnicodeDecodeError:
            text = content.decode("latin-1")
    reader = csv.DictReader(io.StringIO(text))
    created = 0
    updated = 0
    errors = []

    def _norm_code(c):
        # Match ignoring stray quotes / spaces / tabs so re-imports update the
        # existing die instead of creating a whitespace-only duplicate.
        return re.sub(r"\s+", "", (c or "").strip().strip('"').strip()).upper()

    # Build a lookup of existing dies by normalized code (collection is small).
    existing_dies = await db.dies.find({}, {"die_id": 1, "code": 1, "_id": 0}).to_list(None)
    by_norm = {_norm_code(d.get("code", "")): d["die_id"] for d in existing_dies}

    # Categories come from the Product Category master (match on slug or label).
    valid_categories = {v["value"] for v in await lookup_values("product_category", target_db=db)}
    for row in reader:
        try:
            code = re.sub(r"\s+", " ", (row.get("code", "") or "").strip().strip('"').strip())
            name = (row.get("name", "") or "").strip()
            if not code or not name:
                errors.append("Row missing code or name")
                continue
            norm = _norm_code(code)
            sv = (row.get("stock_qty", "") or "").strip()
            stock_qty = int(sv) if sv.lstrip("-").isdigit() else 0
            raw_cat = await canonical_name("product_category", row.get("category") or "", target_db=db)
            category = raw_cat if raw_cat in valid_categories else "decorative"

            existing_id = by_norm.get(norm)
            if existing_id:
                # Update stock + metadata; preserve image_url and reserved_qty.
                await db.dies.update_one({"die_id": existing_id}, {"$set": {
                    "code": code,
                    "name": name,
                    "type": row.get("type", "standard").strip().lower(),
                    "category": category,
                    "stock_qty": stock_qty,
                    "min_level": int(row.get("min_level", 5) or 5),
                    "description": row.get("description", "").strip(),
                }})
                updated += 1
                continue

            die_id = f"die_{uuid.uuid4().hex[:8]}"
            await db.dies.insert_one({
                "die_id": die_id,
                "code": code,
                "name": name,
                "type": row.get("type", "standard").strip().lower(),
                "category": category,
                "stock_qty": stock_qty,
                "reserved_qty": 0,
                "min_level": int(row.get("min_level", 5) or 5),
                "image_url": "",
                "description": row.get("description", "").strip(),
                "is_active": True,
            })
            by_norm[norm] = die_id
            created += 1
        except Exception as e:
            errors.append(str(e))
    return {"created": created, "updated": updated, "duplicates": 0, "errors": errors[:10]}


# ==================== FILE UPLOAD & PROXY ====================

@router.post("/upload")
async def upload_file(file: UploadFile = File(...), request: Request = None):
    ext = file.filename.split(".")[-1] if "." in file.filename else "bin"
    path = f"uploads/{uuid.uuid4()}.{ext}"
    data = await file.read()
    save_file(path, data)
    return {"url": f"/api/files/{path}"}


_EXTRA_MIME = {".jfif": "image/jpeg", ".webp": "image/webp", ".avif": "image/avif"}

# Inbound WhatsApp media (services/wa_inbox.store_media writes `whatsapp/in/<instance>/<id>.<ext>`)
# is a customer's document: served only to a logged-in user. Outbound attachments
# (`uploads/whatsapp/...`) stay public because Evolution fetches them by URL.
_WA_INBOUND_PREFIX = "whatsapp/in/"


def is_private_service_media(path: str) -> bool:
    """Complaint photos (`service/…`) are for logged-in staff only."""
    p = posixpath.normpath("/" + str(path or "").replace("\\", "/")).lstrip("/")
    return p.startswith("service/")


def is_inbound_wa_media(path: str) -> bool:
    """True for a `/files/{path}` request that points inside `whatsapp/in/`. Normalised the way
    the filesystem will read it (`\\` -> `/`, `//` and `.` segments collapsed, leading `/`
    dropped) so `whatsapp//in/x` or `./whatsapp/in/x` cannot slip past the auth gate."""
    p = posixpath.normpath("/" + str(path or "").replace("\\", "/")).lstrip("/")
    return p.startswith(_WA_INBOUND_PREFIX)


@router.get("/files/{path:path}")
async def get_file(path: str, request: Request):
    if is_inbound_wa_media(path) or is_private_service_media(path):
        await get_current_user(request)          # 401 when not logged in — before any disk read
    # Block path traversal: resolve the real path and confirm it stays inside the uploads
    # dir, so a crafted "../" link can't read server config/secrets outside the folder.
    base = os.path.realpath(UPLOADS_DIR)
    full_path = os.path.realpath(os.path.join(base, path))
    if full_path != base and not full_path.startswith(base + os.sep):
        raise HTTPException(status_code=403, detail="Invalid path")
    if not os.path.isfile(full_path):
        raise HTTPException(status_code=404, detail="File not found")
    ext = os.path.splitext(full_path)[1].lower()
    media_type = _EXTRA_MIME.get(ext) or mimetypes.guess_type(full_path)[0] or "application/octet-stream"
    return FileResponse(full_path, media_type=media_type)


# ==================== PACKAGE ENDPOINTS ====================

@router.get("/packages")
async def get_packages():
    pkgs = await db.packages.find({}, {"_id": 0}).to_list(100)
    return pkgs


@router.post("/packages")
async def create_package(request: Request):
    user = await get_current_user(request)
    require_module(user, "package_master", "read_write")
    body = await request.json()
    package_id = f"pkg_{uuid.uuid4().hex[:8]}"
    pkg_doc = {
        "package_id": package_id,
        "name": body.get("name", "").lower().replace(" ", "_"),
        "display_name": body.get("display_name", body.get("name", "")),
        "base_price": body.get("base_price", 0),
        "std_die_qty": body.get("std_die_qty", 0),
        "machine_qty": body.get("machine_qty", 0),
        "large_die_qty": body.get("large_die_qty", 0),
        "gst_pct": body.get("gst_pct", 18),
        "items": body.get("items", []),
        "machine_category": body.get("machine_category"),
        "package_type": await canonical_name("package_type", body.get("package_type", ""), target_db=db),
        "is_active": True,
    }
    await db.packages.insert_one(pkg_doc)
    return await db.packages.find_one({"package_id": package_id}, {"_id": 0})


@router.put("/packages/{package_id}")
async def update_package(package_id: str, request: Request):
    await get_current_user(request)
    body = await request.json()
    allowed = {}
    for key in ("display_name", "base_price", "std_die_qty", "large_die_qty", "machine_qty", "gst_pct", "items", "is_active", "machine_category", "package_type"):
        if key in body:
            allowed[key] = body[key]
    if "package_type" in allowed:
        allowed["package_type"] = await canonical_name("package_type", allowed["package_type"], target_db=db)
    if allowed:
        await db.packages.update_one({"package_id": package_id}, {"$set": allowed})
    return await db.packages.find_one({"package_id": package_id}, {"_id": 0})


@router.delete("/packages/{package_id}")
async def delete_package(package_id: str, request: Request):
    user = await get_current_user(request)
    require_module(user, "package_master", "read_write_delete")
    await db.packages.delete_one({"package_id": package_id})
    return {"message": "Package deleted"}


# ==================== STOCK MANAGEMENT ====================

@router.post("/stock/movement")
async def create_stock_movement(movement_input: StockMovementCreate, request: Request):
    user = await get_current_user(request)
    require_module(user, "stock_management", "read_write")

    die = await db.dies.find_one({"die_id": movement_input.die_id}, {"_id": 0})
    if not die:
        raise HTTPException(status_code=404, detail="Die not found")

    movement_id = f"mov_{uuid.uuid4().hex[:12]}"
    movement_doc = {
        "movement_id": movement_id,
        "die_id": movement_input.die_id,
        "die_code": die["code"],
        "die_name": die["name"],
        "movement_type": movement_input.movement_type,
        "quantity": movement_input.quantity,
        "sales_person_id": movement_input.sales_person_id,
        "sales_person_name": None,
        "notes": movement_input.notes,
        "movement_date": __import__("datetime").datetime.now(__import__("datetime").timezone.utc).isoformat(),
        "reference_number": movement_input.reference_number,
    }

    if movement_input.movement_type == "stock_in":
        await db.dies.update_one({"die_id": movement_input.die_id}, {"$inc": {"stock_qty": movement_input.quantity}})
    elif movement_input.movement_type == "stock_out":
        await db.dies.update_one({"die_id": movement_input.die_id}, {"$inc": {"stock_qty": -movement_input.quantity}})
    elif movement_input.movement_type == "physical_adjustment":
        # Reconcile: set system stock to the counted quantity. Record the
        # before/after/variance so the count history is reliable (no note-parsing).
        system_qty = int(die.get("stock_qty", 0) or 0)
        counted = movement_input.counted_qty
        if counted is None:
            raise HTTPException(status_code=400, detail="counted_qty required for physical_adjustment")
        counted = int(counted)
        variance = counted - system_qty
        await db.dies.update_one({"die_id": movement_input.die_id}, {"$set": {"stock_qty": counted}})
        movement_doc.update({
            "quantity": abs(variance),
            "system_qty": system_qty,
            "counted_qty": counted,
            "variance": variance,
            "session_date": movement_input.session_date,
            "session_notes": movement_input.session_notes,
        })
    elif movement_input.movement_type == "allocated_to_sales":
        await db.sales_person_stock.update_one(
            {"sales_person_id": movement_input.sales_person_id, "die_id": movement_input.die_id},
            {"$inc": {"allocated_qty": movement_input.quantity, "current_holding": movement_input.quantity}},
            upsert=True,
        )
        # Allocating to a sales person removes those units from warehouse stock.
        await db.dies.update_one(
            {"die_id": movement_input.die_id},
            {"$inc": {"stock_qty": -movement_input.quantity}},
        )
    elif movement_input.movement_type == "returned_from_sales":
        if not movement_input.sales_person_id:
            raise HTTPException(status_code=400, detail="sales_person_id required for returned_from_sales")
        await db.sales_person_stock.update_one(
            {"sales_person_id": movement_input.sales_person_id, "die_id": movement_input.die_id},
            {"$inc": {"current_holding": -movement_input.quantity}},
            upsert=True,
        )
        # Returned units go back into warehouse stock.
        await db.dies.update_one(
            {"die_id": movement_input.die_id},
            {"$inc": {"stock_qty": movement_input.quantity}},
        )

    await db.stock_movements.insert_one(movement_doc)
    return await db.stock_movements.find_one({"movement_id": movement_id}, {"_id": 0})


QUICK_ADJUST_MAX = 1000


@router.post("/stock/quick-adjust")
async def quick_adjust_stock(request: Request):
    """Store page +/- : change one item's stock by `delta` in one tap.

    Recorded as an ordinary stock_in / stock_out movement (same history as the
    Inventory Stock In/Out dialog). A decrease needs a reason and can never take
    stock below zero — checked inside the update itself, so two quick taps from
    two people can't both pass."""
    user = await get_current_user(request)
    if not (has_module(user, "store", "read_write") or has_module(user, "stock_management", "read_write")):
        raise HTTPException(status_code=403, detail="You don't have edit access to the Store")
    body = await request.json()
    try:
        delta = int(body.get("delta"))
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="delta must be a whole number")
    if delta == 0 or abs(delta) > QUICK_ADJUST_MAX:
        raise HTTPException(status_code=400, detail=f"Change must be between 1 and {QUICK_ADJUST_MAX}")
    reason = str(body.get("reason") or "").strip()[:200]
    if delta < 0 and not reason:
        raise HTTPException(status_code=400, detail="Give a reason for reducing stock")
    die_id = str(body.get("die_id") or "")
    die = await db.dies.find_one({"die_id": die_id}, {"_id": 0})
    if not die:
        raise HTTPException(status_code=404, detail="Item not found")

    q = {"die_id": die_id}
    if delta < 0:
        q["stock_qty"] = {"$gte": -delta}
    res = await db.dies.update_one(q, {"$inc": {"stock_qty": delta}})
    if not res.modified_count:
        raise HTTPException(status_code=409, detail=f"Only {int(die.get('stock_qty') or 0)} in stock — can't remove {-delta}")

    now = __import__("datetime").datetime.now(__import__("datetime").timezone.utc).isoformat()
    await db.stock_movements.insert_one({
        "movement_id": f"mov_{uuid.uuid4().hex[:12]}", "die_id": die_id,
        "die_code": die.get("code"), "die_name": die.get("name"),
        "movement_type": "stock_in" if delta > 0 else "stock_out", "quantity": abs(delta),
        "sales_person_id": None, "sales_person_name": None,
        "notes": f"Quick adjust (Store){': ' + reason if reason else ''}",
        "movement_date": now, "reference_number": None,
        "created_by": user["email"], "created_by_name": user.get("name", ""),
    })
    after = await db.dies.find_one({"die_id": die_id}, {"_id": 0, "stock_qty": 1, "reserved_qty": 1})
    stock_qty = int(after.get("stock_qty") or 0)
    return {"die_id": die_id, "stock_qty": stock_qty, "reserved_qty": int(after.get("reserved_qty") or 0),
            "below_reserved": stock_qty < int(after.get("reserved_qty") or 0)}


@router.get("/stock/movements")
async def get_stock_movements(request: Request):
    user = await get_current_user(request)
    require_module(user, "stock_management", "read")
    movements = await db.stock_movements.find({}, {"_id": 0}).sort("movement_date", -1).limit(100).to_list(100)
    return movements


# Movement types that ADD to warehouse stock vs REMOVE from it — used to reverse
# a movement's effect when an admin deletes it.
_INBOUND_TYPES = {"purchase_in", "stock_in", "returnable_in", "returned_from_sales"}
_OUTBOUND_TYPES = {"stock_out", "returnable_out", "allocated_to_sales"}


async def _reverse_movement(mov: dict):
    """Undo a stock_movements row's effect on the item's stock_qty.

    Inbound types are decremented, outbound types incremented, and a
    physical_adjustment is restored to its recorded pre-count system_qty. Resolves
    the item via item_ref ({source,id}) or the legacy die_id/purchase_item_id field.
    """
    mtype = mov.get("movement_type")
    qty = float(mov.get("quantity", 0) or 0)
    ref = mov.get("item_ref") or {}
    src = ref.get("source") or ("die" if mov.get("die_id") else ("purchase_item" if mov.get("purchase_item_id") else None))
    _id = ref.get("id") or mov.get("die_id") or mov.get("purchase_item_id")
    coll = "dies" if src == "die" else "purchase_items" if src == "purchase_item" else None
    key = "die_id" if coll == "dies" else "purchase_item_id"
    if not coll or not _id:
        return
    if mtype == "physical_adjustment":
        if mov.get("system_qty") is not None:
            await db[coll].update_one({key: _id}, {"$set": {"stock_qty": int(mov["system_qty"])}})
    elif mtype in _INBOUND_TYPES:
        await db[coll].update_one({key: _id}, {"$inc": {"stock_qty": -qty}})
    elif mtype in _OUTBOUND_TYPES:
        await db[coll].update_one({key: _id}, {"$inc": {"stock_qty": qty}})


@router.delete("/stock/movements/{movement_id}")
async def delete_stock_movement(movement_id: str, request: Request):
    """Admin-only: delete a stock movement and reverse its effect on stock."""
    user = await get_current_user(request)
    if get_team(user) != "admin":
        raise HTTPException(status_code=403, detail="Admins only")
    mov = await db.stock_movements.find_one({"movement_id": movement_id}, {"_id": 0})
    if not mov:
        raise HTTPException(status_code=404, detail="Movement not found")
    await _reverse_movement(mov)
    await snapshot_and_delete(
        [("stock_movements", {"movement_id": movement_id})],
        root_type="stock_movement", root_id=movement_id,
        root_label=f"{mov.get('movement_type')} x{mov.get('quantity')}",
        deleted_by=user["email"])
    return {"message": "Movement deleted and stock reversed"}


# ==================== PURCHASE ALERTS ====================

@router.get("/purchase-alerts")
async def get_purchase_alerts(request: Request, status: Optional[str] = None):
    user = await get_current_user(request)
    query = {}
    if status:
        query["status"] = status
    alerts = await db.purchase_alerts.find(query, {"_id": 0}).sort("created_at", -1).to_list(1000)
    return alerts


@router.put("/purchase-alerts/{alert_id}/status")
async def update_alert_status(alert_id: str, status: str, request: Request):
    user = await get_current_user(request)
    await db.purchase_alerts.update_one({"alert_id": alert_id}, {"$set": {"status": status}})
    return {"message": "Alert updated"}


@router.post("/low-stock-alert/run")
async def run_low_stock_alert_now(request: Request):
    """Admin: run the low-stock digest immediately (in-app notification + email).
    The same job runs automatically every day at 8am IST."""
    user = await get_current_user(request)
    require_module(user, "purchase_alerts", "read_write")
    from scheduler import run_low_stock_check  # lazy import avoids any import cycle
    return await run_low_stock_check(trigger="manual")


# ==================== SALES PERSON STOCK HOLDINGS ====================

@router.get("/sales-person-stock")
async def get_sales_person_stock(request: Request):
    user = await get_current_user(request)
    require_module(user, "stock_management", "read")
    holdings = await db.sales_person_stock.find({}, {"_id": 0}).to_list(1000)
    # Enrich with salesperson name and die info
    sp_map = {sp["sales_person_id"]: sp async for sp in db.salespersons.find({}, {"_id": 0})}
    die_map = {d["die_id"]: d async for d in db.dies.find({}, {"_id": 0})}
    result = []
    for h in holdings:
        sp = sp_map.get(h.get("sales_person_id"), {})
        die = die_map.get(h.get("die_id"), {})
        result.append({
            **h,
            "sales_person_name": sp.get("name", "Unknown"),
            "die_code": die.get("code", ""),
            "die_name": die.get("name", ""),
        })
    # Group by sales person
    grouped = {}
    for r in result:
        sp_id = r["sales_person_id"]
        if sp_id not in grouped:
            grouped[sp_id] = {"sales_person_id": sp_id, "sales_person_name": r["sales_person_name"], "holdings": [], "total_units": 0}
        grouped[sp_id]["holdings"].append(r)
        grouped[sp_id]["total_units"] += r.get("current_holding", 0)
    return list(grouped.values())


# ==================== SALESPERSONS ====================
# Single source of truth: users collection.
# salespersons collection is kept in sync but users is authoritative.

@router.get("/salespersons")
async def get_salespersons(request: Request):
    await get_current_user(request)
    # Read from users — project to the salesperson shape callers expect
    users = await db.users.find(
        {"is_active": {"$ne": False}, "role": {"$in": ["admin", "sales_person", "accounts", "store"]}},
        {"_id": 0, "user_id": 1, "name": 1, "email": 1, "phone": 1, "role": 1, "is_active": 1}
    ).to_list(1000)
    result = []
    for u in users:
        # Find matching salesperson record for the sales_person_id field
        sp = await db.salespersons.find_one({"email": u["email"]}, {"_id": 0, "sales_person_id": 1})
        result.append({
            "sales_person_id": sp["sales_person_id"] if sp else u["user_id"],
            "name": u["name"],
            "email": u["email"],
            "phone": u.get("phone", ""),
            "is_active": u.get("is_active", True),
            "user_id": u["user_id"],
        })
    return result
