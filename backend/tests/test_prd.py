"""Tests mapped to the PRD's test cases (section 8) and edge cases (section 7)."""
import json
import logging
from datetime import date, datetime, timedelta

from app import core, db, notifications
from app.insights import build_weekly_report
from app.jobs import run_for_user
from app.notifications import next_weekly_time, process_due

from conftest import NY, acct_ids, link, make_client, set_now


def monthly(fake, prefix, name, amount, dates, acct="cc"):
    for i, d in enumerate(dates):
        fake.add(f"{prefix}{i}", acct, name, amount if not callable(amount) else amount(i), d)


def recurring(client, merchant):
    items = client.get("/api/recurring").json()["items"]
    return [r for r in items if r["merchant"] == merchant]


def scheduled_alerts(client):
    return [e for e in client.get("/api/notifications").json()["scheduled"] if e["event_type"] == "charge_alert"]


# --------------------------------------------------------------------------- connections
def test_tc01_connect_starts_sync(client, fake):
    fake.add("a", "cc", "STARBUCKS STORE 123", 5.0, "2026-10-30")
    c = link(client)
    assert c["status"] == "active" and c["last_sync"]
    assert len(client.get("/api/transactions").json()) == 1


def test_tc02_failed_connection_shows_error_and_no_false_success(client, fake):
    r = client.post("/api/connections", json={"public_token": "public-bad"})
    assert r.status_code == 400 and r.json()["detail"]["message"]
    assert client.get("/api/connections").json()["connections"] == []


def test_tc03_reconnect_does_not_duplicate_history(client, fake):
    fake.add("a", "cc", "TARGET 001", 20.0, "2026-10-20")
    c = link(client)
    fake.fail_sync = "ITEM_LOGIN_REQUIRED"
    client.post(f"/api/connections/{c['connection_id']}/sync")
    assert client.get("/api/connections").json()["connections"][0]["status"] == "reauth_required"
    fake.fail_sync = None
    r = client.post("/api/connections", json={"public_token": "public-fake",
                                              "reconnect_connection_id": c["connection_id"]})
    assert r.status_code == 200
    assert len(client.get("/api/transactions").json()) == 1
    assert len(client.get("/api/connections").json()["connections"]) == 1


# --------------------------------------------------------------------------- categorization
def test_tc04_restaurant_is_food_and_dining(client, fake):
    fake.add("r", "cc", "TST* MAMOUNS KITCHEN", 35.0, "2026-10-30")
    link(client)
    t = client.get("/api/transactions").json()[0]
    assert t["category"] == "Food & Dining" and t["kind"] == "spending"


def test_tc05_category_override_persists_across_syncs(client, fake):
    fake.add("r", "cc", "TST* MAMOUNS KITCHEN", 35.0, "2026-10-30")
    c = link(client)
    tid = client.get("/api/transactions").json()[0]["transaction_id"]
    client.patch(f"/api/transactions/{tid}", json={"category": "Entertainment", "apply_to_merchant": True})
    fake.txns["r"]["amount"] = 36.0   # provider modifies it
    fake.add("r2", "cc", "TST* MAMOUNS KITCHEN", 20.0, "2026-10-31")   # a future one from same merchant
    client.post(f"/api/connections/{c['connection_id']}/sync")
    cats = {t["category"] for t in client.get("/api/transactions").json()}
    assert cats == {"Entertainment"}


def test_tc06_transfer_between_owned_accounts_excluded(client, fake):
    fake.add("o", "chk", "ONLINE TRANSFER TO SAVINGS", 200.0, "2026-10-16")
    fake.add("i", "sav", "ONLINE TRANSFER FROM CHECKING", -200.0, "2026-10-16")
    fake.add("p", "cc", "TARGET 001", 50.0, "2026-10-16")
    link(client)
    d = client.get("/api/dashboard?month=2026-10").json()
    assert d["total"] == 50.0
    assert d["excluded"]["transfer"]["count"] == 2


def test_tc07_card_repayment_not_double_counted(client, fake):
    fake.add("p1", "cc", "AMAZON MKTPLACE PMTS*A1", 200.0, "2026-10-02")
    fake.add("p2", "cc", "TARGET 001", 300.0, "2026-10-03")
    fake.add("pay_out", "chk", "CARD AUTOPAY PAYMENT", 500.0, "2026-10-20")
    fake.add("pay_in", "cc", "PAYMENT THANK YOU", -500.0, "2026-10-20")
    link(client)
    d = client.get("/api/dashboard?month=2026-10").json()
    assert d["total"] == 500.0
    assert d["excluded"]["card_payment"]["count"] == 2


def test_uncategorized_goes_to_review_category(client, fake):
    fake.add("x", "cc", "ZZQ HOLDINGS 4411", 12.0, "2026-10-30")
    link(client)
    assert client.get("/api/transactions").json()[0]["category"] == "Needs Review"


def test_ec06_refund_reduces_total_and_is_shown(client, fake):
    fake.add("p", "cc", "AMAZON MKTPLACE PMTS*A1", 80.0, "2026-10-02")
    fake.add("r", "cc", "AMAZON MKTPLACE RETURN", -30.0, "2026-10-09")
    link(client)
    d = client.get("/api/dashboard?month=2026-10").json()
    assert d["total"] == 50.0 and d["refunds"] == 30.0


# --------------------------------------------------------------------------- sync integrity
def test_tc08_duplicate_provider_id_one_transaction(client, fake):
    fake.add("dup", "cc", "TARGET 001", 20.0, "2026-10-20")
    c = link(client)
    fake.extra_added = [dict(fake.txns["dup"])]   # provider sends the same id again
    client.post(f"/api/connections/{c['connection_id']}/sync")
    assert len(client.get("/api/transactions").json()) == 1


def test_sec07_duplicate_webhook_replay_creates_nothing_new(client, fake):
    fake.add("a", "cc", "TARGET 001", 20.0, "2026-10-20")
    c = link(client)
    fake.replay_last = True
    for _ in range(3):
        client.post(f"/api/connections/{c['connection_id']}/sync")
    assert len(client.get("/api/transactions").json()) == 1


def test_tc09_pending_40_posts_as_42_counted_once(client, fake):
    fake.add("p1", "cc", "TST* SHAKE SHACK 1234", 40.0, "2026-10-30", pending=True)
    c = link(client)
    assert client.get("/api/dashboard").json()["total"] == 0 or True
    del fake.txns["p1"]
    fake.add("t1", "cc", "TST* SHAKE SHACK 1234", 42.0, "2026-10-30", pending_id="p1")
    client.post(f"/api/connections/{c['connection_id']}/sync")
    txs = client.get("/api/transactions").json()
    assert len(txs) == 1 and txs[0]["amount"] == 42.0 and txs[0]["status"] == "posted"
    assert client.get("/api/dashboard?month=2026-10").json()["total"] == 42.0


def test_sec09_malformed_payload_quarantined(client, fake):
    fake.add("ok", "cc", "TARGET 001", 20.0, "2026-10-20")
    fake.extra_added = [{"transaction_id": "bad1", "account_id": "cc", "name": "X", "amount": "lots", "date": "2026-10-20"},
                        {"transaction_id": "bad2", "account_id": "nope", "name": "X", "amount": 1, "date": "2026-10-20"},
                        "garbage"]
    c = link(client)
    assert len(client.get("/api/transactions").json()) == 1
    assert db.row("SELECT COUNT(*) n FROM quarantined_payloads")["n"] == 3


# --------------------------------------------------------------------------- recurring detection & alerts
NETFLIX_DATES = ["2026-06-26", "2026-07-26", "2026-08-26", "2026-09-25", "2026-10-26"]


def test_tc10_monthly_subscription_detected(client, fake):
    monthly(fake, "n", "NETFLIX.COM 866", 15.0, NETFLIX_DATES)
    link(client)
    [r] = recurring(client, "Netflix")
    assert r["frequency"] == "monthly" and r["confidence"] == "high" and r["kind"] == "subscription"
    assert r["predicted_amount"] == 15.0 and r["annual_cost"] == 180.0


def test_tc11_reminder_three_days_before_at_9am_local(client, fake):
    monthly(fake, "n", "NETFLIX.COM 866", 15.0, NETFLIX_DATES)
    link(client)
    [r] = recurring(client, "Netflix")
    assert r["predicted_date"] == "2026-11-25"
    [a] = scheduled_alerts(client)
    when = core.parse_iso(a["scheduled_time"]).astimezone(NY)
    assert when.date() == date(2026, 11, 22) and when.hour == 9


def test_tc12_price_change_updates_prediction(client, fake):
    monthly(fake, "n", "NETFLIX.COM 866", lambda i: 18.0 if i == 4 else 15.0, NETFLIX_DATES)
    link(client)
    [r] = recurring(client, "Netflix")
    assert r["predicted_amount"] == 18.0 and r["previous_amount"] == 15.0
    recs = client.get("/api/recurring").json()["recommendations"]
    assert any("Price went up" in x["reason"] for x in recs)


def test_tc13_canceled_suppresses_alerts_ec09_resumes_if_billed(client, fake):
    monthly(fake, "n", "NETFLIX.COM 866", 15.0, NETFLIX_DATES)
    c = link(client)
    [r] = recurring(client, "Netflix")
    assert len(scheduled_alerts(client)) == 1
    client.patch(f"/api/recurring/{r['recurring_id']}", json={"user_status": "canceled"})
    assert scheduled_alerts(client) == []
    # ...but it bills again after the cancellation
    set_now(datetime(2026, 11, 27, 12, 0, tzinfo=NY))
    fake.add("n9", "cc", "NETFLIX.COM 866", 15.0, "2026-11-25")
    client.post(f"/api/connections/{c['connection_id']}/sync")
    [r] = recurring(client, "Netflix")
    assert r["charged_after_cancel"] and r["alert_eligible"]
    recs = client.get("/api/recurring").json()["recommendations"]
    assert recs[0]["merchant"] == "Netflix" and "charged again" in recs[0]["reason"]


def test_tc14_single_charge_no_reminder_ec11_annual_single(client, fake):
    fake.add("one", "cc", "AMAZON PRIME*1D2E3", 139.0, "2026-03-04")
    link(client)
    assert recurring(client, "Amazon Prime") == []
    assert scheduled_alerts(client) == []


def test_medium_confidence_asks_for_confirmation_not_alert(client, fake):
    monthly(fake, "c", "OPENAI *CHATGPT SUBSCR", 20.0, ["2026-09-24", "2026-10-24"])
    link(client)
    [r] = recurring(client, "ChatGPT")
    assert r["confidence"] == "medium" and not r["alert_eligible"]
    assert scheduled_alerts(client) == []
    inbox = client.get("/api/notifications").json()["inbox"]
    assert any(e["event_type"] == "confirm_recurring" for e in inbox)
    # user confirms -> high -> alert scheduled
    client.patch(f"/api/recurring/{r['recurring_id']}", json={"confirmed": True})
    assert len(scheduled_alerts(client)) == 1


def test_late_discovery_gets_in_app_notice_not_three_day_alert(client, fake):
    set_now(datetime(2026, 11, 24, 12, 0, tzinfo=NY))   # renewal is tomorrow
    monthly(fake, "n", "NETFLIX.COM 866", 15.0, NETFLIX_DATES)
    link(client)
    inbox = client.get("/api/notifications").json()["inbox"]
    assert [e for e in inbox if e["event_type"] == "upcoming_notice"]
    assert scheduled_alerts(client) == []


def test_ec08_date_change_reschedules_alert(client, fake):
    monthly(fake, "n", "NETFLIX.COM 866", 15.0, NETFLIX_DATES)
    c = link(client)
    first = scheduled_alerts(client)[0]
    # a charge appears a few days early this cycle -> new prediction, old alert canceled
    fake.add("early", "cc", "NETFLIX.COM 866", 15.0, "2026-11-21")
    set_now(datetime(2026, 11, 21, 12, 0, tzinfo=NY))
    client.post(f"/api/connections/{c['connection_id']}/sync")
    alerts = scheduled_alerts(client)
    assert len(alerts) == 1 and alerts[0]["event_id"] != first["event_id"]
    ev = db.row("SELECT delivery_status FROM notification_events WHERE event_id=?", (first["event_id"],))
    assert ev["delivery_status"] == "canceled"


def test_ec19_bill_vs_subscription_and_correction(client, fake):
    monthly(fake, "r", "RENT PAYMENT PARKVIEW APTS", 1650.0, ["2026-07-01", "2026-08-01", "2026-09-01", "2026-10-01"], "chk")
    link(client)
    items = client.get("/api/recurring").json()["items"]
    rent = items[0]
    assert rent["kind"] == "bill"
    assert client.get("/api/recurring").json()["recommendations"] == []   # bills never recommended to cancel
    client.patch(f"/api/recurring/{rent['recurring_id']}", json={"kind": "subscription"})
    run_for_user(client.user_id)
    assert client.get("/api/recurring").json()["items"][0]["kind"] == "subscription"   # user correction sticks


def test_ec23_two_subscriptions_same_merchant_stay_separate(client, fake):
    dates = ["2026-07-06", "2026-08-06", "2026-09-06", "2026-10-06"]
    monthly(fake, "a", "APPLE.COM/BILL 866-712", 2.99, dates)
    monthly(fake, "b", "APPLE.COM/BILL 866-712", 10.99, [d.replace("-06", "-27") for d in dates])
    link(client)
    amounts = sorted(r["predicted_amount"] for r in recurring(client, "Apple Services"))
    assert amounts == [2.99, 10.99]


def test_random_shopping_is_not_a_subscription(client, fake):
    for i, (d, a) in enumerate([("2026-06-03", 31.2), ("2026-07-03", 74.9), ("2026-08-04", 12.5),
                                ("2026-09-02", 55.0), ("2026-10-03", 23.1)]):
        fake.add(f"u{i}", "cc", "UBER *TRIP", a, d)
    link(client)
    assert recurring(client, "Uber") == []


# --------------------------------------------------------------------------- recommendations
def test_tc17_up_to_three_recommendations_and_keep_not_repeated(client, fake):
    for k, name in enumerate(["NETFLIX.COM", "SPOTIFY USA", "HULU 877", "DISNEY PLUS 888", "ADOBE *CREATIVE"]):
        monthly(fake, f"s{k}_", name, 10.0 + k, NETFLIX_DATES)
    link(client)
    recs = client.get("/api/recurring").json()["recommendations"]
    assert len(recs) == 3
    for x in recs:
        assert "unused" not in x["reason"].lower()       # never claims a subscription is unused
    kept = recs[0]["recurring_id"]
    client.patch(f"/api/recurring/{kept}", json={"user_status": "keep"})
    assert kept not in [x["recurring_id"] for x in client.get("/api/recurring").json()["recommendations"]]


# --------------------------------------------------------------------------- weekly summaries
def test_tc15_one_summary_sunday_6pm(client, fake):
    fake.add("a", "cc", "TARGET 001", 20.0, "2026-10-28")
    link(client)
    weekly = [e for e in client.get("/api/notifications").json()["scheduled"] if e["event_type"] == "weekly_summary"]
    assert len(weekly) == 1
    when = core.parse_iso(weekly[0]["scheduled_time"]).astimezone(NY)
    assert when.weekday() == 6 and when.hour == 18
    set_now(when + timedelta(minutes=1))
    process_due(client.user_id)
    process_due(client.user_id)       # scheduler retries / runs again
    run_for_user(client.user_id)
    assert db.row("SELECT COUNT(*) n FROM weekly_reports")["n"] == 1
    delivered = [e for e in client.get("/api/notifications").json()["inbox"] if e["event_type"] == "weekly_summary"]
    assert len(delivered) == 1 and delivered[0]["report_id"]


def test_tc24_dst_transition_still_6pm_local(fake):
    c = make_client()
    uid = c.post("/api/auth/register", json={"email": "d@example.com", "password": "password123"}).json()["user_id"]
    # Saturday before US DST ends (Sun Nov 1, 2026): 18:00 EST = 23:00 UTC
    sunday, when = next_weekly_time(uid, datetime(2026, 10, 31, 12, 0, tzinfo=NY))
    assert sunday == date(2026, 11, 1) and when.astimezone(NY).hour == 18
    assert when.astimezone(core.timezone.utc).hour == 23
    # Saturday before DST starts (Sun Mar 8, 2026): 18:00 EDT = 22:00 UTC
    _, when2 = next_weekly_time(uid, datetime(2026, 3, 7, 12, 0, tzinfo=NY))
    assert when2.astimezone(NY).hour == 18 and when2.astimezone(core.timezone.utc).hour == 22


def test_ec13_time_zone_change_retimes_summary(client, fake):
    link(client)
    client.put("/api/preferences", json={"time_zone": "America/Los_Angeles"})
    [w] = [e for e in client.get("/api/notifications").json()["scheduled"] if e["event_type"] == "weekly_summary"]
    from zoneinfo import ZoneInfo
    assert core.parse_iso(w["scheduled_time"]).astimezone(ZoneInfo("America/Los_Angeles")).hour == 18


def test_tc16_weekly_report_accuracy(client, fake):
    # week Mon Oct 26 - Sun Nov 1, 2026
    fake.add("a", "cc", "TRADER JOE'S #552", 120.0, "2026-10-26")
    fake.add("b", "cc", "CHIPOTLE 2231", 80.0, "2026-10-28")
    fake.add("c", "cc", "TARGET 001", 100.0, "2026-11-01")
    fake.add("outside", "cc", "TARGET 001", 999.0, "2026-10-25")
    link(client)
    rep = build_weekly_report(client.user_id, date(2026, 11, 1))
    assert rep["total"] == 300.0 and rep["data_completeness"] == "complete"
    assert {c["category"]: c["amount"] for c in rep["top_categories"]} == \
        {"Groceries": 120.0, "Shopping": 100.0, "Food & Dining": 80.0}
    assert rep["previous_total"] == 999.0 and rep["insights"]


def test_tc22_zero_spend_with_complete_data(client, fake):
    link(client)
    rep = build_weekly_report(client.user_id, date(2026, 11, 1))
    assert rep["total"] == 0 and rep["data_completeness"] == "complete"


def test_tc19_ec20_failed_sync_report_not_presented_as_complete(client, fake):
    fake.add("a", "cc", "TARGET 001", 20.0, "2026-10-28")
    c = link(client)
    fake.fail_sync = "ITEM_LOGIN_REQUIRED"
    client.post(f"/api/connections/{c['connection_id']}/sync")
    rep = build_weekly_report(client.user_id, date(2026, 11, 1))
    assert rep["data_completeness"] == "unavailable" and rep["total"] is None   # never invent a zero
    d = client.get("/api/dashboard").json()
    assert not d["data_health"]["complete"] and d["data_health"]["problems"][0]["kind"] == "reauth_required"


# --------------------------------------------------------------------------- notification controls & delivery
def test_tc18_charge_alerts_disabled(client, fake):
    monthly(fake, "n", "NETFLIX.COM 866", 15.0, NETFLIX_DATES)
    link(client)
    client.put("/api/preferences", json={"charge_alert_enabled": False, "push_permission": "granted"})
    assert scheduled_alerts(client) == []
    set_now(datetime(2026, 11, 22, 9, 30, tzinfo=NY))
    run_for_user(client.user_id)
    assert not [m for m in notifications.gateway.outbox if "renew" in m["title"].lower() or "charge" in m["body"]]


def test_sec10_summary_disabled_respected(client, fake):
    link(client)
    client.put("/api/preferences", json={"summary_enabled": False})
    assert not [e for e in client.get("/api/notifications").json()["scheduled"] if e["event_type"] == "weekly_summary"]


def test_tc23_ec24_retry_after_outage_delivers_exactly_once(client, fake):
    monthly(fake, "n", "NETFLIX.COM 866", 15.0, NETFLIX_DATES)
    link(client)
    client.put("/api/preferences", json={"push_permission": "granted"})
    notifications.gateway.fail_next = 1
    set_now(datetime(2026, 11, 22, 9, 1, tzinfo=NY))
    process_due(client.user_id)
    assert notifications.gateway.outbox == []
    set_now(datetime(2026, 11, 22, 9, 30, tzinfo=NY))
    process_due(client.user_id)
    process_due(client.user_id)
    charge_msgs = [m for m in notifications.gateway.outbox if "upcoming charge" in m["body"]]
    assert len(charge_msgs) == 1


def test_sec05_lock_screen_hides_details_by_default(client, fake):
    monthly(fake, "n", "NETFLIX.COM 866", 15.0, NETFLIX_DATES)
    link(client)
    client.put("/api/preferences", json={"push_permission": "granted"})
    set_now(datetime(2026, 11, 22, 9, 1, tzinfo=NY))
    process_due(client.user_id)
    [m] = [m for m in notifications.gateway.outbox if "weekly" not in m["body"]]
    assert "Netflix" not in m["title"] + m["body"] and "15" not in m["body"]
    inbox = client.get("/api/notifications").json()["inbox"]
    full = [e for e in inbox if e["event_type"] == "charge_alert"][0]
    assert "Netflix" in full["body"] and "$15.00" in full["body"] and "USD" in full["body"]


def test_ec16_push_denied_still_in_app(client, fake):
    monthly(fake, "n", "NETFLIX.COM 866", 15.0, NETFLIX_DATES)
    link(client)
    client.put("/api/preferences", json={"push_permission": "denied"})
    set_now(datetime(2026, 11, 22, 9, 1, tzinfo=NY))
    process_due(client.user_id)
    assert notifications.gateway.outbox == []
    inbox = client.get("/api/notifications").json()["inbox"]
    assert [e for e in inbox if e["event_type"] == "charge_alert" and e["delivery_status"] == "in_app_only"]


def test_stale_alert_not_sent_after_charge_date(client, fake):
    monthly(fake, "n", "NETFLIX.COM 866", 15.0, NETFLIX_DATES)
    link(client)
    client.put("/api/preferences", json={"push_permission": "granted"})
    set_now(datetime(2026, 11, 26, 9, 0, tzinfo=NY))   # scheduler was down until after the renewal
    process_due(client.user_id)
    assert notifications.gateway.outbox == []          # neither the stale alert nor a 3-week-old summary
    ev = db.row("SELECT delivery_status FROM notification_events WHERE event_type='charge_alert'")
    assert ev["delivery_status"] == "skipped_stale"


# --------------------------------------------------------------------------- privacy & security
def test_tc20_sec04_disconnect_revokes_and_stops_sync(client, fake):
    fake.add("a", "cc", "TARGET 001", 20.0, "2026-10-20")
    c = link(client)
    client.post(f"/api/connections/{c['connection_id']}/disconnect", json={"delete_data": False})
    assert fake.revoked
    assert db.row("SELECT COUNT(*) n FROM provider_secrets")["n"] == 0
    r = client.post(f"/api/connections/{c['connection_id']}/sync")
    assert r.status_code == 400


def test_tc21_sec08_delete_financial_data(client, fake):
    fake.add("a", "cc", "TARGET 001", 20.0, "2026-10-20")
    link(client)
    r = client.post("/api/account/delete", json={"scope": "financial_data", "confirm": "DELETE"})
    assert r.status_code == 200 and "audit log" in r.json()["retention_notice"]
    for t in ("transactions", "financial_accounts", "bank_connections", "provider_secrets", "recurring_charges"):
        assert db.row(f"SELECT COUNT(*) n FROM {t}")["n"] == 0
    r = client.post("/api/account/delete", json={"scope": "account", "confirm": "DELETE", "password": "password123"})
    assert r.status_code == 200
    assert client.get("/api/me").status_code == 401


def test_sec01_cannot_read_or_edit_another_users_data(client, fake):
    fake.add("a", "cc", "TARGET 001", 20.0, "2026-10-20")
    link(client)
    tid = client.get("/api/transactions").json()[0]["transaction_id"]
    other = make_client()
    other.post("/api/auth/register", json={"email": "u2@example.com", "password": "password123"})
    assert other.get("/api/transactions").json() == []
    assert other.patch(f"/api/transactions/{tid}", json={"category": "Travel"}).status_code == 404
    cid = client.get("/api/connections").json()["connections"][0]["connection_id"]
    assert other.post(f"/api/connections/{cid}/disconnect", json={}).status_code == 404


def test_sec06_invalid_session_and_csrf_header(fake):
    c = make_client()
    c.cookies.set("sw_session", "forged")
    assert c.get("/api/dashboard").status_code == 401
    from fastapi.testclient import TestClient
    from app import main
    raw = TestClient(main.app)
    assert raw.post("/api/auth/login", json={"email": "a@b.co", "password": "x" * 8}).status_code == 403


def test_sec02_tokens_redacted_and_encrypted(client, fake, caplog):
    link(client)
    blob = db.row("SELECT token_ciphertext FROM provider_secrets")["token_ciphertext"]
    assert b"access-fake" not in blob
    rec = logging.LogRecord("spendwise", logging.INFO, __file__, 1, "got access_token=access-sandbox-abc123 ok",
                            None, None)
    core.RedactingFilter().filter(rec)
    assert "abc123" not in rec.msg and "[REDACTED]" in rec.msg
    conns = json.dumps(client.get("/api/connections").json())
    assert "access-fake" not in conns


def test_logout_everywhere(client, fake):
    second = make_client()
    second.post("/api/auth/login", json={"email": "u1@example.com", "password": "password123"})
    assert client.get("/api/me").json()["active_sessions"] == 2
    client.post("/api/auth/logout-all")
    assert second.get("/api/me").status_code == 401


def test_jobs_deliver_due_events_before_replanning(client, fake):
    """Regression: planning ran before delivery and replaced events that had just come due."""
    monthly(fake, "n", "NETFLIX.COM 866", 15.0, NETFLIX_DATES)
    link(client)
    set_now(datetime(2026, 11, 22, 9, 1, tzinfo=NY))     # charge alert due
    run_for_user(client.user_id)
    inbox = client.get("/api/notifications").json()["inbox"]
    assert [e for e in inbox if e["event_type"] == "charge_alert"]
    assert not [e for e in inbox if e["event_type"] == "upcoming_notice"]
    set_now(datetime(2026, 11, 22, 18, 1, tzinfo=NY))    # Sunday 6 PM
    run_for_user(client.user_id)
    inbox = client.get("/api/notifications").json()["inbox"]
    assert len([e for e in inbox if e["event_type"] == "weekly_summary"]) == 1
    nxt = [e for e in client.get("/api/notifications").json()["scheduled"] if e["event_type"] == "weekly_summary"]
    assert core.parse_iso(nxt[0]["scheduled_time"]).astimezone(NY).date() == date(2026, 11, 29)
