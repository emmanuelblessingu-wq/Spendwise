"""SpendWise backend. Loads backend/.env (if present) into the environment before anything reads config.
Secrets such as PLAID_SECRET live only in that file, which is git-ignored and never returned by the API."""
import os
from pathlib import Path

_env = Path(__file__).resolve().parent.parent / ".env"
if _env.exists():
    for _line in _env.read_text().splitlines():
        _line = _line.strip()
        if not _line or _line.startswith("#") or "=" not in _line:
            continue
        _k, _v = _line.split("=", 1)
        os.environ.setdefault(_k.strip(), _v.strip().strip('"').strip("'"))
