#!/usr/bin/env python3
"""
Spendwise - a private, local spending tracker.

  * Import CSV exports from any bank / credit card (columns are auto-detected).
  * Categorizes every transaction and shows where your money goes each month.
  * Finds recurring charges and subscriptions, and flags the ones you don't use,
    ones that got more expensive, and ones still charging after you cancelled.

Everything stays on your computer (a SQLite file next to this script).
Python 3.9+ standard library only - nothing to install.

Quick start:
    python3 spendwise.py demo                      # try it with sample data
    python3 spendwise.py import ~/Downloads/chase.csv --account "Chase"
    python3 spendwise.py report --open             # HTML dashboard
    python3 spendwise.py review                    # go through your subscriptions
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import random
import re
import sqlite3
import statistics
import sys
import webbrowser
from collections import defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent
DEFAULT_DB = HERE / "spendwise.db"
RULES_PATH = HERE / "rules.json"
REPORT_PATH = HERE / "report.html"

# --------------------------------------------------------------------------- #
# Rules: categories, merchant aliases, overrides. Written to rules.json on first
# run so you can edit them; edits apply retroactively to all transactions.
# --------------------------------------------------------------------------- #
DEFAULT_RULES = {
    "_help": (
        "Categories are checked top to bottom; the first keyword that matches the "
        "transaction description (whole words, case-insensitive) wins. "
        "'aliases' turn messy bank text into a clean merchant name. "
        "'merchant_overrides' force a merchant into a category (set via: spendwise.py categorize). "
        "Categories listed in 'excluded_categories' don't count as spending."
    ),
    "excluded_categories": ["Transfers", "Income"],
    "subscription_categories": ["Streaming", "Apps & Memberships", "Fitness"],
    "bill_categories": ["Housing", "Utilities", "Insurance", "Education", "Fees", "Transfers"],
    "categories": {
        "Transfers": ["PAYMENT THANK YOU", "AUTOPAY", "AUTOMATIC PAYMENT", "EPAYMENT", "ONLINE PAYMENT",
                      "CREDIT CARD PAYMENT", "CARD PAYMENT", "ACH PMT", "TRANSFER TO", "TRANSFER FROM",
                      "ONLINE TRANSFER", "SAVINGS TRANSFER"],
        "Income": ["PAYROLL", "DIRECT DEP", "DIRECT DEPOSIT", "SALARY", "INTEREST PAID", "DIVIDEND",
                   "TAX REFUND", "STIPEND"],
        "Housing": ["RENT", "MORTGAGE", "APTS", "APARTMENTS", "PROPERTY MGMT", "HOA"],
        "Insurance": ["GEICO", "PROGRESSIVE", "STATE FARM", "ALLSTATE", "LEMONADE", "INSURANCE"],
        "Utilities": ["ELECTRIC", "EVERSOURCE", "CON ED", "NATIONAL GRID", "WATER", "COMCAST", "XFINITY",
                      "VERIZON", "AT&T", "T-MOBILE", "SPECTRUM", "OPTIMUM", "INTERNET"],
        "Streaming": ["NETFLIX", "HULU", "DISNEY", "DISNEY+", "HBO", "MAX.COM", "SPOTIFY", "PEACOCK",
                      "PARAMOUNT", "YOUTUBE PREMIUM", "YOUTUBE", "APPLE MUSIC", "PRIME VIDEO", "SIRIUSXM",
                      "TIDAL", "CRUNCHYROLL"],
        "Apps & Memberships": ["ADOBE", "APPLE.COM/BILL", "APPLE", "ICLOUD", "GOOGLE STORAGE", "GOOGLE ONE",
                               "DROPBOX", "MICROSOFT", "MSFT", "OPENAI", "CHATGPT", "NOTION", "AUDIBLE",
                               "DUOLINGO", "LINKEDIN", "CANVA", "GITHUB", "1PASSWORD", "NYTIMES", "NY TIMES",
                               "WSJ", "PATREON", "CHEGG", "GRAMMARLY", "AMAZON PRIME", "COSTCO MEMBERSHIP"],
        "Fitness": ["PLANET FITNESS", "PELOTON", "CLASSPASS", "EQUINOX", "GYM", "YMCA", "ORANGETHEORY",
                    "STRAVA"],
        "Dining": ["UBER EATS", "DOORDASH", "GRUBHUB", "CHIPOTLE", "SWEETGREEN", "MCDONALD'S", "MCDONALDS",
                   "SHAKE SHACK", "PIZZA", "RESTAURANT", "GRILL", "SUSHI", "TACO", "BURGER", "KITCHEN",
                   "DINER", "CHICK-FIL-A", "WENDY'S", "PANERA", "DOMINO'S", "THAI", "RAMEN"],
        "Coffee": ["STARBUCKS", "DUNKIN", "COFFEE", "CAFE", "PEET'S", "BLUE BOTTLE", "TIM HORTONS"],
        "Groceries": ["TRADER JOE'S", "TRADER JOE", "WHOLE FOODS", "WHOLEFDS", "STOP & SHOP", "SAFEWAY",
                      "KROGER", "ALDI", "PUBLIX", "WEGMANS", "GROCERY", "INSTACART", "COSTCO", "SHOPRITE",
                      "FOOD LION"],
        "Transport": ["UBER", "LYFT", "MTA", "TRANSIT", "AMTRAK", "PARKING", "PARKMOBILE", "TOLL", "E-ZPASS",
                      "EZPASS", "METRO-NORTH", "CITIBIKE"],
        "Gas": ["SHELL", "EXXON", "EXXONMOBIL", "MOBIL", "CHEVRON", "BP", "SUNOCO", "CITGO", "SPEEDWAY"],
        "Health": ["CVS", "WALGREENS", "RITE AID", "PHARMACY", "DENTAL", "DENTIST", "MEDICAL", "HOSPITAL",
                   "CLINIC", "LABCORP"],
        "Personal Care": ["SEPHORA", "ULTA", "SALON", "BARBER", "SPA", "NAIL"],
        "Travel": ["AIRLINES", "AIR LINES", "DELTA", "JETBLUE", "SOUTHWEST", "AIRBNB", "HOTEL", "MARRIOTT",
                   "HILTON", "HYATT", "EXPEDIA", "BOOKING.COM"],
        "Entertainment": ["AMC", "CINEMA", "THEATER", "THEATRE", "TICKETMASTER", "STUBHUB", "STEAM",
                          "PLAYSTATION", "XBOX", "NINTENDO", "MUSEUM", "EVENTBRITE"],
        "Education": ["TUITION", "BOOKSTORE", "COURSERA", "UDEMY", "UNIVERSITY", "COLLEGE"],
        "Fees": ["FEE", "INTEREST CHARGE", "OVERDRAFT", "ATM"],
        "Gifts & Donations": ["DONATION", "GOFUNDME", "CHARITY", "RED CROSS"],
        "Shopping": ["AMAZON", "AMZN", "TARGET", "WALMART", "BEST BUY", "IKEA", "ETSY", "EBAY", "TJ MAXX",
                     "MARSHALLS", "ZARA", "H&M", "UNIQLO", "NIKE", "SHEIN", "MACY'S"],
        "Peer-to-peer": ["VENMO", "ZELLE", "CASH APP", "PAYPAL"],
    },
    "aliases": {
        "NETFLIX": "Netflix", "SPOTIFY": "Spotify", "HULU": "Hulu", "DISNEY PLUS": "Disney+",
        "DISNEYPLUS": "Disney+", "DISNEY+": "Disney+", "HBO MAX": "Max", "MAX.COM": "Max",
        "PEACOCK": "Peacock", "PARAMOUNT": "Paramount+", "YOUTUBE PREMIUM": "YouTube Premium",
        "GOOGLE *YOUTUBE": "YouTube Premium", "APPLE.COM/BILL": "Apple (iCloud/App Store)",
        "AMAZON PRIME": "Amazon Prime", "AMZN PRIME": "Amazon Prime", "PRIME VIDEO": "Prime Video",
        "AMAZON": "Amazon", "AMZN": "Amazon", "AUDIBLE": "Audible", "ADOBE": "Adobe", "DROPBOX": "Dropbox",
        "MICROSOFT": "Microsoft", "MSFT": "Microsoft", "OPENAI": "ChatGPT", "CHATGPT": "ChatGPT",
        "NOTION": "Notion", "DUOLINGO": "Duolingo", "LINKEDIN": "LinkedIn", "NYTIMES": "New York Times",
        "NY TIMES": "New York Times", "GOOGLE STORAGE": "Google One", "GOOGLE ONE": "Google One",
        "PLANET FITNESS": "Planet Fitness", "PELOTON": "Peloton", "CLASSPASS": "ClassPass",
        "STARBUCKS": "Starbucks", "DUNKIN": "Dunkin'", "UBER EATS": "Uber Eats", "UBER": "Uber",
        "LYFT": "Lyft", "DOORDASH": "DoorDash", "GRUBHUB": "Grubhub", "CHIPOTLE": "Chipotle",
        "TARGET": "Target", "WALMART": "Walmart", "COSTCO": "Costco", "TRADER JOE": "Trader Joe's",
        "WHOLE FOODS": "Whole Foods", "WHOLEFDS": "Whole Foods", "CVS": "CVS", "WALGREENS": "Walgreens",
        "SHELL": "Shell", "EXXON": "Exxon", "VENMO": "Venmo", "ZELLE": "Zelle", "AIRBNB": "Airbnb",
        "DELTA AIR": "Delta", "VERIZON": "Verizon", "COMCAST": "Xfinity", "XFINITY": "Xfinity",
    },
    "merchant_overrides": {},
}

# When no rule matches, use the bank's own category column (if the CSV has one).
BANK_CATEGORY_MAP = {
    "food & drink": "Dining", "restaurants": "Dining", "groceries": "Groceries", "gas": "Gas",
    "travel": "Travel", "shopping": "Shopping", "merchandise": "Shopping", "entertainment": "Entertainment",
    "health & wellness": "Health", "personal": "Personal Care", "bills & utilities": "Utilities",
    "home": "Housing", "automotive": "Transport", "fees & adjustments": "Fees", "education": "Education",
    "gifts & donations": "Gifts & Donations",
}

US_STATES = set("AL AK AZ AR CA CO CT DE FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ "
                "NM NY NC ND OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY DC".split())

NOISE_PREFIX = re.compile(
    r"^(?:SQ\s?\*|TST\*\s?|SP\s\*?|PAYPAL\s?\*|PP\*|POS\s|DEBIT CARD PURCHASE\s*-?\s*|"
    r"PURCHASE AUTHORIZED ON \d\d/\d\d\s*|CHECKCARD\s\d+\s*|RECURRING PAYMENT\s*-?\s*|"
    r"ACH (?:DEBIT|WITHDRAWAL)\s*)+",
    re.I,
)


def load_rules() -> dict:
    if not RULES_PATH.exists():
        RULES_PATH.write_text(json.dumps(DEFAULT_RULES, indent=2))
        return json.loads(json.dumps(DEFAULT_RULES))
    rules = json.loads(RULES_PATH.read_text())
    for k, v in DEFAULT_RULES.items():
        rules.setdefault(k, v)
    return rules


def save_rules(rules: dict) -> None:
    RULES_PATH.write_text(json.dumps(rules, indent=2))


class Categorizer:
    def __init__(self, rules: dict):
        self.rules = rules
        self.aliases = sorted(rules["aliases"].items(), key=lambda kv: -len(kv[0]))
        self.patterns = [
            (cat, re.compile(r"(?<![A-Z0-9])(?:" + "|".join(re.escape(k.upper()) for k in kws) + r")(?![A-Z0-9])"))
            for cat, kws in rules["categories"].items() if kws
        ]
        self.overrides = {k.lower(): v for k, v in rules.get("merchant_overrides", {}).items()}
        self.excluded = set(rules["excluded_categories"])

    def merchant(self, desc: str) -> str:
        up = desc.upper()
        for key, name in self.aliases:
            if key.upper() in up:
                return name
        s = NOISE_PREFIX.sub("", up.strip())
        s = re.split(r"[*#]", s)[0]
        tokens: list[str] = []
        for tok in s.split():
            tok = tok.strip(".,-/:")
            if not tok:
                continue
            if re.search(r"\d", tok):
                if tokens:
                    break  # store numbers / phone numbers / dates mark the end of the name
                continue
            tokens.append(tok)
        if len(tokens) > 1 and tokens[-1] in US_STATES:
            tokens = tokens[:-1]
        tokens = tokens[:4]
        if not tokens:
            return desc.strip()[:40] or "Unknown"
        return " ".join(t.capitalize() if len(t) > 2 else t for t in tokens)

    def category(self, desc: str, merchant: str, amount: float, bank_cat: str | None) -> str:
        if merchant.lower() in self.overrides:
            return self.overrides[merchant.lower()]
        text = f"{desc.upper()} | {merchant.upper()}"
        cat = None
        for name, pat in self.patterns:
            if pat.search(text):
                cat = name
                break
        if cat is None and bank_cat:
            cat = BANK_CATEGORY_MAP.get(bank_cat.strip().lower())
        if cat is None:
            # Unrecognized money coming in is almost always income/transfer, not a refund.
            cat = "Income" if amount < 0 else "Other"
        return cat


# --------------------------------------------------------------------------- #
# Database
# --------------------------------------------------------------------------- #
def connect(db_path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS transactions (
            id TEXT PRIMARY KEY, date TEXT NOT NULL, description TEXT NOT NULL,
            amount REAL NOT NULL,            -- positive = money out (spending)
            account TEXT, bank_category TEXT, imported_at TEXT);
        CREATE INDEX IF NOT EXISTS idx_tx_date ON transactions(date);
        CREATE TABLE IF NOT EXISTS sub_status (
            merchant TEXT PRIMARY KEY, status TEXT NOT NULL, updated TEXT NOT NULL, note TEXT);
        """
    )
    return conn


def load_transactions(conn: sqlite3.Connection, cz: Categorizer) -> list[dict]:
    out = []
    for r in conn.execute("SELECT * FROM transactions ORDER BY date"):
        m = cz.merchant(r["description"])
        out.append({
            "date": date.fromisoformat(r["date"]), "description": r["description"], "merchant": m,
            "amount": r["amount"], "account": r["account"],
            "category": cz.category(r["description"], m, r["amount"], r["bank_category"]),
        })
    return out


# --------------------------------------------------------------------------- #
# CSV import
# --------------------------------------------------------------------------- #
DATE_FORMATS = ["%Y-%m-%d", "%m/%d/%Y", "%m/%d/%y", "%Y/%m/%d", "%d-%b-%Y", "%b %d, %Y", "%d %b %Y",
                "%m-%d-%Y", "%Y%m%d"]


def parse_date(s: str) -> date:
    s = s.strip().split(" ")[0] if re.match(r"\d{4}-\d\d-\d\d[ T]", s.strip()) else s.strip()
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            pass
    raise ValueError(f"unrecognized date: {s!r}")


def parse_amount(s: str) -> float | None:
    s = (s or "").strip()
    if not s:
        return None
    neg = s.startswith("(") and s.endswith(")") or s.startswith("-") or s.upper().endswith("DR")
    s = re.sub(r"[^\d.]", "", s.replace(",", ""))
    if not s:
        return None
    v = float(s)
    return -v if neg else v


def _find(headers: list[str], exact: list[str], contains: list[str], avoid: tuple = ()) -> int | None:
    for e in exact:
        if e in headers:
            return headers.index(e)
    for i, h in enumerate(headers):
        if any(c in h for c in contains) and not any(a in h for a in avoid):
            return i
    return None


def read_bank_csv(path: Path, spending_sign: str = "auto") -> list[dict]:
    text = path.read_text(encoding="utf-8-sig", errors="replace")
    rows = list(csv.reader(text.splitlines()))
    header_idx = None
    for i, row in enumerate(rows[:40]):  # some banks put a preamble above the header
        low = [c.strip().lower() for c in row]
        if any("date" in c for c in low) and any(k in c for c in low for k in ("amount", "debit", "withdrawal")):
            header_idx = i
            break
    if header_idx is None:
        raise SystemExit(f"{path.name}: couldn't find a header row with a date and an amount column.")
    headers = [h.strip().lower() for h in rows[header_idx]]
    c_date = _find(headers, ["transaction date", "trans. date", "date"], ["date"], avoid=("post",))
    if c_date is None:
        c_date = _find(headers, [], ["date"])
    c_desc = _find(headers, ["description", "merchant", "payee", "name", "transaction description", "details"],
                   ["desc", "merchant", "payee", "name"])
    if c_desc is None:
        c_desc = _find(headers, ["memo"], ["memo"])
    c_amt = _find(headers, ["amount", "transaction amount"], ["amount"])
    c_debit = _find(headers, ["debit", "withdrawal", "withdrawals"], ["debit", "withdrawal"])
    c_credit = _find(headers, ["credit", "deposit", "deposits"], ["credit", "deposit"])
    c_cat = _find(headers, ["category"], ["category"])
    if c_desc is None or (c_amt is None and c_debit is None):
        raise SystemExit(f"{path.name}: couldn't identify description/amount columns in {headers}")

    raw = []
    for row in rows[header_idx + 1:]:
        if not row or len(row) <= max(c_date, c_desc):
            continue
        try:
            d = parse_date(row[c_date])
        except ValueError:
            continue
        if c_debit is not None and c_amt is None:
            debit = parse_amount(row[c_debit]) if c_debit < len(row) else None
            credit = parse_amount(row[c_credit]) if c_credit is not None and c_credit < len(row) else None
            amt = abs(debit or 0) - abs(credit or 0)
            signed_already = True
        else:
            amt = parse_amount(row[c_amt]) if c_amt < len(row) else None
            signed_already = False
        if amt is None or amt == 0:
            continue
        bank_cat = row[c_cat].strip() if c_cat is not None and c_cat < len(row) else None
        raw.append({"date": d, "description": " ".join(row[c_desc].split()), "amount": amt,
                    "bank_category": bank_cat, "signed": signed_already})

    if raw and not raw[0]["signed"]:
        if spending_sign == "auto":
            negatives = sum(1 for r in raw if r["amount"] < 0)
            flip = negatives > len(raw) / 2  # most rows are purchases; if they're negative, flip
        else:
            flip = spending_sign == "negative"
        if flip:
            for r in raw:
                r["amount"] = -r["amount"]
    return raw


def import_files(conn: sqlite3.Connection, files: list[str], account: str | None, spending_sign: str) -> None:
    now = datetime.now().isoformat(timespec="seconds")
    for f in files:
        path = Path(f).expanduser()
        rows = read_bank_csv(path, spending_sign)
        acct = account or path.stem
        seen: dict[tuple, int] = defaultdict(int)
        added = 0
        for r in rows:
            key = (acct, r["date"].isoformat(), r["description"], round(r["amount"], 2))
            seen[key] += 1  # identical purchases on the same day stay distinct, re-imports don't duplicate
            tid = hashlib.sha1(repr((key, seen[key])).encode()).hexdigest()[:20]
            cur = conn.execute(
                "INSERT OR IGNORE INTO transactions VALUES (?,?,?,?,?,?,?)",
                (tid, r["date"].isoformat(), r["description"], round(r["amount"], 2), acct,
                 r["bank_category"], now),
            )
            added += cur.rowcount
        conn.commit()
        if rows:
            span = f"{min(r['date'] for r in rows)} to {max(r['date'] for r in rows)}"
            print(f"  {path.name}: {len(rows)} rows ({span}), {added} new, {len(rows) - added} already imported")
        else:
            print(f"  {path.name}: no transactions found")


# --------------------------------------------------------------------------- #
# Analysis
# --------------------------------------------------------------------------- #
CADENCES = [  # name, days, tolerance, min charges needed
    ("weekly", 7, 2, 4), ("every 2 weeks", 14, 3, 3), ("monthly", 30.44, 5, 3),
    ("quarterly", 91, 10, 2), ("yearly", 365, 20, 2),
]
MONTH_DAYS = 30.44


def month_key(d: date) -> str:
    return f"{d.year:04d}-{d.month:02d}"


def months_between(a: str, b: str) -> list[str]:
    y, m = map(int, a.split("-"))
    out = []
    while f"{y:04d}-{m:02d}" <= b:
        out.append(f"{y:04d}-{m:02d}")
        m += 1
        if m == 13:
            y, m = y + 1, 1
    return out


def detect_recurring(txns: list[dict], rules: dict, statuses: dict, ref: date) -> list[dict]:
    excluded = set(rules["excluded_categories"])
    sub_cats = set(rules["subscription_categories"])
    bill_cats = set(rules["bill_categories"])
    by_merchant: dict[str, list[dict]] = defaultdict(list)
    for t in txns:
        if t["amount"] > 0 and t["category"] not in excluded:
            by_merchant[t["merchant"]].append(t)

    subs = []
    for merchant, ts in by_merchant.items():
        ts.sort(key=lambda t: t["date"])
        if len(ts) < 2:
            continue
        gaps = [(b["date"] - a["date"]).days for a, b in zip(ts, ts[1:])]
        med_gap = statistics.median(gaps)
        cad = next((c for c in CADENCES if abs(med_gap - c[1]) <= c[2]), None)
        if not cad:
            continue
        name, days, tol, min_n = cad
        amts = [t["amount"] for t in ts]
        on_beat = sum(1 for g in gaps if abs(g - days) <= tol * 1.5) / len(gaps)
        steady = sum(1 for a, b in zip(amts, amts[1:]) if abs(a - b) <= max(1.0, 0.12 * a)) / len(gaps)
        if on_beat < 0.7 or steady < 0.7:
            continue
        if len(ts) < min_n and not (name == "monthly" and len(ts) == 2 and abs(amts[0] - amts[1]) < 0.01):
            continue

        last = ts[-1]
        status = statuses.get(merchant)
        active = (ref - last["date"]).days <= days * 1.5 + 5
        cancelled_on = date.fromisoformat(status["updated"]) if status and status["status"] == "cancelled" else None
        charged_after_cancel = [t for t in ts if cancelled_on and t["date"] > cancelled_on]
        if not active and not charged_after_cancel:
            continue

        monthly = last["amount"] * MONTH_DAYS / days
        is_bill = last["category"] in bill_cats and last["category"] not in sub_cats
        flags = []  # (level, text)
        level = "ok"
        st = status["status"] if status else None
        if charged_after_cancel:
            total = sum(t["amount"] for t in charged_after_cancel)
            flags.append(("critical", f"Charged {len(charged_after_cancel)}x (${total:,.2f}) after you cancelled "
                                      f"on {cancelled_on:%b %-d} - dispute it"))
        elif st == "cancelled":
            continue
        if st == "unused":
            flags.append(("critical", "You said you don't use this - cancel it"))
        first_amt = ts[0]["amount"]
        if last["amount"] > first_amt * 1.03 and last["amount"] - first_amt >= 0.5:
            since = next(t["date"] for t in ts if t["amount"] > first_amt * 1.03)
            flags.append(("warning", f"Price went up ${first_amt:,.2f} -> ${last['amount']:,.2f} ({since:%b %Y})"))
        if (ref - ts[0]["date"]).days <= 45 and not is_bill:
            flags.append(("warning", "New recurring charge - a free trial that converted?"))
        if st is None and not is_bill:
            flags.append(("warning", "Not reviewed yet - still using it?"))
        elif st == "used" and not is_bill:
            age = (ref - date.fromisoformat(status["updated"])).days
            if age > 90:
                flags.append(("warning", f"Last confirmed in use {age} days ago - still using it?"))

        if any(f[0] == "critical" for f in flags):
            level = "critical"
        elif any(f[0] == "warning" for f in flags) and st != "essential":
            level = "warning"
        if st == "essential":
            flags = [f for f in flags if f[0] == "critical" or f[1].startswith("Price")]

        subs.append({
            "merchant": merchant, "category": last["category"], "cadence": name,
            "amount": round(last["amount"], 2), "monthly": round(monthly, 2), "yearly": round(monthly * 12, 2),
            "last_date": last["date"].isoformat(),
            "next_date": (last["date"] + timedelta(days=round(days))).isoformat(),
            "first_date": ts[0]["date"].isoformat(), "count": len(ts),
            "total_paid": round(sum(amts), 2), "status": st or "unreviewed", "level": level,
            "flags": [f[1] for f in flags], "is_subscription": not is_bill,
        })

    # Overlapping services in the same category (e.g., 4 streaming services)
    by_cat = defaultdict(list)
    for s in subs:
        if s["is_subscription"] and s["status"] not in ("cancelled",):
            by_cat[s["category"]].append(s)
    for cat, group in by_cat.items():
        if cat == "Streaming" and len(group) >= 3:
            total = sum(s["monthly"] for s in group)
            for s in group:
                s["flags"].append(f"You pay for {len(group)} streaming services (${total:,.2f}/mo) - rotate them?")

    rank = {"critical": 0, "warning": 1, "ok": 2}
    subs.sort(key=lambda s: (rank[s["level"]], not s["is_subscription"], -s["monthly"]))
    return subs


def build_data(conn: sqlite3.Connection, rules: dict) -> dict:
    cz = Categorizer(rules)
    txns = load_transactions(conn, cz)
    if not txns:
        raise SystemExit("No transactions yet. Import a CSV first:  python3 spendwise.py import FILE.csv")
    ref = max(t["date"] for t in txns)
    statuses = {r["merchant"]: dict(r) for r in conn.execute("SELECT * FROM sub_status")}
    excluded = set(rules["excluded_categories"])
    spend = [t for t in txns if t["category"] not in excluded]

    months = months_between(month_key(min(t["date"] for t in txns)), month_key(ref))
    by_month = {m: {"total": 0.0, "cats": defaultdict(float), "merch": defaultdict(lambda: [0.0, 0]), "n": 0,
                    "income": 0.0} for m in months}
    for t in txns:
        bm = by_month[month_key(t["date"])]
        if t["category"] == "Income":
            bm["income"] += -t["amount"]
    for t in spend:
        bm = by_month[month_key(t["date"])]
        bm["total"] += t["amount"]
        bm["cats"][t["category"]] += t["amount"]
        bm["merch"][t["merchant"]][0] += t["amount"]
        bm["merch"][t["merchant"]][1] += 1
        bm["n"] += 1

    cat_totals = defaultdict(float)
    for t in spend:
        cat_totals[t["category"]] += t["amount"]
    subs = detect_recurring(txns, rules, statuses, ref)
    return {
        "generated": datetime.now().strftime("%b %-d, %Y %-I:%M %p"),
        "refDate": ref.isoformat(),
        "firstDate": min(t["date"] for t in txns).isoformat(),
        "months": months,
        "categories": [c for c, _ in sorted(cat_totals.items(), key=lambda kv: -kv[1])],
        "byMonth": {
            m: {
                "total": round(v["total"], 2), "income": round(v["income"], 2), "n": v["n"],
                "cats": {c: round(a, 2) for c, a in v["cats"].items()},
                "merchants": sorted(([k, round(a, 2), n] for k, (a, n) in v["merch"].items()),
                                    key=lambda x: -x[1])[:12],
            } for m, v in by_month.items()
        },
        "subs": subs,
        "txCount": len(txns),
        "accounts": sorted({t["account"] for t in txns if t["account"]}),
    }


# --------------------------------------------------------------------------- #
# Terminal output
# --------------------------------------------------------------------------- #
def fmt_month(m: str) -> str:
    return datetime.strptime(m, "%Y-%m").strftime("%B %Y")


def print_summary(data: dict, month: str | None) -> None:
    months = data["months"]
    m = month or months[-1]
    if m not in data["byMonth"]:
        raise SystemExit(f"No data for {m}. Available: {months[0]} to {months[-1]}")
    cur = data["byMonth"][m]
    idx = months.index(m)
    prev = [data["byMonth"][p] for p in months[max(0, idx - 3):idx]]
    partial = m == month_key(date.fromisoformat(data["refDate"]))
    print(f"\n  {fmt_month(m)}{'  (so far, through ' + data['refDate'] + ')' if partial else ''}")
    print(f"  Total spent: ${cur['total']:,.2f}  across {cur['n']} transactions", end="")
    if prev:
        avg = sum(p["total"] for p in prev) / len(prev)
        diff = cur["total"] - avg
        print(f"   ({'+' if diff >= 0 else '-'}${abs(diff):,.0f} vs your {len(prev)}-month average)")
    else:
        print()

    print("\n  Where it went")
    cats = sorted(cur["cats"].items(), key=lambda kv: -kv[1])
    top = cats[0][1] if cats else 1
    for c, a in cats:
        if a <= 0:
            continue
        bar = "█" * max(1, round(28 * a / top))
        share = 100 * a / cur["total"] if cur["total"] else 0
        print(f"   {c:<20} ${a:>9,.2f}  {share:4.0f}%  {bar}")

    print("\n  Top merchants")
    for name, a, n in cur["merchants"][:8]:
        print(f"   {name:<28} ${a:>9,.2f}  ({n}x)")

    subs = data["subs"]
    flagged = [s for s in subs if s["level"] != "ok"]
    sub_m = sum(s["monthly"] for s in subs if s["is_subscription"])
    bill_m = sum(s["monthly"] for s in subs if not s["is_subscription"])
    print(f"\n  Subscriptions: ${sub_m:,.2f}/month (${sub_m * 12:,.0f}/year)"
          f"   + recurring bills: ${bill_m:,.2f}/month")
    for s in flagged:
        icon = "✖" if s["level"] == "critical" else "!"
        print(f"   {icon} {s['merchant']:<26} ${s['amount']:>7,.2f} {s['cadence']:<9} {'; '.join(s['flags'])}")
    if any(s["status"] == "unreviewed" for s in subs):
        print("\n  Tip: run `python3 spendwise.py review` to mark which of these you actually use.")
    print()


# --------------------------------------------------------------------------- #
# HTML report
# --------------------------------------------------------------------------- #
def write_report(data: dict, out: Path) -> None:
    template = (HERE / "report_template.html").read_text()
    blob = json.dumps(data).replace("</", "<\\/")
    out.write_text(template.replace("/*__DATA__*/null", blob))


# --------------------------------------------------------------------------- #
# Subscription review
# --------------------------------------------------------------------------- #
STATUS_WORDS = {"used": "used", "using": "used", "use": "used", "unused": "unused", "notused": "unused",
                "essential": "essential", "keep": "essential", "cancelled": "cancelled", "canceled": "cancelled",
                "clear": None, "reset": None}


def set_status(conn, merchant: str, status: str | None, when: date | None = None) -> None:
    if status is None:
        conn.execute("DELETE FROM sub_status WHERE merchant=?", (merchant,))
    else:
        conn.execute("INSERT OR REPLACE INTO sub_status VALUES (?,?,?,NULL)",
                     (merchant, status, (when or date.today()).isoformat()))
    conn.commit()


def match_merchant(name: str, merchants: list[str]) -> str:
    exact = [m for m in merchants if m.lower() == name.lower()]
    if exact:
        return exact[0]
    hits = [m for m in merchants if name.lower() in m.lower()]
    if len(hits) == 1:
        return hits[0]
    if not hits:
        raise SystemExit(f"No merchant matching {name!r}. Try `python3 spendwise.py subs` to see names.")
    raise SystemExit(f"{name!r} matches several merchants: {', '.join(hits)} - be more specific.")


def review(conn, data: dict) -> None:
    subs = [s for s in data["subs"] if s["status"] != "essential" and (s["is_subscription"] or s["level"] != "ok")]
    if not subs:
        print("Nothing to review.")
        return
    print("\nFor each recurring charge, have you used it in the last month?")
    print("  [y] yes, using it   [n] no, not using it   [e] essential bill (rent, phone...)")
    print("  [c] I already cancelled it   [s] skip   [q] quit\n")
    choices = {"y": "used", "n": "unused", "e": "essential", "c": "cancelled"}
    for s in subs:
        while True:
            ans = input(f"  {s['merchant']} - ${s['amount']:,.2f} {s['cadence']} (${s['yearly']:,.0f}/yr), "
                        f"status: {s['status']} > ").strip().lower()[:1]
            if ans in choices:
                set_status(conn, s["merchant"], choices[ans])
                if ans == "n":
                    print(f"    -> cancelling saves ${s['yearly']:,.2f}/year. Mark it [c] once you have.")
                break
            if ans in ("s", ""):
                break
            if ans == "q":
                return
    print("\nSaved. Run `python3 spendwise.py report` to see the updated picture.")


# --------------------------------------------------------------------------- #
# Demo data
# --------------------------------------------------------------------------- #
def make_demo_csvs(folder: Path) -> list[Path]:
    rng = random.Random(7)
    start, end = date(2026, 1, 1), date(2026, 11, 15)
    checking, card = [], []

    def days():
        d = start
        while d <= end:
            yield d
            d += timedelta(days=1)

    for d in days():
        if d.day in (1, 15):
            checking.append((d, "ACME RESEARCH LLC PAYROLL DIRECT DEP", 2650.00))
        if d.day == 1:
            checking.append((d, "RENT PAYMENT - PARKVIEW APTS WEB PMT", -1650.00))
        if d.day == 8:
            checking.append((d, "EVERSOURCE ELECTRIC BILL PAY", -round(rng.uniform(55, 120), 2)))
        if d.day == 12:
            checking.append((d, "VERIZON WIRELESS PAYMENT", -65.00))
        if d.day == 18:
            checking.append((d, "COMCAST XFINITY INTERNET", -70.00))
        if d.day == 20:
            checking.append((d, "AMEX EPAYMENT ACH PMT", -round(rng.uniform(1100, 1500), 2)))
        if rng.random() < 0.04:
            checking.append((d, f"VENMO PAYMENT {rng.randint(1000000, 9999999)}", -round(rng.uniform(12, 60), 2)))

        def c(desc, amt):
            card.append((d, desc, round(amt, 2)))

        if d.day == 3:
            c("NETFLIX.COM 866-579-7172 CA", 15.49 if d < date(2026, 7, 1) else 17.99)
        if d.day == 9:
            c("SPOTIFY USA 877-778-1161", 11.99)
        if d.day == 12:
            c("HULU 877-8244858 CA", 7.99)
        if d.day == 21:
            c("DISNEY PLUS 888-905-7888 CA", 13.99)
        if d.day == 5:
            c("PLANET FITNESS #1123 CT", 24.99)
        if d.day == 14:
            c("ADOBE *CREATIVE CLD 408-536-6000", 22.99)
        if d.day == 27:
            c("APPLE.COM/BILL 866-712-7753 CA", 2.99)
        if d.day == 2 and d >= date(2026, 10, 1):
            c("MAX.COM 855-442-6629 NY", 16.99)
        if d.day == 16 and d >= date(2026, 9, 1):
            c("AUDIBLE*2K8LM45 AMZN.COM/BILL", 14.95)
        if d == date(2026, 3, 4):
            c("AMAZON PRIME*1D2E3 AMZN.COM/BILL", 139.00)
        if d.weekday() == 5 or (d.weekday() == 2 and rng.random() < 0.5):
            c(f"TRADER JOE'S #552 NEW HAVEN CT", rng.uniform(38, 115))
        if rng.random() < 0.06:
            c("WHOLEFDS NHV 10234", rng.uniform(25, 80))
        if rng.random() < 0.38:
            c(f"STARBUCKS STORE {rng.randint(10000, 99999)}", rng.uniform(4.5, 8.75))
        if rng.random() < 0.28:
            c(rng.choice(["SQ *JOES PIZZA", "TST* SHAKE SHACK 1234", "CHIPOTLE 2231", "SWEETGREEN NEW HAVEN",
                          "UBER EATS PENDING", "DOORDASH*THAI TASTE", "TST* MAMOUNS KITCHEN"]),
              rng.uniform(13, 48))
        if d.weekday() in (4, 5) and rng.random() < 0.45:
            c(rng.choice(["UBER *TRIP HELP.UBER.COM", "LYFT *RIDE SUN 2PM"]), rng.uniform(9, 34))
        if d.day in (6, 22):
            c("SHELL OIL 57444 NEW HAVEN CT", rng.uniform(32, 52))
        if rng.random() < 0.10 + (0.25 if d.month == 11 else 0):
            c(f"AMAZON MKTPLACE PMTS*{rng.choice('ABCDEFG')}{rng.randint(100, 999)}", rng.uniform(12, 95))
        if rng.random() < 0.04:
            c("TARGET 00012345", rng.uniform(20, 140))
        if rng.random() < 0.02:
            c("CVS/PHARMACY #01234", rng.uniform(8, 45))
        if d == date(2026, 7, 10):
            c("DELTA AIR LINES 0062312345", 428.40)
        if d == date(2026, 7, 18):
            c("AIRBNB * HMQ2K4X", 386.00)
        if d == date(2026, 4, 11):
            c("TICKETMASTER LIVE NATION", 142.50)
        if d == date(2026, 8, 30):
            c("AMAZON MKTPLACE PMTS*RETURN", -45.99)

    folder.mkdir(parents=True, exist_ok=True)
    p1, p2 = folder / "demo_checking.csv", folder / "demo_creditcard.csv"
    with p1.open("w", newline="") as f:  # checking-style: money out is negative
        w = csv.writer(f)
        w.writerow(["Posting Date", "Description", "Amount", "Type"])
        for d, desc, a in checking:
            w.writerow([d.strftime("%m/%d/%Y"), desc, f"{a:.2f}", "DEBIT" if a < 0 else "CREDIT"])
    with p2.open("w", newline="") as f:  # card-style: purchases positive
        w = csv.writer(f)
        w.writerow(["Date", "Description", "Amount"])
        for d, desc, a in card:
            w.writerow([d.isoformat(), desc, f"{a:.2f}"])
    return [p1, p2]


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #
def main(argv=None) -> None:
    ap = argparse.ArgumentParser(prog="spendwise", description="Track spending and unused subscriptions.")
    ap.add_argument("--db", default=os.environ.get("SPENDWISE_DB", str(DEFAULT_DB)), help="database file")
    sp = ap.add_subparsers(dest="cmd", required=True)

    p = sp.add_parser("import", help="import bank/credit-card CSV exports")
    p.add_argument("files", nargs="+")
    p.add_argument("--account", help="account name (default: file name)")
    p.add_argument("--spending-sign", choices=["auto", "negative", "positive"], default="auto",
                   help="how purchases appear in the Amount column (default: auto-detect)")

    p = sp.add_parser("summary", help="print this month's breakdown in the terminal")
    p.add_argument("--month", help="YYYY-MM (default: latest)")

    p = sp.add_parser("report", help="write the HTML dashboard (and print the summary)")
    p.add_argument("--month", help="YYYY-MM month for the terminal summary")
    p.add_argument("--out", default=str(REPORT_PATH))
    p.add_argument("--open", action="store_true", help="open it in your browser")

    sp.add_parser("subs", help="list recurring charges and subscriptions")
    sp.add_parser("review", help="go through your subscriptions and mark which ones you use")

    p = sp.add_parser("mark", help="mark a subscription: used | unused | essential | cancelled | clear")
    p.add_argument("merchant")
    p.add_argument("status", choices=sorted(STATUS_WORDS))
    p.add_argument("--date", help="when (YYYY-MM-DD), e.g. the day you cancelled; default today")

    p = sp.add_parser("categorize", help="always put a merchant in a category")
    p.add_argument("merchant")
    p.add_argument("category")

    p = sp.add_parser("uncategorized", help="merchants that landed in 'Other'")
    p.add_argument("--limit", type=int, default=25)

    p = sp.add_parser("demo", help="build a demo database + report from generated sample data")
    p.add_argument("--open", action="store_true")

    a = ap.parse_args(argv)
    rules = load_rules()

    if a.cmd == "demo":
        demo_dir = HERE / "demo"
        db = demo_dir / "demo.db"
        demo_dir.mkdir(exist_ok=True)
        if db.exists():
            db.unlink()
        conn = connect(db)
        print("Generating sample bank exports...")
        import_files(conn, [str(p) for p in make_demo_csvs(demo_dir)], None, "auto")
        # Pretend the user already reviewed a few subscriptions:
        set_status(conn, "Planet Fitness", "unused", date(2026, 10, 2))
        set_status(conn, "Hulu", "cancelled", date(2026, 9, 1))
        set_status(conn, "Spotify", "used", date(2026, 11, 1))
        set_status(conn, "Verizon", "essential", date(2026, 11, 1))
        set_status(conn, "Xfinity", "essential", date(2026, 11, 1))
        data = build_data(conn, rules)
        print_summary(data, None)
        out = demo_dir / "report_demo.html"
        write_report(data, out)
        print(f"Demo dashboard: {out}")
        if a.open:
            webbrowser.open(out.as_uri())
        return

    conn = connect(Path(a.db).expanduser())

    if a.cmd == "import":
        print("Importing...")
        import_files(conn, a.files, a.account, a.spending_sign)
        n = conn.execute("SELECT COUNT(*) FROM transactions").fetchone()[0]
        print(f"Done. {n} transactions in your database. Next: python3 spendwise.py report --open")
    elif a.cmd == "summary":
        print_summary(build_data(conn, rules), a.month)
    elif a.cmd == "report":
        data = build_data(conn, rules)
        print_summary(data, a.month)
        out = Path(a.out).expanduser()
        write_report(data, out)
        print(f"Dashboard written to {out}")
        if a.open:
            webbrowser.open(out.resolve().as_uri())
    elif a.cmd == "subs":
        data = build_data(conn, rules)
        subs = data["subs"]
        if not subs:
            print("No recurring charges detected yet (need ~3 months of history for monthly ones).")
        for s in subs:
            mark = {"critical": "✖", "warning": "!", "ok": "✓"}[s["level"]]
            print(f" {mark} {s['merchant']:<26} ${s['amount']:>8,.2f} {s['cadence']:<13} "
                  f"${s['yearly']:>8,.2f}/yr  last {s['last_date']}  [{s['status']}]")
            for fl in s["flags"]:
                print(f"      - {fl}")
        total = sum(s["monthly"] for s in subs)
        print(f"\n Total: ${total:,.2f}/month, ${total * 12:,.2f}/year")
    elif a.cmd == "review":
        review(conn, build_data(conn, rules))
    elif a.cmd == "mark":
        cz = Categorizer(rules)
        merchants = sorted({cz.merchant(r[0]) for r in conn.execute("SELECT description FROM transactions")})
        m = match_merchant(a.merchant, merchants)
        when = date.fromisoformat(a.date) if a.date else None
        set_status(conn, m, STATUS_WORDS[a.status], when)
        print(f"{m}: {STATUS_WORDS[a.status] or 'status cleared'}")
    elif a.cmd == "categorize":
        cats = list(rules["categories"]) + ["Other"]
        cat = next((c for c in cats if c.lower() == a.category.lower()), a.category)
        if cat not in cats:
            print(f"Note: '{cat}' is a new category (existing: {', '.join(cats)})")
        rules.setdefault("merchant_overrides", {})[a.merchant] = cat
        save_rules(rules)
        print(f"'{a.merchant}' will now always be categorized as {cat}.")
    elif a.cmd == "uncategorized":
        cz = Categorizer(rules)
        totals = defaultdict(lambda: [0.0, 0, ""])
        for t in load_transactions(conn, cz):
            if t["category"] == "Other":
                e = totals[t["merchant"]]
                e[0] += t["amount"]
                e[1] += 1
                e[2] = t["description"]
        if not totals:
            print("Everything is categorized.")
        for m, (amt, n, ex) in sorted(totals.items(), key=lambda kv: -kv[1][0])[: a.limit]:
            print(f"  {m:<28} ${amt:>9,.2f} ({n}x)   e.g. {ex}")
        if totals:
            print('\nFix with:  python3 spendwise.py categorize "Merchant Name" Dining')


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit(130)
