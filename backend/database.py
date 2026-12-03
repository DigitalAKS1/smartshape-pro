from dotenv import load_dotenv
from pathlib import Path

ROOT_DIR = Path(__file__).parent
load_dotenv(ROOT_DIR / '.env')

from motor.motor_asyncio import AsyncIOMotorClient
import asyncio
import os
import time
import logging

# MongoDB connection.
# IMPORTANT: never let a bad/unreachable DB URL crash the whole app on *import* —
# that turns into an endless restart/crash-loop on container hosts (e.g. Railway).
# If the client can't be created (missing env var, or a placeholder/invalid SRV host
# like "cluster.mongodb.net" that fails DNS), we log loudly and leave db = None. The
# app still boots, /api/health reports the problem, and DB-backed requests fail with a
# clear error instead of the process dying over and over.
mongo_url = os.environ.get('MONGO_URL') or os.environ.get('MONGODB_URL')
db_name = os.environ.get('DB_NAME', 'smartshape_prod')
client = None
db = None
read_db = None
_primary_db = None

# ── Read routing ────────────────────────────────────────────────────────────
# A request that only READS (HTTP GET) is served from a replica-set secondary;
# everything else — every write, every POST/PUT/DELETE handler, every background
# job — uses the primary exactly as before. Why: on this cluster the primary hands
# back documents ~100x slower than a secondary (see `read_db` below), and a
# secondary is only ~5 ms behind. Writes issued from inside a GET handler still go
# to the primary (a read preference never redirects a write).
# Switch it off without a deploy of code: set SECONDARY_READS=0 in the backend env.
import contextvars
_secondary_reads = contextvars.ContextVar("secondary_reads", default=False)
SECONDARY_READS_ENABLED = os.environ.get("SECONDARY_READS", "1") != "0"
# GET paths that must still read their own just-written data from the primary.
_PRIMARY_ONLY_PREFIXES = ("/api/auth/", "/api/health")


class _RoutedDB:
    """Stands in for the Motor database. Attribute / item access is forwarded to
    the primary handle, or to its secondary-reading twin while the current
    request is marked read-only."""
    __slots__ = ()

    @staticmethod
    def _handle():
        return read_db if (_secondary_reads.get() and read_db is not None) else _primary_db

    def __getattr__(self, name):
        return getattr(self._handle(), name)

    def __getitem__(self, name):
        return self._handle()[name]

    def __repr__(self):
        return f"<RoutedDB secondary={_secondary_reads.get()}>"


class SecondaryReadsMiddleware:
    """Pure ASGI middleware: marks GET requests so their reads use a secondary."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if (SECONDARY_READS_ENABLED and scope.get("type") == "http" and scope.get("method") == "GET"
                and not str(scope.get("path", "")).startswith(_PRIMARY_ONLY_PREFIXES)):
            token = _secondary_reads.set(True)
            try:
                await self.app(scope, receive, send)
            finally:
                _secondary_reads.reset(token)
        else:
            await self.app(scope, receive, send)
db_init_error = None
try:
    if not mongo_url:
        raise RuntimeError("MONGO_URL (or MONGODB_URL) environment variable is not set")
    # serverSelectionTimeoutMS keeps real outages from hanging requests for ~30s.
    client = AsyncIOMotorClient(mongo_url, serverSelectionTimeoutMS=5000)
    db = client[db_name]
    # Same connection pool, but reads go to a replica-set SECONDARY. Measured on
    # prod 2026-12-03: the primary returned documents at ~12 ms EACH (schools list
    # 17 s, contacts 12 s) while a secondary served the same query in 0.1 s, and
    # was only ~5 ms behind a write. Use it for big read-only LIST endpoints via
    # reader(db); every write and every read-then-write stays on `db`.
    from pymongo import ReadPreference
    read_db = client.get_database(db_name, read_preference=ReadPreference.SECONDARY_PREFERRED)
    _primary_db = db
    db = _RoutedDB()          # same object for every module that does `from database import db`
except Exception as e:
    db_init_error = str(e)
    logging.error(
        "DATABASE NOT INITIALISED — backend started but cannot use MongoDB. "
        "Check the MONGO_URL/DB_NAME environment variables on this host "
        "(a placeholder host such as 'cluster.mongodb.net' will fail DNS). Error: %s",
        str(e)[:300])


def reader(handle):
    """The secondary-reading twin of the real `db` for heavy read-only lists.
    A route passes its module-level `db`; when that has been swapped (tests use
    mongomock) or no twin exists, the same handle comes straight back."""
    return read_db if (handle is db and read_db is not None) else handle


async def _i(coro):
    """Create one index, but never let a failure (e.g. a unique index over
    pre-existing duplicate data) crash app startup. Logs and continues."""
    try:
        await coro
    except Exception as e:  # DuplicateKeyError, IndexOptionsConflict, etc.
        logging.warning("index skipped: %s", str(e)[:180])


# Retry bounds for _wait_for_db_ready(). Reasoning:
#   - _WAIT_TIMEOUT_S = 20s: the client is built with serverSelectionTimeoutMS=5000,
#     so a single failed ping can itself take up to ~5s to raise. Cold-start Atlas
#     handshakes (SRV DNS resolution + TLS) observed in production resolved on the
#     very next attempt after the first timeout — i.e. within roughly one 5s window.
#     20s gives ~4x headroom over that observed worst case (a handful of attempts)
#     while still bounding the extra boot time to a low number of seconds, not
#     minutes, so a genuinely dead database doesn't stall the container health check.
#   - _WAIT_INTERVAL_S = 1.0s: the delay *between* attempts, on top of whatever the
#     attempt itself blocked for. Long enough that we aren't hammering Atlas with
#     reconnect attempts while it's cold; short enough that a connection which
#     becomes ready mid-wait is picked up almost immediately rather than adding
#     noticeable extra latency.
_WAIT_TIMEOUT_S = 20.0
_WAIT_INTERVAL_S = 1.0


async def _wait_for_db_ready(target_db, timeout_s: float = _WAIT_TIMEOUT_S,
                              interval_s: float = _WAIT_INTERVAL_S) -> None:
    """Block briefly until the Mongo connection is warm, before any startup work runs.

    Atlas connections are cold at container start — SRV DNS resolution plus TLS
    handshake routinely exceeds the 5s serverSelectionTimeoutMS the client is built
    with (see the comment above `client = AsyncIOMotorClient(...)`). That means the
    FIRST database operation issued after boot can raise ServerSelectionTimeoutError
    while every later one succeeds instantly once the connection is warm.

    Every step downstream of this call (index creation via _i(), the
    field-definition seed, the mail-touch backfill) is individually wrapped in a
    non-fatal try/except, so that first failure is SILENT — it just quietly skips
    real work. That silently broke the field-definition seed in production: the
    import column aliases (phone/source/notes -> internal keys) never got (re)seeded,
    so those CSV columns were dropped on every import until someone noticed and ran
    the seed by hand.

    This waits the cold start out with a short, bounded, non-fatal retry loop
    instead of letting the first real operation eat the failure. It must NEVER
    raise: on genuine unreachability it logs an error and returns anyway, exactly
    like the downstream guards it's protecting — a degraded boot (indexes/seed
    skipped, same as today) is safer than a hung or crashed one.
    """
    if target_db is None:
        return
    start = time.monotonic()
    attempt = 0
    while True:
        attempt += 1
        try:
            await target_db.command("ping")
        except Exception as e:
            elapsed = time.monotonic() - start
            if elapsed >= timeout_s:
                logging.error(
                    "Database still unreachable after %.1fs (%d attempts) — "
                    "proceeding with startup anyway; index creation, the "
                    "field-definition seed and backfills will run against a "
                    "cold/down connection and may silently no-op (existing "
                    "non-fatal guards apply). Last error: %s",
                    elapsed, attempt, str(e)[:200])
                return
            await asyncio.sleep(interval_s)
            continue
        else:
            elapsed = time.monotonic() - start
            if attempt > 1:
                logging.info(
                    "Database connection ready after %.1fs (%d attempts)",
                    elapsed, attempt)
            return


async def ensure_wa_indexes(target_db):
    """WhatsApp collections (spec 2026-09-24, W1). All via _i(): an index that cannot be built
    over existing data logs and moves on instead of crashing startup."""
    # D9: one row per (instance, provider message id). PARTIAL: queued/skipped/failed rows have
    # no provider id yet, and a plain unique index would reject the second such row.
    await _i(target_db.wa_messages.create_index(
        [("instance_name", 1), ("provider_msg_id", 1)], unique=True,
        partialFilterExpression={"provider_msg_id": {"$type": "string"}}, background=True))
    await _i(target_db.wa_messages.create_index("message_id", unique=True, background=True))
    await _i(target_db.wa_messages.create_index([("chat_id", 1), ("created_at", -1)], background=True))
    await _i(target_db.wa_messages.create_index([("contact_id", 1), ("created_at", -1)], background=True))
    await _i(target_db.wa_messages.create_index([("school_id", 1), ("created_at", -1)], background=True))
    await _i(target_db.wa_messages.create_index(     # queue drainer claim (due, oldest first)
        [("status", 1), ("instance_name", 1), ("send_after", 1), ("created_at", 1)], background=True))
    await _i(target_db.wa_messages.create_index(     # stale-`sending` sweeper
        [("status", 1), ("sending_at", 1)], background=True))
    await _i(target_db.wa_messages.create_index(     # one marketing message per contact per number per day
        [("instance_name", 1), ("to_jid", 1), ("sent_day", 1)], background=True))
    await _i(target_db.wa_chats.create_index([("instance_name", 1), ("last_message_at", -1)], background=True))
    await _i(target_db.wa_chats.create_index("contact_id", background=True))
    # W2 inbox: one chat per (instance, remote jid); the inbox lists by status, newest first;
    # filters by assignee / school / lead.
    await _i(target_db.wa_chats.create_index("chat_id", unique=True, background=True))
    await _i(target_db.wa_chats.create_index([("status", 1), ("last_message_at", -1)], background=True))
    await _i(target_db.wa_chats.create_index("assignee_email", background=True))
    await _i(target_db.wa_chats.create_index("school_id", background=True))
    await _i(target_db.wa_chats.create_index("lead_id", background=True))
    # W2 back-fill of the raw stub: unprocessed events, oldest first.
    await _i(target_db.wa_events_raw.create_index([("processed", 1), ("received_at", 1)], background=True))
    await _i(target_db.wa_send_ledger.create_index([("instance_name", 1), ("day", 1)], unique=True, background=True))
    await _i(target_db.wa_instances.create_index("instance_name", unique=True, background=True))
    await _i(target_db.wa_instances.create_index("owner_email", background=True))
    await _i(target_db.wa_instances.create_index("phone_e164", background=True))
    await _i(target_db.wa_number_cache.create_index("phone_e164", unique=True, background=True))
    await _i(target_db.wa_opt_outs.create_index("phone_e164", background=True))
    # Lookup masters (Phase 1): one row per (list, value) — makes concurrent first-read seeding safe.
    await _i(target_db.lookup_values.create_index([("list_key", 1), ("value", 1)], unique=True, background=True))
    await _i(target_db.schools.create_index("school_category", background=True))
    # Catalogue Master (Phase 3-3): share links + per-catalogue counts.
    await _i(target_db.catalogue_shares.create_index("token", unique=True, background=True))
    await _i(target_db.catalogue_shares.create_index("catalogue_id", background=True))
    # Quotation requests (Phase 3-2): newest first per status.
    await _i(target_db.quotation_requests.create_index([("status", 1), ("created_at", -1)], background=True))
    await _i(target_db.quotation_requests.create_index("request_id", unique=True, background=True))
    # Past purchases (Phase 2): per-school history + re-upload dedupe.
    await _i(target_db.past_purchases.create_index([("school_id", 1), ("purchase_date", -1)], background=True))
    # Unique among live records, so two simultaneous saves/imports can't double an
    # order, while a soft-deleted one can still be re-added.
    await _i(target_db.past_purchases.create_index(
        "dedupe_key", unique=True, name="dedupe_key_live_unique",
        partialFilterExpression={"is_deleted": False}, background=True))
    await _i(target_db.wa_events_raw.create_index([("instance_name", 1), ("received_at", -1)], background=True))
    # TTLs need a real datetime field. Raw inbound events are kept 30 days (W2 back-fills from
    # them); a receipt parked for a row still `sending` is useless after a day.
    await _i(target_db.wa_events_raw.create_index("received_at", expireAfterSeconds=30 * 86400, background=True))
    await _i(target_db.wa_receipts_pending.create_index("at", expireAfterSeconds=86400, background=True))
    await _i(target_db.wa_receipts_pending.create_index([("instance_name", 1), ("provider_msg_id", 1)],
                                                        background=True))


async def connect_db():
    """Called on startup — creates indexes (best-effort) and verifies connection.

    Every index is created independently and non-fatally: a single bad index
    (such as a unique constraint over existing duplicate values) must NEVER abort
    startup, or the container fails its health check and the deploy is rejected.
    """
    if db is None:
        logging.error("connect_db skipped — database not initialised (%s)", db_init_error)
        return

    # Wait for a cold Atlas connection to warm up before doing any real work
    # below — see _wait_for_db_ready()'s docstring for why this matters and
    # reasoning for the bounds. Never raises; a genuinely dead DB just falls
    # through to the existing non-fatal guards on every step below.
    await _wait_for_db_ready(db)

    # ── Unique constraints ──────────────────────────────────────────────────
    await _i(db.users.create_index("email", unique=True))
    await _i(db.dies.create_index("code", unique=True))
    await _i(db.contacts.create_index("contact_id", unique=True))
    await _i(db.contacts.create_index("phone", background=True))   # dedup checks
    await _i(db.contacts.create_index("phone_norm", background=True))  # normalized dedup (P2.2)

    # ── Forms builder ────────────────────────────────────────────────────────
    await _i(db.forms.create_index("form_id", unique=True))
    await _i(db.forms.create_index("public_token", unique=True))
    # Custom link slug — unique only among forms that set one (sparse/partial).
    await _i(db.forms.create_index(
        "slug", unique=True,
        partialFilterExpression={"slug": {"$type": "string"}}, background=True))
    await _i(db.form_responses.create_index("response_id", unique=True))
    await _i(db.form_responses.create_index(
        [("form_id", 1), ("submitted_at", -1)], background=True))

    # ── Auth / session ──────────────────────────────────────────────────────
    await db.login_attempts.create_index("identifier")
    await db.user_sessions.create_index([("user_id", 1), ("expires_at", 1)], background=True)
    await db.login_logs.create_index([("user_email", 1), ("login_time", -1)], background=True)
    await db.trusted_devices.create_index("user_email", background=True)
    await db.push_subscriptions.create_index("email", background=True)

    # ── Schools ─────────────────────────────────────────────────────────────
    # UNIQUE on school_id (D3). Non-fatal via _i(): on a DB that still has
    # DUPLICATE school_id values (or an older NON-unique school_id index), this
    # raises DuplicateKeyError / IndexOptionsConflict, which _i swallows so
    # startup never crashes — the unique index simply isn't created yet.
    # To land it cleanly: run /crm/maintenance/integrity-detect, dedup the
    # reported duplicate school_id values, drop any old non-unique school_id
    # index, then restart. NO auto-dedup here (never delete rows on startup).
    await _i(db.schools.create_index("school_id", unique=True, background=True))
    await db.schools.create_index([("school_name", 1), ("is_deleted", 1)], background=True)
    await db.schools.create_index("is_deleted", background=True)
    await _i(db.schools.create_index("phone_norm", background=True))  # normalized dedup (P2.2)

    # ── Contacts ────────────────────────────────────────────────────────────
    await db.contacts.create_index([("school_id", 1), ("is_deleted", 1)], background=True)
    await db.contacts.create_index([("assigned_to", 1), ("is_deleted", 1)], background=True)
    await db.contacts.create_index("is_deleted", background=True)
    await db.contacts.create_index("lead_id", background=True)

    # ── Leads ───────────────────────────────────────────────────────────────
    # UNIQUE on lead_id (D3). Non-fatal via _i(): pre-existing duplicate lead_id
    # values make this a no-op (DuplicateKeyError swallowed) rather than crashing
    # startup. Dedup via integrity-detect BEFORE relying on the constraint.
    await _i(db.leads.create_index("lead_id", unique=True, background=True))
    await db.leads.create_index([("school_id", 1), ("is_deleted", 1)], background=True)
    await db.leads.create_index([("assigned_to", 1), ("is_deleted", 1)], background=True)
    await db.leads.create_index([("stage", 1), ("is_deleted", 1)], background=True)
    await db.leads.create_index("is_deleted", background=True)
    await db.leads.create_index("created_at", background=True)
    await db.leads.create_index("converted_from_contact", background=True)
    await db.leads.create_index("referred_by_contact_id", background=True)
    await _i(db.leads.create_index("phone_norm", background=True))  # normalized dedup (P2.2)
    # lead.contact_id is the canonical contact link — the drip duplicate guard
    # (same person never twice, D5/R3) looks leads up by it.
    await _i(db.leads.create_index("contact_id", background=True))

    # ── CRM child collections ───────────────────────────────────────────────
    await db.followups.create_index([("lead_id", 1), ("status", 1)], background=True)
    await db.followups.create_index([("assigned_to", 1), ("followup_date", 1)], background=True)
    await db.call_notes.create_index([("lead_id", 1), ("created_at", -1)], background=True)
    await db.tasks.create_index([("lead_id", 1), ("status", 1)], background=True)
    await db.tasks.create_index([("assigned_to", 1), ("due_date", 1)], background=True)
    await db.physical_dispatches.create_index("lead_id", background=True)

    # ── Quotations ──────────────────────────────────────────────────────────
    await db.quotations.create_index([("school_id", 1), ("created_at", -1)], background=True)
    await db.quotations.create_index([("lead_id", 1), ("created_at", -1)], background=True)
    await db.quotations.create_index([("quotation_status", 1), ("created_at", -1)], background=True)
    await db.quotations.create_index("quote_number", background=True)
    await db.catalogue_selections.create_index("quotation_id", background=True)
    await db.catalogue_selection_items.create_index("catalogue_selection_id", background=True)
    await db.quotation_edit_history.create_index([("quotation_id", 1), ("edited_at", -1)], background=True)

    # ── Orders ──────────────────────────────────────────────────────────────
    await _i(db.orders.create_index([("quotation_id", 1)], unique=True, background=True))
    await db.orders.create_index([("school_id", 1), ("order_status", 1)], background=True)
    await db.orders.create_index([("lead_id", 1)], background=True)
    await db.orders.create_index("order_number", background=True)
    await db.order_items.create_index([("order_id", 1)], background=True)
    await db.order_timeline.create_index([("order_id", 1), ("timestamp", -1)], background=True)
    await db.payments.create_index([("order_id", 1), ("payment_date", -1)], background=True)
    await db.dispatches.create_index([("order_id", 1)], background=True)
    await db.dispatches.create_index([("school_id", 1), ("dispatch_date", -1)], background=True)

    # ── Inventory ───────────────────────────────────────────────────────────
    await db.stock_movements.create_index([("die_id", 1), ("movement_date", -1)], background=True)
    await _i(db.sales_person_stock.create_index(
        [("sales_person_id", 1), ("die_id", 1)], unique=True, background=True
    ))

    # ── Marketing ───────────────────────────────────────────────────────────
    await db.whatsapp_campaigns.create_index([("status", 1), ("created_at", -1)], background=True)
    await db.whatsapp_scheduled.create_index([("campaign_id", 1), ("status", 1)], background=True)
    await db.whatsapp_scheduled.create_index([("phone", 1), ("status", 1)], background=True)
    await db.email_campaigns.create_index([("status", 1), ("created_at", -1)], background=True)
    await db.email_scheduled.create_index([("campaign_id", 1), ("status", 1)], background=True)
    # Sequence names are deduped case-insensitively on create (D7). Deliberately
    # NOT unique: legacy rows written before `name_lower` existed, and the seeder's
    # historical system twin, would make a unique index fail at startup.
    await _i(db.drip_sequences.create_index("name_lower", background=True))
    await db.drip_enrollments.create_index([("lead_id", 1), ("status", 1)], background=True)
    await db.drip_enrollments.create_index([("sequence_id", 1), ("status", 1)], background=True)
    await db.drip_enrollments.create_index("next_step_at", background=True)
    # An enrolment can key a contact instead of a lead (D5); a contact-only one
    # reaches its school through `school_id`. Guarded: never crash startup.
    await _i(db.drip_enrollments.create_index([("contact_id", 1), ("status", 1)], background=True))
    await _i(db.drip_enrollments.create_index([("school_id", 1), ("status", 1)], background=True))
    # To-post queue (B): the cross-run "everything owed to the post office" scan.
    await _i(db.mail_touches.create_index([("verify_status", 1), ("planned_date", 1)],
                                          background=True))
    await _i(db.mail_touches.create_index("touch_id", background=True))
    await _i(db.mail_touches.create_index([("sequence_id", 1), ("step_number", 1)],
                                          background=True))
    # D4: the dispatch -> touch back-link, read on every dispatch list.
    await _i(db.physical_dispatches.create_index("touch_id", background=True))
    # The exact join key the backfill migration (and any re-link) uses.
    await _i(db.physical_dispatches.create_index([("enrollment_id", 1), ("step_number", 1)],
                                                 background=True))
    # D3: the one shared Materials catalogue. `piece_type` is what a drip step's
    # `material_type` and a run/touch's `piece_type` store, and it is what the
    # idempotent seed matches on, so it is the lookup that matters.
    await _i(db.mail_materials.create_index("material_id", unique=True, background=True))
    await _i(db.mail_materials.create_index("piece_type", background=True))
    await db.greeting_logs.create_index([("contact_id", 1), ("sent_at", -1)], background=True)
    await db.greeting_logs.create_index([("phone", 1), ("year", 1)], background=True)
    await db.whatsapp_logs.create_index([("lead_id", 1), ("sent_at", -1)], background=True)

    # ── Field sales ─────────────────────────────────────────────────────────
    await db.visit_plans.create_index([("school_id", 1), ("visit_date", 1)], background=True)
    await db.visit_plans.create_index([("assigned_to", 1), ("visit_date", 1)], background=True)

    # ── HR / Payroll ────────────────────────────────────────────────────────
    await db.leaves.create_index([("user_email", 1), ("from_date", -1)], background=True)
    await db.leaves.create_index([("status", 1), ("from_date", 1)], background=True)

    # ── Training & Support ──────────────────────────────────────────────────
    await db.training_sessions.create_index("date", background=True)
    await db.session_registrations.create_index("session_id", background=True)
    await db.support_tickets.create_index([("status", 1), ("created_at", -1)], background=True)

    # ── Activity / Audit ────────────────────────────────────────────────────
    await db.activity_logs.create_index([("entity_type", 1), ("entity_id", 1), ("created_at", -1)], background=True)
    await db.activity_logs.create_index("created_at", background=True)

    # ── FMS ─────────────────────────────────────────────────────────────────
    await db.fms_stage_logs.create_index([("flow_id", 1), ("at", 1)], background=True)
    await db.fms_stages.create_index([("status", 1), ("plan_done", 1)], background=True)
    await db.fms_notifications.create_index([("stage_id", 1), ("kind", 1), ("channel", 1)], background=True)

    # ── Customer portal ─────────────────────────────────────────────────────
    await db.school_notifications.create_index([("school_id", 1), ("read", 1)], background=True)
    await db.customer_accounts.create_index("catalogue_token", background=True)

    # ── Procurement ─────────────────────────────────────────────────────────
    await db.vendors.create_index("name", background=True)
    await db.vendors.create_index("is_active", background=True)
    await db.vendor_items.create_index([("vendor_id", 1)], background=True)
    await db.vendor_items.create_index([("item_ref.id", 1)], background=True)
    await _i(db.vendor_items.create_index(
        [("vendor_id", 1), ("item_ref.source", 1), ("item_ref.id", 1)],
        unique=True, background=True))
    await db.purchase_items.create_index("name", background=True)
    await db.requisitions.create_index([("status", 1), ("created_at", -1)], background=True)
    await db.purchase_orders.create_index([("status", 1), ("created_at", -1)], background=True)
    await db.purchase_orders.create_index("vendor_id", background=True)
    await db.purchase_orders.create_index("requisition_id", background=True)
    await db.goods_receipts.create_index("po_id", background=True)
    await db.goods_receipts.create_index([("status", 1), ("created_at", -1)], background=True)
    await db.procurement_stage_logs.create_index([("doc_type", 1), ("doc_id", 1), ("at", 1)], background=True)
    await db.challans.create_index([("type", 1), ("status", 1), ("created_at", -1)], background=True)

    # ── Certificates ─────────────────────────────────────────────────────────
    await db.cert_templates.create_index("is_active", background=True)
    await db.cert_batches.create_index([("created_at", -1)], background=True)
    await db.cert_items.create_index([("batch_id", 1), ("gen_status", 1)], background=True)

    # ── FMS action logs ───────────────────────────────────────────────────────
    # Idempotency is enforced by a deterministic _id (stage:action:event) in the
    # dispatcher, not this index; this index just serves the per-flow audit query.
    await db.fms_action_logs.create_index([("flow_id", 1), ("at", 1)], background=True)

    # ── Field-definition registry indexes (Import Center) ────────────────────
    await _i(db.field_definitions.create_index([("entity", 1), ("is_active", 1)], background=True))
    await _i(db.field_definitions.create_index([("key", 1)], unique=True, background=True))

    # ── Engagement ledger (Engagement OS, Phase 0) ───────────────────────────
    # Per-account lookups by school/lead/contact, newest-first, plus an
    # idempotency guard on dedup_key (sparse: only events that set one).
    await _i(db.engagement_events.create_index([("school_id", 1), ("at", -1)], background=True))
    await _i(db.engagement_events.create_index([("lead_id", 1), ("at", -1)], background=True))
    await _i(db.engagement_events.create_index([("contact_id", 1), ("at", -1)], background=True))
    await _i(db.engagement_events.create_index("dedup_key", unique=True, sparse=True, background=True))

    # ── WhatsApp team numbers (spec 2026-09-24, W1) ───────────────────────────
    await ensure_wa_indexes(db)

    logging.info("Database indexes created/verified (%d collections indexed)", 32)

    # ── Field-definition master seed (28 importable fields) ──────────────────
    try:
        from field_registry import seed_field_definitions as _seed_fields
        await _seed_fields(db)
    except Exception as e:            # never let a seed/reconcile break startup
        # Loud on purpose: a skipped seed leaves import column aliases (e.g.
        # phone/source/notes -> internal keys) stale or missing, which makes
        # CSV/Excel imports SILENTLY DROP those columns on every import from now
        # until this seed is re-run — see field_registry.seed_field_definitions().
        # Re-run manually with: python -c "import asyncio, database as d, \
        # field_registry as fr; asyncio.run(fr.seed_field_definitions(d.db))"
        logging.error(
            "field_definitions seed FAILED — import column aliases "
            "(phone/source/notes/etc -> internal keys) are now stale or missing. "
            "CSV/Excel imports will SILENTLY DROP those columns until this seed "
            "is re-run. Error: %s", str(e)[:180])

    # ── Offline-mail touch lifecycle backfill ────────────────────────────────
    try:
        res = await backfill_mail_touch_lifecycle(db)
        if res["updated"]:
            logging.info("mail-touch lifecycle backfilled on %d touch(es)", res["updated"])
    except Exception as e:            # never let a backfill break startup
        logging.warning("mail-touch backfill skipped: %s", str(e)[:180])


async def backfill_mail_touch_lifecycle(target_db) -> dict:
    """Give every pre-lifecycle mail touch a planned date and a verify status.

    A touch on a run that was already marked 'posted' backfills as SENT — the old
    UI stamped the whole run at once, and treating that history as 'pending' would
    make every past campaign read as never-posted and collapse the ROI numbers.
    Idempotent: only touches missing the fields are written, so it is safe on every
    boot and safe to re-run by hand.
    """
    scanned = updated = 0
    runs = {}
    cursor = target_db.mail_touches.find({"verify_status": {"$exists": False}}, {"_id": 0})
    async for t in cursor:
        scanned += 1
        rid = t.get("run_id", "")
        if rid not in runs:
            runs[rid] = await target_db.mail_runs.find_one(
                {"run_id": rid}, {"_id": 0, "status": 1, "send_date": 1, "created_at": 1}) or {}
        run = runs[rid]
        planned = str(run.get("send_date") or "").strip() or str(run.get("created_at") or "")[:10]
        was_posted = run.get("status") in ("posted", "closed") or bool(t.get("posted_at"))
        res = await target_db.mail_touches.update_one({"touch_id": t["touch_id"]}, {"$set": {
            "planned_date": planned,
            "verify_status": "sent" if was_posted else "pending",
            "printed_at": t.get("printed_at"),
            "print_batch_id": t.get("print_batch_id", ""),
            "replan_count": int(t.get("replan_count", 0) or 0),
            "source": t.get("source", "manual"),
        }})
        updated += res.modified_count
    return {"scanned": scanned, "updated": updated}


async def close_db():
    """Called on shutdown — closes the Motor client."""
    if client is not None:
        client.close()
        logging.info("Database connection closed")
