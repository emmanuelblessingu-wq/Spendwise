"""SpendWise API (FastAPI). Run: uvicorn app.main:app --reload --port 8000"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import os
import secrets
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from typing import Literal
from zoneinfo import ZoneInfo, available_timezones

import json
import re

import webauthn as wa
from fastapi import BackgroundTasks, Depends, FastAPI, HTTPException, Query, Request, Response
from webauthn.helpers import base64url_to_bytes, bytes_to_base64url
from webauthn.helpers.structs import (AuthenticatorAttachment, AuthenticatorSelectionCriteria,
                                      PublicKeyCredentialDescriptor, ResidentKeyRequirement,
                                      UserVerificationRequirement)
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, field_validator

from . import db, jobs, plaid_webhooks, uploads
from . import provider as providers
from .categorize import ALL_CATEGORIES, SPENDING_CATEGORIES
from .core import (DEV_MODE, audit, decrypt_secret, encrypt_secret, hash_password, iso, log, new_id, parse_iso, set_clock,
                   token_hash, utcnow, verify_password)
from .ingest import connection_health, disconnect, recategorize_user, sync_connection
from .insights import build_weekly_report, current_insights, dashboard, local_today, period_id, _report_out
from .notifications import gateway, inbox, plan_for_user, prefs, process_due, scheduled, sync_problem_notice
from .provider import LinkError, provider
from .recurring import detect_for_user, list_for_user, review_recommendations

SESSION_COOKIE = "sw_session"
SESSION_DAYS = 14


@asynccontextmanager
async def lifespan(app: FastAPI):
    db.get_conn()
    task = None
    if os.environ.get("SPENDWISE_JOBS", "1") == "1":
        task = asyncio.create_task(jobs.loop())
    yield
    if task:
        task.cancel()


app = FastAPI(title="SpendWise API", version="0.1.0", lifespan=lifespan)


@app.middleware("http")
async def csrf_and_headers(request: Request, call_next):
    # Mutating requests must carry a custom header, which browsers won't add cross-site without CORS approval.
    # Provider webhooks come from Plaid's servers, not a browser; they're verified by signature instead.
    if (request.method in ("POST", "PUT", "PATCH", "DELETE") and request.headers.get("x-spendwise") != "1"
            and not request.url.path.startswith("/api/webhooks/")):
        return JSONResponse({"detail": "Missing X-SpendWise header"}, status_code=403)
    resp = await call_next(request)
    resp.headers["Cache-Control"] = "no-store"
    resp.headers["X-Content-Type-Options"] = "nosniff"
    return resp


# --------------------------------------------------------------------------- auth
def current_user(request: Request) -> dict:
    token = request.cookies.get(SESSION_COOKIE)
    if not token:
        raise HTTPException(401, "Not signed in")
    s = db.row("SELECT * FROM sessions WHERE token_hash=?", (token_hash(token),))
    if not s or s["expires_at"] < iso(datetime.now(timezone.utc)):
        raise HTTPException(401, "Session expired - please sign in again")
    u = db.row("""SELECT user_id, email, name, phone, time_zone, account_status, onboarded, created_at
                  FROM users WHERE user_id=?""", (s["user_id"],))
    if not u or u["account_status"] != "active":
        raise HTTPException(401, "Account unavailable")
    return u


def _valid_tz(tz: str) -> str:
    try:
        ZoneInfo(tz)
    except Exception:
        raise ValueError("Unknown time zone")
    return tz


class Credentials(BaseModel):
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=8, max_length=200)
    time_zone: str = "America/New_York"

    @field_validator("email")
    @classmethod
    def _email(cls, v: str) -> str:
        v = v.strip().lower()
        if "@" not in v or "." not in v.split("@")[-1]:
            raise ValueError("Enter a valid email")
        return v

    @field_validator("time_zone")
    @classmethod
    def _tz(cls, v: str) -> str:
        return _valid_tz(v)


def _start_session(resp: Response, user_id: str, request: Request) -> None:
    token = secrets.token_urlsafe(32)
    now = datetime.now(timezone.utc)
    db.get_conn().execute("INSERT INTO sessions VALUES (?,?,?,?,?)",
                          (token_hash(token), user_id, iso(now), iso(now + timedelta(days=SESSION_DAYS)),
                           (request.headers.get("user-agent") or "")[:200]))
    resp.set_cookie(SESSION_COOKIE, token, httponly=True, samesite="lax", max_age=SESSION_DAYS * 86400,
                    secure=os.environ.get("SPENDWISE_SECURE_COOKIES") == "1", path="/")


@app.post("/api/auth/register")
def register(body: Credentials, request: Request, response: Response):
    if db.row("SELECT 1 FROM users WHERE email=?", (body.email,)):
        raise HTTPException(409, "An account with this email already exists")
    uid = new_id("usr")
    db.get_conn().execute("INSERT INTO users (user_id, email, password_hash, time_zone, created_at) VALUES (?,?,?,?,?)",
                          (uid, body.email, hash_password(body.password), body.time_zone, iso(utcnow())))
    prefs(uid)
    audit(uid, "auth.register")
    _start_session(response, uid, request)
    return {"user_id": uid, "email": body.email}


@app.post("/api/auth/login")
def login(body: Credentials, request: Request, response: Response):
    u = db.row("SELECT * FROM users WHERE email=?", (body.email,))
    if not u or not verify_password(body.password, u["password_hash"]) or u["account_status"] != "active":
        audit(u["user_id"] if u else None, "auth.login_failed")
        raise HTTPException(401, "Email or password is incorrect")
    audit(u["user_id"], "auth.login")
    _start_session(response, u["user_id"], request)
    return {"user_id": u["user_id"], "email": u["email"]}


@app.post("/api/auth/logout")
def logout(request: Request, response: Response):
    token = request.cookies.get(SESSION_COOKIE)
    if token:
        db.get_conn().execute("DELETE FROM sessions WHERE token_hash=?", (token_hash(token),))
    response.delete_cookie(SESSION_COOKIE, path="/")
    return {"ok": True}


@app.post("/api/auth/logout-all")
def logout_all(response: Response, user=Depends(current_user)):
    db.get_conn().execute("DELETE FROM sessions WHERE user_id=?", (user["user_id"],))
    audit(user["user_id"], "auth.logout_all")
    response.delete_cookie(SESSION_COOKIE, path="/")
    return {"ok": True}


@app.get("/api/me")
def me(user=Depends(current_user)):
    n_sessions = db.row("SELECT COUNT(*) n FROM sessions WHERE user_id=?", (user["user_id"],))["n"]
    n_passkeys = db.row("SELECT COUNT(*) n FROM passkeys WHERE user_id=?", (user["user_id"],))["n"]
    return {**user, "onboarded": bool(user["onboarded"]), "active_sessions": n_sessions, "dev_mode": DEV_MODE,
            "passkeys": n_passkeys, "now": iso(utcnow())}


@app.post("/api/onboarding/complete")
def onboarding_complete(user=Depends(current_user)):
    db.get_conn().execute("UPDATE users SET onboarded=1 WHERE user_id=?", (user["user_id"],))
    return {"ok": True}


@app.get("/api/timezones")
def timezones():
    return sorted(tz for tz in available_timezones() if "/" in tz and not tz.startswith(("Etc/", "SystemV/")))


# --------------------------------------------------------------------------- bank connections
@app.get("/api/institutions")
def institutions(user=Depends(current_user)):
    return provider.institutions()


PERMISSIONS = ["Account names and the last 4 digits of account numbers",
               "Transactions (amount, date, description)", "Balances are NOT requested",
               "We never see or store your bank password"]


def default_provider():
    return providers.get("plaid") or provider


class LinkTokenBody(BaseModel):
    provider: Literal["plaid", "simulated"] | None = None
    reconnect_connection_id: str | None = None


@app.post("/api/connections/link-token")
def link_token(body: LinkTokenBody | None = None, user=Depends(current_user)):
    body = body or LinkTokenBody()
    if body.reconnect_connection_id:
        c = _own_connection(user["user_id"], body.reconnect_connection_id)
        p = providers.get(c["provider"]) or provider
        access = None
        if p.name == "plaid":
            sec = db.row("SELECT token_ciphertext FROM provider_secrets WHERE connection_id=?", (c["connection_id"],))
            if not sec:
                raise HTTPException(400, {"code": "NO_TOKEN", "message": "Access was revoked. Remove this account and connect it again."})
            access = decrypt_secret(sec["token_ciphertext"])
    else:
        p = providers.get(body.provider) if body.provider else default_provider()
        if p is None:
            raise HTTPException(400, {"code": "PROVIDER_UNAVAILABLE", "message": "Bank connections aren't set up yet."})
        if p.name == "simulated" and providers.get("plaid") and not DEV_MODE:
            raise HTTPException(400, {"code": "PROVIDER_UNAVAILABLE", "message": "Test banks are only available in dev mode."})
        access = None
    try:
        token = p.create_link_token(user["user_id"], access) if p.name == "plaid" else p.create_link_token(user["user_id"])
    except LinkError as e:
        raise HTTPException(400, {"code": e.code, "message": e.message})
    return {"provider": p.name, "link_token": token, "permissions": PERMISSIONS,
            "update_mode": bool(body.reconnect_connection_id and p.name == "plaid"),
            "simulated_available": DEV_MODE, "plaid_env": getattr(providers.get("plaid"), "env", None)}


class LinkBody(BaseModel):
    public_token: str = Field(max_length=200)
    reconnect_connection_id: str | None = None
    provider: Literal["plaid", "simulated"] | None = None


def _user_seed(user_id: str) -> str:
    return hashlib.sha256(user_id.encode()).hexdigest()[:12]


@app.post("/api/connections")
def create_connection(body: LinkBody, user=Depends(current_user)):
    uid = user["user_id"]
    p = providers.get(body.provider) if body.provider else (provider if body.public_token.startswith("public-sim-") else default_provider())
    if p is None:
        raise HTTPException(400, {"code": "PROVIDER_UNAVAILABLE", "message": "Bank connections aren't set up yet."})
    try:
        res = p.exchange_public_token(body.public_token, _user_seed(uid), utcnow())
    except LinkError as e:
        audit(uid, "connection.link_failed", e.code)
        raise HTTPException(400, {"code": e.code, "message": e.message})
    conn = db.get_conn()
    if body.reconnect_connection_id:
        c = db.row("SELECT * FROM bank_connections WHERE connection_id=? AND user_id=?",
                   (body.reconnect_connection_id, uid))
        if not c:
            raise HTTPException(404, "Connection not found")
        if c["institution_id"] != res.institution_id:
            raise HTTPException(400, {"code": "INSTITUTION_MISMATCH", "message": "Choose the same bank to reconnect."})
        cid = c["connection_id"]
        # Keep the cursor: transaction ids are stable, so reconnecting never duplicates history (TC-03).
        conn.execute("UPDATE bank_connections SET status='active', error_message=NULL WHERE connection_id=?", (cid,))
        audit(uid, "connection.reconnect", cid)
    else:
        existing = db.row("""SELECT connection_id FROM bank_connections WHERE user_id=? AND institution_id=? AND
                             status!='disconnected'""", (uid, res.institution_id))
        if existing:
            raise HTTPException(409, {"code": "ALREADY_CONNECTED",
                                      "message": f"{res.institution} is already connected. Use Reconnect if it has a problem."})
        cid = new_id("con")
        conn.execute("""INSERT INTO bank_connections (connection_id, user_id, provider, institution_id, institution,
                        status, created_at, provider_item_id) VALUES (?,?,?,?,?,'active',?,?)""",
                     (cid, uid, p.name, res.institution_id, res.institution, iso(utcnow()), res.item_id))
        audit(uid, "connection.link", f"{cid} {res.institution}")
    conn.execute("INSERT OR REPLACE INTO provider_secrets VALUES (?,?)", (cid, encrypt_secret(res.access_token)))
    for a in res.accounts:
        conn.execute("""INSERT OR IGNORE INTO financial_accounts (account_id, connection_id, user_id,
                        provider_account_id, name, mask, account_type, subtype, currency) VALUES (?,?,?,?,?,?,?,?,?)""",
                     (new_id("acc"), cid, uid, a["provider_account_id"], a["name"], a["mask"], a["type"],
                      a["subtype"], a["currency"]))
    result = sync_connection(cid)    # successful connection starts the initial import (US-01)
    detect_for_user(uid)
    plan_for_user(uid)
    process_due(uid)
    return {"connection": _connection_out(db.row("SELECT * FROM bank_connections WHERE connection_id=?", (cid,))),
            "sync": result}


def _connection_out(c: dict) -> dict:
    accts = db.rows("SELECT account_id, name, mask, account_type, subtype, currency FROM financial_accounts "
                    "WHERE connection_id=?", (c["connection_id"],))
    return {k: c[k] for k in ("connection_id", "provider", "institution_id", "institution", "status", "error_message",
                              "last_sync", "last_attempt", "history_start", "created_at")} | {"accounts": accts}


@app.post("/api/connections/{cid}/reconnected")
def reconnected(cid: str, user=Depends(current_user)):
    """Plaid Link 'update mode' finished: the same connection works again (no new token exchange needed)."""
    c = _own_connection(user["user_id"], cid)
    db.get_conn().execute("UPDATE bank_connections SET status='active', error_message=NULL WHERE connection_id=?", (cid,))
    audit(user["user_id"], "connection.reconnect", cid)
    res = sync_connection(cid)
    detect_for_user(user["user_id"])
    plan_for_user(user["user_id"])
    return {"connection": _connection_out(db.row("SELECT * FROM bank_connections WHERE connection_id=?", (c["connection_id"],))),
            "sync": res}


# --------------------------------------------------------------------------- Plaid webhooks
WEBHOOK_SYNC_CODES = {"SYNC_UPDATES_AVAILABLE", "DEFAULT_UPDATE", "INITIAL_UPDATE", "HISTORICAL_UPDATE"}
WEBHOOK_REAUTH_CODES = {"PENDING_EXPIRATION", "PENDING_DISCONNECT", "USER_PERMISSION_REVOKED", "LOGIN_REPAIRED"}


def _sync_and_plan(cid: str, user_id: str) -> None:
    try:
        sync_connection(cid)
        detect_for_user(user_id)
        plan_for_user(user_id)
        process_due(user_id)
    except Exception:
        log.exception("webhook-triggered sync failed")


@app.post("/api/webhooks/plaid")
async def plaid_webhook(request: Request, background: BackgroundTasks):
    plaid = providers.get("plaid")
    if plaid is None:
        raise HTTPException(404)
    body = await request.body()
    if len(body) > 64_000:
        raise HTTPException(413)
    try:
        plaid_webhooks.verify(body, request.headers.get("plaid-verification"), plaid.webhook_verification_key)
    except plaid_webhooks.WebhookRejected as e:
        log.warning("rejected Plaid webhook: %s", e)
        raise HTTPException(401, "invalid webhook signature")
    try:
        msg = json.loads(body)
    except json.JSONDecodeError:
        raise HTTPException(400)
    item_id, code, wtype = msg.get("item_id"), msg.get("webhook_code"), msg.get("webhook_type")
    c = db.row("SELECT * FROM bank_connections WHERE provider='plaid' AND provider_item_id=? AND status!='disconnected'",
               (item_id,)) if item_id else None
    if not c:
        return {"ok": True, "ignored": "unknown item"}      # e.g. already disconnected: nothing to do
    if wtype == "TRANSACTIONS" and code in WEBHOOK_SYNC_CODES:
        background.add_task(_sync_and_plan, c["connection_id"], c["user_id"])
    elif wtype == "ITEM" and (code in WEBHOOK_REAUTH_CODES - {"LOGIN_REPAIRED"} or
                              (code == "ERROR" and (msg.get("error") or {}).get("error_code") == "ITEM_LOGIN_REQUIRED")):
        db.get_conn().execute("""UPDATE bank_connections SET status='reauth_required', error_message=? WHERE connection_id=?""",
                              ("Your bank needs you to sign in again to keep updating.", c["connection_id"]))
        sync_problem_notice(c["user_id"], c["connection_id"], c["institution"],
                            "Your bank needs you to sign in again. Reconnect in Settings to keep your spending up to date.")
    elif wtype == "ITEM" and code == "LOGIN_REPAIRED":
        db.get_conn().execute("UPDATE bank_connections SET status='active', error_message=NULL WHERE connection_id=?",
                              (c["connection_id"],))
        background.add_task(_sync_and_plan, c["connection_id"], c["user_id"])
    audit(c["user_id"], "webhook.plaid", f"{wtype}/{code}")
    return {"ok": True}


@app.get("/api/connections")
def list_connections(user=Depends(current_user)):
    cs = db.rows("SELECT * FROM bank_connections WHERE user_id=? ORDER BY created_at", (user["user_id"],))
    return {"connections": [_connection_out(c) for c in cs], "health": connection_health(user["user_id"])}


def _own_connection(user_id: str, cid: str) -> dict:
    c = db.row("SELECT * FROM bank_connections WHERE connection_id=? AND user_id=?", (cid, user_id))
    if not c:
        raise HTTPException(404, "Connection not found")
    return c


@app.post("/api/connections/{cid}/sync")
def sync_now(cid: str, user=Depends(current_user)):
    c = _own_connection(user["user_id"], cid)
    if c["status"] == "disconnected":
        raise HTTPException(400, "This account is disconnected")
    if c["provider"] == "upload":
        raise HTTPException(400, "Uploaded accounts update when you upload a newer statement.")
    res = sync_connection(cid)
    detect_for_user(user["user_id"])
    plan_for_user(user["user_id"])
    return res


class DisconnectBody(BaseModel):
    delete_data: bool = False


@app.post("/api/connections/{cid}/disconnect")
def disconnect_connection(cid: str, body: DisconnectBody, user=Depends(current_user)):
    _own_connection(user["user_id"], cid)
    disconnect(user["user_id"], cid, body.delete_data)
    detect_for_user(user["user_id"])
    plan_for_user(user["user_id"])
    return {"ok": True}


@app.get("/api/accounts")
def accounts(user=Depends(current_user)):
    return db.rows("""SELECT a.account_id, a.name, a.mask, a.account_type, a.subtype, a.currency, c.institution,
                      c.status AS connection_status FROM financial_accounts a JOIN bank_connections c USING (connection_id)
                      WHERE a.user_id=? AND c.status!='disconnected'""", (user["user_id"],))


# --------------------------------------------------------------------------- dashboard & transactions
@app.get("/api/dashboard")
def get_dashboard(month: str | None = Query(None, pattern=r"^\d{4}-\d{2}$"),
                  account_id: list[str] | None = Query(None), user=Depends(current_user)):
    return dashboard(user["user_id"], month, account_id)


@app.get("/api/insights")
def insights(limit: int = Query(5, ge=1, le=10), user=Depends(current_user)):
    return current_insights(user["user_id"], limit)


@app.get("/api/categories")
def categories():
    return {"spending": SPENDING_CATEGORIES, "all": ALL_CATEGORIES}


@app.get("/api/transactions")
def transactions(month: str | None = Query(None, pattern=r"^\d{4}-\d{2}$"), account_id: str | None = None,
                 category: str | None = None, q: str | None = Query(None, max_length=100),
                 kind: str | None = None, user=Depends(current_user)):
    sql = """SELECT t.transaction_id, t.date, t.description, t.merchant, t.amount, t.currency, t.category, t.kind,
             t.category_source, t.status, t.account_id, a.name AS account_name, a.mask FROM transactions t
             JOIN financial_accounts a USING (account_id) WHERE t.user_id=?"""
    params: list = [user["user_id"]]
    if month:
        sql += " AND substr(t.date,1,7)=?"
        params.append(month)
    if account_id:
        sql += " AND t.account_id=?"
        params.append(account_id)
    if category:
        sql += " AND t.category=?"
        params.append(category)
    if kind:
        sql += " AND t.kind=?"
        params.append(kind)
    if q:
        sql += " AND (t.merchant LIKE ? OR t.description LIKE ?)"
        params += [f"%{q}%", f"%{q}%"]
    return db.rows(sql + " ORDER BY t.date DESC, t.amount DESC LIMIT 1000", params)


class CategoryChange(BaseModel):
    category: str
    apply_to_merchant: bool = True


@app.patch("/api/transactions/{tid}")
def change_category(tid: str, body: CategoryChange, user=Depends(current_user)):
    if body.category not in ALL_CATEGORIES:
        raise HTTPException(400, "Unknown category")
    t = db.row("SELECT * FROM transactions WHERE transaction_id=? AND user_id=?", (tid, user["user_id"]))
    if not t:
        raise HTTPException(404, "Transaction not found")
    from .categorize import kind_for
    conn = db.get_conn()
    conn.execute("UPDATE transactions SET category=?, kind=?, category_source='user' WHERE transaction_id=?",
                 (body.category, kind_for(body.category, t["amount"]), tid))
    if body.apply_to_merchant:   # remembered for this merchant's past and future transactions (US-04)
        conn.execute("INSERT OR REPLACE INTO category_rules VALUES (?,?,?)",
                     (user["user_id"], t["merchant"], body.category))
        recategorize_user(user["user_id"])
    detect_for_user(user["user_id"])
    plan_for_user(user["user_id"])
    return db.row("SELECT transaction_id, category, kind, category_source FROM transactions WHERE transaction_id=?",
                  (tid,))


# --------------------------------------------------------------------------- recurring & subscriptions
@app.get("/api/recurring")
def recurring(user=Depends(current_user)):
    items = list_for_user(user["user_id"])
    return {"items": items, "recommendations": review_recommendations(user["user_id"], 3)}


class RecurringUpdate(BaseModel):
    user_status: Literal["unreviewed", "keep", "review", "canceled", "dismissed"] | None = None
    confirmed: bool | None = None
    kind: Literal["subscription", "bill"] | None = None
    predicted_amount: float | None = Field(None, gt=0, lt=100000)
    frequency: Literal["weekly", "monthly", "quarterly", "annual"] | None = None
    trial_ends_on: str | None = Field(None, pattern=r"^(\d{4}-\d{2}-\d{2})?$")


@app.patch("/api/recurring/{rid}")
def update_recurring(rid: str, body: RecurringUpdate, user=Depends(current_user)):
    r = db.row("SELECT * FROM recurring_charges WHERE recurring_id=? AND user_id=?", (rid, user["user_id"]))
    if not r:
        raise HTTPException(404, "Not found")
    conn = db.get_conn()
    now = iso(utcnow())
    if body.user_status is not None:
        conn.execute("""UPDATE recurring_charges SET user_status=?, status_changed_at=?, charged_after_cancel=0,
                        keep_amount=CASE WHEN ?='keep' THEN predicted_amount ELSE keep_amount END,
                        user_confirmed=CASE WHEN ? IN ('keep','review','canceled') THEN 1
                                            WHEN ?='dismissed' THEN 0 ELSE user_confirmed END
                        WHERE recurring_id=?""", (body.user_status, now, body.user_status, body.user_status,
                                                   body.user_status, rid))
    if body.confirmed is not None:
        conn.execute("UPDATE recurring_charges SET user_confirmed=? WHERE recurring_id=?", (int(body.confirmed), rid))
        if not body.confirmed:
            conn.execute("UPDATE recurring_charges SET user_status='dismissed', status_changed_at=? WHERE recurring_id=?",
                         (now, rid))
    if body.kind is not None:
        conn.execute("UPDATE recurring_charges SET kind=?, kind_source='user' WHERE recurring_id=?", (body.kind, rid))
    if body.predicted_amount is not None or body.frequency is not None:
        conn.execute("""UPDATE recurring_charges SET predicted_amount=COALESCE(?, predicted_amount),
                        frequency=COALESCE(?, frequency), user_confirmed=1 WHERE recurring_id=?""",
                     (body.predicted_amount, body.frequency, rid))
    if body.trial_ends_on is not None:
        conn.execute("UPDATE recurring_charges SET trial_ends_on=? WHERE recurring_id=?",
                     (body.trial_ends_on or None, rid))
    audit(user["user_id"], "recurring.update", f"{rid} {body.model_dump(exclude_none=True)}")
    if body.predicted_amount is None and body.frequency is None:
        detect_for_user(user["user_id"])   # recompute confidence with the user's input
    plan_for_user(user["user_id"])
    return next(x for x in list_for_user(user["user_id"]) if x["recurring_id"] == rid)


# --------------------------------------------------------------------------- notifications & reports
@app.get("/api/notifications")
def notifications(user=Depends(current_user)):
    return {"inbox": inbox(user["user_id"]), "scheduled": scheduled(user["user_id"])}


@app.post("/api/notifications/{eid}/read")
def mark_read(eid: str, user=Depends(current_user)):
    db.get_conn().execute("UPDATE notification_events SET read=1 WHERE event_id=? AND user_id=?",
                          (eid, user["user_id"]))
    return {"ok": True}


@app.post("/api/notifications/read-all")
def mark_all_read(user=Depends(current_user)):
    db.get_conn().execute("UPDATE notification_events SET read=1 WHERE user_id=?", (user["user_id"],))
    return {"ok": True}


@app.get("/api/reports")
def reports(user=Depends(current_user)):
    return [_report_out(r) for r in db.rows("SELECT * FROM weekly_reports WHERE user_id=? ORDER BY period DESC",
                                            (user["user_id"],))]


@app.get("/api/reports/{rid}")
def report(rid: str, user=Depends(current_user)):
    r = db.row("SELECT * FROM weekly_reports WHERE report_id=? AND user_id=?", (rid, user["user_id"]))
    if not r:
        raise HTTPException(404, "Report not found")
    return _report_out(r)


class Prefs(BaseModel):
    charge_alert_enabled: bool | None = None
    summary_enabled: bool | None = None
    privacy_setting: Literal["hide_details", "show_details"] | None = None
    alert_hour: int | None = Field(None, ge=0, le=23)
    push_permission: Literal["default", "granted", "denied"] | None = None
    time_zone: str | None = None

    @field_validator("time_zone")
    @classmethod
    def _tz(cls, v):
        return None if v is None else _valid_tz(v)


@app.get("/api/preferences")
def get_prefs(user=Depends(current_user)):
    p = prefs(user["user_id"])
    return {**p, "charge_alert_enabled": bool(p["charge_alert_enabled"]),
            "summary_enabled": bool(p["summary_enabled"]), "time_zone": user["time_zone"]}


@app.put("/api/preferences")
def put_prefs(body: Prefs, user=Depends(current_user)):
    uid = user["user_id"]
    prefs(uid)
    conn = db.get_conn()
    fields = body.model_dump(exclude_none=True)
    tz = fields.pop("time_zone", None)
    if tz:
        conn.execute("UPDATE users SET time_zone=? WHERE user_id=?", (tz, uid))
    for k, v in fields.items():
        conn.execute(f"UPDATE notification_preferences SET {k}=? WHERE user_id=?",
                     (int(v) if isinstance(v, bool) else v, uid))
    if "alert_hour" in fields or tz:
        # re-time still-scheduled charge alerts by re-planning them from scratch
        conn.execute("""UPDATE notification_events SET delivery_status='canceled' WHERE user_id=? AND
                        event_type='charge_alert' AND delivery_status='scheduled'""", (uid,))
        conn.execute("""DELETE FROM notification_events WHERE user_id=? AND event_type='charge_alert' AND
                        delivery_status='canceled' AND delivered_at IS NULL""", (uid,))
    audit(uid, "preferences.update", str(body.model_dump(exclude_none=True)))
    plan_for_user(uid)
    return get_prefs(current_user_by_id(uid))


def current_user_by_id(uid: str) -> dict:
    return db.row("SELECT user_id, email, time_zone FROM users WHERE user_id=?", (uid,))


# --------------------------------------------------------------------------- privacy: deletion
class DeleteBody(BaseModel):
    scope: Literal["financial_data", "account"]
    confirm: str
    password: str | None = None      # required to close the account


RETENTION_NOTICE = ("We delete your transactions, connected accounts, subscriptions, reports and notifications "
                    "immediately, and revoke SpendWise's access at your bank. We keep a minimal security audit "
                    "log (event names and timestamps, no financial data) for up to 12 months, as required for fraud "
                    "prevention, then delete it.")


@app.post("/api/account/delete")
def delete_data(body: DeleteBody, response: Response, user=Depends(current_user)):
    if body.confirm != "DELETE":
        raise HTTPException(400, "Type DELETE to confirm")
    uid = user["user_id"]
    if body.scope == "account" and not _check_password(uid, body.password):
        raise HTTPException(400, "Your password is incorrect")
    for c in db.rows("SELECT connection_id FROM bank_connections WHERE user_id=?", (uid,)):
        disconnect(uid, c["connection_id"], delete_data=True)
    with db.tx() as conn:
        for table in ("transactions", "financial_accounts", "bank_connections", "recurring_charges",
                      "notification_events", "weekly_reports", "category_rules", "uploads"):
            conn.execute(f"DELETE FROM {table} WHERE user_id=?", (uid,))
        if body.scope == "account":
            conn.execute("DELETE FROM users WHERE user_id=?", (uid,))
    audit(uid, f"privacy.delete_{body.scope}")
    if body.scope == "account":
        response.delete_cookie(SESSION_COOKIE, path="/")
    return {"ok": True, "scope": body.scope, "retention_notice": RETENTION_NOTICE}


# --------------------------------------------------------------------------- statement uploads (fallback)
class UploadBody(BaseModel):
    filename: str = Field("statement.csv", max_length=200)
    content: str | None = Field(None, max_length=6_000_000)          # CSV text
    pdf_base64: str | None = Field(None, max_length=7_200_000)       # PDF statement bytes, base64
    sign: Literal["auto", "negative", "positive"] = "auto"
    account_id: str | None = None                 # an existing uploaded account
    new_account_name: str | None = Field(None, max_length=60)
    account_type: Literal["depository", "credit"] = "credit"


def _pdf_bytes(body: "UploadBody") -> bytes | None:
    if not body.pdf_base64:
        return None
    try:
        return base64.b64decode(body.pdf_base64, validate=True)
    except Exception:
        raise HTTPException(400, "The PDF didn't upload correctly. Please try again.")


def _upload_call(fn):
    try:
        return fn()
    except uploads.UploadError as e:
        raise HTTPException(400, str(e))


@app.post("/api/uploads/preview")
def upload_preview(body: UploadBody, user=Depends(current_user)):
    acct_type = body.account_type
    if body.account_id:
        a = db.row("SELECT account_type FROM financial_accounts WHERE account_id=? AND user_id=?",
                   (body.account_id, user["user_id"]))
        if not a:
            raise HTTPException(404, "Account not found")
        acct_type = a["account_type"]
    pdf = _pdf_bytes(body)
    return _upload_call(lambda: uploads.preview(user["user_id"], body.content, body.sign, body.account_id, acct_type, pdf))


@app.post("/api/uploads")
def upload_import(body: UploadBody, user=Depends(current_user)):
    pdf = _pdf_bytes(body)
    res = _upload_call(lambda: uploads.import_statement(user["user_id"], body.content, body.sign, body.account_id,
                                                        body.new_account_name, body.account_type, body.filename, pdf))
    detect_for_user(user["user_id"])
    plan_for_user(user["user_id"])
    process_due(user["user_id"])
    return res


@app.get("/api/uploads")
def upload_list(user=Depends(current_user)):
    accounts = db.rows("""SELECT a.account_id, a.name, a.account_type FROM financial_accounts a
                          JOIN bank_connections c USING (connection_id)
                          WHERE a.user_id=? AND c.provider='upload' AND c.status!='disconnected'""", (user["user_id"],))
    return {"accounts": accounts, "uploads": uploads.list_uploads(user["user_id"])}


@app.post("/api/uploads/{upload_id}/undo")
def upload_undo(upload_id: str, user=Depends(current_user)):
    n = _upload_call(lambda: uploads.undo_upload(user["user_id"], upload_id))
    detect_for_user(user["user_id"])
    plan_for_user(user["user_id"])
    return {"ok": True, "removed": n}


# --------------------------------------------------------------------------- profile & password
def _check_password(user_id: str, password: str | None) -> bool:
    u = db.row("SELECT password_hash FROM users WHERE user_id=?", (user_id,))
    return bool(u and password and verify_password(password, u["password_hash"]))


def normalize_phone(raw: str) -> str | None:
    """US-first: 10 digits -> +1XXXXXXXXXX; international numbers must start with + (8-15 digits)."""
    raw = raw.strip()
    if not raw:
        return None
    if re.search(r"[^\d\s+().-]", raw):
        raise ValueError("Use digits only, e.g. (203) 555-0123")
    digits = re.sub(r"\D", "", raw)
    if raw.startswith("+"):
        if not 8 <= len(digits) <= 15:
            raise ValueError("International numbers need 8-15 digits after the +")
        return "+" + digits
    if len(digits) == 10:
        return "+1" + digits
    if len(digits) == 11 and digits.startswith("1"):
        return "+" + digits
    raise ValueError("Enter a 10-digit US number, or start with + and your country code")


class ProfileBody(BaseModel):
    name: str | None = Field(None, max_length=100)
    phone: str | None = Field(None, max_length=30)
    email: str | None = Field(None, max_length=254)
    current_password: str | None = None

    @field_validator("phone")
    @classmethod
    def _phone(cls, v):
        return None if v is None else (normalize_phone(v) or "")

    @field_validator("email")
    @classmethod
    def _email(cls, v):
        return None if v is None else Credentials._email(v)


@app.put("/api/me/profile")
def update_profile(body: ProfileBody, user=Depends(current_user)):
    uid = user["user_id"]
    conn = db.get_conn()
    if body.email is not None and body.email != user["email"]:
        if not _check_password(uid, body.current_password):
            raise HTTPException(400, "Enter your current password to change your email")
        if db.row("SELECT 1 FROM users WHERE email=? AND user_id!=?", (body.email, uid)):
            raise HTTPException(409, "Another account already uses this email")
        conn.execute("UPDATE users SET email=? WHERE user_id=?", (body.email, uid))
        audit(uid, "profile.email_changed")
    if body.name is not None:
        conn.execute("UPDATE users SET name=? WHERE user_id=?", (body.name.strip() or None, uid))
    if body.phone is not None:
        conn.execute("UPDATE users SET phone=? WHERE user_id=?", (body.phone or None, uid))
    audit(uid, "profile.update", ",".join(k for k, v in body.model_dump().items() if v is not None and k != "current_password"))
    return db.row("SELECT user_id, email, name, phone FROM users WHERE user_id=?", (uid,))


class PasswordBody(BaseModel):
    current_password: str
    new_password: str = Field(min_length=8, max_length=200)


@app.post("/api/auth/change-password")
def change_password(body: PasswordBody, request: Request, user=Depends(current_user)):
    uid = user["user_id"]
    if not _check_password(uid, body.current_password):
        raise HTTPException(400, "Your current password is incorrect")
    if body.current_password == body.new_password:
        raise HTTPException(400, "Choose a password you haven't been using")
    conn = db.get_conn()
    conn.execute("UPDATE users SET password_hash=? WHERE user_id=?", (hash_password(body.new_password), uid))
    # Sign out every other device; keep this one.
    current = token_hash(request.cookies.get(SESSION_COOKIE, ""))
    n = conn.execute("DELETE FROM sessions WHERE user_id=? AND token_hash!=?", (uid, current)).rowcount
    audit(uid, "auth.password_changed")
    return {"ok": True, "signed_out_sessions": n}


# --------------------------------------------------------------------------- passkeys (Face ID / Touch ID)
RP_ID = os.environ.get("SPENDWISE_RP_ID", "localhost")
ORIGINS = os.environ.get("SPENDWISE_ORIGINS", "http://localhost:3000").split(",")
CHALLENGE_TTL = timedelta(minutes=5)


def _save_challenge(kind: str, challenge: bytes, user_id: str | None) -> str:
    cid = new_id("chl")
    conn = db.get_conn()
    conn.execute("DELETE FROM webauthn_challenges WHERE expires_at<?", (iso(datetime.now(timezone.utc)),))
    conn.execute("INSERT INTO webauthn_challenges VALUES (?,?,?,?,?)",
                 (cid, user_id, kind, challenge, iso(datetime.now(timezone.utc) + CHALLENGE_TTL)))
    return cid


def _take_challenge(cid: str, kind: str) -> dict:
    c = db.row("SELECT * FROM webauthn_challenges WHERE challenge_id=? AND kind=?", (cid, kind))
    db.get_conn().execute("DELETE FROM webauthn_challenges WHERE challenge_id=?", (cid,))   # single use
    if not c or c["expires_at"] < iso(datetime.now(timezone.utc)):
        raise HTTPException(400, "This request expired. Please try again.")
    return c


@app.get("/api/passkeys")
def list_passkeys(user=Depends(current_user)):
    return db.rows("SELECT credential_id, label, created_at, last_used_at FROM passkeys WHERE user_id=? "
                   "ORDER BY created_at", (user["user_id"],))


@app.post("/api/passkeys/register/options")
def passkey_register_options(user=Depends(current_user)):
    existing = db.rows("SELECT credential_id FROM passkeys WHERE user_id=?", (user["user_id"],))
    opts = wa.generate_registration_options(
        rp_id=RP_ID, rp_name="SpendWise", user_name=user["email"], user_id=user["user_id"].encode(),
        user_display_name=user["name"] or user["email"],
        authenticator_selection=AuthenticatorSelectionCriteria(
            authenticator_attachment=AuthenticatorAttachment.PLATFORM,     # this device's Face ID / Touch ID
            resident_key=ResidentKeyRequirement.REQUIRED,
            user_verification=UserVerificationRequirement.REQUIRED),
        exclude_credentials=[PublicKeyCredentialDescriptor(id=base64url_to_bytes(e["credential_id"]))
                             for e in existing])
    cid = _save_challenge("register", opts.challenge, user["user_id"])
    return {"challenge_id": cid, "options": json.loads(wa.options_to_json(opts))}


class PasskeyRegister(BaseModel):
    challenge_id: str
    credential: dict
    label: str = Field("This device", max_length=60)


@app.post("/api/passkeys/register/verify")
def passkey_register_verify(body: PasskeyRegister, user=Depends(current_user)):
    c = _take_challenge(body.challenge_id, "register")
    if c["user_id"] != user["user_id"]:
        raise HTTPException(400, "This request expired. Please try again.")
    try:
        v = wa.verify_registration_response(credential=body.credential, expected_challenge=c["challenge"],
                                            expected_rp_id=RP_ID, expected_origin=ORIGINS,
                                            require_user_verification=True)
    except Exception as e:
        log.warning("passkey registration failed: %s", type(e).__name__)
        raise HTTPException(400, "Couldn't verify Face ID / Touch ID. Please try again.")
    db.get_conn().execute("INSERT OR REPLACE INTO passkeys VALUES (?,?,?,?,?,?,NULL)",
                          (bytes_to_base64url(v.credential_id), user["user_id"], v.credential_public_key,
                           v.sign_count, body.label.strip() or "This device", iso(utcnow())))
    audit(user["user_id"], "auth.passkey_added")
    return {"ok": True}


@app.delete("/api/passkeys/{credential_id}")
def passkey_delete(credential_id: str, user=Depends(current_user)):
    n = db.get_conn().execute("DELETE FROM passkeys WHERE credential_id=? AND user_id=?",
                              (credential_id, user["user_id"])).rowcount
    if not n:
        raise HTTPException(404, "Not found")
    audit(user["user_id"], "auth.passkey_removed")
    return {"ok": True}


@app.post("/api/auth/passkey/options")
def passkey_login_options():
    opts = wa.generate_authentication_options(rp_id=RP_ID, user_verification=UserVerificationRequirement.REQUIRED)
    cid = _save_challenge("authenticate", opts.challenge, None)
    return {"challenge_id": cid, "options": json.loads(wa.options_to_json(opts))}


class PasskeyLogin(BaseModel):
    challenge_id: str
    credential: dict


@app.post("/api/auth/passkey/verify")
def passkey_login_verify(body: PasskeyLogin, request: Request, response: Response):
    c = _take_challenge(body.challenge_id, "authenticate")
    cred_id = str(body.credential.get("rawId") or body.credential.get("id") or "")
    pk = db.row("SELECT * FROM passkeys WHERE credential_id=?", (cred_id,))
    fail = HTTPException(401, "Face ID / Touch ID sign-in didn't work. Use your password instead.")
    if not pk:
        raise fail
    try:
        v = wa.verify_authentication_response(credential=body.credential, expected_challenge=c["challenge"],
                                              expected_rp_id=RP_ID, expected_origin=ORIGINS,
                                              credential_public_key=pk["public_key"],
                                              credential_current_sign_count=pk["sign_count"],
                                              require_user_verification=True)
    except Exception as e:
        log.warning("passkey sign-in failed: %s", type(e).__name__)
        audit(pk["user_id"], "auth.passkey_login_failed")
        raise fail
    u = db.row("SELECT user_id, email, account_status FROM users WHERE user_id=?", (pk["user_id"],))
    if not u or u["account_status"] != "active":
        raise fail
    db.get_conn().execute("UPDATE passkeys SET sign_count=?, last_used_at=? WHERE credential_id=?",
                          (v.new_sign_count, iso(utcnow()), cred_id))
    audit(u["user_id"], "auth.login_passkey")
    _start_session(response, u["user_id"], request)
    return {"user_id": u["user_id"], "email": u["email"]}


# --------------------------------------------------------------------------- dev tools (prototype only)
def _dev_only():
    if not DEV_MODE:
        raise HTTPException(404)


class ClockBody(BaseModel):
    set_to: str | None = None
    advance_hours: float | None = None
    reset: bool = False


@app.get("/api/dev/state")
def dev_state(user=Depends(current_user)):
    _dev_only()
    return {"now": iso(utcnow()), "local_today": local_today(user["user_id"]).isoformat(),
            "push_outbox": [m for m in gateway.outbox if m["user_id"] == user["user_id"]][-20:],
            "scheduled": scheduled(user["user_id"])}


@app.post("/api/dev/clock")
def dev_clock(body: ClockBody, user=Depends(current_user)):
    _dev_only()
    if body.reset:
        set_clock(None)
    elif body.set_to:
        set_clock(parse_iso(body.set_to))
    elif body.advance_hours:
        set_clock(utcnow() + timedelta(hours=body.advance_hours))
    result = jobs.run_for_user(user["user_id"], force_sync=True)
    return {"now": iso(utcnow()), **result}


@app.post("/api/dev/jump-to-next")
def dev_jump(kind: Literal["charge_alert", "weekly_summary"], user=Depends(current_user)):
    """Move the demo clock to the next scheduled alert or weekly summary and deliver it."""
    _dev_only()
    ev = db.row("""SELECT scheduled_time FROM notification_events WHERE user_id=? AND event_type=? AND
                   delivery_status='scheduled' ORDER BY scheduled_time LIMIT 1""", (user["user_id"], kind))
    if not ev:
        raise HTTPException(404, "Nothing of that kind is scheduled")
    set_clock(parse_iso(ev["scheduled_time"]) + timedelta(minutes=1))
    result = jobs.run_for_user(user["user_id"], force_sync=True)
    return {"now": iso(utcnow()), **result}


@app.post("/api/dev/run-jobs")
def dev_run(user=Depends(current_user)):
    _dev_only()
    return jobs.run_for_user(user["user_id"], force_sync=True)


@app.post("/api/dev/sample-report")
def dev_sample_report(user=Depends(current_user)):
    """Build the report for the most recent completed week (without waiting for Sunday)."""
    _dev_only()
    today = local_today(user["user_id"])
    sunday = today - timedelta(days=(today.weekday() + 1) % 7)   # most recent Sunday
    return build_weekly_report(user["user_id"], sunday)


@app.get("/api/health")
def health():
    plaid = providers.get("plaid")
    return {"ok": True, "provider": default_provider().name, "plaid_env": getattr(plaid, "env", None), "dev_mode": DEV_MODE}
