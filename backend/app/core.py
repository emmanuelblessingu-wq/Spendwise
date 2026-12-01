"""Clock, ids, secrets, redacted logging, audit log."""
from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import os
import re
import secrets
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

from cryptography.fernet import Fernet

from . import db

DEV_MODE = os.environ.get("SPENDWISE_DEV", "1") == "1"   # Phase 1 prototype: dev tools on by default

# --------------------------------------------------------------------------- clock
# The prototype has an adjustable clock so a demo can jump to "Sunday 6 PM" or "3 days before a
# renewal". Only available in dev mode; production always uses real time.


def utcnow() -> datetime:
    if DEV_MODE:
        r = db.row("SELECT value FROM app_state WHERE key='clock_offset_seconds'")
        if r:
            return datetime.now(timezone.utc) + timedelta(seconds=float(r["value"]))
    return datetime.now(timezone.utc)


def set_clock(target: datetime | None) -> None:
    if target is None:
        db.get_conn().execute("DELETE FROM app_state WHERE key='clock_offset_seconds'")
        return
    offset = (target - datetime.now(timezone.utc)).total_seconds()
    db.get_conn().execute("INSERT OR REPLACE INTO app_state VALUES ('clock_offset_seconds', ?)", (str(offset),))


def iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat(timespec="seconds")


def parse_iso(s: str) -> datetime:
    dt = datetime.fromisoformat(s)
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:16]}"


# --------------------------------------------------------------------------- passwords & sessions
def hash_password(pw: str) -> str:
    salt = secrets.token_bytes(16)
    dk = hashlib.scrypt(pw.encode(), salt=salt, n=2**14, r=8, p=1, dklen=32)
    return "scrypt$" + base64.b64encode(salt).decode() + "$" + base64.b64encode(dk).decode()


def verify_password(pw: str, stored: str) -> bool:
    try:
        _, salt_b64, dk_b64 = stored.split("$")
        dk = hashlib.scrypt(pw.encode(), salt=base64.b64decode(salt_b64), n=2**14, r=8, p=1, dklen=32)
        return hmac.compare_digest(dk, base64.b64decode(dk_b64))
    except Exception:
        return False


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


# --------------------------------------------------------------------------- provider-token encryption
_KEY_FILE = Path(__file__).resolve().parent.parent / ".secret_key"


def _fernet() -> Fernet:
    key = os.environ.get("SPENDWISE_SECRET_KEY")
    if not key:
        if not _KEY_FILE.exists():
            _KEY_FILE.write_bytes(Fernet.generate_key())
            _KEY_FILE.chmod(0o600)
        key = _KEY_FILE.read_bytes().decode()
    return Fernet(key.encode() if isinstance(key, str) else key)


def encrypt_secret(value: str) -> bytes:
    return _fernet().encrypt(value.encode())


def decrypt_secret(blob: bytes) -> str:
    return _fernet().decrypt(blob).decode()


# --------------------------------------------------------------------------- logging with redaction (SEC-02)
_SECRET_PATTERNS = [
    re.compile(r"(access[-_]?token|secret|password|authorization|sw_session)([\"'=:\s]+)([^\s\"',;]+)", re.I),
    re.compile(r"\b(access-(?:sandbox|development|production|sim)-[A-Za-z0-9-]+)"),
]


def redact(text: str) -> str:
    text = _SECRET_PATTERNS[0].sub(lambda m: f"{m.group(1)}{m.group(2)}[REDACTED]", text)
    return _SECRET_PATTERNS[1].sub("[REDACTED]", text)


class RedactingFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        record.msg = redact(str(record.getMessage()))
        record.args = ()
        return True


log = logging.getLogger("spendwise")
if not log.handlers:
    h = logging.StreamHandler()
    h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    h.addFilter(RedactingFilter())
    log.addHandler(h)
    log.setLevel(logging.INFO)
    log.propagate = False


def audit(user_id: str | None, action: str, detail: str = "") -> None:
    db.get_conn().execute("INSERT INTO audit_log (user_id, action, detail, created_at) VALUES (?,?,?,?)",
                          (user_id, action, redact(detail), iso(utcnow())))
