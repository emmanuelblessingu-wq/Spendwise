"""Notification scheduling & delivery (US-06, US-07, section 6.5, EC-08/09/13/14/15/16/24, TC-11/23/24).

Every notification is a NotificationEvent with a unique (user, dedupe_key), so re-planning or
retrying never creates a duplicate. Delivery claims an event atomically before sending.
In this prototype "push" goes to a simulated gateway (an outbox); all events also appear in the
in-app inbox. Phase 2 swaps PushGateway for Firebase Cloud Messaging / web push.
"""
from __future__ import annotations

import json
from datetime import date, datetime, time, timedelta

from . import db
from .core import iso, log, new_id, parse_iso, utcnow
from .insights import build_weekly_report, period_id, user_tz
from .recurring import list_for_user, needs_alert

ALERT_LEAD_DAYS = 3
MAX_ATTEMPTS = 4


class PushGateway:
    """Simulated push provider. `fail_next` lets tests simulate an outage (EC-24)."""

    def __init__(self):
        self.outbox: list[dict] = []
        self.fail_next = 0

    def send(self, user_id: str, title: str, body: str, event_id: str) -> None:
        if self.fail_next > 0:
            self.fail_next -= 1
            raise RuntimeError("push provider unavailable")
        self.outbox.append({"user_id": user_id, "title": title, "body": body, "event_id": event_id})


gateway = PushGateway()


def prefs(user_id: str) -> dict:
    p = db.row("SELECT * FROM notification_preferences WHERE user_id=?", (user_id,))
    if not p:
        db.get_conn().execute("INSERT OR IGNORE INTO notification_preferences (user_id) VALUES (?)", (user_id,))
        p = db.row("SELECT * FROM notification_preferences WHERE user_id=?", (user_id,))
    return p


def next_weekly_time(user_id: str, now: datetime) -> tuple[date, datetime]:
    """Next Sunday 18:00 in the user's saved IANA time zone (handles DST by building local wall time)."""
    tz = user_tz(user_id)
    local_now = now.astimezone(tz)
    days_ahead = (6 - local_now.weekday()) % 7
    sunday = local_now.date() + timedelta(days=days_ahead)
    when = datetime.combine(sunday, time(18, 0), tzinfo=tz)
    if when <= local_now:
        sunday += timedelta(days=7)
        when = datetime.combine(sunday, time(18, 0), tzinfo=tz)
    return sunday, when


def _money(v: float, cur: str = "USD") -> str:
    return f"${v:,.2f}" if cur == "USD" else f"{v:,.2f} {cur}"


def _insert(user_id: str, event_type: str, key: str, when: datetime, title: str, body: str,
            push_title: str | None, push_body: str | None, status: str = "scheduled",
            recurring_id: str | None = None, payload: dict | None = None) -> bool:
    cur = db.get_conn().execute(
        """INSERT OR IGNORE INTO notification_events (event_id, user_id, event_type, dedupe_key, recurring_id,
           scheduled_time, delivery_status, title, body, push_title, push_body, payload, created_at, delivered_at)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (new_id("evt"), user_id, event_type, key, recurring_id, iso(when), status, title, body, push_title,
         push_body, json.dumps(payload or {}), iso(utcnow()), iso(utcnow()) if status != "scheduled" else None))
    return cur.rowcount == 1


def _charge_texts(r: dict, privacy: str) -> tuple[str, str, str, str]:
    d = date.fromisoformat(r["predicted_date"])
    title = f"{r['merchant']} renews in 3 days"
    body = (f"{r['merchant']} is expected to charge about {_money(r['predicted_amount'], r['currency'])} "
            f"({r['currency']}) on {d:%a, %b %-d}. This is an estimate based on your past charges.")
    if privacy == "show_details":
        return title, body, title, f"About {_money(r['predicted_amount'], r['currency'])} on {d:%b %-d}"
    return title, body, "SpendWise", "You have an upcoming charge. Open SpendWise to see details."


def plan_for_user(user_id: str) -> None:
    now = utcnow()
    p = prefs(user_id)
    conn = db.get_conn()
    tz = user_tz(user_id)
    for r in list_for_user(user_id):
        rid = r["recurring_id"]
        eligible = needs_alert(r) and p["charge_alert_enabled"] and r["predicted_date"]
        keep_key = None
        if eligible:
            pdate = date.fromisoformat(r["predicted_date"])
            key = f"charge:{rid}:{pdate.isoformat()}"
            when = datetime.combine(pdate - timedelta(days=ALERT_LEAD_DAYS), time(p["alert_hour"], 0), tzinfo=tz)
            charge_day_start = datetime.combine(pdate, time(0, 0), tzinfo=tz)
            title, body, ptitle, pbody = _charge_texts(r, p["privacy_setting"])
            already = conn.execute("""SELECT 1 FROM notification_events WHERE user_id=? AND dedupe_key=?""",
                                   (user_id, key)).fetchone()
            if already and now >= when:
                keep_key = key   # due (or done): leave it to process_due, don't re-announce it as a late notice
            elif now < when:
                keep_key = key
                exists = conn.execute("SELECT 1 FROM notification_events WHERE user_id=? AND dedupe_key=?",
                                      (user_id, key)).fetchone()
                if exists:   # refresh text if the amount changed; time is part of the key's date
                    conn.execute("""UPDATE notification_events SET title=?, body=?, push_title=?, push_body=?,
                                    scheduled_time=? WHERE user_id=? AND dedupe_key=? AND delivery_status='scheduled'""",
                                 (title, body, ptitle, pbody, iso(when), user_id, key))
                else:
                    _insert(user_id, "charge_alert", key, when, title, body, ptitle, pbody, recurring_id=rid,
                            payload={"merchant": r["merchant"], "amount": r["predicted_amount"],
                                     "currency": r["currency"], "date": r["predicted_date"]})
            elif now < charge_day_start:
                # Discovered too late for a 3-day reminder: in-app notice, not presented as a 3-day reminder.
                days = (pdate - now.astimezone(tz).date()).days
                _insert(user_id, "upcoming_notice", f"notice:{rid}:{pdate.isoformat()}", now,
                        f"{r['merchant']} is expected to charge soon",
                        f"We just detected this recurring charge: about {_money(r['predicted_amount'])} "
                        f"expected {'tomorrow' if days == 1 else f'in {days} days'} ({pdate:%b %-d}).",
                        None, None, status="in_app_only", recurring_id=rid,
                        payload={"merchant": r["merchant"], "amount": r["predicted_amount"], "date": r["predicted_date"]})
        # Cancel any other still-scheduled alert for this charge (prediction changed, canceled, alerts off).
        conn.execute("""UPDATE notification_events SET delivery_status='canceled' WHERE user_id=? AND recurring_id=?
                        AND event_type='charge_alert' AND delivery_status='scheduled' AND dedupe_key IS NOT ?""",
                     (user_id, rid, keep_key))
        # Medium confidence: ask the user to confirm instead of asserting a renewal date.
        if (r["confidence"] == "medium" and r["active"] and not r["user_confirmed"]
                and r["user_status"] == "unreviewed"):
            _insert(user_id, "confirm_recurring", f"confirm:{rid}", now, f"Is {r['merchant']} a recurring charge?",
                    f"We've seen {r['charge_count']} similar charges of about {_money(r['predicted_amount'])} "
                    f"({', '.join(r['confidence_reasons']) or 'limited history'}). Confirm it to get renewal reminders.",
                    None, None, status="in_app_only", recurring_id=rid)

    if p["summary_enabled"]:
        sunday, when = next_weekly_time(user_id, now)
        key = f"weekly:{period_id(sunday)}"
        # A time-zone change re-times a still-scheduled summary for the same period.
        conn.execute("""UPDATE notification_events SET scheduled_time=? WHERE user_id=? AND dedupe_key=?
                        AND delivery_status='scheduled'""", (iso(when), user_id, key))
        _insert(user_id, "weekly_summary", key, when, "Your weekly spending summary", "", "SpendWise", "",
                payload={"sunday": sunday.isoformat()})
        # Only cancel *future* summaries for other periods; a due one is delivered (or skipped if stale) by process_due.
        conn.execute("""UPDATE notification_events SET delivery_status='canceled' WHERE user_id=? AND
                        event_type='weekly_summary' AND delivery_status='scheduled' AND dedupe_key!=?
                        AND scheduled_time>?""", (user_id, key, iso(now)))
    else:
        conn.execute("""UPDATE notification_events SET delivery_status='canceled' WHERE user_id=? AND
                        event_type='weekly_summary' AND delivery_status='scheduled'""", (user_id,))


def _claim(event_id: str) -> bool:
    cur = db.get_conn().execute("""UPDATE notification_events SET delivery_status='sending', attempts=attempts+1
                                   WHERE event_id=? AND delivery_status='scheduled'""", (event_id,))
    return cur.rowcount == 1


def _finish(e: dict, title: str, body: str, push_title: str, push_body: str, extra: dict | None = None) -> None:
    p = prefs(e["user_id"])
    conn = db.get_conn()
    status = "in_app_only"
    if p["push_permission"] == "granted":
        try:
            gateway.send(e["user_id"], push_title, push_body, e["event_id"])
            status = "delivered"
        except Exception as ex:
            log.warning("push failed for %s: %s", e["event_id"], ex)
            # Retry within a safe window; the claimed event is re-queued, so no duplicate is created.
            if e["attempts"] + 1 < MAX_ATTEMPTS:
                retry_at = utcnow() + timedelta(minutes=5 * (e["attempts"] + 1))
                conn.execute("""UPDATE notification_events SET delivery_status='scheduled', scheduled_time=?,
                                title=?, body=?, push_title=?, push_body=? WHERE event_id=?""",
                             (iso(retry_at), title, body, push_title, push_body, e["event_id"]))
                return
            status = "failed"   # still visible in the in-app inbox
    conn.execute("""UPDATE notification_events SET delivery_status=?, delivered_at=?, title=?, body=?, push_title=?,
                    push_body=?, report_id=COALESCE(?, report_id) WHERE event_id=?""",
                 (status, iso(utcnow()), title, body, push_title, push_body, (extra or {}).get("report_id"),
                  e["event_id"]))


def process_due(user_id: str | None = None) -> int:
    now = utcnow()
    sql = "SELECT * FROM notification_events WHERE delivery_status='scheduled' AND scheduled_time<=?"
    params: list = [iso(now)]
    if user_id:
        sql += " AND user_id=?"
        params.append(user_id)
    handled = 0
    for e in db.rows(sql + " ORDER BY scheduled_time", params):
        if not _claim(e["event_id"]):
            continue    # another worker/retry already took it (TC-23)
        handled += 1
        p = prefs(e["user_id"])
        conn = db.get_conn()
        if e["event_type"] == "charge_alert":
            r = next((x for x in list_for_user(e["user_id"]) if x["recurring_id"] == e["recurring_id"]), None)
            pdate = e["dedupe_key"].rsplit(":", 1)[1]
            tz = user_tz(e["user_id"])
            if not p["charge_alert_enabled"] or r is None or not needs_alert(r) or r["predicted_date"] != pdate:
                conn.execute("UPDATE notification_events SET delivery_status='canceled' WHERE event_id=?",
                             (e["event_id"],))
                continue
            if now.astimezone(tz).date().isoformat() >= pdate:
                conn.execute("UPDATE notification_events SET delivery_status='skipped_stale' WHERE event_id=?",
                             (e["event_id"],))
                continue
            title, body, ptitle, pbody = _charge_texts(r, p["privacy_setting"])
            _finish(e, title, body, ptitle, pbody)
        elif e["event_type"] == "weekly_summary":
            if not p["summary_enabled"]:
                conn.execute("UPDATE notification_events SET delivery_status='canceled' WHERE event_id=?",
                             (e["event_id"],))
                continue
            if now - parse_iso(e["scheduled_time"]) > timedelta(hours=24):
                # Scheduler was down: don't send last week's summary days late; the next one is planned below.
                conn.execute("UPDATE notification_events SET delivery_status='skipped_stale' WHERE event_id=?",
                             (e["event_id"],))
                continue
            sunday = date.fromisoformat(json.loads(e["payload"])["sunday"])
            rep = build_weekly_report(e["user_id"], sunday)
            if rep["data_completeness"] == "unavailable":
                title = "Weekly summary: we couldn't get your bank data"
                body = "Your accounts haven't synced, so we're not showing totals. Reconnect to see your summary."
            else:
                label = "" if rep["data_completeness"] == "complete" else " (incomplete data)"
                top = ", ".join(c["category"] for c in rep["top_categories"]) or "no spending"
                title = f"You spent ${rep['total']:,.2f} this week{label}"
                body = f"Top categories: {top}."
                if rep["recommendations"]:
                    body += f" {len(rep['recommendations'])} subscription(s) worth a look."
            if p["privacy_setting"] == "show_details":
                ptitle, pbody = title, body
            else:
                ptitle, pbody = "SpendWise", "Your weekly summary is ready."
            _finish(e, title, body, ptitle, pbody, {"report_id": rep["report_id"]})
    return handled


def sync_problem_notice(user_id: str, connection_id: str, institution: str, message: str) -> None:
    today = utcnow().date().isoformat()
    _insert(user_id, "sync_problem", f"sync:{connection_id}:{today}", utcnow(), f"{institution} needs attention",
            message, None, None, status="in_app_only")


def inbox(user_id: str, limit: int = 100) -> list[dict]:
    out = db.rows("""SELECT event_id, event_type, recurring_id, report_id, scheduled_time, delivery_status, title,
                     body, push_title, push_body, read, delivered_at FROM notification_events
                     WHERE user_id=? AND delivery_status IN ('delivered','in_app_only','failed')
                     ORDER BY COALESCE(delivered_at, scheduled_time) DESC LIMIT ?""", (user_id, limit))
    for e in out:
        e["read"] = bool(e["read"])
    return out


def scheduled(user_id: str) -> list[dict]:
    return db.rows("""SELECT event_id, event_type, recurring_id, scheduled_time, title, push_title, push_body
                      FROM notification_events WHERE user_id=? AND delivery_status='scheduled'
                      ORDER BY scheduled_time""", (user_id,))


def next_run_hint(user_id: str) -> str | None:
    r = db.row("""SELECT MIN(scheduled_time) t FROM notification_events WHERE user_id=? AND
                  delivery_status='scheduled'""", (user_id,))
    return r["t"] if r else None


__all__ = ["plan_for_user", "process_due", "inbox", "scheduled", "prefs", "gateway", "next_weekly_time",
           "sync_problem_notice", "parse_iso"]
