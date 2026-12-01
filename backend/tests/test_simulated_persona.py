"""End-to-end on the simulated persona, whose ground truth is known from the generator.
Checks the PRD's proposed pilot metrics on simulated data (section 2.2)."""
from datetime import datetime

import pytest

from app import ingest, main
from app.provider import SimulatedProvider

from conftest import NY, make_client, set_now

TRUE_RECURRING = {  # merchant -> amounts of real recurring series in the simulated persona
    "Rent Payment Parkview Apts": {1650.0}, "Xfinity": {70.0}, "Verizon": {65.0}, "Planet Fitness": {24.99},
    "Adobe": {22.99}, "Netflix": {17.99}, "Disney+": {13.99}, "Spotify": {11.99}, "Hulu": {7.99},
    "Apple Services": {2.99, 10.99}, "New York Times": {4.0}, "ChatGPT": {20.0}, "Eversource": None,
}


@pytest.fixture
def sim(fake, monkeypatch):
    sp = SimulatedProvider()
    monkeypatch.setattr(ingest, "provider", sp)
    monkeypatch.setattr(main, "provider", sp)
    set_now(datetime(2026, 11, 18, 12, 0, tzinfo=NY))
    c = make_client()
    c.post("/api/auth/register", json={"email": "p@example.com", "password": "password123"})
    for inst in ("sim_bank", "sim_card"):
        assert c.post("/api/connections", json={"public_token": f"public-sim-{inst}"}).status_code == 200
    return c


def test_high_confidence_recurring_precision(sim):
    items = sim.get("/api/recurring").json()["items"]
    high = [r for r in items if r["confidence"] == "high"]
    correct = [r for r in high if r["merchant"] in TRUE_RECURRING
               and (TRUE_RECURRING[r["merchant"]] is None or r["predicted_amount"] in TRUE_RECURRING[r["merchant"]])]
    precision = len(correct) / len(high)
    assert precision >= 0.95, [r["merchant"] for r in high if r not in correct]
    assert len(high) >= 11
    # ChatGPT is new (2 charges): medium, needs confirmation; Amazon Prime (1 annual charge) not detected
    assert {r["merchant"]: r["confidence"] for r in items}.get("ChatGPT") == "medium"
    assert not [r for r in items if r["merchant"] == "Amazon Prime"]


def test_categorization_and_exclusions_on_persona(sim):
    txs = sim.get("/api/transactions").json()
    by_desc = {}
    for t in txs:
        by_desc.setdefault(t["description"], t)
    expect = {
        "NETFLIX.COM 866-579-7172 CA": ("Subscriptions", "spending"),
        "TRADER JOE'S #552 NEW HAVEN CT": ("Groceries", "spending"),
        "RENT PAYMENT - PARKVIEW APTS WEB PMT": ("Housing", "spending"),
        "ACME RESEARCH LLC PAYROLL DIRECT DEP": ("Income", "income"),
        "AUTOPAY PAYMENT - THANK YOU": ("Credit Card Payment", "card_payment"),
        "SANDBOX REWARDS CARD AUTOPAY PAYMENT": ("Credit Card Payment", "card_payment"),
        "ONLINE TRANSFER TO SAVINGS XXXX4410": ("Transfer", "transfer"),
        "ONLINE TRANSFER FROM CHECKING XXXX2281": ("Transfer", "transfer"),
        "SHELL OIL 57444 NEW HAVEN CT": ("Transportation", "spending"),
        "TST* SHAKE SHACK 1234": ("Food & Dining", "spending"),
    }
    for desc, (cat, kind) in expect.items():
        assert (by_desc[desc]["category"], by_desc[desc]["kind"]) == (cat, kind), desc
    needs_review = [t for t in txs if t["category"] == "Needs Review"]
    assert len(needs_review) / len(txs) < 0.10


def test_flaky_bank_delayed_then_needs_reauth(sim):
    r = sim.post("/api/connections", json={"public_token": "public-sim-sim_flaky"})
    assert r.status_code == 200
    health = sim.get("/api/connections").json()["health"]
    assert any(p["kind"] == "delayed" for p in health["problems"])        # EC-18
    cid = r.json()["connection"]["connection_id"]
    sim.post(f"/api/connections/{cid}/sync")
    conns = {c["connection_id"]: c for c in sim.get("/api/connections").json()["connections"]}
    assert conns[cid]["status"] == "reauth_required"                       # EC-01
    r = sim.post("/api/connections", json={"public_token": "public-sim-sim_flaky-reconnect",
                                           "reconnect_connection_id": cid})
    assert r.status_code == 200
    assert sim.post(f"/api/connections/{cid}/sync").json()["ok"]


def test_unsupported_institution_explained(sim):
    r = sim.post("/api/connections", json={"public_token": "public-sim-unsupported_cu"})
    assert r.status_code == 400 and r.json()["detail"]["code"] == "INSTITUTION_NOT_SUPPORTED"   # EC-02


def test_time_moves_forward_pending_posts_without_duplicates(sim):
    before = {(t["description"], t["date"]) for t in sim.get("/api/transactions").json() if t["status"] == "pending"}
    set_now(datetime(2026, 11, 22, 12, 0, tzinfo=NY))
    sim.post("/api/dev/run-jobs")
    txs = sim.get("/api/transactions").json()
    pend_now = {(t["description"], t["date"]) for t in txs if t["status"] == "pending"}
    assert not (before & pend_now)                     # yesterday's pending items are now posted
    ids = [t["transaction_id"] for t in txs]
    assert len(ids) == len(set(ids))


def test_insights_have_one_action_each(sim):
    items = sim.get("/api/insights").json()
    assert 1 <= len(items) <= 5
    for i in items:
        assert set(i["action"]) == {"label", "href"} and i["action"]["href"].startswith("/")
        assert i["tone"] in ("attention", "positive", "neutral")
        assert "unused" not in (i["title"] + i["body"]).lower()      # never claims a subscription is unused
    keys = [i["key"].split(":")[0] for i in items]
    assert "price" in keys                         # Netflix went up
    assert "unreviewed" in keys
    price = next(i for i in items if i["key"].startswith("price"))
    assert price["action"]["label"] == "Review subscription" and "review=" in price["action"]["href"]


def test_insights_without_accounts(fake):
    c = make_client()
    c.post("/api/auth/register", json={"email": "n@example.com", "password": "password123"})
    [i] = c.get("/api/insights").json()
    assert i["key"] == "connect" and i["action"]["href"] == "/settings"
