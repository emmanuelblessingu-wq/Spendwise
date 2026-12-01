"""Database access. SQLite for the Phase 1 prototype; the schema is plain SQL that maps 1:1 to
the PRD's core entities (section 6.6) so it can move to PostgreSQL for the Phase 2 pilot."""
from __future__ import annotations

import os
import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path

DB_PATH = Path(os.environ.get("SPENDWISE_DB", Path(__file__).resolve().parent.parent / "spendwise.db"))

SCHEMA = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS users (
    user_id         TEXT PRIMARY KEY,
    email           TEXT NOT NULL UNIQUE,
    password_hash   TEXT NOT NULL,
    time_zone       TEXT NOT NULL DEFAULT 'America/New_York',
    account_status  TEXT NOT NULL DEFAULT 'active',      -- active | deletion_requested
    onboarded       INTEGER NOT NULL DEFAULT 0,
    created_at      TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS sessions (
    token_hash  TEXT PRIMARY KEY,
    user_id     TEXT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    created_at  TEXT NOT NULL,
    expires_at  TEXT NOT NULL,
    user_agent  TEXT
);

CREATE TABLE IF NOT EXISTS bank_connections (
    connection_id   TEXT PRIMARY KEY,
    user_id         TEXT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    provider        TEXT NOT NULL,
    institution_id  TEXT NOT NULL,
    institution     TEXT NOT NULL,
    status          TEXT NOT NULL,          -- active | syncing | error | reauth_required | disconnected
    error_message   TEXT,
    last_sync       TEXT,                   -- last *successful* sync (UTC ISO)
    last_attempt    TEXT,
    sync_cursor     TEXT,
    history_start   TEXT,                   -- earliest date the provider gave us
    created_at      TEXT NOT NULL
);

-- Provider access tokens live apart from everything else, encrypted, and are never returned by the API.
CREATE TABLE IF NOT EXISTS provider_secrets (
    connection_id    TEXT PRIMARY KEY REFERENCES bank_connections(connection_id) ON DELETE CASCADE,
    token_ciphertext BLOB NOT NULL
);

CREATE TABLE IF NOT EXISTS financial_accounts (
    account_id        TEXT PRIMARY KEY,
    connection_id     TEXT NOT NULL REFERENCES bank_connections(connection_id) ON DELETE CASCADE,
    user_id           TEXT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    provider_account_id TEXT NOT NULL,
    name              TEXT NOT NULL,
    mask              TEXT,
    account_type      TEXT NOT NULL,        -- depository | credit
    subtype           TEXT,
    currency          TEXT NOT NULL DEFAULT 'USD',
    UNIQUE (connection_id, provider_account_id)
);

CREATE TABLE IF NOT EXISTS transactions (
    transaction_id          TEXT PRIMARY KEY,
    user_id                 TEXT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    account_id              TEXT NOT NULL REFERENCES financial_accounts(account_id) ON DELETE CASCADE,
    provider_transaction_id TEXT NOT NULL,
    pending_transaction_id  TEXT,
    amount                  REAL NOT NULL,   -- positive = money out, negative = money in
    currency                TEXT NOT NULL DEFAULT 'USD',
    description             TEXT NOT NULL,
    merchant                TEXT NOT NULL,
    category                TEXT NOT NULL,
    kind                    TEXT NOT NULL,   -- spending | refund | income | transfer | card_payment
    category_source         TEXT NOT NULL DEFAULT 'rules',   -- rules | user | provider
    date                    TEXT NOT NULL,
    status                  TEXT NOT NULL,   -- pending | posted
    updated_at              TEXT NOT NULL,
    UNIQUE (account_id, provider_transaction_id)
);
CREATE INDEX IF NOT EXISTS idx_tx_user_date ON transactions(user_id, date);

CREATE TABLE IF NOT EXISTS quarantined_payloads (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    connection_id TEXT,
    reason      TEXT NOT NULL,
    received_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS category_rules (      -- user corrections, reused for future transactions
    user_id   TEXT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    merchant  TEXT NOT NULL,
    category  TEXT NOT NULL,
    PRIMARY KEY (user_id, merchant)
);

CREATE TABLE IF NOT EXISTS recurring_charges (
    recurring_id      TEXT PRIMARY KEY,
    user_id           TEXT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    series_key        TEXT NOT NULL,
    merchant          TEXT NOT NULL,
    category          TEXT NOT NULL,
    kind              TEXT NOT NULL,          -- subscription | bill
    kind_source       TEXT NOT NULL DEFAULT 'auto',
    frequency         TEXT NOT NULL,          -- weekly | monthly | quarterly | annual
    predicted_amount  REAL NOT NULL,
    previous_amount   REAL,
    price_changed_on  TEXT,
    currency          TEXT NOT NULL DEFAULT 'USD',
    predicted_date    TEXT,
    last_charge_date  TEXT NOT NULL,
    first_charge_date TEXT NOT NULL,
    charge_count      INTEGER NOT NULL,
    confidence        TEXT NOT NULL,          -- high | medium | low
    confidence_reasons TEXT NOT NULL DEFAULT '[]',
    user_status       TEXT NOT NULL DEFAULT 'unreviewed',  -- unreviewed | keep | review | canceled | dismissed
    user_confirmed    INTEGER NOT NULL DEFAULT 0,
    status_changed_at TEXT,
    keep_amount       REAL,                   -- price when the user said Keep (so a price rise can re-surface it)
    charged_after_cancel INTEGER NOT NULL DEFAULT 0,
    trial_ends_on     TEXT,                   -- only ever set by the user (EC-12)
    active            INTEGER NOT NULL DEFAULT 1,
    account_id        TEXT,
    updated_at        TEXT NOT NULL,
    UNIQUE (user_id, series_key)
);

CREATE TABLE IF NOT EXISTS notification_preferences (
    user_id               TEXT PRIMARY KEY REFERENCES users(user_id) ON DELETE CASCADE,
    charge_alert_enabled  INTEGER NOT NULL DEFAULT 1,
    summary_enabled       INTEGER NOT NULL DEFAULT 1,
    privacy_setting       TEXT NOT NULL DEFAULT 'hide_details',  -- hide_details | show_details (lock-screen)
    alert_hour            INTEGER NOT NULL DEFAULT 9,
    push_permission       TEXT NOT NULL DEFAULT 'default'        -- default | granted | denied
);

CREATE TABLE IF NOT EXISTS notification_events (
    event_id        TEXT PRIMARY KEY,
    user_id         TEXT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    event_type      TEXT NOT NULL,     -- charge_alert | upcoming_notice | confirm_recurring | weekly_summary | sync_problem
    dedupe_key      TEXT NOT NULL,
    recurring_id    TEXT,
    report_id       TEXT,
    scheduled_time  TEXT NOT NULL,     -- UTC ISO
    delivery_status TEXT NOT NULL,     -- scheduled | delivered | in_app_only | canceled | skipped_stale | failed
    attempts        INTEGER NOT NULL DEFAULT 0,
    title           TEXT NOT NULL,
    body            TEXT NOT NULL,     -- full detail, shown inside the signed-in app
    push_title      TEXT,
    push_body       TEXT,              -- what a lock screen would show (privacy-filtered)
    payload         TEXT NOT NULL DEFAULT '{}',
    read            INTEGER NOT NULL DEFAULT 0,
    created_at      TEXT NOT NULL,
    delivered_at    TEXT,
    UNIQUE (user_id, dedupe_key)
);

CREATE TABLE IF NOT EXISTS weekly_reports (
    report_id         TEXT PRIMARY KEY,
    user_id           TEXT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    period            TEXT NOT NULL,       -- ISO week, e.g. 2026-W47
    period_start      TEXT NOT NULL,       -- UTC ISO
    period_end        TEXT NOT NULL,
    total_spending    REAL,                -- NULL when data is unavailable (never invent a zero)
    data_completeness TEXT NOT NULL,       -- complete | partial | unavailable
    content           TEXT NOT NULL,
    created_at        TEXT NOT NULL,
    UNIQUE (user_id, period)
);

CREATE TABLE IF NOT EXISTS audit_log (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id    TEXT,
    action     TEXT NOT NULL,
    detail     TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS app_state (key TEXT PRIMARY KEY, value TEXT);

-- Passkeys (Face ID / Touch ID / Windows Hello) via WebAuthn. We store only the public key.
CREATE TABLE IF NOT EXISTS passkeys (
    credential_id  TEXT PRIMARY KEY,           -- base64url
    user_id        TEXT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    public_key     BLOB NOT NULL,
    sign_count     INTEGER NOT NULL DEFAULT 0,
    label          TEXT NOT NULL,
    created_at     TEXT NOT NULL,
    last_used_at   TEXT
);

CREATE TABLE IF NOT EXISTS uploads (            -- statement (CSV) uploads, the fallback to bank connections
    upload_id   TEXT PRIMARY KEY,
    user_id     TEXT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    account_id  TEXT REFERENCES financial_accounts(account_id) ON DELETE CASCADE,
    filename    TEXT NOT NULL,
    row_count   INTEGER NOT NULL,
    added       INTEGER NOT NULL,
    duplicates  INTEGER NOT NULL,
    skipped     INTEGER NOT NULL,
    date_from   TEXT NOT NULL,
    date_to     TEXT NOT NULL,
    created_at  TEXT NOT NULL,
    undone_at   TEXT
);

CREATE TABLE IF NOT EXISTS webauthn_challenges (
    challenge_id TEXT PRIMARY KEY,
    user_id      TEXT,                        -- NULL for sign-in (user not known yet)
    kind         TEXT NOT NULL,               -- register | authenticate
    challenge    BLOB NOT NULL,
    expires_at   TEXT NOT NULL
);
"""

# Columns added after the first release; applied to existing databases on startup.
MIGRATIONS = [
    ("users", "name", "ALTER TABLE users ADD COLUMN name TEXT"),
    ("users", "phone", "ALTER TABLE users ADD COLUMN phone TEXT"),
    ("transactions", "upload_id", "ALTER TABLE transactions ADD COLUMN upload_id TEXT"),
    ("bank_connections", "provider_item_id", "ALTER TABLE bank_connections ADD COLUMN provider_item_id TEXT"),
]


def _migrate(conn: sqlite3.Connection) -> None:
    for table, column, sql in MIGRATIONS:
        cols = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
        if column not in cols:
            conn.execute(sql)

_local = threading.local()
_init_lock = threading.Lock()
_initialized: set[str] = set()


def _connect(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(path, check_same_thread=False, timeout=30, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    return conn


def get_conn() -> sqlite3.Connection:
    path = DB_PATH
    conn = getattr(_local, "conn", None)
    if conn is None or getattr(_local, "path", None) != str(path):
        conn = _connect(path)
        _local.conn, _local.path = conn, str(path)
    if str(path) not in _initialized:
        with _init_lock:
            conn.executescript(SCHEMA)
            _migrate(conn)
            _initialized.add(str(path))
    return conn


def set_db_path(path: Path) -> None:
    """Used by tests to point at a throwaway database."""
    global DB_PATH
    DB_PATH = Path(path)
    if getattr(_local, "conn", None) is not None:
        _local.conn.close()
        _local.conn = None


@contextmanager
def tx():
    conn = get_conn()
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise


def rows(sql: str, params=()) -> list[dict]:
    return [dict(r) for r in get_conn().execute(sql, params)]


def row(sql: str, params=()) -> dict | None:
    r = get_conn().execute(sql, params).fetchone()
    return dict(r) if r else None
