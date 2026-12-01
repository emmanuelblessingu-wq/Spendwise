"""Transaction ingestion & reconciliation (US-02, EC-03/04/05/21, SEC-07/09)."""
from __future__ import annotations

from datetime import date, timedelta

from . import db
from .categorize import categorize, kind_for, normalize_merchant
from .core import audit, decrypt_secret, iso, log, new_id, utcnow
from . import provider as providers
from .provider import SyncError, provider

REQUIRED = {"transaction_id": str, "account_id": str, "name": str, "date": str}


def _validate(t: dict) -> str | None:
    """Return a reason if the provider payload is malformed (SEC-09)."""
    if not isinstance(t, dict):
        return "not an object"
    for k, typ in REQUIRED.items():
        if not isinstance(t.get(k), typ) or not t.get(k):
            return f"missing/invalid {k}"
    amt = t.get("amount")
    if not isinstance(amt, (int, float)) or isinstance(amt, bool) or amt != amt or abs(amt) > 1e7:
        return "missing/invalid amount"
    try:
        date.fromisoformat(t["date"])
    except ValueError:
        return "invalid date"
    cur = t.get("iso_currency_code") or "USD"
    if not isinstance(cur, str) or len(cur) != 3:
        return "invalid currency"
    return None


def user_rules(user_id: str) -> dict[str, str]:
    return {r["merchant"].lower(): r["category"]
            for r in db.rows("SELECT merchant, category FROM category_rules WHERE user_id=?", (user_id,))}


def _upsert(conn, user_id: str, account: dict, t: dict, rules: dict[str, str]) -> None:
    merchant = normalize_merchant(t["name"], t.get("merchant_name"))
    amount = round(float(t["amount"]), 2)
    category, kind, source = categorize(t["name"], merchant, amount, account["account_type"], t.get("category"), rules)
    now = iso(utcnow())
    existing = conn.execute(
        "SELECT transaction_id, category_source, category FROM transactions WHERE account_id=? AND provider_transaction_id=?",
        (account["account_id"], t["transaction_id"])).fetchone()
    if existing and existing["category_source"] == "user":   # never overwrite a user's correction
        category, kind, source = existing["category"], kind_for(existing["category"], amount), "user"
    status = "pending" if t.get("pending") else "posted"
    if existing:
        conn.execute(
            """UPDATE transactions SET amount=?, currency=?, description=?, merchant=?, category=?, kind=?,
               category_source=?, date=?, status=?, pending_transaction_id=?, updated_at=? WHERE transaction_id=?""",
            (amount, t.get("iso_currency_code") or "USD", t["name"], merchant, category, kind, source, t["date"],
             status, t.get("pending_transaction_id"), now, existing["transaction_id"]))
    else:
        conn.execute(
            """INSERT INTO transactions (transaction_id, user_id, account_id, provider_transaction_id,
               pending_transaction_id, amount, currency, description, merchant, category, kind, category_source,
               date, status, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (new_id("txn"), user_id, account["account_id"], t["transaction_id"], t.get("pending_transaction_id"),
             amount, t.get("iso_currency_code") or "USD", t["name"], merchant, category, kind, source, t["date"],
             status, now))
    # Pending -> posted: drop the pending copy so it is never counted twice (EC-04, TC-09).
    if status == "posted" and t.get("pending_transaction_id"):
        conn.execute("DELETE FROM transactions WHERE account_id=? AND provider_transaction_id=?",
                     (account["account_id"], t["pending_transaction_id"]))


def sync_connection(connection_id: str) -> dict:
    c = db.row("SELECT * FROM bank_connections WHERE connection_id=?", (connection_id,))
    if not c or c["status"] == "disconnected":
        return {"ok": False, "error": "not connected"}
    if c["provider"] == "upload":
        return {"ok": True, "added": 0, "modified": 0, "removed": 0, "quarantined": 0, "upload": True}
    secret = db.row("SELECT token_ciphertext FROM provider_secrets WHERE connection_id=?", (connection_id,))
    now = utcnow()
    db.get_conn().execute("UPDATE bank_connections SET last_attempt=?, status='syncing' WHERE connection_id=?",
                          (iso(now), connection_id))
    try:
        if not secret:
            raise SyncError("NO_TOKEN", "Access was revoked. Reconnect this account.")
        prov = providers.get(c["provider"]) or provider
        result = prov.sync(decrypt_secret(secret["token_ciphertext"]), c["sync_cursor"], now)
    except SyncError as e:
        status = "reauth_required" if e.code in ("ITEM_LOGIN_REQUIRED", "NO_TOKEN", "ITEM_REVOKED") else "error"
        db.get_conn().execute("UPDATE bank_connections SET status=?, error_message=? WHERE connection_id=?",
                              (status, e.message, connection_id))
        log.warning("sync failed for %s: %s", connection_id, e.code)
        return {"ok": False, "error": e.message, "status": status}

    accounts = {a["provider_account_id"]: a for a in
                db.rows("SELECT * FROM financial_accounts WHERE connection_id=?", (connection_id,))}
    rules = user_rules(c["user_id"])
    added = modified = quarantined = 0
    with db.tx() as conn:
        for kind_list, label in ((result.added, "added"), (result.modified, "modified")):
            for t in kind_list:
                reason = _validate(t)
                acct = accounts.get(t.get("account_id")) if isinstance(t, dict) else None
                if reason is None and acct is None:
                    reason = "unknown account"
                if reason:
                    conn.execute("INSERT INTO quarantined_payloads (connection_id, reason, received_at) VALUES (?,?,?)",
                                 (connection_id, reason, iso(now)))
                    quarantined += 1
                    continue
                _upsert(conn, c["user_id"], acct, t, rules)
                if label == "added":
                    added += 1
                else:
                    modified += 1
        for tid in result.removed:
            conn.execute("""DELETE FROM transactions WHERE provider_transaction_id=? AND account_id IN
                            (SELECT account_id FROM financial_accounts WHERE connection_id=?)""", (tid, connection_id))
        if result.not_ready and not (result.added or result.modified):
            # Plaid is still pulling history right after linking: keep the cursor, check again in a minute or two.
            conn.execute("""UPDATE bank_connections SET status='syncing', error_message=?, sync_cursor=COALESCE(NULLIF(?, ''), sync_cursor)
                            WHERE connection_id=?""",
                         ("Your bank is still sending your transaction history. This usually takes a minute or two.",
                          result.next_cursor, connection_id))
        else:
            conn.execute("""UPDATE bank_connections SET status='active', error_message=NULL, last_sync=?, sync_cursor=?,
                            history_start=COALESCE(history_start, ?) WHERE connection_id=?""",
                         (iso(now), result.next_cursor,
                          result.history_start or min((t["date"] for t in result.added if isinstance(t, dict) and t.get("date")), default=None),
                          connection_id))
    reconcile_transfers(c["user_id"])
    return {"ok": True, "added": added, "modified": modified, "removed": len(result.removed),
            "quarantined": quarantined}


def reconcile_transfers(user_id: str) -> int:
    """Match money moving between two of the user's own accounts (EC-03, TC-06, TC-07).
    An outflow on one account and an inflow of the same amount on another within 3 days, where at least
    one side already looks like a transfer/payment, are both excluded from spending."""
    txs = db.rows("""SELECT t.transaction_id, t.account_id, t.amount, t.date, t.category, t.kind, t.category_source,
                            a.account_type FROM transactions t JOIN financial_accounts a USING (account_id)
                     WHERE t.user_id=? AND t.status='posted' ORDER BY t.date""", (user_id,))
    outs = [t for t in txs if t["amount"] > 0]
    ins = [t for t in txs if t["amount"] < 0]
    used: set[str] = set()
    updates = []
    transferish = {"transfer", "card_payment", "income"}
    for o in outs:
        if o["category_source"] == "user":
            continue
        od = date.fromisoformat(o["date"])
        for i in ins:
            if i["transaction_id"] in used or i["account_id"] == o["account_id"] or i["category_source"] == "user":
                continue
            if abs(i["amount"] + o["amount"]) > 0.005:
                continue
            if abs((date.fromisoformat(i["date"]) - od).days) > 3:
                continue
            if not (o["kind"] in transferish or i["kind"] in transferish or o["category"] == "Peer Payments"):
                continue
            cat = "Credit Card Payment" if i["account_type"] == "credit" else "Transfer"
            for t in (o, i):
                if t["category"] != cat:
                    updates.append((cat, kind_for(cat, t["amount"]), t["transaction_id"]))
            used.add(i["transaction_id"])
            break
    if updates:
        with db.tx() as conn:
            conn.executemany("UPDATE transactions SET category=?, kind=? WHERE transaction_id=?", updates)
    return len(updates)


def recategorize_user(user_id: str) -> None:
    """Re-apply rules after a user correction, keeping per-transaction user edits."""
    rules = user_rules(user_id)
    txs = db.rows("""SELECT t.transaction_id, t.description, t.merchant, t.amount, t.category_source, a.account_type
                     FROM transactions t JOIN financial_accounts a USING (account_id) WHERE t.user_id=?""", (user_id,))
    with db.tx() as conn:
        for t in txs:
            if t["category_source"] == "user" and t["merchant"].lower() not in rules:
                continue
            cat, kind, src = categorize(t["description"], t["merchant"], t["amount"], t["account_type"], None, rules)
            conn.execute("UPDATE transactions SET category=?, kind=?, category_source=? WHERE transaction_id=?",
                         (cat, kind, src, t["transaction_id"]))
    reconcile_transfers(user_id)


def connection_health(user_id: str) -> dict:
    """Data freshness / completeness for the whole user (US-02, EC-01, EC-18)."""
    now = utcnow()
    conns = db.rows("SELECT * FROM bank_connections WHERE user_id=? AND status!='disconnected'", (user_id,))
    problems = []
    stale_cutoff = now - timedelta(hours=36)
    oldest_sync = None
    for c in conns:
        last = c["last_sync"]
        if c["provider"] == "upload":
            # Uploaded statements are only as current as the newest one; flag when it's getting old.
            newest = db.row("""SELECT MAX(t.date) d FROM transactions t JOIN financial_accounts a USING (account_id)
                               WHERE a.connection_id=?""", (c["connection_id"],))
            nd = newest["d"] if newest else None
            if not nd or (now.date() - date.fromisoformat(nd)).days > 10:
                acct = db.row("SELECT account_id FROM financial_accounts WHERE connection_id=?", (c["connection_id"],))
                problems.append({"connection_id": c["connection_id"], "institution": c["institution"],
                                 "account_id": acct["account_id"] if acct else None, "kind": "upload_outdated",
                                 "message": (f"Uploaded statement ends {nd}. Upload a newer one to keep totals complete."
                                             if nd else "No statement uploaded yet.")})
            continue
        if c["status"] == "syncing" and not last:
            problems.append({"connection_id": c["connection_id"], "institution": c["institution"], "kind": "importing",
                             "message": "Still importing your history. This usually takes a minute or two."})
            continue
        if c["status"] in ("error", "reauth_required"):
            problems.append({"connection_id": c["connection_id"], "institution": c["institution"],
                             "kind": c["status"], "message": c["error_message"] or "Connection problem"})
        elif last is None or last < iso(stale_cutoff):
            problems.append({"connection_id": c["connection_id"], "institution": c["institution"],
                             "kind": "stale", "message": f"Not updated since {last or 'never'}"})
        if last and (oldest_sync is None or last < oldest_sync):
            oldest_sync = last
    # A bank whose newest posted transaction is far older than its last sync is running behind (EC-18).
    for c in conns:
        if c["status"] != "active" or c["provider"] == "upload":
            continue
        newest = db.row("""SELECT MAX(t.date) d FROM transactions t JOIN financial_accounts a USING (account_id)
                           WHERE a.connection_id=?""", (c["connection_id"],))
        if not (newest and newest["d"]):
            continue
        nd = date.fromisoformat(newest["d"])
        recent = db.row("""SELECT COUNT(*) n FROM transactions t JOIN financial_accounts a USING (account_id)
                           WHERE a.connection_id=? AND t.date>?""", (c["connection_id"], (nd - timedelta(days=90)).isoformat()))["n"]
        typical_gap = 90 / max(recent, 1)
        # Only a normally-busy account going quiet suggests a delayed feed; a card used once a month is fine.
        if (now.date() - nd).days > max(6, 3 * typical_gap):
            problems.append({"connection_id": c["connection_id"], "institution": c["institution"], "kind": "delayed",
                             "message": f"Newest transaction is from {newest['d']} - this bank's feed may be delayed"})
    return {
        "has_connections": bool(conns),
        "complete": bool(conns) and not problems,
        "oldest_successful_sync": oldest_sync,
        "problems": problems,
        "history_start": min((c["history_start"] for c in conns if c["history_start"]), default=None),
    }


def disconnect(user_id: str, connection_id: str, delete_data: bool) -> bool:
    c = db.row("SELECT * FROM bank_connections WHERE connection_id=? AND user_id=?", (connection_id, user_id))
    if not c:
        return False
    s = db.row("SELECT token_ciphertext FROM provider_secrets WHERE connection_id=?", (connection_id,))
    if s:
        try:
            (providers.get(c["provider"]) or provider).revoke(decrypt_secret(s["token_ciphertext"]))
        except Exception:  # revoke locally regardless; the token is deleted below
            log.warning("provider revoke failed for %s", connection_id)
    with db.tx() as conn:
        conn.execute("DELETE FROM provider_secrets WHERE connection_id=?", (connection_id,))
        if delete_data:
            conn.execute("DELETE FROM bank_connections WHERE connection_id=?", (connection_id,))
        else:
            conn.execute("UPDATE bank_connections SET status='disconnected', sync_cursor=NULL WHERE connection_id=?",
                         (connection_id,))
    audit(user_id, "connection.disconnect", f"{connection_id} delete_data={delete_data}")
    return True
