"""Statement upload: the fallback when a bank can't be connected (PRD 4.2 'Optional fallback', EC-02).

A CSV exported from any bank or card site is parsed (columns auto-detected), previewed, then imported
into an "uploaded account". Each uploaded account is a bank_connection with provider='upload', so it
appears next to linked banks and goes through the same categorization, transfer matching, recurring
detection and alerts. Re-uploading the same or an overlapping statement never duplicates transactions.
"""
from __future__ import annotations

import csv
import hashlib
import io
import re
from collections import defaultdict
from datetime import date, datetime

from . import db
from .categorize import categorize, normalize_merchant
from .core import audit, iso, new_id, utcnow
from .ingest import reconcile_transfers, user_rules

MAX_BYTES = 5 * 1024 * 1024
MAX_ROWS = 20000
DATE_FORMATS = ["%Y-%m-%d", "%m/%d/%Y", "%m/%d/%y", "%Y/%m/%d", "%d-%b-%Y", "%b %d, %Y", "%d %b %Y", "%m-%d-%Y",
                "%Y%m%d"]


class UploadError(Exception):
    pass


def _parse_date(s: str) -> date:
    s = s.strip()
    if re.match(r"\d{4}-\d\d-\d\d[ T]", s):
        s = s[:10]
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            pass
    raise ValueError(f"unrecognized date {s!r}")


def _parse_amount(s: str) -> float | None:
    s = (s or "").strip()
    if not s:
        return None
    neg = (s.startswith("(") and s.endswith(")")) or s.startswith("-") or s.upper().endswith("DR")
    digits = re.sub(r"[^\d.]", "", s.replace(",", ""))
    if not digits or digits.count(".") > 1:
        raise ValueError(f"unrecognized amount {s!r}")
    v = float(digits)
    return -v if neg else v


def _find(headers: list[str], exact: list[str], contains: list[str], avoid: tuple = ()) -> int | None:
    for e in exact:
        if e in headers:
            return headers.index(e)
    for i, h in enumerate(headers):
        if any(c in h for c in contains) and not any(a in h for a in avoid):
            return i
    return None


def parse_statement(content: str, sign: str = "auto") -> dict:
    """Parse a bank/card CSV. Returns detected columns, rows (amount: + = money out), skipped rows, sign info."""
    if len(content.encode("utf-8", "ignore")) > MAX_BYTES:
        raise UploadError("That file is larger than 5 MB. Export a shorter date range and try again.")
    content = content.lstrip("﻿")
    try:
        rows = list(csv.reader(io.StringIO(content)))
    except csv.Error:
        raise UploadError("This doesn't look like a CSV file. Export your transactions as CSV and try again.")
    header_idx = None
    for i, r in enumerate(rows[:40]):              # some banks put account info above the header
        low = [c.strip().lower() for c in r]
        if any("date" in c for c in low) and any(k in c for c in low for k in ("amount", "debit", "withdrawal", "credit")):
            header_idx = i
            break
    if header_idx is None:
        raise UploadError("This file doesn't look like bank transactions: there's no column with dates and amounts. "
                          "Upload your bank's PDF statement, or a transactions CSV exported from its website.")
    raw_headers = [h.strip() for h in rows[header_idx]]
    headers = [h.lower() for h in raw_headers]
    c_date = _find(headers, ["transaction date", "trans. date", "trans date", "date"], ["date"], avoid=("post",))
    if c_date is None:
        c_date = _find(headers, [], ["date"])
    c_desc = _find(headers, ["description", "merchant", "payee", "name", "transaction description", "details",
                             "merchant name"], ["desc", "merchant", "payee", "name"])
    if c_desc is None:
        c_desc = _find(headers, ["memo"], ["memo"])
    c_amt = _find(headers, ["amount", "transaction amount"], ["amount"])
    c_debit = _find(headers, ["debit", "withdrawal", "withdrawals", "debit amount"], ["debit", "withdrawal"])
    c_credit = _find(headers, ["credit", "deposit", "deposits", "credit amount"], ["credit", "deposit"])
    if c_desc is None or (c_amt is None and c_debit is None):
        raise UploadError(f"Couldn't tell which columns hold the description and amount (found: {', '.join(raw_headers)}).")

    parsed, skipped = [], []
    for n, r in enumerate(rows[header_idx + 1:], start=header_idx + 2):
        if not any(c.strip() for c in r):
            continue
        if len(r) <= max(c_date, c_desc):
            skipped.append({"line": n, "reason": "too few columns"})
            continue
        try:
            d = _parse_date(r[c_date])
        except ValueError:
            skipped.append({"line": n, "reason": f"date '{r[c_date][:20]}' not recognized"})
            continue
        try:
            if c_amt is None or (c_debit is not None and c_credit is not None and not (r[c_amt] if c_amt < len(r) else "").strip()):
                debit = _parse_amount(r[c_debit]) if c_debit is not None and c_debit < len(r) else None
                credit = _parse_amount(r[c_credit]) if c_credit is not None and c_credit < len(r) else None
                amount = abs(debit or 0) - abs(credit or 0)
                signed = True
            else:
                amount = _parse_amount(r[c_amt]) if c_amt < len(r) else None
                signed = False
        except ValueError as e:
            skipped.append({"line": n, "reason": str(e)})
            continue
        desc = " ".join(r[c_desc].split())
        if amount is None or amount == 0 or not desc:
            skipped.append({"line": n, "reason": "no amount" if not desc or amount in (None, 0) else "no description"})
            continue
        parsed.append({"date": d, "description": desc[:200], "amount": round(amount, 2), "signed": signed, "line": n})
        if len(parsed) > MAX_ROWS:
            raise UploadError(f"That file has more than {MAX_ROWS:,} transactions. Export a shorter date range.")
    if not parsed:
        raise UploadError("No transactions found in this file.")

    # Single amount column: decide which sign means money out. Most rows on a statement are purchases.
    unsigned = [p for p in parsed if not p["signed"]]
    negatives = sum(1 for p in unsigned if p["amount"] < 0)
    detected = "negative" if unsigned and negatives > len(unsigned) / 2 else "positive"
    use = detected if sign == "auto" else sign
    if use == "negative":
        for p in unsigned:
            p["amount"] = -p["amount"]
    columns = {"date": raw_headers[c_date], "description": raw_headers[c_desc]}
    if c_amt is not None:
        columns["amount"] = raw_headers[c_amt]
    if c_debit is not None:
        columns["money_out"] = raw_headers[c_debit]
    if c_credit is not None:
        columns["money_in"] = raw_headers[c_credit]
    return {"rows": parsed, "skipped": skipped, "columns": columns,
            "sign": {"has_single_amount_column": bool(unsigned), "detected": detected, "used": use}}


# --------------------------------------------------------------------------- PDF statements
_DATE_START = re.compile(r"^(\d{1,2}/\d{1,2}(?:/\d{2,4})?)\s+(.*)$")
_AMOUNT_END = re.compile(r"(?:^|\s)(-?\$?\(?-?[\d,]+\.\d{2}\)?)$")
_PERIOD = re.compile(r"(?:for|from)\s+([A-Z][a-z]+ \d{1,2}, \d{4})\s+(?:to|through|-)\s+([A-Z][a-z]+ \d{1,2}, \d{4})")
_SKIP = re.compile(r"^(total|beginning balance|ending balance|subtotal|daily (ending )?balance|continued|page \d|"
                   r"date\s+(transaction\s+)?description|note your|braille)", re.I)
_IN_SECTION = re.compile(r"deposits|additions|credits|money in", re.I)
_OUT_SECTION = re.compile(r"withdrawals|subtractions|debits|service fees|checks|purchases|payments", re.I)


def _pdf_text(data: bytes) -> str:
    import pdfplumber
    try:
        with pdfplumber.open(io.BytesIO(data)) as pdf:
            if len(pdf.pages) > 60:
                raise UploadError("That PDF has more than 60 pages. Upload one monthly statement at a time.")
            return "\n".join((page.extract_text() or "") for page in pdf.pages)
    except UploadError:
        raise
    except Exception as e:
        if "password" in str(e).lower() or "encrypt" in str(e).lower():
            raise UploadError("This PDF is password-protected. Download it again without a password, or use CSV.")
        raise UploadError("Couldn't open this PDF. Make sure it's the statement PDF from your bank's website.")


def parse_pdf_statement(data: bytes) -> dict:
    """Read transactions from a bank statement PDF (text-based, e.g. Bank of America eStatements).
    Lines starting with a date and ending with an amount are transactions; descriptions that wrap onto the
    next line are joined. Section headings (Deposits / Withdrawals / Service fees) decide money in vs out
    when the statement prints amounts without a minus sign."""
    if len(data) > MAX_BYTES:
        raise UploadError("That file is larger than 5 MB.")
    if not data.startswith(b"%PDF"):
        raise UploadError("This file isn't a PDF.")
    text = _pdf_text(data)
    if len(text.strip()) < 40:
        raise UploadError("This PDF looks like a scanned image, so its text can't be read. Download the CSV instead.")
    period = _PERIOD.search(text)
    end_date = datetime.strptime(period.group(2), "%B %d, %Y").date() if period else None

    rows: list[dict] = []
    skipped: list[dict] = []
    section = None           # "in" | "out"
    open_tx = None           # transaction whose amount hasn't been seen yet
    last = None              # most recent completed transaction (for wrapped description lines)
    for n, raw in enumerate(text.splitlines(), start=1):
        line = " ".join(raw.split())
        if not line:
            continue
        m = _DATE_START.match(line)
        if not m:
            if _SKIP.match(line) or "account #" in line.lower() or "account number" in line.lower():
                if line.lower().startswith("total"):
                    last = None
                continue
            amt_only = _AMOUNT_END.search(line)
            if open_tx is not None:
                if amt_only:
                    open_tx["description"] += " " + line[:amt_only.start()].strip()
                    open_tx["amount_text"] = amt_only.group(1)
                    rows.append(open_tx)
                    last, open_tx = open_tx, None
                else:
                    open_tx["description"] += " " + line
                continue
            # A heading changes which way money moves; a short line right after a transaction is a wrapped description.
            if len(line) < 60 and not amt_only and _OUT_SECTION.search(line) and not _IN_SECTION.search(line.split(" - ")[0]):
                section, last = "out", None
                continue
            if len(line) < 60 and not amt_only and _IN_SECTION.search(line):
                section, last = "in", None
                continue
            if last is not None and not amt_only and len(line) <= 80:
                last["description"] += " " + line
            continue
        if section is None:
            continue
        date_s, rest = m.group(1), m.group(2)
        a = _AMOUNT_END.search(rest)
        tx = {"date_text": date_s, "description": rest[:a.start()].strip() if a else rest, "line": n,
              "section": section, "amount_text": a.group(1) if a else None}
        if a:
            rows.append(tx)
            last, open_tx = tx, None
        else:
            open_tx, last = tx, None

    parsed = []
    for tx in rows:
        try:
            ds = tx["date_text"]
            if ds.count("/") == 2:
                d = _parse_date(ds)
            else:
                if not end_date:
                    raise ValueError("no year on this date and no statement period found")
                mo, dy = map(int, ds.split("/"))
                year = end_date.year - (1 if mo > end_date.month else 0)
                d = date(year, mo, dy)
            v = _parse_amount(tx["amount_text"])
        except ValueError as e:
            skipped.append({"line": tx["line"], "reason": str(e)})
            continue
        if not v:
            continue                       # e.g. "$0.00" balance-inquiry fee
        if tx["amount_text"].lstrip("$").startswith(("-", "(")):
            out = True
        else:
            out = tx["section"] == "out"
        amount = abs(v) if out else -abs(v)       # + = money out
        desc = " ".join(tx["description"].split())[:200]
        if not desc:
            skipped.append({"line": tx["line"], "reason": "no description"})
            continue
        parsed.append({"date": d, "description": desc, "amount": round(amount, 2), "signed": True, "line": tx["line"]})
    if not parsed:
        raise UploadError("Couldn't find transactions in this PDF. This layout isn't supported yet. "
                          "Download a CSV from your bank's website instead.")
    return {"rows": parsed, "skipped": skipped, "columns": {"source": "PDF statement"},
            "sign": {"has_single_amount_column": False, "detected": "negative", "used": "negative"}}


def parse_any(content: str | None, pdf_bytes: bytes | None, sign: str) -> dict:
    if pdf_bytes is not None:
        return parse_pdf_statement(pdf_bytes)
    if content is None:
        raise UploadError("No file received.")
    if content.lstrip().startswith("%PDF"):
        raise UploadError("This is a PDF. Choose the file again so it's read as a PDF statement.")
    return parse_statement(content, sign)


def _row_id(account_id: str, p: dict, occurrence: int) -> str:
    key = f"{account_id}|{p['date'].isoformat()}|{p['description']}|{p['amount']:.2f}|{occurrence}"
    return "csv_" + hashlib.sha256(key.encode()).hexdigest()[:24]


def _with_ids(account_id: str, rows: list[dict]) -> list[tuple[str, dict]]:
    # Identical purchases on the same day stay distinct; re-uploading the same file yields the same ids.
    seen: dict[tuple, int] = defaultdict(int)
    out = []
    for p in rows:
        k = (p["date"], p["description"], p["amount"])
        seen[k] += 1
        out.append((_row_id(account_id, p, seen[k]), p))
    return out


def preview(user_id: str, content: str | None, sign: str, account_id: str | None, account_type: str,
            pdf_bytes: bytes | None = None) -> dict:
    parsed = parse_any(content, pdf_bytes, sign)
    rules = user_rules(user_id)
    already = 0
    if account_id:
        ids = [i for i, _ in _with_ids(account_id, parsed["rows"])]
        existing = set()
        for k in range(0, len(ids), 500):
            chunk = ids[k:k + 500]
            existing |= {r["provider_transaction_id"] for r in db.rows(
                f"SELECT provider_transaction_id FROM transactions WHERE account_id=? AND provider_transaction_id IN "
                f"({','.join('?' * len(chunk))})", [account_id, *chunk])}
        already = len(existing)
    sample = []
    for p in parsed["rows"][:10]:
        m = normalize_merchant(p["description"])
        cat, kind, _ = categorize(p["description"], m, p["amount"], account_type, None, rules)
        sample.append({"date": p["date"].isoformat(), "description": p["description"], "merchant": m,
                       "amount": p["amount"], "category": cat, "kind": kind})
    rows = parsed["rows"]
    return {
        "columns": parsed["columns"], "sign": parsed["sign"], "row_count": len(rows),
        "money_out_count": sum(1 for p in rows if p["amount"] > 0),
        "money_in_count": sum(1 for p in rows if p["amount"] < 0),
        "date_from": min(p["date"] for p in rows).isoformat(), "date_to": max(p["date"] for p in rows).isoformat(),
        "already_imported": already, "skipped": parsed["skipped"][:10], "skipped_count": len(parsed["skipped"]),
        "sample": sample,
    }


def ensure_upload_account(user_id: str, account_id: str | None, name: str | None, account_type: str) -> dict:
    if account_id:
        a = db.row("""SELECT a.*, c.provider, c.status FROM financial_accounts a JOIN bank_connections c USING (connection_id)
                      WHERE a.account_id=? AND a.user_id=?""", (account_id, user_id))
        if not a:
            raise UploadError("Account not found.")
        if a["provider"] != "upload":
            raise UploadError("That account is connected to its bank and updates automatically. "
                              "Upload statements only for accounts SpendWise can't connect to.")
        if a["status"] == "disconnected":
            raise UploadError("That uploaded account was removed. Create a new one.")
        return a
    name = (name or "").strip()
    if not name:
        raise UploadError("Give this account a name, like “Chase Freedom card”.")
    now = iso(utcnow())
    cid, aid = new_id("con"), new_id("acc")
    with db.tx() as conn:
        conn.execute("""INSERT INTO bank_connections (connection_id, user_id, provider, institution_id, institution,
                        status, created_at) VALUES (?,?,'upload','upload',?,'active',?)""", (cid, user_id, name[:60], now))
        conn.execute("""INSERT INTO financial_accounts (account_id, connection_id, user_id, provider_account_id, name,
                        mask, account_type, subtype, currency) VALUES (?,?,?,?,?,NULL,?,?, 'USD')""",
                     (aid, cid, user_id, aid, name[:60], account_type,
                      "credit card" if account_type == "credit" else "checking"))
    audit(user_id, "upload.account_created", aid)
    return db.row("SELECT a.*, 'upload' AS provider, 'active' AS status FROM financial_accounts a WHERE account_id=?", (aid,))


def import_statement(user_id: str, content: str | None, sign: str, account_id: str | None, new_name: str | None,
                     account_type: str, filename: str, pdf_bytes: bytes | None = None) -> dict:
    parsed = parse_any(content, pdf_bytes, sign)   # parse first: a bad file never creates an empty account
    acct = ensure_upload_account(user_id, account_id, new_name, account_type)
    rules = user_rules(user_id)
    upload_id = new_id("upl")
    now = iso(utcnow())
    added = 0
    with db.tx() as conn:
        for tid, p in _with_ids(acct["account_id"], parsed["rows"]):
            m = normalize_merchant(p["description"])
            cat, kind, src = categorize(p["description"], m, p["amount"], acct["account_type"], None, rules)
            cur = conn.execute(
                """INSERT OR IGNORE INTO transactions (transaction_id, user_id, account_id, provider_transaction_id,
                   amount, currency, description, merchant, category, kind, category_source, date, status, updated_at,
                   upload_id) VALUES (?,?,?,?,?,'USD',?,?,?,?,?,?,'posted',?,?)""",
                (new_id("txn"), user_id, acct["account_id"], tid, p["amount"], p["description"], m, cat, kind, src,
                 p["date"].isoformat(), now, upload_id))
            added += cur.rowcount
        dates = [p["date"] for p in parsed["rows"]]
        conn.execute("""INSERT INTO uploads (upload_id, user_id, account_id, filename, row_count, added, duplicates,
                        skipped, date_from, date_to, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                     (upload_id, user_id, acct["account_id"], filename[:120], len(parsed["rows"]), added,
                      len(parsed["rows"]) - added, len(parsed["skipped"]), min(dates).isoformat(),
                      max(dates).isoformat(), now))
        conn.execute("""UPDATE bank_connections SET last_sync=?, status='active', error_message=NULL,
                        history_start=MIN(COALESCE(history_start, ?), ?) WHERE connection_id=?""",
                     (now, min(dates).isoformat(), min(dates).isoformat(), acct["connection_id"]))
    reconcile_transfers(user_id)
    audit(user_id, "upload.import", f"{upload_id} rows={len(parsed['rows'])} added={added}")
    return {"upload_id": upload_id, "account_id": acct["account_id"], "account_name": acct["name"],
            "row_count": len(parsed["rows"]), "added": added, "duplicates": len(parsed["rows"]) - added,
            "skipped_count": len(parsed["skipped"]), "skipped": parsed["skipped"][:10],
            "date_from": min(dates).isoformat(), "date_to": max(dates).isoformat()}


def list_uploads(user_id: str) -> list[dict]:
    return db.rows("""SELECT u.upload_id, u.account_id, a.name AS account_name, u.filename, u.row_count, u.added,
                      u.duplicates, u.skipped, u.date_from, u.date_to, u.created_at, u.undone_at,
                      (SELECT COUNT(*) FROM transactions t WHERE t.upload_id=u.upload_id) AS still_present
                      FROM uploads u LEFT JOIN financial_accounts a USING (account_id)
                      WHERE u.user_id=? ORDER BY u.created_at DESC LIMIT 50""", (user_id,))


def undo_upload(user_id: str, upload_id: str) -> int:
    u = db.row("SELECT * FROM uploads WHERE upload_id=? AND user_id=?", (upload_id, user_id))
    if not u:
        raise UploadError("Upload not found.")
    with db.tx() as conn:
        n = conn.execute("DELETE FROM transactions WHERE upload_id=? AND user_id=?", (upload_id, user_id)).rowcount
        conn.execute("UPDATE uploads SET undone_at=? WHERE upload_id=?", (iso(utcnow()), upload_id))
    reconcile_transfers(user_id)
    audit(user_id, "upload.undo", f"{upload_id} removed={n}")
    return n
