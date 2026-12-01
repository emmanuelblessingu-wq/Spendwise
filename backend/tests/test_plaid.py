"""Plaid provider + webhooks against a mock Plaid server (no network, no real keys)."""
import base64
import hashlib
import json
import time

import httpx
import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature

from app import db, ingest, main, plaid_webhooks
from app import provider as providers
from app.plaid_provider import PlaidProvider
from app.provider import SyncError

from conftest import make_client


def tx(tid, name, amount, date, acct="acc_chk", pending=False, pending_id=None, pfc="GENERAL_MERCHANDISE", merchant=None):
    return {"transaction_id": tid, "account_id": acct, "name": name, "merchant_name": merchant, "amount": amount,
            "date": date, "pending": pending, "pending_transaction_id": pending_id, "iso_currency_code": "USD",
            "personal_finance_category": {"primary": pfc, "detailed": pfc + "_OTHER"}}


class MockPlaid:
    """Minimal stand-in for Plaid's API. `pages` is a list of /transactions/sync responses keyed by cursor."""

    def __init__(self):
        self.calls: list[tuple[str, dict]] = []
        self.sync_pages: dict[str, dict] = {}
        self.fail: dict[str, dict] = {}       # path -> error body (one-shot)
        self.signing_key = ec.generate_private_key(ec.SECP256R1())

    def jwk(self):
        n = self.signing_key.public_key().public_numbers()
        b = lambda i: base64.urlsafe_b64encode(i.to_bytes(32, "big")).rstrip(b"=").decode()
        return {"alg": "ES256", "crv": "P-256", "kid": "kid1", "kty": "EC", "use": "sig", "x": b(n.x), "y": b(n.y),
                "created_at": 1, "expired_at": None}

    def sign(self, body: bytes, iat=None) -> str:
        b64 = lambda d: base64.urlsafe_b64encode(json.dumps(d).encode()).rstrip(b"=").decode()
        h, p = b64({"alg": "ES256", "kid": "kid1", "typ": "JWT"}), b64({"iat": iat or int(time.time()),
                                                                        "request_body_sha256": hashlib.sha256(body).hexdigest()})
        r, s = decode_dss_signature(self.signing_key.sign(f"{h}.{p}".encode(), ec.ECDSA(hashes.SHA256())))
        sig = base64.urlsafe_b64encode(r.to_bytes(32, "big") + s.to_bytes(32, "big")).rstrip(b"=").decode()
        return f"{h}.{p}.{sig}"

    def __call__(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        path = request.url.path
        self.calls.append((path, body))
        assert body["client_id"] == "cid" and body["secret"] == "sec"
        if path in self.fail:
            return httpx.Response(400, json=self.fail.pop(path))
        if path == "/link/token/create":
            return httpx.Response(200, json={"link_token": "link-sandbox-abc", "expiration": "x", "request_id": "r"})
        if path == "/item/public_token/exchange":
            assert body["public_token"] == "public-sandbox-123"
            return httpx.Response(200, json={"access_token": "access-sandbox-xyz", "item_id": "item_1", "request_id": "r"})
        if path == "/accounts/get":
            return httpx.Response(200, json={
                "item": {"institution_id": "ins_109508", "institution_name": "First Platypus Bank", "item_id": "item_1"},
                "accounts": [
                    {"account_id": "acc_chk", "name": "Plaid Checking", "mask": "0000", "type": "depository", "subtype": "checking",
                     "balances": {"iso_currency_code": "USD"}},
                    {"account_id": "acc_cc", "name": "Plaid Credit Card", "mask": "3333", "type": "credit", "subtype": "credit card",
                     "balances": {"iso_currency_code": "USD"}},
                    {"account_id": "acc_inv", "name": "Plaid IRA", "mask": "5555", "type": "investment", "subtype": "ira",
                     "balances": {"iso_currency_code": "USD"}},
                ]})
        if path == "/transactions/sync":
            page = self.sync_pages.get(body.get("cursor", ""), {"added": [], "modified": [], "removed": [],
                                                                "next_cursor": body.get("cursor", ""), "has_more": False})
            return httpx.Response(200, json={"transactions_update_status": "HISTORICAL_UPDATE_COMPLETE", **page})
        if path == "/item/remove":
            return httpx.Response(200, json={"request_id": "r"})
        if path == "/webhook_verification_key/get":
            return httpx.Response(200, json={"key": self.jwk(), "request_id": "r"})
        return httpx.Response(404, json={"error_code": "NOT_FOUND", "error_message": path})


@pytest.fixture
def plaid(fake, monkeypatch):
    mock = MockPlaid()
    p = PlaidProvider("cid", "sec", "sandbox", transport=httpx.MockTransport(mock), webhook_url="https://example.test/api/webhooks/plaid")
    monkeypatch.setitem(providers._registry, "plaid", p)
    plaid_webhooks._key_cache.clear()
    mock.provider = p
    return mock


def link_plaid(client):
    r = client.post("/api/connections", json={"public_token": "public-sandbox-123", "provider": "plaid"})
    assert r.status_code == 200, r.text
    return r.json()


def test_link_token_requests_only_transactions(client, plaid):
    r = client.post("/api/connections/link-token", json={})
    assert r.status_code == 200 and r.json()["provider"] == "plaid" and r.json()["link_token"] == "link-sandbox-abc"
    _, body = plaid.calls[-1]
    assert body["products"] == ["transactions"] and body["country_codes"] == ["US"]
    assert body["user"]["client_user_id"] == client.user_id and body["webhook"].endswith("/api/webhooks/plaid")
    assert "access_token" not in body


def test_connect_imports_with_pagination_and_maps_categories(client, plaid):
    plaid.sync_pages = {
        "": {"added": [tx("t1", "Uber 063015 SF**POOL**", 6.33, "2026-11-02", pfc="TRANSPORTATION", merchant="Uber"),
                       tx("t2", "Tectra Inc", 500.0, "2026-11-03", acct="acc_cc", pfc="ENTERTAINMENT")],
             "modified": [], "removed": [], "next_cursor": "c1", "has_more": True},
        "c1": {"added": [tx("t3", "INTRST PYMNT", -4.22, "2026-11-04", pfc="INCOME")],
               "modified": [], "removed": [], "next_cursor": "c2", "has_more": False},
    }
    res = link_plaid(client)
    c = res["connection"]
    assert c["provider"] == "plaid" and c["institution"] == "First Platypus Bank"
    assert {a["name"] for a in c["accounts"]} == {"Plaid Checking", "Plaid Credit Card"}   # investment account skipped
    assert res["sync"]["added"] == 3
    txs = {t["description"]: t for t in client.get("/api/transactions").json()}
    assert txs["Uber 063015 SF**POOL**"]["category"] == "Transportation"
    assert txs["INTRST PYMNT"]["kind"] == "income"
    row = db.row("SELECT provider_item_id, sync_cursor FROM bank_connections")
    assert row == {"provider_item_id": "item_1", "sync_cursor": "c2"}
    secret = db.row("SELECT token_ciphertext FROM provider_secrets")["token_ciphertext"]
    assert b"access-sandbox-xyz" not in secret                       # stored encrypted
    assert "access-sandbox" not in json.dumps(client.get("/api/connections").json())


def test_pending_to_posted_and_removed(client, plaid):
    plaid.sync_pages = {"": {"added": [tx("p1", "TST* SHAKE SHACK", 40.0, "2026-11-05", acct="acc_cc", pending=True, pfc="FOOD_AND_DRINK")],
                             "modified": [], "removed": [], "next_cursor": "c1", "has_more": False}}
    res = link_plaid(client)
    plaid.sync_pages["c1"] = {"added": [tx("t1", "TST* SHAKE SHACK", 47.2, "2026-11-05", acct="acc_cc", pending_id="p1", pfc="FOOD_AND_DRINK")],
                              "modified": [], "removed": [{"transaction_id": "p1"}], "next_cursor": "c2", "has_more": False}
    client.post(f"/api/connections/{res['connection']['connection_id']}/sync")
    txs = client.get("/api/transactions").json()
    assert len(txs) == 1 and txs[0]["amount"] == 47.2 and txs[0]["status"] == "posted"


def test_mutation_during_pagination_restarts_from_original_cursor(plaid):
    p = plaid.provider
    plaid.sync_pages = {"": {"added": [tx("a", "A", 1.0, "2026-11-01")], "modified": [], "removed": [], "next_cursor": "c1", "has_more": True},
                        "c1": {"added": [tx("b", "B", 2.0, "2026-11-01")], "modified": [], "removed": [], "next_cursor": "c2", "has_more": False}}
    real = plaid.__call__
    state = {"failed": False}

    def flaky(request):
        body = json.loads(request.content)
        if request.url.path == "/transactions/sync" and body.get("cursor") == "c1" and not state["failed"]:
            state["failed"] = True
            return httpx.Response(400, json={"error_code": "TRANSACTIONS_SYNC_MUTATION_DURING_PAGINATION", "error_message": "x"})
        return real(request)

    p._http = httpx.Client(base_url="https://sandbox.plaid.com", transport=httpx.MockTransport(flaky))
    res = p.sync("access-sandbox-xyz", None, None)
    assert [t["transaction_id"] for t in res.added] == ["a", "b"]          # no duplicates from the failed attempt
    assert res.next_cursor == "c2"


def test_not_ready_keeps_connection_importing(client, plaid):
    plaid.sync_pages = {"": {"added": [], "modified": [], "removed": [], "next_cursor": "", "has_more": False,
                             "transactions_update_status": "NOT_READY"}}
    res = link_plaid(client)
    assert res["connection"]["status"] == "syncing"
    health = client.get("/api/connections").json()["health"]
    assert health["problems"][0]["kind"] == "importing"


def test_login_required_maps_to_reconnect_and_update_mode(client, plaid):
    res = link_plaid(client)
    cid = res["connection"]["connection_id"]
    plaid.fail["/transactions/sync"] = {"error_code": "ITEM_LOGIN_REQUIRED", "error_message": "login required",
                                        "display_message": None}
    client.post(f"/api/connections/{cid}/sync")
    assert client.get("/api/connections").json()["connections"][0]["status"] == "reauth_required"
    r = client.post("/api/connections/link-token", json={"reconnect_connection_id": cid}).json()
    assert r["update_mode"] is True
    _, body = plaid.calls[-1]
    assert body["access_token"] == "access-sandbox-xyz" and "products" not in body
    r = client.post(f"/api/connections/{cid}/reconnected")
    assert r.status_code == 200 and r.json()["connection"]["status"] == "active"


def test_link_errors_are_shown_and_nothing_saved(client, plaid):
    plaid.fail["/item/public_token/exchange"] = {"error_code": "INVALID_PUBLIC_TOKEN", "error_message": "bad",
                                                 "display_message": "Please try connecting again."}
    r = client.post("/api/connections", json={"public_token": "public-sandbox-123", "provider": "plaid"})
    assert r.status_code == 400 and r.json()["detail"]["message"] == "Please try connecting again."
    assert db.row("SELECT COUNT(*) n FROM bank_connections")["n"] == 0


def test_disconnect_removes_item_at_plaid(client, plaid):
    res = link_plaid(client)
    client.post(f"/api/connections/{res['connection']['connection_id']}/disconnect", json={"delete_data": True})
    assert ("/item/remove", {"client_id": "cid", "secret": "sec", "access_token": "access-sandbox-xyz"}) in plaid.calls
    assert db.row("SELECT COUNT(*) n FROM provider_secrets")["n"] == 0


def post_webhook(client, plaid, payload: dict, sign=True, iat=None):
    body = json.dumps(payload).encode()
    headers = {"Content-Type": "application/json"}
    if sign:
        headers["Plaid-Verification"] = plaid.sign(body, iat)
    return client.post("/api/webhooks/plaid", content=body, headers=headers)


def test_signed_webhook_triggers_sync(client, plaid):
    res = link_plaid(client)
    plaid.sync_pages[""] = plaid.sync_pages.get("", {"added": [], "modified": [], "removed": [], "next_cursor": "", "has_more": False})
    cursor = db.row("SELECT sync_cursor FROM bank_connections")["sync_cursor"] or ""
    plaid.sync_pages[cursor] = {"added": [tx("n1", "NETFLIX.COM", 17.99, "2026-11-06", acct="acc_cc", pfc="ENTERTAINMENT")],
                                "modified": [], "removed": [], "next_cursor": "c9", "has_more": False}
    raw = make_client()        # Plaid's servers: no session cookie, no X-SpendWise header
    raw.headers.pop("X-SpendWise")
    r = post_webhook(raw, plaid, {"webhook_type": "TRANSACTIONS", "webhook_code": "SYNC_UPDATES_AVAILABLE", "item_id": "item_1"})
    assert r.status_code == 200
    assert any(t["description"] == "NETFLIX.COM" for t in client.get("/api/transactions").json())
    # replaying the same webhook is harmless
    post_webhook(raw, plaid, {"webhook_type": "TRANSACTIONS", "webhook_code": "SYNC_UPDATES_AVAILABLE", "item_id": "item_1"})
    assert len([t for t in client.get("/api/transactions").json() if t["description"] == "NETFLIX.COM"]) == 1


def test_unsigned_forged_or_stale_webhooks_rejected(client, plaid):
    link_plaid(client)
    raw = make_client()
    payload = {"webhook_type": "TRANSACTIONS", "webhook_code": "SYNC_UPDATES_AVAILABLE", "item_id": "item_1"}
    assert post_webhook(raw, plaid, payload, sign=False).status_code == 401
    assert post_webhook(raw, plaid, payload, iat=int(time.time()) - 3600).status_code == 401
    body = json.dumps(payload).encode()
    tampered = json.dumps({**payload, "item_id": "item_other"}).encode()
    r = raw.post("/api/webhooks/plaid", content=tampered, headers={"Plaid-Verification": plaid.sign(body), "Content-Type": "application/json"})
    assert r.status_code == 401


def test_item_webhook_marks_reconnect_needed(client, plaid):
    link_plaid(client)
    r = post_webhook(make_client(), plaid, {"webhook_type": "ITEM", "webhook_code": "PENDING_EXPIRATION", "item_id": "item_1"})
    assert r.status_code == 200
    assert client.get("/api/connections").json()["connections"][0]["status"] == "reauth_required"
    assert any(e["event_type"] == "sync_problem" for e in client.get("/api/notifications").json()["inbox"])


def test_secrets_redacted_from_logs():
    from app.core import redact
    assert "abc" not in redact('{"client_id": "cid", "secret": "abc", "access_token": "access-production-abc"}')
