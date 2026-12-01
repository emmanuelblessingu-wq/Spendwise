"""Recurring payment detection with confidence levels (US-05, section 6.4, EC-07/08/10/11/19/23)."""
from __future__ import annotations

import json
import statistics
from collections import defaultdict
from datetime import date, timedelta

from . import db
from .categorize import BILL_CATEGORIES
from .core import iso, new_id, utcnow
from .ingest import connection_health

# name, period days, allowed jitter (days), charges needed for HIGH confidence
FREQUENCIES = [("weekly", 7, 2, 4), ("monthly", 30.44, 5, 3), ("quarterly", 91.3, 10, 3), ("annual", 365.25, 20, 3)]
PERIOD = {f[0]: f[1] for f in FREQUENCIES}
MONTH_DAYS = 30.44
AMOUNT_BAND = 0.25   # charges within 25% of a series' latest amount belong to the same series


def _series(charges: list[dict]) -> list[list[dict]]:
    """Split one merchant's charges into separate billing relationships by amount (EC-23): e.g. two
    Apple subscriptions at $2.99 and $10.99 stay separate, while $15 -> $18 is one series with a price change."""
    groups: list[list[dict]] = []
    for c in sorted(charges, key=lambda c: c["date"]):
        best = None
        for g in groups:
            last = g[-1]["amount"]
            if abs(c["amount"] - last) <= AMOUNT_BAND * last and (best is None or
                                                                abs(c["amount"] - last) < abs(c["amount"] - best[-1]["amount"])):
                best = g
        if best is None:
            groups.append([c])
        else:
            best.append(c)
    return groups


VARIABLE_BILL_CATEGORIES = {"Utilities"}   # electricity etc. legitimately vary month to month


def on_beat_strict(gaps: list[int], freq: tuple) -> float:
    return sum(1 for g in gaps if abs(g - freq[1]) <= freq[2]) / len(gaps)


def _assess(ts: list[dict], today: date, data_fresh: bool, noise: int = 0) -> dict | None:
    """`noise` = this merchant's other, non-matching purchases. Frequently-visited merchants (Uber, Target)
    need stronger evidence so that ordinary shopping isn't mistaken for a subscription."""
    if len(ts) < 2:
        return None   # EC-11: a single charge (even an annual one) is not evidence of recurrence
    dates = [date.fromisoformat(t["date"]) for t in ts]
    # Several charges on the same day (e.g. two coffees) aren't a subscription pattern.
    gaps = [(b - a).days for a, b in zip(dates, dates[1:])]
    if min(gaps) == 0:
        return None
    med = statistics.median(gaps)
    freq = next((f for f in FREQUENCIES if abs(med - f[1]) <= f[2] * 1.5), None)
    if not freq:
        return None
    name, days, jitter, need_high = freq
    on_beat = sum(1 for g in gaps if abs(g - days) <= jitter) / len(gaps)
    amts = [t["amount"] for t in ts]
    tol = 0.30 if ts[-1]["category"] in VARIABLE_BILL_CATEGORIES else 0.05
    steady = sum(1 for a, b in zip(amts, amts[1:]) if abs(a - b) <= max(0.5, tol * a)) / len(gaps)
    # Allow one price change; otherwise recurring charges must be stable in amount.
    if len(gaps) - round(steady * len(gaps)) > 1 or (len(gaps) == 1 and steady < 1):
        return None
    if noise > len(ts) and (len(ts) < 3 or steady < 0.9 or on_beat_strict(gaps, freq) < 0.9):
        return None
    last_date = dates[-1]
    overdue = (today - last_date).days > days + jitter * 2
    reasons = []
    if len(ts) >= need_high and on_beat >= 0.85 and steady >= 0.75:
        conf = "high"
        reasons.append(f"{len(ts)} charges about every {round(days)} days")
    elif on_beat >= 0.5:
        conf = "medium"
        if len(ts) < need_high:
            reasons.append(f"only {len(ts)} charges so far")
        if on_beat < 0.85:
            reasons.append("charge dates vary")
        if steady < 0.75:
            reasons.append("amount varies")
    else:
        return None
    if overdue:
        conf = "low" if conf == "medium" else "medium"
        reasons.append("expected charge hasn't appeared")
    if not data_fresh and conf == "high":
        conf = "medium"
        reasons.append("bank data isn't up to date")
    # Predict the next date from the last charge, rolling forward past today if one was skipped.
    nxt = last_date + timedelta(days=round(days))
    while nxt < today:
        nxt += timedelta(days=round(days))
    price_change = None
    if len(amts) >= 2 and abs(amts[-1] - amts[-2]) > max(0.5, 0.03 * amts[-2]):
        price_change = (amts[-2], ts[-1]["date"])
    elif len(amts) >= 3:
        # A change a few cycles ago still matters until the user has seen it
        for k in range(len(amts) - 1, 0, -1):
            if abs(amts[k] - amts[k - 1]) > max(0.5, 0.03 * amts[k - 1]):
                if (today - dates[k]).days <= 180:
                    price_change = (amts[k - 1], ts[k]["date"])
                break
    return {"frequency": name, "confidence": conf, "reasons": reasons, "predicted_date": nxt.isoformat(),
            "predicted_amount": round(amts[-1], 2), "last_charge_date": last_date.isoformat(),
            "first_charge_date": dates[0].isoformat(), "count": len(ts), "price_change": price_change,
            "active": (today - last_date).days <= days * 2 + jitter}


def detect_for_user(user_id: str) -> list[dict]:
    today = utcnow().date()
    health = connection_health(user_id)
    txs = db.rows("""SELECT transaction_id, account_id, merchant, category, amount, date, currency FROM transactions
                     WHERE user_id=? AND status='posted' AND kind='spending' ORDER BY date""", (user_id,))
    by_merchant: dict[tuple, list[dict]] = defaultdict(list)
    for t in txs:
        by_merchant[(t["merchant"], t["currency"])].append(t)

    existing = {r["series_key"]: r for r in db.rows("SELECT * FROM recurring_charges WHERE user_id=?", (user_id,))}
    seen_keys = set()
    now = iso(utcnow())
    with db.tx() as conn:
        for (merchant, currency), charges in by_merchant.items():
            for series in _series(charges):
                a = _assess(series, today, health["complete"], noise=len(charges) - len(series))
                if not a:
                    continue
                # Stable key: merchant + amount band of the *first* charge, so a later price change keeps the id.
                key = f"{merchant}|{currency}|{round(series[0]['amount'])}"
                prev = existing.get(key)
                if prev is None:
                    # a series whose first charge shifted bands: look for a same-merchant series with matching start
                    prev = next((r for r in existing.values() if r["merchant"] == merchant
                                 and r["first_charge_date"] == a["first_charge_date"]), None)
                    if prev:
                        key = prev["series_key"]
                seen_keys.add(key)
                category = series[-1]["category"]
                kind = "bill" if category in BILL_CATEGORIES else "subscription"
                conf = a["confidence"]
                if prev and prev["user_confirmed"] and prev["user_status"] != "dismissed":
                    conf = "high" if conf != "low" else "medium"   # user confirmation raises confidence
                charged_after_cancel = 0
                if prev and prev["user_status"] == "canceled" and prev["status_changed_at"]:
                    charged_after_cancel = int(a["last_charge_date"] > prev["status_changed_at"][:10])
                pc_amt, pc_date = a["price_change"] or (None, None)
                if prev:
                    conn.execute(
                        """UPDATE recurring_charges SET category=?, kind=CASE WHEN kind_source='user' THEN kind ELSE ? END,
                           frequency=?, predicted_amount=?, previous_amount=?, price_changed_on=?, predicted_date=?,
                           last_charge_date=?, first_charge_date=?, charge_count=?, confidence=?, confidence_reasons=?,
                           charged_after_cancel=?, active=?, account_id=?, updated_at=? WHERE recurring_id=?""",
                        (category, kind, a["frequency"], a["predicted_amount"], pc_amt, pc_date, a["predicted_date"],
                         a["last_charge_date"], a["first_charge_date"], a["count"], conf, json.dumps(a["reasons"]),
                         charged_after_cancel, int(a["active"]), series[-1]["account_id"], now, prev["recurring_id"]))
                else:
                    conn.execute(
                        """INSERT INTO recurring_charges (recurring_id, user_id, series_key, merchant, category, kind,
                           frequency, predicted_amount, previous_amount, price_changed_on, currency, predicted_date,
                           last_charge_date, first_charge_date, charge_count, confidence, confidence_reasons, active,
                           account_id, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                        (new_id("rec"), user_id, key, merchant, category, kind, a["frequency"], a["predicted_amount"],
                         pc_amt, pc_date, currency, a["predicted_date"], a["last_charge_date"], a["first_charge_date"],
                         a["count"], conf, json.dumps(a["reasons"]), int(a["active"]), series[-1]["account_id"], now))
        # Series that no longer show a pattern (e.g. transactions deleted) become inactive unless user-confirmed.
        for key, r in existing.items():
            if key not in seen_keys and not r["user_confirmed"]:
                conn.execute("UPDATE recurring_charges SET active=0, confidence='low' WHERE recurring_id=?",
                             (r["recurring_id"],))
    return list_for_user(user_id)


def monthly_equivalent(r: dict) -> float:
    return round(r["predicted_amount"] * MONTH_DAYS / PERIOD[r["frequency"]], 2)


def needs_alert(r: dict) -> bool:
    """Qualifies for an automatic 3-day reminder (US-06)."""
    if r["user_status"] == "dismissed" or not r["active"]:
        return False
    if r["user_status"] == "canceled" and not r["charged_after_cancel"]:
        return False   # EC-09: suppressed unless billing continues
    return r["confidence"] == "high"


def list_for_user(user_id: str) -> list[dict]:
    out = []
    for r in db.rows("SELECT * FROM recurring_charges WHERE user_id=? ORDER BY predicted_amount DESC", (user_id,)):
        r["confidence_reasons"] = json.loads(r["confidence_reasons"])
        r["monthly_equivalent"] = monthly_equivalent(r)
        r["annual_cost"] = round(r["monthly_equivalent"] * 12, 2)
        r["user_confirmed"] = bool(r["user_confirmed"])
        r["active"] = bool(r["active"])
        r["charged_after_cancel"] = bool(r["charged_after_cancel"])
        r["alert_eligible"] = needs_alert(r)
        out.append(r)
    return out


def review_recommendations(user_id: str, limit: int = 3) -> list[dict]:
    """Up to three subscriptions worth reviewing (US-08). Never claims a subscription is unused."""
    picks = []
    for r in list_for_user(user_id):
        if r["kind"] != "subscription" or not r["active"] or r["confidence"] == "low":
            continue
        if r["user_status"] in ("dismissed",):
            continue
        reason, score = None, 0.0
        if r["user_status"] == "canceled":
            if not r["charged_after_cancel"]:
                continue
            reason, score = "You marked this canceled, but it was charged again. Check with the merchant.", 1000
        elif r["user_status"] == "keep":
            # don't nag about Keep unless something changed (price went up since they chose Keep)
            if r["keep_amount"] is not None and r["predicted_amount"] > r["keep_amount"] * 1.03:
                reason, score = (f"Price went up since you chose Keep (${r['keep_amount']:.2f} -> "
                                 f"${r['predicted_amount']:.2f})."), 500
            else:
                continue
        elif r["user_status"] == "review":
            reason, score = "You flagged this to review. Is it still worth it?", 400
        elif r["previous_amount"] and r["predicted_amount"] > r["previous_amount"]:
            reason, score = (f"Price went up from ${r['previous_amount']:.2f} to ${r['predicted_amount']:.2f}."), 300
        elif r["user_status"] == "unreviewed":
            reason, score = "You haven't reviewed this yet.", 100
        else:
            continue
        picks.append({"recurring_id": r["recurring_id"], "merchant": r["merchant"], "reason": reason,
                      "predicted_amount": r["predicted_amount"], "frequency": r["frequency"],
                      "monthly_equivalent": r["monthly_equivalent"], "annual_cost": r["annual_cost"],
                      "_score": score + r["annual_cost"] / 100})
    picks.sort(key=lambda p: -p["_score"])
    for p in picks:
        p.pop("_score")
    return picks[:limit]
