"""Spending dashboard + weekly report calculations (US-03, US-07). All figures are computed from stored
transactions; insights are template sentences grounded in those numbers (no free-form AI claims)."""
from __future__ import annotations

import json
from collections import defaultdict
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from . import db
from .core import iso, new_id, utcnow
from .ingest import connection_health
from .recurring import list_for_user, review_recommendations

SPEND_KINDS = ("spending", "refund")


def user_tz(user_id: str) -> ZoneInfo:
    u = db.row("SELECT time_zone FROM users WHERE user_id=?", (user_id,))
    try:
        return ZoneInfo(u["time_zone"]) if u else ZoneInfo("America/New_York")
    except Exception:
        return ZoneInfo("America/New_York")


def local_today(user_id: str) -> date:
    return utcnow().astimezone(user_tz(user_id)).date()


def _spend_rows(user_id: str, start: date, end: date, account_ids: list[str] | None = None) -> list[dict]:
    sql = """SELECT t.*, a.name AS account_name FROM transactions t JOIN financial_accounts a USING (account_id)
             JOIN bank_connections c ON c.connection_id = a.connection_id
             WHERE t.user_id=? AND t.date>=? AND t.date<=? AND t.kind IN ('spending','refund')
             AND c.status != 'disconnected'"""
    params: list = [user_id, start.isoformat(), end.isoformat()]
    if account_ids:
        sql += f" AND t.account_id IN ({','.join('?' * len(account_ids))})"
        params += account_ids
    return db.rows(sql, params)


def _totals(txs: list[dict]) -> dict:
    cats: dict[str, dict] = defaultdict(lambda: {"spent": 0.0, "refunds": 0.0})
    merch: dict[str, dict] = defaultdict(lambda: {"total": 0.0, "count": 0, "category": ""})
    for t in txs:
        c = cats[t["category"]]
        if t["kind"] == "refund":
            c["refunds"] += -t["amount"]
        else:
            c["spent"] += t["amount"]
        m = merch[t["merchant"]]
        m["total"] += t["amount"]
        m["count"] += 1
        m["category"] = t["category"]
    gross = sum(c["spent"] for c in cats.values())
    refunds = sum(c["refunds"] for c in cats.values())
    return {
        "total": round(gross - refunds, 2), "gross": round(gross, 2), "refunds": round(refunds, 2),
        "categories": sorted(({"category": k, "spent": round(v["spent"], 2), "refunds": round(v["refunds"], 2),
                               "net": round(v["spent"] - v["refunds"], 2)} for k, v in cats.items()),
                             key=lambda c: -c["net"]),
        "merchants": sorted(({"merchant": k, "total": round(v["total"], 2), "count": v["count"],
                              "category": v["category"]} for k, v in merch.items()), key=lambda m: -m["total"]),
        "pending_count": sum(1 for t in txs if t["status"] == "pending"),
    }


def _month_bounds(month: str) -> tuple[date, date]:
    y, m = map(int, month.split("-"))
    start = date(y, m, 1)
    end = (date(y + (m == 12), m % 12 + 1, 1) - timedelta(days=1))
    return start, end


def _shift_month(month: str, delta: int) -> str:
    y, m = map(int, month.split("-"))
    idx = y * 12 + (m - 1) + delta
    return f"{idx // 12:04d}-{idx % 12 + 1:02d}"


def dashboard(user_id: str, month: str | None, account_ids: list[str] | None) -> dict:
    today = local_today(user_id)
    month = month or f"{today:%Y-%m}"
    start, end = _month_bounds(month)
    is_current = start <= today <= end
    upto = min(end, today)
    cur = _totals(_spend_rows(user_id, start, upto, account_ids))

    # Previous comparable period: same elapsed days of the previous month when this month is in progress.
    pm = _shift_month(month, -1)
    pstart, pend = _month_bounds(pm)
    if is_current:
        pend = min(pend, pstart + timedelta(days=(upto - start).days))
    prev = _totals(_spend_rows(user_id, pstart, pend, account_ids))
    prev_by_cat = {c["category"]: c["net"] for c in prev["categories"]}
    for c in cur["categories"]:
        c["previous"] = prev_by_cat.get(c["category"], 0.0)

    # Excluded money movement, shown for transparency (US-03)
    sql = """SELECT t.kind, SUM(ABS(t.amount)) s, COUNT(*) n FROM transactions t WHERE t.user_id=? AND t.date>=?
             AND t.date<=? AND t.kind IN ('transfer','card_payment','income')"""
    params: list = [user_id, start.isoformat(), upto.isoformat()]
    if account_ids:
        sql += f" AND t.account_id IN ({','.join('?' * len(account_ids))})"
        params += account_ids
    excluded = {r["kind"]: {"total": round(r["s"] or 0, 2), "count": r["n"]}
                for r in db.rows(sql + " GROUP BY t.kind", params)}

    health = connection_health(user_id)
    notes = []
    if health["history_start"] and start.isoformat() < health["history_start"]:
        notes.append(f"Your bank only provided history from {health['history_start']}, so this month is incomplete.")
    if is_current:
        notes.append(f"Month in progress: through {today:%b %-d}. Compared with {pstart:%b %-d}–{pend:%b %-d}.")
    if cur["pending_count"]:
        notes.append(f"{cur['pending_count']} pending transaction(s) included; amounts can change when they post.")
    if is_current and not health["complete"] and health["has_connections"]:
        notes.append("Some accounts aren't up to date, so totals may be missing recent transactions.")

    # Trend: last 6 months
    trend = []
    for k in range(5, -1, -1):
        m = _shift_month(month, -k)
        ms, me = _month_bounds(m)
        if ms > today:
            continue
        trend.append({"month": m, "total": _totals(_spend_rows(user_id, ms, min(me, today), account_ids))["total"],
                      "partial": ms <= today <= me})

    first = db.row("SELECT MIN(date) d FROM transactions WHERE user_id=?", (user_id,))
    months = []
    if first and first["d"]:
        m = first["d"][:7]
        while m <= f"{today:%Y-%m}":
            months.append(m)
            m = _shift_month(m, 1)

    upcoming = [r for r in list_for_user(user_id) if r["active"] and r["predicted_date"]
                and r["user_status"] not in ("dismissed",) and r["confidence"] != "low"
                and not (r["user_status"] == "canceled" and not r["charged_after_cancel"])
                and today.isoformat() <= r["predicted_date"] <= (today + timedelta(days=14)).isoformat()]
    upcoming.sort(key=lambda r: r["predicted_date"])

    return {
        "month": month, "is_current": is_current, "through": upto.isoformat(), "months": months,
        "total": cur["total"], "gross": cur["gross"], "refunds": cur["refunds"],
        "previous": {"month": pm, "start": pstart.isoformat(), "end": pend.isoformat(), "total": prev["total"]},
        "categories": cur["categories"], "merchants": cur["merchants"][:10], "excluded": excluded,
        "trend": trend, "notes": notes, "data_health": health,
        "upcoming": [{"recurring_id": r["recurring_id"], "merchant": r["merchant"], "amount": r["predicted_amount"],
                      "date": r["predicted_date"], "confidence": r["confidence"]} for r in upcoming],
    }


# --------------------------------------------------------------------------- weekly report
def week_window(user_id: str, sunday: date) -> tuple[datetime, datetime]:
    """Monday 00:00 -> Sunday 18:00 local, returned as aware datetimes in UTC (DST-safe via zoneinfo)."""
    tz = user_tz(user_id)
    monday = sunday - timedelta(days=6)
    start = datetime.combine(monday, time(0, 0), tzinfo=tz)
    end = datetime.combine(sunday, time(18, 0), tzinfo=tz)
    return start, end


def period_id(sunday: date) -> str:
    y, w, _ = sunday.isocalendar()
    return f"{y}-W{w:02d}"


def build_weekly_report(user_id: str, sunday: date) -> dict:
    """Create (or return the existing) report for the week ending on `sunday`. One per period (US-07)."""
    pid = period_id(sunday)
    existing = db.row("SELECT * FROM weekly_reports WHERE user_id=? AND period=?", (user_id, pid))
    if existing:
        return _report_out(existing)
    start_dt, end_dt = week_window(user_id, sunday)
    monday = sunday - timedelta(days=6)
    health = connection_health(user_id)

    # Transactions carry dates, not times, so the window covers Monday..Sunday dates for both periods
    # (the same elapsed window is used for the comparison week).
    cur = _totals(_spend_rows(user_id, monday, sunday))
    prev = _totals(_spend_rows(user_id, monday - timedelta(days=7), sunday - timedelta(days=7)))

    if not health["has_connections"]:
        completeness = "unavailable"
    elif health["history_start"] and health["history_start"] > (monday - timedelta(days=7)).isoformat():
        completeness = "partial"
    elif not health["complete"]:
        synced_after = [p for p in health["problems"] if p["kind"] in ("error", "reauth_required", "stale")]
        all_conns = db.row("SELECT COUNT(*) n FROM bank_connections WHERE user_id=? AND status!='disconnected'",
                           (user_id,))["n"]
        completeness = "unavailable" if len(synced_after) >= all_conns else "partial"
    else:
        completeness = "complete"

    total = None if completeness == "unavailable" else cur["total"]
    insights: list[str] = []
    if completeness != "unavailable":
        if cur["total"] == 0 and completeness == "complete":
            insights.append("No spending recorded this week.")
        top = [c for c in cur["categories"] if c["net"] > 0][:3]
        prev_by = {c["category"]: c["net"] for c in prev["categories"]}
        changes = sorted(((c["category"], c["net"] - prev_by.get(c["category"], 0)) for c in cur["categories"]),
                         key=lambda x: -abs(x[1]))
        if changes and abs(changes[0][1]) >= 10:
            cat, d = changes[0]
            insights.append(f"{cat} was ${_usd0(abs(d))} {'higher' if d > 0 else 'lower'} than the week before.")
        if cur["merchants"]:
            m = cur["merchants"][0]
            insights.append(f"Most money went to {m['merchant']}: ${m['total']:,.2f} across {m['count']} "
                            f"transaction{'s' if m['count'] != 1 else ''}.")
        subs = next((c["net"] for c in cur["categories"] if c["category"] == "Subscriptions"), 0)
        if subs:
            insights.append(f"Subscriptions took ${subs:,.2f} this week.")
    else:
        top = []
    recs = review_recommendations(user_id, 3) if completeness != "unavailable" else []
    upcoming = [r for r in list_for_user(user_id) if r["alert_eligible"] and r["predicted_date"]
                and sunday.isoformat() < r["predicted_date"] <= (sunday + timedelta(days=7)).isoformat()]
    content = {
        "period": pid, "start_local": start_dt.isoformat(), "end_local": end_dt.isoformat(),
        "dates": {"start": monday.isoformat(), "end": sunday.isoformat()},
        "total": total, "refunds": cur["refunds"] if total is not None else None,
        "previous_total": prev["total"] if completeness != "unavailable" else None,
        "top_categories": [{"category": c["category"], "amount": c["net"]} for c in top],
        "insights": insights, "recommendations": recs,
        "upcoming": [{"merchant": r["merchant"], "amount": r["predicted_amount"], "date": r["predicted_date"]}
                     for r in sorted(upcoming, key=lambda r: r["predicted_date"])],
        "data_completeness": completeness, "data_problems": health["problems"],
    }
    rid = new_id("rpt")
    conn = db.get_conn()
    conn.execute("""INSERT OR IGNORE INTO weekly_reports (report_id, user_id, period, period_start, period_end,
                    total_spending, data_completeness, content, created_at) VALUES (?,?,?,?,?,?,?,?,?)""",
                 (rid, user_id, pid, iso(start_dt), iso(end_dt), total, completeness, json.dumps(content),
                  iso(utcnow())))
    return _report_out(db.row("SELECT * FROM weekly_reports WHERE user_id=? AND period=?", (user_id, pid)))


def _report_out(r: dict) -> dict:
    return {"report_id": r["report_id"], "period": r["period"], "created_at": r["created_at"],
            "data_completeness": r["data_completeness"], "total_spending": r["total_spending"],
            **json.loads(r["content"])}


# --------------------------------------------------------------------------- "one insight, one next action"
def _usd0(x: float) -> str:
    """Whole dollars, rounding halves up like the web app does (so $506.50 shows as $507 everywhere)."""
    from decimal import ROUND_HALF_UP, Decimal
    return f"{int(Decimal(str(round(x, 2))).quantize(Decimal('1'), rounding=ROUND_HALF_UP)):,}"

def current_insights(user_id: str, limit: int = 5) -> list[dict]:
    """Short, calculated insights, each with exactly one next action. Ordered by how much attention they need.
    tone: attention (peach/amber) | positive (mint) | neutral."""
    today = local_today(user_id)
    month = f"{today:%Y-%m}"
    out: list[dict] = []

    def add(key, tone, title, body, label, href, weight):
        out.append({"key": key, "tone": tone, "title": title, "body": body,
                    "action": {"label": label, "href": href}, "_w": weight})

    health = connection_health(user_id)
    if not health["has_connections"]:
        add("connect", "attention", "Connect an account to get started",
            "SpendWise needs your transactions to show where your money goes.", "Connect an account", "/settings", 1000)
        return [{k: v for k, v in i.items() if k != "_w"} for i in out]
    for p in health["problems"]:
        if p["kind"] in ("reauth_required", "error"):
            add(f"sync:{p['connection_id']}", "attention", f"{p['institution']} stopped updating",
                "Recent spending from this account is missing until you reconnect.", "Reconnect",
                f"/settings?reconnect={p['connection_id']}", 900)
        elif p["kind"] == "upload_outdated":
            add(f"upload:{p['connection_id']}", "attention", f"{p['institution']} needs a newer statement",
                p["message"], "Upload statement",
                f"/upload?account={p.get('account_id') or ''}", 600)

    recs = list_for_user(user_id)
    for r in recs:
        if r["user_status"] == "canceled" and r["charged_after_cancel"] and r["active"]:
            add(f"after_cancel:{r['recurring_id']}", "attention", f"{r['merchant']} charged you after you canceled",
                f"The latest charge was about ${r['predicted_amount']:,.2f} on {date.fromisoformat(r['last_charge_date']):%b %-d}. "
                "Check with them or dispute it with your bank.", "Review subscription",
                f"/subscriptions?review={r['recurring_id']}", 950)
    for r in recs:
        if (r["kind"] == "subscription" and r["active"] and r["previous_amount"] and r["user_status"] != "canceled"
                and r["predicted_amount"] > r["previous_amount"]
                and not (r["user_status"] == "keep" and r["keep_amount"] and r["keep_amount"] >= r["predicted_amount"])):
            yearly = (r["predicted_amount"] - r["previous_amount"]) * 30.44 * 12 / {"weekly": 7, "monthly": 30.44,
                                                                                 "quarterly": 91.3, "annual": 365.25}[r["frequency"]]
            add(f"price:{r['recurring_id']}", "attention", f"{r['merchant']} got more expensive",
                f"It went from ${r['previous_amount']:,.2f} to ${r['predicted_amount']:,.2f}, about ${_usd0(yearly)} more a year.",
                "Review subscription", f"/subscriptions?review={r['recurring_id']}", 700)
    unreviewed = [r for r in recs if r["kind"] == "subscription" and r["active"] and r["confidence"] == "high"
                  and r["user_status"] == "unreviewed"]
    if unreviewed:
        yearly = sum(r["annual_cost"] for r in unreviewed)
        add("unreviewed", "neutral", f"{len(unreviewed)} subscription{'s' if len(unreviewed) != 1 else ''} to check in on",
            f"Together they cost about ${_usd0(yearly)} a year. A quick review tells SpendWise which ones you still value.",
            "Review subscriptions", "/subscriptions", 500 + min(yearly, 400) / 4)
    for r in recs:
        if r["confidence"] == "medium" and r["active"] and r["user_status"] == "unreviewed" and not r["user_confirmed"]:
            add(f"confirm:{r['recurring_id']}", "neutral", f"Is {r['merchant']} a regular charge?",
                f"We've seen {r['charge_count']} similar charges of about ${r['predicted_amount']:,.2f}. "
                "Confirm it to get a reminder before the next one.", "Confirm", f"/subscriptions?review={r['recurring_id']}", 400)
            break

    # Spending pace vs the same point last month
    d = dashboard(user_id, month, None)
    prev = d["previous"]["total"]
    if prev > 0 and d["total"] > 0:
        diff = d["total"] - prev
        top_up = max(d["categories"], key=lambda c: c["net"] - c["previous"], default=None)
        if diff > max(50, 0.1 * prev) and top_up and top_up["net"] - top_up["previous"] > 25:
            add("pace_up", "attention", f"{top_up['category']} is running higher this month",
                f"${_usd0(top_up['net'])} so far, versus ${_usd0(top_up['previous'])} by this point last month.",
                f"See {top_up['category']}",
                f"/transactions?month={month}&category={top_up['category']}", 450)
        elif diff < -max(50, 0.1 * prev):
            add("pace_down", "positive", "You're spending less than last month",
                f"${_usd0(abs(diff))} less than at this point last month. Nice.", "See spending", f"/spending?month={month}", 200)
    n_review = db.row("""SELECT COUNT(*) n FROM transactions WHERE user_id=? AND category='Needs Review'
                         AND date>=?""", (user_id, (today - timedelta(days=90)).isoformat()))["n"]
    if n_review:
        add("needs_review", "neutral", f"{n_review} transaction{'s' if n_review != 1 else ''} need a category",
            "Sorting them makes your spending breakdown more accurate. SpendWise remembers your choice next time.",
            "Categorize", "/transactions?category=Needs%20Review", 300)
    soon = [u for u in d["upcoming"] if u["date"] <= (today + timedelta(days=7)).isoformat()]
    if soon:
        total = sum(u["amount"] for u in soon)
        add("upcoming", "neutral", f"About ${_usd0(total)} in regular charges this week",
            ", ".join(f"{u['merchant']} (est. ${u['amount']:,.2f})" for u in soon[:3]) + (" and more." if len(soon) > 3 else "."),
            "See what's coming", "/subscriptions", 250)
    out.sort(key=lambda i: -i["_w"])
    return [{k: v for k, v in i.items() if k != "_w"} for i in out[:limit]]
