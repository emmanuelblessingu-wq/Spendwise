import os
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

os.environ["SPENDWISE_JOBS"] = "0"
# Never let tests use real Plaid keys from backend/.env (they'd hit the network and create real Items).
os.environ["PLAID_CLIENT_ID"] = ""
os.environ["PLAID_SECRET"] = ""
os.environ["SPENDWISE_DEV"] = "1"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app import core, db, ingest, main, notifications  # noqa: E402
from app.provider import LinkError, LinkResult, SyncError, SyncResult  # noqa: E402

NY = ZoneInfo("America/New_York")


class FakeProvider:
    """Scripted provider: tests put transactions in `txns` and the next sync returns the diff."""
    name = "fake"

    def __init__(self):
        self.txns: dict[str, dict] = {}
        self.snapshots: dict[str, dict] = {}
        self.fail_sync: str | None = None
        self.extra_added: list = []     # raw (possibly malformed) payloads to add on next sync
        self.replay_last = False        # resend the previous batch (duplicate webhook)
        self.revoked: set[str] = set()
        self._last: SyncResult | None = None

    def institutions(self):
        return [{"id": "fake_bank", "name": "Fake Bank", "supported": True, "description": ""}]

    def create_link_token(self, user_id):
        return "link-fake"

    def exchange_public_token(self, public_token, user_seed, now):
        if public_token == "public-bad":
            raise LinkError("INVALID_CREDENTIALS", "Authorization failed")
        return LinkResult(f"access-fake-{user_seed}", "item-1", "fake_bank", "Fake Bank", [
            {"provider_account_id": "chk", "name": "Checking", "mask": "1111", "type": "depository",
             "subtype": "checking", "currency": "USD"},
            {"provider_account_id": "sav", "name": "Savings", "mask": "2222", "type": "depository",
             "subtype": "savings", "currency": "USD"},
            {"provider_account_id": "cc", "name": "Card", "mask": "3333", "type": "credit",
             "subtype": "credit card", "currency": "USD"},
        ])

    def sync(self, access_token, cursor, now):
        if access_token in self.revoked:
            raise SyncError("ITEM_REVOKED", "revoked")
        if self.fail_sync:
            raise SyncError(self.fail_sync, "The bank needs you to sign in again.")
        if self.replay_last and self._last:
            return self._last
        old = self.snapshots.get(cursor or "", {})
        new = {k: dict(v) for k, v in self.txns.items()}
        res = SyncResult(added=[t for k, t in new.items() if k not in old] + self.extra_added,
                         modified=[t for k, t in new.items() if k in old and old[k] != t],
                         removed=[k for k in old if k not in new], history_start="2025-01-01")
        self.extra_added = []
        res.next_cursor = f"c{len(self.snapshots) + 1}"
        self.snapshots[res.next_cursor] = new
        self._last = res
        return res

    def revoke(self, access_token):
        self.revoked.add(access_token)

    # helpers
    def add(self, tid, acct, name, amount, date, pending=False, pending_id=None, currency="USD"):
        self.txns[tid] = {"transaction_id": tid, "account_id": acct, "name": name, "amount": amount, "date": date,
                          "pending": pending, "pending_transaction_id": pending_id, "iso_currency_code": currency,
                          "category": None, "merchant_name": None}


@pytest.fixture
def fake(tmp_path, monkeypatch):
    db.set_db_path(tmp_path / "test.db")
    db._initialized.discard(str(tmp_path / "test.db"))
    fp = FakeProvider()
    monkeypatch.setattr(ingest, "provider", fp)
    monkeypatch.setattr(main, "provider", fp)
    notifications.gateway.outbox.clear()
    notifications.gateway.fail_next = 0
    set_now(datetime(2026, 11, 1, 12, 0, tzinfo=NY))
    yield fp
    core.set_clock(None)


def set_now(dt: datetime):
    core.set_clock(dt)


def make_client():
    return TestClient(main.app, headers={"X-SpendWise": "1"})


@pytest.fixture
def client(fake):
    c = make_client()
    r = c.post("/api/auth/register", json={"email": "u1@example.com", "password": "password123",
                                           "time_zone": "America/New_York"})
    assert r.status_code == 200
    c.user_id = r.json()["user_id"]
    return c


def link(client):
    r = client.post("/api/connections", json={"public_token": "public-fake"})
    assert r.status_code == 200, r.text
    return r.json()["connection"]


def acct_ids(client):
    return {a["name"]: a["account_id"] for a in client.get("/api/accounts").json()}
