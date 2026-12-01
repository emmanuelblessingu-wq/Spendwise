"""Financial-data provider interface + a simulated provider for the Phase 1 prototype.

The interface mirrors Plaid's flow so the Phase 2 pilot can drop in a real PlaidProvider:
  create_link_token -> (user picks bank in Link UI) -> public_token -> exchange_public_token -> access_token
  sync(access_token, cursor) -> added / modified / removed, next_cursor      (like /transactions/sync)
  revoke(access_token)                                                        (like /item/remove)
Amounts use Plaid's convention: positive = money leaving the account.

SimulatedProvider generates a realistic, deterministic history for a student / early-career
persona, including pending->posted changes, transfers between owned accounts, card payments,
refunds, a price increase, two Apple subscriptions, a new trial-like charge, and banks that fail.
"""
from __future__ import annotations

import hashlib
import json
import random
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta


class LinkError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code, self.message = code, message


class SyncError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code, self.message = code, message


@dataclass
class LinkResult:
    access_token: str
    item_id: str
    institution_id: str
    institution: str
    accounts: list[dict]


@dataclass
class SyncResult:
    added: list[dict] = field(default_factory=list)
    modified: list[dict] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)
    next_cursor: str = ""
    history_start: str | None = None
    not_ready: bool = False        # the provider is still pulling the initial history (Plaid NOT_READY)


class FinancialDataProvider:
    name = "base"

    def institutions(self) -> list[dict]: ...
    def create_link_token(self, user_id: str) -> str: ...
    def exchange_public_token(self, public_token: str, user_seed: str, now: datetime) -> LinkResult: ...
    def sync(self, access_token: str, cursor: str | None, now: datetime) -> SyncResult: ...
    def revoke(self, access_token: str) -> None: ...


# --------------------------------------------------------------------------- simulated provider
INSTITUTIONS = [
    {"id": "sim_bank", "name": "Sandbox National Bank", "supported": True,
     "description": "Checking + savings. Your paycheck, rent, bills and transfers."},
    {"id": "sim_card", "name": "Sandbox Rewards Card", "supported": True,
     "description": "Credit card. Everyday spending and most subscriptions."},
    {"id": "sim_flaky", "name": "Flaky Federal Credit Union", "supported": True,
     "description": "Test bank: transactions arrive late and the connection breaks after the first sync."},
    {"id": "sim_fail", "name": "Broken Bank", "supported": True,
     "description": "Test bank: authorization always fails."},
    {"id": "unsupported_cu", "name": "Hometown Credit Union", "supported": False,
     "description": "Not supported by our data provider yet."},
]
HISTORY_DAYS = 330
PENDING_DAYS = 2


def _rng(*parts) -> random.Random:
    return random.Random(hashlib.sha256(":".join(map(str, parts)).encode()).hexdigest())


def _card_bill(seed: str, month_start: date) -> float:
    """Card payment amount for a statement month - identical on both sides of the payment."""
    return round(_rng(seed, "cardbill", month_start.isoformat()).uniform(900, 1500), 2)


def _gen_day(seed: str, inst: str, d: date, today: date, anchor: date) -> list[dict]:
    """All transactions for one institution on one day. Persona events are positioned relative to
    `anchor` (the day the account was linked) so history never shifts; only pending status uses today."""
    out: list[dict] = []
    r = _rng(seed, inst, d.isoformat())
    pending_age = (today - d).days
    age_days = (anchor - d).days

    def tx(acct: str, name: str, amount: float, cat: str, tip: float = 0.0):
        base = hashlib.sha1(f"{seed}:{inst}:{d}:{len(out)}:{name}".encode()).hexdigest()[:14]
        amount = round(amount, 2)
        pending = pending_age < PENDING_DAYS
        rec = {"account_id": acct, "name": name, "date": d.isoformat(), "iso_currency_code": "USD",
               "category": cat, "merchant_name": None}
        if pending:
            out.append({**rec, "transaction_id": f"p_{base}", "amount": amount, "pending": True,
                        "pending_transaction_id": None})
        else:  # once posted, the pending version disappears and a posted one (maybe with tip) appears
            out.append({**rec, "transaction_id": f"t_{base}", "amount": round(amount + tip, 2), "pending": False,
                        "pending_transaction_id": f"p_{base}"})

    month_start = d.replace(day=1)
    if inst == "sim_bank":
        if d.day in (1, 15):
            tx("chk", "ACME RESEARCH LLC PAYROLL DIRECT DEP", -2650.00, "INCOME")
        if d.day == 1:
            tx("chk", "RENT PAYMENT - PARKVIEW APTS WEB PMT", 1650.00, "RENT_AND_UTILITIES")
        if d.day == 8:
            tx("chk", "EVERSOURCE ELECTRIC BILL PAY", r.uniform(55, 120), "RENT_AND_UTILITIES")
        if d.day == 12:
            tx("chk", "VERIZON WIRELESS PAYMENT", 65.00, "RENT_AND_UTILITIES")
        if d.day == 18:
            tx("chk", "COMCAST XFINITY INTERNET", 70.00, "RENT_AND_UTILITIES")
        if d.day == 5:
            tx("chk", "PLANET FITNESS CLUB FEES", 24.99, "PERSONAL_CARE")
        if d.day == 20:  # pay last month's card bill
            prev = (month_start - timedelta(days=1)).replace(day=1)
            tx("chk", "SANDBOX REWARDS CARD AUTOPAY PAYMENT", _card_bill(seed, prev), "LOAN_PAYMENTS")
        if d.day == 16:
            tx("chk", "ONLINE TRANSFER TO SAVINGS XXXX4410", 200.00, "TRANSFER_OUT")
            tx("sav", "ONLINE TRANSFER FROM CHECKING XXXX2281", -200.00, "TRANSFER_IN")
        if d.day == 28:
            tx("sav", "INTEREST PAYMENT", -round(r.uniform(1.2, 3.4), 2), "INCOME")
        if r.random() < 0.05:
            tx("chk", f"VENMO PAYMENT {r.randint(1000000, 9999999)}", r.uniform(12, 60), "TRANSFER_OUT")
        if r.random() < 0.02:
            tx("chk", "VENMO CASHOUT", -r.uniform(15, 45), "TRANSFER_IN")

    elif inst == "sim_card":
        if d.day == 20:
            prev = (month_start - timedelta(days=1)).replace(day=1)
            tx("cc", "AUTOPAY PAYMENT - THANK YOU", -_card_bill(seed, prev), "LOAN_PAYMENTS")
        if d.day == 3:
            tx("cc", "NETFLIX.COM 866-579-7172 CA", 17.99 if age_days < 140 else 15.49, "ENTERTAINMENT")
        if d.day == 9:
            tx("cc", "SPOTIFY USA 877-778-1161", 11.99, "ENTERTAINMENT")
        if d.day == 12:
            tx("cc", "HULU 877-8244858 CA", 7.99, "ENTERTAINMENT")
        if d.day == 21:
            tx("cc", "DISNEY PLUS 888-905-7888 CA", 13.99, "ENTERTAINMENT")
        if d.day == 14:
            tx("cc", "ADOBE *CREATIVE CLD 408-536-6000", 22.99, "GENERAL_SERVICES")
        if d.day == 27:
            tx("cc", "APPLE.COM/BILL 866-712-7753 CA", 2.99, "GENERAL_SERVICES")      # iCloud
        if d.day == 6:
            tx("cc", "APPLE.COM/BILL 866-712-7753 CA", 10.99, "GENERAL_SERVICES")     # a second Apple sub
        if d.day == 24 and age_days <= 70:
            tx("cc", "OPENAI *CHATGPT SUBSCR", 20.00, "GENERAL_SERVICES")             # new: only 2-3 charges
        if age_days == 200:
            tx("cc", "AMAZON PRIME*1D2E3 AMZN.COM/BILL", 139.00, "GENERAL_MERCHANDISE")  # one annual charge
        if age_days % 28 == 4:
            tx("cc", "NYTIMES*NYTIMES DIGITAL", 4.00, "GENERAL_SERVICES")             # every 4 weeks
        if d.weekday() == 5 or (d.weekday() == 2 and r.random() < 0.5):
            tx("cc", "TRADER JOE'S #552 NEW HAVEN CT", r.uniform(38, 115), "FOOD_AND_DRINK")
        if r.random() < 0.06:
            tx("cc", "WHOLEFDS NHV 10234", r.uniform(25, 80), "FOOD_AND_DRINK")
        if r.random() < 0.38:
            tx("cc", f"STARBUCKS STORE {r.randint(10000, 99999)}", r.uniform(4.5, 8.75), "FOOD_AND_DRINK")
        if r.random() < 0.30:
            name = r.choice(["SQ *JOES PIZZA", "TST* SHAKE SHACK 1234", "CHIPOTLE 2231", "SWEETGREEN NEW HAVEN",
                             "UBER EATS PENDING", "DOORDASH*THAI TASTE", "TST* MAMOUNS KITCHEN"])
            amt = r.uniform(13, 48)
            tip = round(amt * 0.18, 2) if name.startswith("TST*") else 0.0   # tip added when it posts (TC-09)
            tx("cc", name, amt, "FOOD_AND_DRINK", tip=tip)
        if d.weekday() in (4, 5) and r.random() < 0.45:
            tx("cc", r.choice(["UBER *TRIP HELP.UBER.COM", "LYFT *RIDE SUN 2PM"]), r.uniform(9, 34), "TRANSPORTATION")
        if d.day in (6, 22):
            tx("cc", "SHELL OIL 57444 NEW HAVEN CT", r.uniform(32, 52), "TRANSPORTATION")
        if r.random() < 0.10 + (0.2 if d.month in (11, 12) else 0):
            tx("cc", f"AMAZON MKTPLACE PMTS*{r.choice('ABCDEFG')}{r.randint(100, 999)}", r.uniform(12, 95),
               "GENERAL_MERCHANDISE")
        if r.random() < 0.04:
            tx("cc", "TARGET 00012345", r.uniform(20, 140), "GENERAL_MERCHANDISE")
        if r.random() < 0.012:
            tx("cc", "AMAZON MKTPLACE RETURN CREDIT", -r.uniform(15, 60), "GENERAL_MERCHANDISE")   # refund
        if r.random() < 0.02:
            tx("cc", "CVS/PHARMACY #01234", r.uniform(8, 45), "MEDICAL")
        if r.random() < 0.015:
            tx("cc", "TICKETMASTER LIVE NATION", r.uniform(45, 160), "ENTERTAINMENT")
        if age_days == 130:
            tx("cc", "DELTA AIR LINES 0062312345", 428.40, "TRAVEL")
        if age_days == 122:
            tx("cc", "AIRBNB * HMQ2K4X", 386.00, "TRAVEL")

    elif inst == "sim_flaky":
        if d.day == 10:
            tx("flk", "GOLD'S GYM MONTHLY DUES", 39.99, "PERSONAL_CARE")
        if r.random() < 0.6:
            tx("flk", r.choice(["SQ *CORNER DELI", "DUNKIN #339041"]), r.uniform(4, 16), "FOOD_AND_DRINK")
    return out


ACCOUNTS = {
    "sim_bank": [
        {"provider_account_id": "chk", "name": "Everyday Checking", "mask": "2281", "type": "depository",
         "subtype": "checking", "currency": "USD"},
        {"provider_account_id": "sav", "name": "High-Yield Savings", "mask": "4410", "type": "depository",
         "subtype": "savings", "currency": "USD"},
    ],
    "sim_card": [{"provider_account_id": "cc", "name": "Rewards Visa", "mask": "9012", "type": "credit",
                  "subtype": "credit card", "currency": "USD"}],
    "sim_flaky": [{"provider_account_id": "flk", "name": "Share Checking", "mask": "7781", "type": "depository",
                   "subtype": "checking", "currency": "USD"}],
}


class SimulatedProvider(FinancialDataProvider):
    name = "simulated"

    def __init__(self):
        self.revoked: set[str] = set()

    def institutions(self) -> list[dict]:
        return INSTITUTIONS

    def create_link_token(self, user_id: str) -> str:
        return "link-sim-" + hashlib.sha1(user_id.encode()).hexdigest()[:12]

    def exchange_public_token(self, public_token: str, user_seed: str, now: datetime) -> LinkResult:
        # public tokens look like public-sim-<institution_id>[-reconnect]
        parts = public_token.split("-")
        if len(parts) < 3 or parts[0] != "public" or parts[1] != "sim":
            raise LinkError("INVALID_PUBLIC_TOKEN", "The bank authorization was invalid or expired. Please try again.")
        inst_id = "-".join(parts[2:]).replace("-reconnect", "")
        inst = next((i for i in INSTITUTIONS if i["id"] == inst_id), None)
        if inst is None or not inst["supported"]:
            raise LinkError("INSTITUTION_NOT_SUPPORTED",
                            "This institution isn't supported yet. You can connect a different bank or card.")
        if inst_id == "sim_fail":
            raise LinkError("INSTITUTION_DOWN", "Broken Bank didn't respond. Nothing was connected - please try again later.")
        nonce = hashlib.sha1(f"{public_token}{random.random()}".encode()).hexdigest()[:8]
        mode = "r" if public_token.endswith("-reconnect") else "n"
        token = f"access-sim-{inst_id}-{user_seed}-{now.date():%Y%m%d}-{mode}{nonce}"
        return LinkResult(token, f"item-{nonce}", inst_id, inst["name"], ACCOUNTS[inst_id])

    def _parse(self, access_token: str) -> tuple[str, str, date, str]:
        if access_token in self.revoked:
            raise SyncError("ITEM_REVOKED", "Access to this account was revoked.")
        inst, seed, anchor, mode = access_token[len("access-sim-"):].split("-")
        return inst, seed, datetime.strptime(anchor, "%Y%m%d").date(), mode[0]

    def _snapshot(self, inst: str, seed: str, anchor: date, as_of: date, lag_days: int = 0) -> dict[str, dict]:
        start = as_of - timedelta(days=HISTORY_DAYS)
        visible_until = as_of - timedelta(days=lag_days)
        snap = {}
        d = start
        while d <= visible_until:
            for t in _gen_day(seed, inst, d, as_of, anchor):
                snap[t["transaction_id"]] = t
            d += timedelta(days=1)
        return snap

    def sync(self, access_token: str, cursor: str | None, now: datetime) -> SyncResult:
        inst, seed, anchor, mode = self._parse(access_token)
        today = now.date()
        if inst == "sim_flaky" and cursor and mode != "r":
            raise SyncError("ITEM_LOGIN_REQUIRED", "Flaky Federal Credit Union needs you to sign in again.")
        lag = 9 if inst == "sim_flaky" else 0   # this bank's feed runs ~9 days behind
        new = self._snapshot(inst, seed, anchor, today, lag)
        if cursor:
            c = json.loads(cursor)
            old = self._snapshot(inst, seed, anchor, date.fromisoformat(c["as_of"]), lag)
        else:
            old = {}
        res = SyncResult()
        for tid, t in new.items():
            if tid not in old:
                res.added.append(t)
            elif old[tid] != t:
                res.modified.append(t)
        res.removed = [tid for tid in old if tid not in new]
        res.next_cursor = json.dumps({"as_of": today.isoformat()})
        res.history_start = (today - timedelta(days=HISTORY_DAYS)).isoformat()
        return res

    def revoke(self, access_token: str) -> None:
        self.revoked.add(access_token)


provider: FinancialDataProvider = SimulatedProvider()   # default for new connections when Plaid isn't configured

# Every connection remembers which provider created it, so simulated test banks and real Plaid
# connections can coexist (e.g. during the pilot).
_registry: dict[str, FinancialDataProvider] = {"simulated": provider}


def register(p: FinancialDataProvider) -> None:
    _registry[p.name] = p


def get(name: str | None) -> FinancialDataProvider | None:
    return _registry.get(name or "")


# Registers Plaid when keys are set. Imported last (plaid_provider imports this module), so either
# module can be imported first without a circular-import error.
from . import plaid_provider  # noqa: E402,F401
