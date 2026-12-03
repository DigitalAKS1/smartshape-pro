from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse, Response
from pydantic import BaseModel
from typing import Optional, List
from datetime import datetime, timezone
import uuid
import io
import json
import logging

from database import db
from services.account_lifecycle import recompute_school_lifecycle
from auth_utils import get_current_user
from rbac import get_team, require_teams, require_superadmin, require_module, sees_all
from audit_backup import snapshot_and_delete
from tally_export import gather_so, build_json, build_voucher_xml, build_envelope
from services.payment_ledger import recompute_and_sync
import crm_contact_calls as cc

router = APIRouter()

VALID_PRODUCTION_STAGES = ["order_created", "in_production", "ready_to_dispatch", "dispatched"]


async def log_activity(user_email: str, action: str, entity_type: str, entity_id: str, details: str = ""):
    await db.activity_logs.insert_one({
        "log_id": f"act_{uuid.uuid4().hex[:8]}",
        "user_email": user_email,
        "action": action,
        "entity_type": entity_type,
        "entity_id": entity_id,
        "details": details,
        "timestamp": datetime.now(timezone.utc).isoformat(),
    })


async def _assert_dispatchable(order, items, allow_credit=False):
    """Guard shared by all dispatch paths: block out-of-stock items and enforce
    the payment threshold before an order can leave the building.

    ``allow_credit=True`` waives ONLY the payment threshold — a deliberate
    "dispatch on credit" for trusted schools / existing customers. The
    out-of-stock check always holds (you still can't ship what you don't have)."""
    for it in items:
        if it.get("status") == "out_of_stock":
            raise HTTPException(status_code=400, detail=f"Cannot dispatch — item out of stock: {it.get('die_name','')}")
    if allow_credit:
        return
    threshold = float(order.get("payment_threshold_pct", 50))
    grand = float(order.get("grand_total", 0) or 0)
    received = float(order.get("total_paid", order.get("payment_received", 0)) or 0)
    if grand > 0 and (received / grand * 100) < threshold:
        raise HTTPException(status_code=400, detail=f"Cannot dispatch — payment below threshold ({threshold}% required). Tick 'Dispatch on credit' to ship anyway.")


def _credit_stamp(user, body):
    """Audit fields recorded when an order is dispatched on credit (unpaid)."""
    return {
        "dispatched_on_credit": True,
        "credit_reason": (body.get("credit_reason") or "").strip(),
        "credit_by": user.get("email", ""),
        "credit_at": datetime.now(timezone.utc).isoformat(),
    }


# ==================== STOCK AVAILABILITY ====================
# Single source of truth for "how much of a die is promised but not yet shipped".
# Committed = sum of open order-item quantities (on_hold + confirmed) across ALL
# orders + quantities currently out on a returnable challan (demo/exhibition/sampling).
# Available = stock_qty - Committed. dies.reserved_qty is a denormalized cache of
# Committed; recompute_reservations() heals any drift between the two.

# Order-item statuses that still hold stock (reserved but not yet fully dispatched).
COMMITTING_ITEM_STATUSES = ["on_hold", "confirmed", "partially_dispatched"]

# An order created from a school/teacher's own selection (catalogue link or
# School Portal reorder) starts here, not "pending" — its lines do NOT commit
# stock (see _is_committing) until Sales/Store calls POST /orders/{id}/confirm.
AWAITING_ITEM_STATUS = "awaiting_confirmation"


def _is_committing(status: str) -> bool:
    """True when this order_item status holds stock — i.e. counts toward
    compute_committed()/compute_availability(). Every place that increments or
    decrements dies.reserved_qty alongside an item write must gate on this,
    so an awaiting-confirmation line never reserves anything."""
    return status in COMMITTING_ITEM_STATUSES


def _active_item_status(order_status: str) -> str:
    """The order_items.status a newly added/edited line should take: the
    normal committing 'on_hold', unless the order itself is still awaiting
    confirmation, in which case the line waits alongside it."""
    return AWAITING_ITEM_STATUS if order_status == "awaiting_confirmation" else "on_hold"


def _remaining_qty(it: dict) -> int:
    """Undispatched remainder of a line = ordered quantity - already dispatched."""
    return max(0, int(it.get("quantity", 1) or 1) - int(it.get("dispatched_qty", 0) or 0))


async def compute_committed(die_id: str, *, exclude_order_item_id: Optional[str] = None) -> int:
    """Live committed quantity for a die from open order items + returnable-out challans.

    Counts only the undispatched remainder of each line, so a partially dispatched
    order keeps reserving exactly what is still owed. exclude_order_item_id lets a
    caller ask "committed by everyone except this line" (used by the Holds view).
    """
    match = {"die_id": die_id, "status": {"$in": COMMITTING_ITEM_STATUSES}}
    if exclude_order_item_id:
        match["order_item_id"] = {"$ne": exclude_order_item_id}
    items = await db.order_items.find(
        match, {"_id": 0, "quantity": 1, "dispatched_qty": 1}).to_list(100000)
    # Note: dies sent out on a returnable challan (demo/exhibition/sampling) reduce
    # physical stock_qty directly at challan time, so they need no term here.
    return sum(_remaining_qty(it) for it in items)


async def compute_availability(die: dict, *, exclude_order_item_id: Optional[str] = None) -> dict:
    """Return {stock_qty, committed, available} for a die document."""
    stock = int(die.get("stock_qty", 0) or 0)
    committed = await compute_committed(die["die_id"], exclude_order_item_id=exclude_order_item_id)
    return {"stock_qty": stock, "committed": committed, "available": stock - committed}


async def recompute_reservations() -> dict:
    """Recalculate every die's reserved_qty cache from live committed demand.

    Migration/heal tool for legacy drift (e.g. the old +1-per-die bug). Returns a
    report of every die whose cached reserved_qty disagreed with reality.
    """
    dies = await db.dies.find({}, {"_id": 0, "die_id": 1, "code": 1, "reserved_qty": 1}).to_list(100000)
    fixed = []
    for d in dies:
        committed = await compute_committed(d["die_id"])
        old = int(d.get("reserved_qty", 0) or 0)
        if committed != old:
            await db.dies.update_one({"die_id": d["die_id"]}, {"$set": {"reserved_qty": committed}})
            fixed.append({"die_id": d["die_id"], "code": d.get("code", ""), "old": old, "new": committed})
    return {"dies_scanned": len(dies), "dies_fixed": len(fixed), "changes": fixed}


# ==================== ORDERS ====================

@router.get("/orders")
async def get_orders(request: Request):
    user = await get_current_user(request)
    if not sees_all(user, "orders"):
        # Own-scoped users see only orders they created (from their quotations)
        query = {"created_by": user["email"]}
    else:
        query = {}
    orders = await db.orders.find(query, {"_id": 0}).sort("created_at", -1).to_list(10000)
    return orders


@router.get("/orders/{order_id}")
async def get_order(order_id: str, request: Request):
    await get_current_user(request)
    order = await db.orders.find_one({"order_id": order_id}, {"_id": 0})
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")
    items = await db.order_items.find(
        {"order_id": order_id, "status": {"$ne": "removed"}}, {"_id": 0}).to_list(1000)
    order["items"] = items
    timeline = await db.order_timeline.find({"order_id": order_id}, {"_id": 0}).sort("timestamp", 1).to_list(100)
    order["timeline"] = timeline
    return order


@router.delete("/orders/{order_id}")
async def delete_order(order_id: str, request: Request, reason: str = ""):
    """Owner-only: permanently delete an order (any status, including dispatched).

    Backs the order + its items/timeline/payments/dispatches into audit_backups, then
    hard-deletes them. Releases the order's reserved (undispatched) stock by recomputing
    reservations from live demand; already-dispatched quantities stay deducted from
    physical stock — the goods left the building. The source quotation is freed (not
    deleted) so it can be re-converted, and any 'won' lead is unlocked.
    """
    user = await get_current_user(request)
    require_superadmin(user)

    order = await db.orders.find_one({"order_id": order_id}, {"_id": 0})
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")

    plan = [
        ("orders", {"order_id": order_id}),
        ("order_items", {"order_id": order_id}),
        ("order_timeline", {"order_id": order_id}),
        ("payments", {"order_id": order_id}),
        ("dispatches", {"order_id": order_id}),
    ]
    result = await snapshot_and_delete(
        plan, root_type="order", root_id=order_id,
        root_label=order.get("order_number", order_id), deleted_by=user["email"],
        reason=reason,
    )

    # Release reserved (undispatched) stock now that this order's items are gone.
    await recompute_reservations()

    # Free the source quotation (kept, re-convertible) and unlock its won lead.
    if order.get("quotation_id"):
        await db.quotations.update_one(
            {"quotation_id": order["quotation_id"]}, {"$set": {"quotation_status": "sent"}})
    if order.get("lead_id"):
        await db.leads.update_one({"lead_id": order["lead_id"]}, {
            "$set": {"is_locked": False, "stage": "negotiation",
                     "updated_at": datetime.now(timezone.utc).isoformat()},
            "$unset": {"order_id": ""},
        })

    await recompute_school_lifecycle(db, order.get("school_id", ""))
    await log_activity(user["email"], "delete", "order", order_id,
                       f"Order {order.get('order_number', order_id)} permanently deleted "
                       f"(backup {result['backup_id']}, {result['total']} docs)")
    return {"message": "Order permanently deleted", **result}


# ==================== ORDER CANCEL / REOPEN (soft, reversible) ====================
# A staff-facing alternative to the superadmin hard-delete: mark an order
# "not finalising" without losing it. Held stock is released and the source
# quotation/lead are freed — all reversible via /reopen.

CANCEL_BLOCK_STATUSES = {"cancelled", "dispatched", "delivered"}


def can_cancel(order_status: str) -> bool:
    """True unless the order is already cancelled or its goods have shipped."""
    return (order_status or "") not in CANCEL_BLOCK_STATUSES


def can_reopen(order_status: str) -> bool:
    """Only a cancelled order can be re-opened."""
    return (order_status or "") == "cancelled"


@router.post("/orders/{order_id}/cancel")
async def cancel_order(order_id: str, request: Request):
    """Soft-cancel an order ('not finalising'): keep it visible, release held
    stock, free the quotation/lead. Reversible via /reopen. Admin & accounts."""
    user = await get_current_user(request)
    order = await db.orders.find_one({"order_id": order_id}, {"_id": 0})
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")
    _assert_can_act_on_order(user, order)
    if order.get("order_status") == "awaiting_confirmation":
        raise HTTPException(status_code=400,
            detail="This order is awaiting confirmation — use Reject instead of Cancel")
    if not can_cancel(order.get("order_status")):
        raise HTTPException(status_code=400,
                            detail="This order can't be cancelled — it's already cancelled or dispatched.")
    try:
        reason = (await request.json()).get("reason", "")
    except Exception:
        reason = ""

    now_iso = datetime.now(timezone.utc).isoformat()
    # Undispatched lines leave the committing statuses so their hold is released.
    await db.order_items.update_many(
        {"order_id": order_id, "status": {"$in": COMMITTING_ITEM_STATUSES}},
        {"$set": {"status": "cancelled"}})
    await db.orders.update_one({"order_id": order_id}, {"$set": {
        "order_status": "cancelled", "updated_at": now_iso,
        "cancelled_by": user["email"], "cancelled_at": now_iso, "cancel_reason": reason}})
    await db.order_timeline.insert_one({
        "timeline_id": f"tl_{uuid.uuid4().hex[:8]}", "order_id": order_id,
        "status": "cancelled",
        "note": "Order cancelled (not finalising)." + (f" Reason: {reason}" if reason else ""),
        "updated_by": user["email"], "timestamp": now_iso})
    # Recompute is authoritative — releases exactly the freed holds.
    await recompute_reservations()
    # Free the source quotation (re-convertible) and unlock the won lead.
    if order.get("quotation_id"):
        await db.quotations.update_one(
            {"quotation_id": order["quotation_id"]}, {"$set": {"quotation_status": "sent"}})
    if order.get("lead_id"):
        await db.leads.update_one({"lead_id": order["lead_id"]}, {
            "$set": {"is_locked": False, "stage": "negotiation", "updated_at": now_iso}})
    await recompute_school_lifecycle(db, order.get("school_id", ""))
    await log_activity(user["email"], "cancel", "order", order_id,
                       f"Order {order.get('order_number', order_id)} cancelled. {reason}".strip())
    return await db.orders.find_one({"order_id": order_id}, {"_id": 0})


@router.post("/orders/{order_id}/reopen")
async def reopen_order(order_id: str, request: Request):
    """Re-open a cancelled order: re-reserve its stock and re-lock the lead. Admin & accounts."""
    user = await get_current_user(request)
    order = await db.orders.find_one({"order_id": order_id}, {"_id": 0})
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")
    _assert_can_act_on_order(user, order)
    if not can_reopen(order.get("order_status")):
        raise HTTPException(status_code=400, detail="Only a cancelled order can be re-opened.")

    now_iso = datetime.now(timezone.utc).isoformat()
    # Lines we cancelled come back on hold (re-reserves the undispatched remainder).
    await db.order_items.update_many(
        {"order_id": order_id, "status": "cancelled"}, {"$set": {"status": "on_hold"}})
    await db.orders.update_one({"order_id": order_id}, {
        "$set": {"order_status": "pending", "updated_at": now_iso},
        "$unset": {"cancelled_by": "", "cancelled_at": "", "cancel_reason": ""}})
    await db.order_timeline.insert_one({
        "timeline_id": f"tl_{uuid.uuid4().hex[:8]}", "order_id": order_id,
        "status": "pending", "note": "Order re-opened.",
        "updated_by": user["email"], "timestamp": now_iso})
    await recompute_reservations()
    if order.get("quotation_id"):
        await db.quotations.update_one(
            {"quotation_id": order["quotation_id"]}, {"$set": {"quotation_status": "confirmed"}})
    if order.get("lead_id"):
        await db.leads.update_one({"lead_id": order["lead_id"]}, {
            "$set": {"is_locked": True, "stage": "won", "updated_at": now_iso}})
    await log_activity(user["email"], "reopen", "order", order_id,
                       f"Order {order.get('order_number', order_id)} re-opened.")
    return await db.orders.find_one({"order_id": order_id}, {"_id": 0})


# ==================== TALLY EXPORT (Sales Order → XML / JSON) ====================

class BulkExportInput(BaseModel):
    order_ids: List[str]
    format: str = "xml"  # "xml" (Tally voucher) | "json"


@router.get("/orders/{order_id}/export")
async def export_order(order_id: str, request: Request, format: str = "xml"):
    """Download a single Sales Order as a Tally-importable XML voucher or JSON."""
    user = await get_current_user(request)
    data = await gather_so(order_id)
    if not data:
        raise HTTPException(status_code=404, detail="Order not found")
    _assert_can_read_order(user, data["order"])
    num = data["order"].get("order_number", order_id)
    if format == "json":
        content = json.dumps(build_json(data), indent=2, ensure_ascii=False, default=str)
        return Response(content, media_type="application/json",
                        headers={"Content-Disposition": f'attachment; filename="SO_{num}.json"'})
    xml = build_envelope([build_voucher_xml(data)],
                         data["company"].get("company_name", "SmartShape"))
    return Response(xml, media_type="application/xml",
                    headers={"Content-Disposition": f'attachment; filename="SO_{num}.xml"'})


@router.post("/orders/export")
async def export_orders_bulk(payload: BulkExportInput, request: Request):
    """Download many Sales Orders at once — one combined Tally XML (multiple
    vouchers, import in one go) or a JSON array."""
    user = await get_current_user(request)
    require_module(user, "orders", "read")
    ids = [i for i in (payload.order_ids or []) if i]
    if not ids:
        raise HTTPException(status_code=400, detail="No orders selected")
    datas = [d for d in [await gather_so(i) for i in ids] if d]
    # An 'own'-scoped user only ever gets their own orders out of a bulk
    # request — silently dropped, not a 403, since the caller picked the ids
    # from their own list and may have included a stray one by mistake.
    if not sees_all(user, "orders"):
        datas = [d for d in datas if _owns_order(user, d["order"])]
    if not datas:
        raise HTTPException(status_code=404, detail="No matching orders")
    company_name = datas[0]["company"].get("company_name", "SmartShape")
    if payload.format == "json":
        content = json.dumps([build_json(d) for d in datas], indent=2, ensure_ascii=False, default=str)
        return Response(content, media_type="application/json",
                        headers={"Content-Disposition": 'attachment; filename="sales_orders.json"'})
    xml = build_envelope([build_voucher_xml(d) for d in datas], company_name)
    return Response(xml, media_type="application/xml",
                    headers={"Content-Disposition": 'attachment; filename="sales_orders_tally.xml"'})


def _ship_to(quot: dict) -> str:
    """One printable delivery address for the store / dispatch team."""
    from routes.quotation_routes import shipping_lines
    lines = shipping_lines(quot)
    if lines is None:
        place = ", ".join(str(x) for x in (quot.get("city"), quot.get("state"), quot.get("pincode")) if x)
        lines = [x for x in (quot.get("school_name"), quot.get("address"), place) if x]
    return "\n".join(str(x) for x in lines)


async def create_order_for_quotation(quotation_id: str, *, created_by: str,
                                     lead_id: Optional[str] = None,
                                     payment_threshold_pct: float = 50.0,
                                     payment_received: float = 0.0,
                                     notes: str = "", source: str = "manual",
                                     order_status: str = "pending"):
    """Create a Sales Order from a quotation + its catalogue selection.

    Idempotent: returns (order, created=False) if an order already exists for the
    quotation. `source` is recorded for audit ('manual' | 'catalogue_submit').
    Shared by the manual admin route and the auto-generation on catalogue submit.
    `order_status='awaiting_confirmation'` creates the order without committing
    any stock — see _active_item_status and POST /orders/{id}/confirm.
    """
    quot = await db.quotations.find_one({"quotation_id": quotation_id}, {"_id": 0})
    if not quot:
        raise HTTPException(status_code=404, detail="Quotation not found")
    existing = await db.orders.find_one({"quotation_id": quotation_id}, {"_id": 0})
    if existing:
        return existing, False

    order_id = f"ord_{uuid.uuid4().hex[:12]}"
    order_num_count = await db.orders.count_documents({})
    order_number = f"ORD-{datetime.now(timezone.utc).year}-{order_num_count + 1:04d}"

    selection = await db.catalogue_selections.find_one({"quotation_id": quotation_id}, {"_id": 0})
    sel_items = []
    if selection:
        sel_items = order_lines_from_selection(await db.catalogue_selection_items.find(
            {"catalogue_selection_id": selection["selection_id"]}, {"_id": 0}
        ).to_list(1000))

    eff_lead_id = lead_id or quot.get("lead_id") or ""
    note_text = notes or (
        "Submitted by school/teacher — awaiting confirmation" if order_status == "awaiting_confirmation"
        else "Auto-created from catalogue submission" if source == "catalogue_submit"
        else "Order created from quotation")
    now_iso = datetime.now(timezone.utc).isoformat()
    order_doc = {
        "order_id": order_id,
        "order_number": order_number,
        "quotation_id": quotation_id,
        "quote_number": quot.get("quote_number", ""),
        "school_id": quot.get("school_id", ""),
        "school_name": quot.get("school_name", ""),
        # Where the goods go: the quote's ship-to, else its billing address.
        "ship_to": _ship_to(quot),
        "lead_id": eff_lead_id,
        # never blank: reports credit the order to this person
        "sales_person_email": quot.get("sales_person_email") or quot.get("created_by", ""),
        "package_name": quot.get("package_name", ""),
        "total_items": len(sel_items),
        "grand_total": quot.get("grand_total", 0),
        "order_status": order_status,
        "production_stage": "order_created",
        "payment_threshold_pct": float(payment_threshold_pct),
        "payment_received": float(payment_received),
        "dispatch_date": None,
        "notes": notes,
        "source": source,
        "auto_created_on_submit": source == "catalogue_submit",
        "created_by": created_by,
        "created_at": now_iso,
        "updated_at": now_iso,
    }
    await db.orders.insert_one(order_doc)
    # A first order turns a prospect into a customer, and every later one keeps
    # the school out of the win-back list. Derived from order history rather
    # than typed, so it cannot drift.
    await recompute_school_lifecycle(db, order_doc.get("school_id", ""))

    # Journal any at-creation advance into the payments ledger and set the
    # collected-amount caches, so total_paid / payment_received are complete and
    # equal from the very first read (see services/payment_ledger).
    synced = await recompute_and_sync(db, order_id)
    if synced:
        order_doc["total_paid"] = synced["total_paid"]
        order_doc["payment_received"] = synced["total_paid"]
        order_doc["payment_status"] = synced["payment_status"]

    item_status = _active_item_status(order_status)
    for item in sel_items:
        order_item_id = f"oi_{uuid.uuid4().hex[:8]}"
        qty = int(item.get("quantity", 1) or 1)
        await db.order_items.insert_one({
            "order_item_id": order_item_id,
            "order_id": order_id,
            "die_id": item.get("die_id"),
            "die_name": item.get("die_name"),
            "die_code": item.get("die_code"),
            "die_type": item.get("die_type"),
            "die_image_url": item.get("die_image_url"),
            "quantity": qty,
            "status": item_status,
        })
        # A caller creating the order directly at "pending"/"confirmed" (e.g.
        # manual admin creation, or the auto-order path when it isn't left at
        # awaiting_confirmation) bypasses Confirm entirely — reservation must
        # happen here or it never happens at all.
        if _is_committing(item_status) and item.get("die_id"):
            await db.dies.update_one({"die_id": item["die_id"]}, {"$inc": {"reserved_qty": qty}})
            die = await db.dies.find_one({"die_id": item["die_id"]}, {"_id": 0})
            if die:
                await _maybe_alert_shortage(die, order_item_id)

    await db.order_timeline.insert_one({
        "timeline_id": f"tl_{uuid.uuid4().hex[:8]}",
        "order_id": order_id,
        "status": order_status,
        "note": note_text,
        "updated_by": created_by,
        "timestamp": now_iso,
    })

    await db.quotations.update_one({"quotation_id": quotation_id}, {"$set": {"quotation_status": "confirmed"}})

    if eff_lead_id:
        await db.leads.update_one({"lead_id": eff_lead_id}, {"$set": {
            "is_locked": True,
            "order_id": order_id,
            "stage": "won",
            "last_activity_date": now_iso,
            "updated_at": now_iso,
        }})
        await log_activity(created_by, "convert_to_order", "lead", eff_lead_id, f"Order {order_number} created")

    await log_activity(created_by, "create", "order", order_id,
                       f"Order {order_number} created from {quot.get('quote_number', '')} ({source})")
    return order_doc, True


@router.post("/orders")
async def create_order_from_quotation(request: Request):
    user = await get_current_user(request)
    # Order creation is a quotation-side action (convert my quotation to an order):
    # gate on quotations write so sales keep this (store stays blocked), matching
    # the prior "store cannot create orders" rule. Lifecycle actions below use the
    # orders module.
    require_module(user, "quotations", "read_write")
    body = await request.json()
    quotation_id = body.get("quotation_id")
    if not quotation_id:
        raise HTTPException(status_code=400, detail="quotation_id required")

    lead_id = body.get("lead_id")
    if lead_id:
        lead = await db.leads.find_one({"lead_id": lead_id}, {"_id": 0})
        if not lead:
            raise HTTPException(status_code=404, detail="Lead not found")
        if lead.get("stage") not in ("negotiation", "won"):
            raise HTTPException(status_code=400, detail="Lead must be in Negotiation or Won stage to convert")

    order, created = await create_order_for_quotation(
        quotation_id, created_by=user["email"], lead_id=lead_id,
        payment_threshold_pct=float(body.get("payment_threshold_pct", 50)),
        payment_received=float(body.get("payment_received", 0)),
        notes=body.get("notes", ""), source="manual",
    )
    if not created:
        raise HTTPException(status_code=400, detail="Order already exists for this quotation")
    return order


@router.put("/orders/{order_id}/status")
async def update_order_status(order_id: str, request: Request):
    user = await get_current_user(request)
    body = await request.json()
    new_status = body.get("status")
    if new_status not in ("pending", "confirmed", "partially_dispatched", "dispatched", "delivered", "cancelled"):
        raise HTTPException(status_code=400, detail="Invalid status")

    order = await db.orders.find_one({"order_id": order_id}, {"_id": 0})
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")
    if order.get("order_status") == "awaiting_confirmation":
        raise HTTPException(status_code=400,
            detail="This order is awaiting confirmation — use Confirm or Reject, not a direct status change")

    update_data = {"order_status": new_status, "updated_at": datetime.now(timezone.utc).isoformat()}
    if new_status == "dispatched":
        update_data["dispatch_date"] = body.get("dispatch_date", datetime.now(timezone.utc).strftime("%Y-%m-%d"))
        items = await db.order_items.find({"order_id": order_id}, {"_id": 0}).to_list(1000)
        allow_credit = bool(body.get("dispatch_on_credit"))
        await _assert_dispatchable(order, items, allow_credit=allow_credit)
        if allow_credit:
            update_data.update(_credit_stamp(user, body))
        for item in items:
            if item.get("status") in ("on_hold", "confirmed", "partially_dispatched"):
                remaining = _remaining_qty(item)
                if remaining <= 0:
                    continue
                await db.dies.update_one({"die_id": item["die_id"]}, {
                    "$inc": {"stock_qty": -remaining, "reserved_qty": -remaining}
                })
                await db.order_items.update_one({"order_item_id": item["order_item_id"]}, {"$set": {
                    "status": "dispatched",
                    "dispatched_qty": int(item.get("quantity", 1) or 1),
                }})
    elif new_status == "delivered":
        await db.order_items.update_many(
            {"order_id": order_id, "status": {"$nin": ["removed", "cancelled", "released"]}},
            {"$set": {"status": "delivered"}})
        # Kick off the Post-Order Implementation & Customer Success flow
        # (Delivery → Training → Implementation → Engagement). Idempotent and
        # best-effort: a flow hiccup must never block the delivery status update.
        try:
            from routes.fms_routes import create_postorder_flow_for_order
            await create_postorder_flow_for_order(order, created_by=user.get("email", "system"))
        except Exception as e:
            logging.warning(f"post-order flow not auto-created for {order_id}: {e}")
    elif new_status == "cancelled":
        items = await db.order_items.find({"order_id": order_id}, {"_id": 0}).to_list(1000)
        for item in items:
            if item.get("status") in ("on_hold", "confirmed", "partially_dispatched"):
                remaining = _remaining_qty(item)
                if remaining > 0:
                    await db.dies.update_one({"die_id": item["die_id"]}, {"$inc": {"reserved_qty": -remaining}})
                await db.order_items.update_one({"order_item_id": item["order_item_id"]}, {"$set": {"status": "cancelled"}})

    await db.orders.update_one({"order_id": order_id}, {"$set": update_data})

    await db.order_timeline.insert_one({
        "timeline_id": f"tl_{uuid.uuid4().hex[:8]}",
        "order_id": order_id,
        "status": new_status,
        "note": body.get("note", f"Status changed to {new_status}"),
        "updated_by": user["email"],
        "timestamp": datetime.now(timezone.utc).isoformat(),
    })

    return await db.orders.find_one({"order_id": order_id}, {"_id": 0})


@router.put("/orders/{order_id}/production-stage")
async def update_order_production_stage(order_id: str, request: Request):
    user = await get_current_user(request)
    body = await request.json()
    new_stage = body.get("production_stage")
    if new_stage not in VALID_PRODUCTION_STAGES:
        raise HTTPException(status_code=400, detail="Invalid production_stage")
    order = await db.orders.find_one({"order_id": order_id}, {"_id": 0})
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")
    if order.get("order_status") == "awaiting_confirmation":
        raise HTTPException(status_code=400,
            detail="This order is awaiting confirmation and has no reserved stock — confirm it first")
    if new_stage == "dispatched":
        items = await db.order_items.find({"order_id": order_id}, {"_id": 0}).to_list(1000)
        await _assert_dispatchable(order, items, allow_credit=bool(body.get("dispatch_on_credit")))
    now_iso = datetime.now(timezone.utc).isoformat()
    await db.orders.update_one({"order_id": order_id}, {"$set": {
        "production_stage": new_stage,
        "updated_at": now_iso,
    }})
    await db.order_timeline.insert_one({
        "timeline_id": f"tl_{uuid.uuid4().hex[:8]}",
        "order_id": order_id,
        "status": new_stage,
        "note": body.get("note", f"Moved to {new_stage}"),
        "updated_by": user["email"],
        "timestamp": now_iso,
    })
    await log_activity(user["email"], "update_production_stage", "order", order_id, f"-> {new_stage}")
    return await db.orders.find_one({"order_id": order_id}, {"_id": 0})


@router.post("/orders/{order_id}/confirm")
async def confirm_order(order_id: str, request: Request):
    """Sales/Store confirms a school/teacher's submitted selection: locks in
    quantities, reserves stock, and moves the order into the normal pending
    lifecycle. A shortage does not block confirmation — it raises the same
    purchase_alerts doc editing an existing order already would."""
    user = await get_current_user(request)
    order = await db.orders.find_one({"order_id": order_id}, {"_id": 0})
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")
    _assert_can_act_on_order(user, order)
    if order.get("order_status") != "awaiting_confirmation":
        raise HTTPException(status_code=400,
            detail=f"Only an order awaiting confirmation can be confirmed (this one is {order.get('order_status')})")

    # Atomic claim: the filter re-checks order_status against the database at
    # the moment of the write, not the read above — so a second, concurrent
    # Confirm (or a Reject racing this one) modifies nothing and 400s cleanly
    # instead of both callers reserving stock for the same order.
    now_iso = datetime.now(timezone.utc).isoformat()
    claim = await db.orders.update_one(
        {"order_id": order_id, "order_status": "awaiting_confirmation"},
        {"$set": {"order_status": "pending", "updated_at": now_iso}})
    if claim.modified_count == 0:
        raise HTTPException(status_code=400,
            detail="Only an order awaiting confirmation can be confirmed")

    items = await db.order_items.find(
        {"order_id": order_id, "status": AWAITING_ITEM_STATUS}, {"_id": 0}).to_list(1000)
    for it in items:
        qty = int(it.get("quantity", 1) or 1)
        await db.order_items.update_one({"order_item_id": it["order_item_id"]}, {"$set": {"status": "on_hold"}})
        await db.dies.update_one({"die_id": it["die_id"]}, {"$inc": {"reserved_qty": qty}})
        die = await db.dies.find_one({"die_id": it["die_id"]}, {"_id": 0})
        if die:
            await _maybe_alert_shortage(die, it["order_item_id"])

    await db.order_timeline.insert_one({
        "timeline_id": f"tl_{uuid.uuid4().hex[:8]}", "order_id": order_id,
        "status": "pending", "note": "Selection confirmed — stock reserved.",
        "updated_by": user["email"], "timestamp": now_iso,
    })
    await log_activity(user["email"], "confirm_order", "order", order_id, "")
    return {"message": "Order confirmed", "items_reserved": len(items)}


@router.post("/orders/{order_id}/reject")
async def reject_order(order_id: str, request: Request):
    """Sales/Store declines a submitted selection. Nothing was reserved for an
    awaiting-confirmation order, so there is no stock to release — a reason is
    mandatory so the school's record shows why."""
    user = await get_current_user(request)
    order = await db.orders.find_one({"order_id": order_id}, {"_id": 0})
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")
    _assert_can_act_on_order(user, order)
    if order.get("order_status") != "awaiting_confirmation":
        raise HTTPException(status_code=400,
            detail=f"Only an order awaiting confirmation can be rejected (this one is {order.get('order_status')})")

    body = await request.json()
    reason = (body.get("reason") or "").strip()
    if not reason:
        raise HTTPException(status_code=400, detail="A reason is required to reject a selection")

    # Atomic claim — see confirm_order for why this can't be a plain read-then-write.
    now_iso = datetime.now(timezone.utc).isoformat()
    claim = await db.orders.update_one(
        {"order_id": order_id, "order_status": "awaiting_confirmation"},
        {"$set": {"order_status": "cancelled", "updated_at": now_iso}})
    if claim.modified_count == 0:
        raise HTTPException(status_code=400,
            detail="Only an order awaiting confirmation can be rejected")
    await db.order_items.update_many(
        {"order_id": order_id, "status": AWAITING_ITEM_STATUS}, {"$set": {"status": "cancelled"}})
    # Undo what order-creation did (mirrors cancel_order): a rejected selection
    # never became real, so it must not leave the quotation "confirmed" or the
    # lead locked as "won" — and the catalogue link must accept a resubmission.
    if order.get("quotation_id"):
        await db.quotations.update_one(
            {"quotation_id": order["quotation_id"]},
            {"$set": {"quotation_status": "sent", "catalogue_status": "sent"}})
    if order.get("lead_id"):
        await db.leads.update_one({"lead_id": order["lead_id"]}, {
            "$set": {"is_locked": False, "stage": "negotiation", "updated_at": now_iso}})
    await db.order_timeline.insert_one({
        "timeline_id": f"tl_{uuid.uuid4().hex[:8]}", "order_id": order_id,
        "status": "cancelled", "note": f"Selection rejected: {reason}",
        "updated_by": user["email"], "timestamp": now_iso,
    })
    await log_activity(user["email"], "reject_order", "order", order_id, reason)
    return {"message": "Order rejected"}


@router.post("/orders/{order_id}/calls")
async def log_order_call(order_id: str, request: Request):
    """Optional call note about a submitted selection — never required to
    Confirm, Edit, or Reject; purely a record of what was discussed."""
    user = await get_current_user(request)
    order = await db.orders.find_one({"order_id": order_id}, {"_id": 0})
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")
    _assert_can_act_on_order(user, order)
    body = await request.json()
    outcome = (body.get("outcome") or "").strip()
    if not cc.is_valid_outcome(outcome):
        raise HTTPException(status_code=422, detail=f"outcome must be one of {list(cc.CALL_OUTCOMES)}")
    now_iso = datetime.now(timezone.utc).isoformat()
    note = cc.build_order_call_note(order, user, outcome, body.get("content", ""), now_iso)
    await db.call_notes.insert_one(dict(note))
    await db.order_timeline.insert_one({
        "timeline_id": f"tl_{uuid.uuid4().hex[:8]}", "order_id": order_id,
        "status": order.get("order_status", "pending"),
        "note": f"Call logged ({outcome}): {body.get('content', '')}".strip(),
        "updated_by": user["email"], "timestamp": now_iso,
    })
    return await db.call_notes.find_one({"note_id": note["note_id"]}, {"_id": 0})


@router.get("/orders/{order_id}/calls")
async def list_order_calls(order_id: str, request: Request):
    user = await get_current_user(request)
    order = await db.orders.find_one({"order_id": order_id}, {"_id": 0})
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")
    _assert_can_act_on_order(user, order)
    return await db.call_notes.find({"order_id": order_id}, {"_id": 0}).sort("created_at", -1).to_list(200)


# ==================== MANAGE SELECTION (order line items) ====================
# Staff (admin/store/accounts) may add/remove dies and change quantities on a
# submitted order until it begins dispatching. Reservations adjust automatically.

EDITABLE_ORDER_STATUSES = ("awaiting_confirmation", "pending", "confirmed")
EDITABLE_ITEM_STATUSES = ("awaiting_confirmation", "on_hold", "confirmed")


def _owns_order(user: dict, order: dict) -> bool:
    """True unless the user holds an 'own'-scoped orders grant (sales reps) for
    a different rep's order. Ownership is the order's own sales_person_email,
    denormalised from its quotation at creation — the same ownership rule the
    quotations/leads grants already use (quotation_routes.py: sales_person_email
    comparisons). An order with no sales_person_email (legacy data) fails
    closed for an own-scoped user rather than granting access by default."""
    return sees_all(user, "orders") or order.get("sales_person_email") == user.get("email")


def _assert_can_act_on_order(user: dict, order: dict):
    """Shared scope gate for confirm/reject/edit-selection/call-log/cancel/
    reopen — every WRITE action on an order."""
    require_module(user, "orders", "read_write")
    if not _owns_order(user, order):
        raise HTTPException(status_code=403, detail="You can only act on orders for your own schools")


def _assert_can_read_order(user: dict, order: dict):
    """Read-level sibling of _assert_can_act_on_order, for export/view actions
    that don't need write access."""
    require_module(user, "orders", "read")
    if not _owns_order(user, order):
        raise HTTPException(status_code=403, detail="You can only view orders for your own schools")


def _assert_can_edit_selection(user, order):
    _assert_can_act_on_order(user, order)
    if order.get("order_status") not in EDITABLE_ORDER_STATUSES:
        raise HTTPException(status_code=400,
            detail=f"Selection is locked once the order is {order.get('order_status')}")


async def _refresh_total_items(order_id: str):
    """Keep order.total_items in sync with its live (non-removed) lines."""
    count = await db.order_items.count_documents(
        {"order_id": order_id, "status": {"$in": list(EDITABLE_ITEM_STATUSES)}})
    await db.orders.update_one({"order_id": order_id},
        {"$set": {"total_items": count, "updated_at": datetime.now(timezone.utc).isoformat()}})


async def _maybe_alert_shortage(die: dict, selection_ref: str):
    """Raise a purchase alert if a die's live availability went negative."""
    avail = await compute_availability(die)
    if avail["available"] < 0:
        short = abs(avail["available"])
        await db.purchase_alerts.insert_one({
            "alert_id": f"alert_{uuid.uuid4().hex[:12]}",
            "die_id": die["die_id"], "die_code": die.get("code", ""),
            "die_name": die.get("name", ""), "die_type": die.get("type", ""),
            "triggered_by_selection_edit": selection_ref,
            "current_stock": avail["stock_qty"], "required_qty": avail["committed"],
            "shortage_qty": short, "priority": "urgent" if short > 10 else "high",
            "status": "pending", "created_at": datetime.now(timezone.utc).isoformat(),
        })


@router.post("/orders/{order_id}/items")
async def add_order_item(order_id: str, request: Request):
    """Add a new die line to a submitted order (staff only, before dispatch)."""
    user = await get_current_user(request)
    order = await db.orders.find_one({"order_id": order_id}, {"_id": 0})
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")
    _assert_can_edit_selection(user, order)

    body = await request.json()
    die_id = body.get("die_id")
    qty = max(1, int(body.get("quantity", 1) or 1))
    if not die_id:
        raise HTTPException(status_code=400, detail="die_id required")
    die = await db.dies.find_one({"die_id": die_id}, {"_id": 0})
    if not die:
        raise HTTPException(status_code=404, detail="Die not found")

    existing = await db.order_items.find_one(
        {"order_id": order_id, "die_id": die_id, "status": {"$in": list(EDITABLE_ITEM_STATUSES)}})
    if existing:
        raise HTTPException(status_code=409,
            detail="Die already on this order — change its quantity instead")

    order_item_id = f"oi_{uuid.uuid4().hex[:8]}"
    item_status = _active_item_status(order.get("order_status"))
    await db.order_items.insert_one({
        "order_item_id": order_item_id, "order_id": order_id,
        "die_id": die_id, "die_name": die["name"], "die_code": die["code"],
        "die_type": die["type"], "die_image_url": die.get("image_url"),
        "quantity": qty, "status": item_status,
    })
    if _is_committing(item_status):
        await db.dies.update_one({"die_id": die_id}, {"$inc": {"reserved_qty": qty}})
        await _maybe_alert_shortage({**die, "die_id": die_id}, order_item_id)
    await _refresh_total_items(order_id)
    await log_activity(user["email"], "add_item", "order", order_id, f"+{qty} x {die['code']}")
    await _log_order_change(order_id, order, user["email"], "staff",
                           [{"action": "add", "qty": qty, "code": die["code"], "name": die["name"]}])
    return {"message": "Item added", "order_item_id": order_item_id}


@router.put("/orders/{order_id}/items/{order_item_id}")
async def update_order_item_qty(order_id: str, order_item_id: str, request: Request):
    """Change a line's quantity; reservation adjusts by the delta (staff, pre-dispatch)."""
    user = await get_current_user(request)
    order = await db.orders.find_one({"order_id": order_id}, {"_id": 0})
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")
    _assert_can_edit_selection(user, order)

    item = await db.order_items.find_one({"order_item_id": order_item_id, "order_id": order_id})
    if not item:
        raise HTTPException(status_code=404, detail="Order item not found")
    if item.get("status") not in EDITABLE_ITEM_STATUSES:
        raise HTTPException(status_code=400, detail=f"Cannot edit a {item.get('status')} item")

    old_qty = int(item.get("quantity", 1) or 1)
    new_qty = max(1, int((await request.json()).get("quantity", 1) or 1))
    delta = new_qty - old_qty
    if delta != 0:
        await db.order_items.update_one({"order_item_id": order_item_id}, {"$set": {"quantity": new_qty}})
        if _is_committing(item.get("status")):
            await db.dies.update_one({"die_id": item["die_id"]}, {"$inc": {"reserved_qty": delta}})
            die = await db.dies.find_one({"die_id": item["die_id"]}, {"_id": 0})
            if die:
                await _maybe_alert_shortage(die, order_item_id)
        await log_activity(user["email"], "update_item_qty", "order", order_id,
                           f"{item.get('die_code','')} -> {new_qty}")
        await _log_order_change(order_id, order, user["email"], "staff",
                               [{"action": "adjust", "code": item.get("die_code"),
                                 "name": item.get("die_name"), "old": old_qty, "new": new_qty}])
    return {"message": "Quantity updated", "quantity": new_qty}


@router.delete("/orders/{order_id}/items/{order_item_id}")
async def remove_order_item(order_id: str, order_item_id: str, request: Request):
    """Remove a die line and release its reservation (staff, pre-dispatch)."""
    user = await get_current_user(request)
    order = await db.orders.find_one({"order_id": order_id}, {"_id": 0})
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")
    _assert_can_edit_selection(user, order)

    item = await db.order_items.find_one({"order_item_id": order_item_id, "order_id": order_id})
    if not item:
        raise HTTPException(status_code=404, detail="Order item not found")
    if item.get("status") not in EDITABLE_ITEM_STATUSES:
        raise HTTPException(status_code=400, detail=f"Cannot remove a {item.get('status')} item")

    if _is_committing(item.get("status")):
        await db.dies.update_one({"die_id": item["die_id"]},
                                 {"$inc": {"reserved_qty": -int(item.get("quantity", 1) or 1)}})
    await db.order_items.update_one({"order_item_id": order_item_id}, {"$set": {"status": "removed"}})
    await _refresh_total_items(order_id)
    await log_activity(user["email"], "remove_item", "order", order_id, f"-{item.get('die_code','')}")
    await _log_order_change(order_id, order, user["email"], "staff",
                           [{"action": "remove", "code": item.get("die_code"), "name": item.get("die_name")}])
    return {"message": "Item removed"}


def build_change_lines(changes):
    """Turn structured order changes into plain, human-readable lines.

    Each change is {action: add|remove|adjust, ...}. Anything else is ignored."""
    lines = []
    for c in changes or []:
        action = c.get("action")
        name = f"{c.get('code', '')} {c.get('name', '')}".strip()
        if action == "add":
            lines.append(f"Added {c.get('qty')} × {name}")
        elif action == "remove":
            lines.append(f"Removed {name}")
        elif action == "adjust":
            lines.append(f"Changed {name} {c.get('old')}→{c.get('new')}")
    return lines


async def _log_order_change(order_id: str, order: dict, by: str, source: str, changes: list):
    """Record a readable change set on the order (change_log + a timeline note).

    source: 'staff' (changed by us) or 'customer' (customer-approved selection)."""
    lines = build_change_lines(changes)
    if not lines:
        return
    now_iso = datetime.now(timezone.utc).isoformat()
    await db.orders.update_one({"order_id": order_id}, {"$push": {"change_log": {
        "at": now_iso, "by": by, "source": source, "lines": lines}}})
    heading = "Changes by us" if source == "staff" else "Customer-approved changes"
    await db.order_timeline.insert_one({
        "timeline_id": f"tl_{uuid.uuid4().hex[:8]}", "order_id": order_id,
        "status": order.get("order_status", "pending"),
        "note": f"{heading}:\n• " + "\n• ".join(lines),
        "updated_by": by, "timestamp": now_iso})


def order_lines_from_selection(items: list) -> list:
    """The catalogue lines that belong on the ORDER: the school's MAIN picks (as per
    the quotation). OPTIONAL extras are outside the quoted price, so they stay on the
    selection for the rep to quote separately; admin-removed lines are gone."""
    return [i for i in (items or [])
            if (i.get("selection_kind") or "main") != "optional" and i.get("status") != "removed_by_admin"]


async def reconcile_order_to_selection(order_id: str, desired: dict, *, actor: str = "system"):
    """Bring an order's *editable* lines in line with a desired {die_id: quantity} set.

    This is the single commit point that makes a customer-approved catalogue change
    real on the order. Reservation follows order_items (the one source of truth), so
    the catalogue-edit path must NOT also touch reserved_qty. Already-shipped lines
    (dispatched / partially_dispatched) are never removed — you cannot un-ship goods;
    such dies are treated as 'already present' so they are not re-added.

    Returns a summary dict {added, removed, adjusted}.
    """
    order = await db.orders.find_one({"order_id": order_id}, {"_id": 0})
    if not order:
        return {"added": 0, "removed": 0, "adjusted": 0}
    item_status = _active_item_status(order.get("order_status"))

    all_items = await db.order_items.find(
        {"order_id": order_id, "status": {"$nin": ["removed", "cancelled", "released"]}}, {"_id": 0}
    ).to_list(1000)
    present_die_ids = {it["die_id"] for it in all_items}
    editable_by_die = {it["die_id"]: it for it in all_items
                       if it.get("status") in EDITABLE_ITEM_STATUSES}

    desired = {d: max(1, int(q or 1)) for d, q in desired.items()}
    added = removed = adjusted = 0
    changes = []  # structured, for a human-readable change list
    now_iso = datetime.now(timezone.utc).isoformat()

    # Remove editable lines no longer desired (release their remaining reservation).
    for die_id, it in editable_by_die.items():
        if die_id not in desired:
            if _is_committing(it.get("status")):
                await db.dies.update_one({"die_id": die_id}, {"$inc": {"reserved_qty": -_remaining_qty(it)}})
            await db.order_items.update_one({"order_item_id": it["order_item_id"]}, {"$set": {"status": "removed"}})
            changes.append({"action": "remove", "code": it.get("die_code"), "name": it.get("die_name")})
            removed += 1

    # Add or adjust desired dies.
    for die_id, qty in desired.items():
        if die_id not in present_die_ids:
            die = await db.dies.find_one({"die_id": die_id}, {"_id": 0})
            if not die:
                continue
            await db.order_items.insert_one({
                "order_item_id": f"oi_{uuid.uuid4().hex[:8]}", "order_id": order_id,
                "die_id": die_id, "die_name": die["name"], "die_code": die["code"],
                "die_type": die["type"], "die_image_url": die.get("image_url"),
                "quantity": qty, "status": item_status,
            })
            if _is_committing(item_status):
                await db.dies.update_one({"die_id": die_id}, {"$inc": {"reserved_qty": qty}})
            changes.append({"action": "add", "qty": qty, "code": die["code"], "name": die["name"]})
            added += 1
        elif die_id in editable_by_die:
            cur = int(editable_by_die[die_id].get("quantity", 1) or 1)
            if qty != cur:
                await db.order_items.update_one(
                    {"order_item_id": editable_by_die[die_id]["order_item_id"]}, {"$set": {"quantity": qty}})
                if _is_committing(editable_by_die[die_id].get("status")):
                    await db.dies.update_one({"die_id": die_id}, {"$inc": {"reserved_qty": qty - cur}})
                changes.append({"action": "adjust", "code": editable_by_die[die_id].get("die_code"),
                                "name": editable_by_die[die_id].get("die_name"), "old": cur, "new": qty})
                adjusted += 1

    if added or removed or adjusted:
        count = await db.order_items.count_documents(
            {"order_id": order_id, "status": {"$in": list(EDITABLE_ITEM_STATUSES)}})
        await db.orders.update_one({"order_id": order_id},
            {"$set": {"total_items": count, "updated_at": now_iso}})
        # Readable, item-by-item record (change_log + timeline note).
        await _log_order_change(order_id, order, actor, "customer", changes)
    return {"added": added, "removed": removed, "adjusted": adjusted}


# ==================== PAYMENTS ====================

@router.post("/orders/{order_id}/payment")
async def record_payment(order_id: str, request: Request):
    user = await get_current_user(request)
    order = await db.orders.find_one({"order_id": order_id}, {"_id": 0})
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")
    body = await request.json()
    amount = float(body.get("amount", 0))
    if amount <= 0:
        raise HTTPException(status_code=400, detail="Amount must be greater than zero")
    payment_id = f"pay_{uuid.uuid4().hex[:12]}"
    payment_doc = {
        "payment_id": payment_id,
        "order_id": order_id,
        "amount": amount,
        "method": body.get("method", "cash"),
        "reference": body.get("reference", ""),
        "notes": body.get("notes", ""),
        "recorded_by": user["email"],
        "payment_date": body.get("payment_date", datetime.now(timezone.utc).strftime("%Y-%m-%d")),
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    await db.payments.insert_one(payment_doc)
    # Recompute from the ledger (incl. the journaled creation advance) and mirror
    # onto BOTH total_paid and payment_received — the fix for balances that read
    # payment_received going stale after a post-creation payment.
    synced = await recompute_and_sync(db, order_id)
    return {**payment_doc, "total_paid": synced["total_paid"], "payment_status": synced["payment_status"]}


@router.get("/orders/{order_id}/payments")
async def get_order_payments(order_id: str, request: Request):
    await get_current_user(request)
    payments = await db.payments.find({"order_id": order_id}, {"_id": 0}).sort("created_at", -1).to_list(None)
    total_paid = sum(p["amount"] for p in payments)
    return {"payments": payments, "total_paid": total_paid}


# ==================== DISPATCHES ====================

@router.post("/dispatches")
async def create_dispatch(request: Request):
    user = await get_current_user(request)
    body = await request.json()
    order_id = body.get("order_id")
    if not order_id:
        raise HTTPException(status_code=400, detail="order_id required")
    order = await db.orders.find_one({"order_id": order_id}, {"_id": 0})
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")
    if order["order_status"] not in ("confirmed", "pending", "partially_dispatched"):
        raise HTTPException(status_code=400, detail=f"Cannot dispatch order in '{order['order_status']}' status")

    items = await db.order_items.find(
        {"order_id": order_id, "status": {"$ne": "removed"}}, {"_id": 0}).to_list(1000)
    allow_credit = bool(body.get("dispatch_on_credit"))
    await _assert_dispatchable(order, items, allow_credit=allow_credit)
    if allow_credit:
        await db.orders.update_one({"order_id": order_id}, {"$set": _credit_stamp(user, body)})

    dispatchable = [it for it in items if it.get("status") in COMMITTING_ITEM_STATUSES and _remaining_qty(it) > 0]
    by_id = {it["order_item_id"]: it for it in dispatchable}

    # Partial dispatch: body.lines = [{order_item_id, quantity}]. Omit lines to ship
    # every remaining unit (full dispatch — preserves old behaviour).
    requested = body.get("lines")
    if requested:
        plan = []
        for ln in requested:
            it = by_id.get(ln.get("order_item_id"))
            if not it:
                continue
            want = max(0, int(ln.get("quantity", 0) or 0))
            ship = min(want, _remaining_qty(it))
            if ship <= 0:
                continue
            stock = int((await db.dies.find_one({"die_id": it["die_id"]}, {"_id": 0, "stock_qty": 1}) or {}).get("stock_qty", 0))
            if ship > stock:
                raise HTTPException(status_code=400,
                    detail=f"Only {stock} in physical stock for {it.get('die_code','')} — reduce dispatch quantity")
            plan.append((it, ship))
    else:
        plan = [(it, _remaining_qty(it)) for it in dispatchable]

    if not plan:
        raise HTTPException(status_code=400, detail="Nothing to dispatch")

    dispatch_id = f"dsp_{uuid.uuid4().hex[:12]}"
    dispatch_count = await db.dispatches.count_documents({})
    dispatch_number = f"DSP-{datetime.now(timezone.utc).year}-{dispatch_count + 1:04d}"
    dispatch_lines = [{
        "order_item_id": it["order_item_id"], "die_id": it["die_id"],
        "die_code": it.get("die_code", ""), "die_name": it.get("die_name", ""),
        "quantity": ship,
    } for it, ship in plan]
    dispatch_doc = {
        "dispatch_id": dispatch_id,
        "dispatch_number": dispatch_number,
        "order_id": order_id,
        "order_number": order.get("order_number", ""),
        "school_name": order.get("school_name", ""),
        "school_id": order.get("school_id", ""),
        "dispatch_date": body.get("dispatch_date", datetime.now(timezone.utc).strftime("%Y-%m-%d")),
        "courier_name": body.get("courier_name", ""),
        "tracking_number": body.get("tracking_number", ""),
        "notes": body.get("notes", ""),
        "lines": dispatch_lines,
        "status": "dispatched",
        "created_by": user["email"],
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    await db.dispatches.insert_one(dispatch_doc)

    for it, ship in plan:
        new_dispatched = int(it.get("dispatched_qty", 0) or 0) + ship
        fully = new_dispatched >= int(it.get("quantity", 1) or 1)
        await db.dies.update_one({"die_id": it["die_id"]}, {
            "$inc": {"stock_qty": -ship, "reserved_qty": -ship}
        })
        await db.order_items.update_one({"order_item_id": it["order_item_id"]}, {"$set": {
            "dispatched_qty": new_dispatched,
            "status": "dispatched" if fully else "partially_dispatched",
        }})

    # Order is fully dispatched only when every live line is fully shipped.
    live = await db.order_items.find(
        {"order_id": order_id, "status": {"$nin": ["removed", "cancelled", "released"]}}, {"_id": 0}).to_list(1000)
    all_done = all(_remaining_qty(it) <= 0 for it in live) if live else True
    order_new_status = "dispatched" if all_done else "partially_dispatched"
    await db.orders.update_one({"order_id": order_id}, {"$set": {
        "order_status": order_new_status,
        "dispatch_date": dispatch_doc["dispatch_date"],
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }})
    shipped_units = sum(ship for _, ship in plan)
    await db.order_timeline.insert_one({
        "timeline_id": f"tl_{uuid.uuid4().hex[:8]}",
        "order_id": order_id,
        "status": order_new_status,
        "note": f"Dispatch {dispatch_number}: {shipped_units} unit(s){'' if all_done else ' (partial)'}. "
                f"{body.get('courier_name', '')} {body.get('tracking_number', '')}".strip(),
        "updated_by": user["email"],
        "timestamp": datetime.now(timezone.utc).isoformat(),
    })

    await db.school_notifications.insert_one({
        "notification_id": f"notif_{uuid.uuid4().hex[:8]}",
        "school_id": order.get("school_id", ""),
        "type": "dispatch",
        "title": "Order Dispatched",
        "message": f"Your order {order.get('order_number', '')} has been dispatched via {body.get('courier_name', 'courier')}.",
        "order_id": order_id,
        "read": False,
        "created_at": datetime.now(timezone.utc).isoformat(),
    })

    return await db.dispatches.find_one({"dispatch_id": dispatch_id}, {"_id": 0})


@router.get("/dispatches")
async def get_dispatches(request: Request):
    user = await get_current_user(request)
    if not sees_all(user, "orders"):
        own_orders = await db.orders.find({"created_by": user["email"]}, {"_id": 0, "order_id": 1}).to_list(10000)
        order_ids = [o["order_id"] for o in own_orders]
        query = {"order_id": {"$in": order_ids}} if order_ids else {"order_id": "__none__"}
    else:
        query = {}
    dispatches = await db.dispatches.find(query, {"_id": 0}).sort("created_at", -1).to_list(5000)
    return dispatches


@router.put("/dispatches/{dispatch_id}/delivered")
async def mark_dispatch_delivered(dispatch_id: str, request: Request):
    user = await get_current_user(request)
    dispatch = await db.dispatches.find_one({"dispatch_id": dispatch_id}, {"_id": 0})
    if not dispatch:
        raise HTTPException(status_code=404, detail="Dispatch not found")
    await db.dispatches.update_one({"dispatch_id": dispatch_id}, {
        "$set": {"status": "delivered", "delivered_at": datetime.now(timezone.utc).isoformat()}
    })
    order_id = dispatch["order_id"]

    # The order is delivered only when every shipment is delivered AND nothing is
    # still owed. Until then, record the partial delivery without closing the order.
    order = await db.orders.find_one({"order_id": order_id}, {"_id": 0}) or {}
    live = await db.order_items.find(
        {"order_id": order_id, "status": {"$nin": ["removed", "cancelled", "released"]}}, {"_id": 0}).to_list(1000)
    fully_dispatched = all(_remaining_qty(it) <= 0 for it in live) if live else True
    other_pending = await db.dispatches.count_documents(
        {"order_id": order_id, "status": {"$ne": "delivered"}, "dispatch_id": {"$ne": dispatch_id}})
    fully_delivered = fully_dispatched and other_pending == 0

    if fully_delivered:
        await db.orders.update_one({"order_id": order_id}, {
            "$set": {"order_status": "delivered", "updated_at": datetime.now(timezone.utc).isoformat()}
        })
        await db.order_items.update_many(
            {"order_id": order_id, "status": {"$nin": ["removed", "cancelled", "released"]}},
            {"$set": {"status": "delivered"}})
    await db.order_timeline.insert_one({
        "timeline_id": f"tl_{uuid.uuid4().hex[:8]}",
        "order_id": order_id,
        "status": "delivered" if fully_delivered else (order.get("order_status") or "partially_dispatched"),
        "note": (f"Delivery confirmed for dispatch {dispatch['dispatch_number']}"
                 + ("" if fully_delivered else " (partial — order still has pending shipments)")),
        "updated_by": user["email"],
        "timestamp": datetime.now(timezone.utc).isoformat(),
    })
    await db.school_notifications.insert_one({
        "notification_id": f"notif_{uuid.uuid4().hex[:8]}",
        "school_id": dispatch.get("school_id", ""),
        "type": "delivered",
        "title": "Order Delivered",
        "message": f"Your order {dispatch.get('order_number', '')} has been delivered.",
        "order_id": order_id,
        "read": False,
        "created_at": datetime.now(timezone.utc).isoformat(),
    })
    return {"message": "Marked as delivered"}


@router.put("/dispatches/{dispatch_id}/tracking")
async def update_dispatch_tracking(dispatch_id: str, request: Request):
    user = await get_current_user(request)
    body = await request.json()
    allowed = {k: body[k] for k in ("tracking_number", "courier_name", "courier_url", "status") if k in body}
    allowed["updated_at"] = datetime.now(timezone.utc).isoformat()
    await db.dispatches.update_one({"dispatch_id": dispatch_id}, {"$set": allowed})
    disp = await db.dispatches.find_one({"dispatch_id": dispatch_id}, {"_id": 0})
    await log_activity(user["email"], "update_tracking", "dispatch", dispatch_id,
                       details=f"{allowed.get('courier_name','')} {allowed.get('tracking_number','')}")
    return disp


@router.get("/dispatches/{dispatch_id}/pdf")
async def dispatch_slip_pdf(dispatch_id: str, request: Request):
    await get_current_user(request)
    dispatch = await db.dispatches.find_one({"dispatch_id": dispatch_id}, {"_id": 0})
    if not dispatch:
        raise HTTPException(status_code=404, detail="Dispatch not found")
    order = await db.orders.find_one({"order_id": dispatch["order_id"]}, {"_id": 0})
    # Prefer the shipment's own lines (what was actually shipped in this dispatch);
    # fall back to all order items for legacy dispatches created before partial support.
    if dispatch.get("lines"):
        items = [{
            "die_code": ln.get("die_code", ""), "die_name": ln.get("die_name", ""),
            "die_type": "", "quantity": ln.get("quantity", 1), "status": "dispatched",
        } for ln in dispatch["lines"]]
    else:
        items = await db.order_items.find({"order_id": dispatch["order_id"]}, {"_id": 0}).to_list(1000)
    company = await db.settings.find_one({"type": "company"}, {"_id": 0}) or {}

    from reportlab.lib.pagesizes import A4
    from reportlab.lib import colors
    from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Spacer, Paragraph
    from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
    from reportlab.lib.units import mm

    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=20*mm, rightMargin=20*mm, topMargin=15*mm, bottomMargin=15*mm)
    styles = getSampleStyleSheet()
    title_style = ParagraphStyle("Title2", parent=styles["Title"], fontSize=16, spaceAfter=6)
    h2 = ParagraphStyle("H2", parent=styles["Heading2"], fontSize=12, spaceAfter=4)
    normal = styles["Normal"]

    elements = []
    elements.append(Paragraph(company.get("company_name", "SmartShape Pro"), title_style))
    elements.append(Paragraph(f"DISPATCH SLIP — {dispatch['dispatch_number']}", h2))
    elements.append(Spacer(1, 4*mm))

    info_data = [
        ["Order:", dispatch.get("order_number", ""), "Date:", dispatch.get("dispatch_date", "")],
        ["School:", dispatch.get("school_name", ""), "Courier:", dispatch.get("courier_name", "")],
        ["Tracking #:", dispatch.get("tracking_number", ""), "Status:", dispatch.get("status", "").upper()],
    ]
    info_table = Table(info_data, colWidths=[70, 180, 70, 180])
    info_table.setStyle(TableStyle([
        ("FONTSIZE", (0, 0), (-1, -1), 9),
        ("FONTNAME", (0, 0), (0, -1), "Helvetica-Bold"),
        ("FONTNAME", (2, 0), (2, -1), "Helvetica-Bold"),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
    ]))
    elements.append(info_table)
    elements.append(Spacer(1, 6*mm))

    item_data = [["#", "Die Code", "Die Name", "Type", "Qty", "Status"]]
    for i, item in enumerate(items, 1):
        item_data.append([
            str(i), item.get("die_code", ""), item.get("die_name", ""),
            item.get("die_type", ""), str(item.get("quantity", 1)), item.get("status", ""),
        ])
    item_table = Table(item_data, colWidths=[25, 80, 150, 70, 40, 80])
    item_table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.Color(0.1, 0.1, 0.18)),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ("FONTSIZE", (0, 0), (-1, -1), 9),
        ("GRID", (0, 0), (-1, -1), 0.5, colors.Color(0.8, 0.8, 0.8)),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.Color(0.96, 0.96, 0.98)]),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
        ("TOPPADDING", (0, 0), (-1, -1), 4),
    ]))
    elements.append(Paragraph("Items", h2))
    elements.append(item_table)
    elements.append(Spacer(1, 8*mm))
    if dispatch.get("notes"):
        elements.append(Paragraph(f"<b>Notes:</b> {dispatch['notes']}", normal))
    elements.append(Spacer(1, 15*mm))
    elements.append(Paragraph("_________________________", normal))
    elements.append(Paragraph("Authorized Signature", normal))

    doc.build(elements)
    buf.seek(0)
    return StreamingResponse(buf, media_type="application/pdf",
                             headers={"Content-Disposition": f"attachment; filename=dispatch_{dispatch['dispatch_number']}.pdf"})


# ==================== HOLDS ====================

@router.get("/holds")
async def get_holds(request: Request):
    user = await get_current_user(request)
    holds = []
    if not sees_all(user, "orders"):
        own_orders = await db.orders.find({"created_by": user["email"]}, {"_id": 0, "order_id": 1}).to_list(10000)
        order_ids = [o["order_id"] for o in own_orders]
        item_query = {"status": "on_hold", "order_id": {"$in": order_ids}} if order_ids else {"status": "on_hold", "order_id": "__none__"}
    else:
        item_query = {"status": "on_hold"}
    items = await db.order_items.find(item_query, {"_id": 0}).to_list(10000)
    for item in items:
        order = await db.orders.find_one({"order_id": item["order_id"]}, {"_id": 0})
        die = await db.dies.find_one({"die_id": item["die_id"]}, {"_id": 0})
        qty = int(item.get("quantity", 1) or 1)
        if die:
            # Availability for everyone EXCEPT this line, so "short" reflects what
            # this line can actually be covered by once others are accounted for.
            avail = await compute_availability(die, exclude_order_item_id=item["order_item_id"])
            available_for_line = avail["available"]
            committed = avail["committed"]
            stock_qty = avail["stock_qty"]
        else:
            available_for_line = committed = stock_qty = 0
        holds.append({
            "order_item_id": item["order_item_id"],
            "order_id": item["order_id"],
            "order_number": order.get("order_number", "") if order else "",
            "school_name": order.get("school_name", "") if order else "",
            "die_id": item["die_id"],
            "die_name": item.get("die_name", ""),
            "die_code": item.get("die_code", ""),
            "die_image_url": (die.get("image_url") if die else None) or item.get("die_image_url"),
            "quantity": qty,
            "hold_date": order.get("created_at", "") if order else "",
            "stock_qty": stock_qty,
            "min_level": die.get("min_level", 0) if die else 0,
            "reserved_qty": die.get("reserved_qty", 0) if die else 0,
            "committed": committed,
            # available shown to the user already accounts for this line's own demand
            "available": available_for_line - qty,
            "short": max(0, qty - available_for_line),
            "status": item.get("status", "on_hold"),
        })
    return holds


@router.post("/holds/bulk-release")
async def bulk_release_holds(request: Request):
    user = await get_current_user(request)
    body = await request.json()
    item_ids = body.get("item_ids", [])
    if not item_ids:
        raise HTTPException(status_code=400, detail="No item IDs provided")
    released = []
    skipped = []
    for order_item_id in item_ids:
        item = await db.order_items.find_one({"order_item_id": order_item_id})
        if not item or item.get("status") != "on_hold":
            skipped.append(order_item_id)
            continue
        await db.dies.update_one({"die_id": item["die_id"]}, {"$inc": {"reserved_qty": -item.get("quantity", 1)}})
        await db.order_items.update_one({"order_item_id": order_item_id}, {"$set": {"status": "released"}})
        released.append(order_item_id)
    return {"released": len(released), "skipped": len(skipped), "released_ids": released}


@router.post("/holds/{order_item_id}/release")
async def release_hold(order_item_id: str, request: Request):
    user = await get_current_user(request)
    item = await db.order_items.find_one({"order_item_id": order_item_id})
    if not item:
        raise HTTPException(status_code=404, detail="Hold item not found")
    if item.get("status") != "on_hold":
        raise HTTPException(status_code=400, detail="Item is not on hold")
    await db.dies.update_one({"die_id": item["die_id"]}, {"$inc": {"reserved_qty": -item.get("quantity", 1)}})
    await db.order_items.update_one({"order_item_id": order_item_id}, {"$set": {"status": "released"}})
    return {"message": "Hold released"}


@router.post("/holds/{order_item_id}/confirm")
async def confirm_hold(order_item_id: str, request: Request):
    user = await get_current_user(request)
    item = await db.order_items.find_one({"order_item_id": order_item_id})
    if not item:
        raise HTTPException(status_code=404, detail="Hold item not found")
    await db.order_items.update_one({"order_item_id": order_item_id}, {"$set": {"status": "confirmed"}})
    return {"message": "Hold confirmed"}


# ==================== STOCK RECONCILIATION ====================

@router.post("/stock/recompute-reservations")
async def recompute_reservations_endpoint(request: Request):
    """Admin/accounts: heal dies.reserved_qty drift by recomputing from live demand.

    Run once after deploying real-quantity reservation to correct legacy data left
    by the old +1-per-die behaviour.
    """
    user = await get_current_user(request)
    require_module(user, "stock_management", "read_write")
    report = await recompute_reservations()
    await log_activity(user["email"], "recompute", "stock", "reservations",
                       f"Recomputed reservations: {report['dies_fixed']}/{report['dies_scanned']} dies corrected")
    return report
