"""Plaid implementation of the FinancialDataProvider interface (PRD Phase 2).

Flow (https://plaid.com/docs/api/):
  /link/token/create        -> link_token for Plaid Link in the browser (also "update mode" for reconnecting)
  /item/public_token/exchange -> access_token + item_id (stored encrypted; never sent to the browser)
  /transactions/sync        -> added / modified / removed since a cursor (paged with has_more)
  /item/remove              -> revoke access when the user disconnects
Only the "transactions" product is requested (data minimization, US-01).
Amounts use Plaid's convention, which SpendWise also uses: positive = money leaving the account.
"""
from __future__ import annotations

import json
import os
from datetime import datetime

import httpx

from .core import log
from .provider import FinancialDataProvider, LinkError, LinkResult, SyncError, SyncResult, register

BASE_URLS = {"sandbox": "https://sandbox.plaid.com", "production": "https://production.plaid.com"}
# Errors that need the user to sign in again through Link (update mode)
REAUTH_CODES = {"ITEM_LOGIN_REQUIRED", "PENDING_EXPIRATION", "PENDING_DISCONNECT", "USER_PERMISSION_REVOKED",
                "ACCESS_NOT_GRANTED", "NO_ACCOUNTS", "INVALID_ACCESS_TOKEN"}
SPENDING_ACCOUNT_TYPES = {"depository", "credit"}


class PlaidAPIError(Exception):
    def __init__(self, code: str, message: str, status: int):
        super().__init__(f"{code}: {message}")
        self.code, self.message, self.status = code, message, status


class PlaidProvider(FinancialDataProvider):
    name = "plaid"

    def __init__(self, client_id: str, secret: str, env: str = "sandbox", transport: httpx.BaseTransport | None = None,
                 webhook_url: str | None = None, redirect_uri: str | None = None):
        if env not in BASE_URLS:
            raise ValueError(f"PLAID_ENV must be one of {sorted(BASE_URLS)}")
        self.env = env
        self._client_id, self._secret = client_id, secret
        self.webhook_url = webhook_url or None
        self.redirect_uri = redirect_uri or None
        self._http = httpx.Client(base_url=BASE_URLS[env], timeout=httpx.Timeout(30.0, connect=10.0), transport=transport)

    # ----------------------------------------------------------------- transport
    def _post(self, path: str, body: dict) -> dict:
        try:
            r = self._http.post(path, json={"client_id": self._client_id, "secret": self._secret, **body})
        except httpx.HTTPError as e:
            raise PlaidAPIError("NETWORK_ERROR", "Couldn't reach Plaid. Check your internet connection.", 0) from e
        try:
            data = r.json()
        except json.JSONDecodeError:
            raise PlaidAPIError("BAD_RESPONSE", "Plaid sent an unexpected response.", r.status_code)
        if r.status_code != 200:
            code = data.get("error_code") or "PLAID_ERROR"
            msg = data.get("display_message") or data.get("error_message") or "Plaid returned an error."
            log.warning("plaid %s failed: %s (request_id=%s)", path, code, data.get("request_id"))
            raise PlaidAPIError(code, msg, r.status_code)
        return data

    # ----------------------------------------------------------------- interface
    def institutions(self) -> list[dict]:
        return []   # Plaid Link shows its own searchable list of 12,000+ institutions

    def create_link_token(self, user_id: str, access_token: str | None = None) -> str:
        body: dict = {
            "client_name": "SpendWise",
            "language": "en",
            "country_codes": ["US"],
            "user": {"client_user_id": user_id},
        }
        if access_token:                       # update mode: re-authenticate an existing connection
            body["access_token"] = access_token
        else:
            body["products"] = ["transactions"]
            body["transactions"] = {"days_requested": 730}
        if self.webhook_url:
            body["webhook"] = self.webhook_url
        if self.redirect_uri:
            body["redirect_uri"] = self.redirect_uri
        try:
            return self._post("/link/token/create", body)["link_token"]
        except PlaidAPIError as e:
            raise LinkError(e.code, f"Couldn't start the bank connection: {e.message}")

    def exchange_public_token(self, public_token: str, user_seed: str, now: datetime) -> LinkResult:
        try:
            ex = self._post("/item/public_token/exchange", {"public_token": public_token})
            access_token, item_id = ex["access_token"], ex["item_id"]
            acc = self._post("/accounts/get", {"access_token": access_token})
        except PlaidAPIError as e:
            raise LinkError(e.code, e.message)
        inst_id = (acc.get("item") or {}).get("institution_id") or "unknown"
        inst_name = (acc.get("item") or {}).get("institution_name") or ""
        if not inst_name and inst_id != "unknown":
            try:
                inst_name = self._post("/institutions/get_by_id",
                                       {"institution_id": inst_id, "country_codes": ["US"]})["institution"]["name"]
            except PlaidAPIError:
                inst_name = ""
        accounts = [{
            "provider_account_id": a["account_id"], "name": a.get("official_name") or a.get("name") or "Account",
            "mask": a.get("mask"), "type": a["type"], "subtype": a.get("subtype"),
            "currency": (a.get("balances") or {}).get("iso_currency_code") or "USD",
        } for a in acc.get("accounts", []) if a.get("type") in SPENDING_ACCOUNT_TYPES]
        if not accounts:
            self.revoke(access_token)
            raise LinkError("NO_SPENDING_ACCOUNTS",
                            "That connection has no checking, savings or credit card accounts, so there's nothing to track.")
        return LinkResult(access_token, item_id, inst_id, inst_name or "Your bank", accounts)

    @staticmethod
    def _convert(t: dict) -> dict:
        pfc = t.get("personal_finance_category") or {}
        return {
            "transaction_id": t["transaction_id"],
            "account_id": t["account_id"],
            "name": t.get("original_description") or t.get("name") or t.get("merchant_name") or "",
            "merchant_name": t.get("merchant_name"),
            "amount": t.get("amount"),
            "date": t.get("date"),
            "pending": bool(t.get("pending")),
            "pending_transaction_id": t.get("pending_transaction_id"),
            "iso_currency_code": t.get("iso_currency_code") or t.get("unofficial_currency_code") or "USD",
            "category": pfc.get("primary"),
        }

    def sync(self, access_token: str, cursor: str | None, now: datetime) -> SyncResult:
        start_cursor = cursor or ""
        for _attempt in range(3):              # restart if Plaid's data changes while we page (documented case)
            res = SyncResult()
            cur = start_cursor
            try:
                while True:
                    body = {"access_token": access_token, "count": 500,
                            "options": {"include_original_description": True}}
                    if cur:
                        body["cursor"] = cur
                    page = self._post("/transactions/sync", body)
                    res.added += [self._convert(t) for t in page.get("added", [])]
                    res.modified += [self._convert(t) for t in page.get("modified", [])]
                    res.removed += [r["transaction_id"] for r in page.get("removed", []) if r.get("transaction_id")]
                    cur = page.get("next_cursor") or cur
                    if page.get("transactions_update_status") == "NOT_READY" and not page.get("added"):
                        res.not_ready = True
                    if not page.get("has_more"):
                        break
                res.next_cursor = cur
                return res
            except PlaidAPIError as e:
                if e.code == "TRANSACTIONS_SYNC_MUTATION_DURING_PAGINATION":
                    continue
                if e.code in REAUTH_CODES:
                    raise SyncError("ITEM_LOGIN_REQUIRED", "Your bank needs you to sign in again to keep updating.")
                raise SyncError(e.code, e.message)
        raise SyncError("SYNC_RETRY_EXHAUSTED", "Your bank's data kept changing during the update. We'll try again shortly.")

    def revoke(self, access_token: str) -> None:
        try:
            self._post("/item/remove", {"access_token": access_token})
        except PlaidAPIError as e:
            if e.code not in ("ITEM_NOT_FOUND", "INVALID_ACCESS_TOKEN"):
                raise

    # ----------------------------------------------------------------- sandbox helper (tests / demo only)
    def sandbox_public_token(self, institution_id: str = "ins_109508") -> str:
        if self.env != "sandbox":
            raise RuntimeError("sandbox only")
        return self._post("/sandbox/public_token/create", {
            "institution_id": institution_id, "initial_products": ["transactions"],
            "options": {"override_username": "user_transactions_dynamic", "override_password": "any"},
        })["public_token"]

    # ----------------------------------------------------------------- webhook verification
    def webhook_verification_key(self, key_id: str) -> dict:
        return self._post("/webhook_verification_key/get", {"key_id": key_id})["key"]


def from_env() -> PlaidProvider | None:
    cid, secret = os.environ.get("PLAID_CLIENT_ID", "").strip(), os.environ.get("PLAID_SECRET", "").strip()
    if not cid or not secret:
        return None
    return PlaidProvider(cid, secret, os.environ.get("PLAID_ENV", "sandbox").strip() or "sandbox",
                         webhook_url=os.environ.get("PLAID_WEBHOOK_URL", "").strip() or None,
                         redirect_uri=os.environ.get("PLAID_REDIRECT_URI", "").strip() or None)


def _register_from_env() -> None:
    try:
        p = from_env()
    except ValueError as e:
        log.error("Plaid not configured: %s", e)
        return
    if p:
        register(p)


_register_from_env()
