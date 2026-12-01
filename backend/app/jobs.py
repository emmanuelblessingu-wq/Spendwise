"""Background processing: scheduled sync/reconciliation, recurrence detection, notification planning
and delivery. In the prototype this runs in-process every minute; Phase 2 moves it to a managed
scheduler + queue workers (same functions)."""
from __future__ import annotations

import asyncio
from datetime import timedelta

from . import db
from .core import iso, log, utcnow
from .ingest import sync_connection
from .notifications import plan_for_user, process_due, sync_problem_notice
from .recurring import detect_for_user

SYNC_EVERY = timedelta(hours=6)


def run_for_user(user_id: str, force_sync: bool = False) -> dict:
    now = utcnow()
    synced = []
    for c in db.rows("SELECT * FROM bank_connections WHERE user_id=? AND status NOT IN ('disconnected')", (user_id,)):
        due = force_sync or c["last_attempt"] is None or c["last_attempt"] < iso(now - SYNC_EVERY)
        if c["status"] == "syncing" and c["last_attempt"] and c["last_attempt"] < iso(now - timedelta(seconds=90)):
            due = True   # initial history still importing at the provider: check again soon
        if c["provider"] == "upload":
            continue   # updated only when the user uploads a statement
        if c["status"] == "reauth_required" and not force_sync:
            due = False   # needs the user; retrying won't help
        if due:
            res = sync_connection(c["connection_id"])
            synced.append({"connection_id": c["connection_id"], **res})
            if not res.get("ok"):
                sync_problem_notice(user_id, c["connection_id"], c["institution"], res.get("error") or "Sync failed")
    detect_for_user(user_id)
    # Deliver what is already due BEFORE re-planning, so planning never replaces an event that just came due.
    delivered = process_due(user_id)
    plan_for_user(user_id)
    delivered += process_due(user_id)
    return {"synced": synced, "notifications_processed": delivered}


def run_all() -> None:
    for u in db.rows("SELECT user_id FROM users WHERE account_status='active'"):
        try:
            run_for_user(u["user_id"])
        except Exception:
            log.exception("background job failed for a user")


async def loop(interval: float = 60.0) -> None:
    while True:
        try:
            await asyncio.to_thread(run_all)
        except Exception:
            log.exception("job loop error")
        await asyncio.sleep(interval)
