"""Check that your Plaid keys work, end to end, in the Plaid sandbox. Run from backend/:

    .venv/bin/python scripts/check_plaid.py

It creates a throwaway sandbox connection, pulls its transactions, then deletes it. Nothing is saved.
"""
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.plaid_provider import PlaidAPIError, from_env  # noqa: E402
from app.provider import LinkError, SyncError  # noqa: E402

p = from_env()
if p is None:
    sys.exit("PLAID_CLIENT_ID / PLAID_SECRET aren't set. Copy backend/.env.example to backend/.env and fill them in.")
print(f"Plaid environment: {p.env}")
if p.env != "sandbox":
    sys.exit("This check only runs in sandbox, so it never touches real accounts. Set PLAID_ENV=sandbox to run it.")
try:
    print("1/4 Creating a link token...", end=" ")
    p.create_link_token("setup-check")
    print("ok")
    print("2/4 Creating a test connection (First Platypus Bank)...", end=" ")
    res = p.exchange_public_token(p.sandbox_public_token(), "check", datetime.now(timezone.utc))
    print(f"ok: {res.institution}, {len(res.accounts)} accounts")
    print("3/4 Pulling transactions (sandbox can take a few seconds to prepare them)...", end=" ", flush=True)
    total, cursor = 0, None
    for _ in range(10):
        r = p.sync(res.access_token, cursor, datetime.now(timezone.utc))
        total += len(r.added)
        cursor = r.next_cursor
        if total and not r.not_ready:
            break
        time.sleep(3)
    print(f"ok: {total} transactions")
    print("4/4 Removing the test connection...", end=" ")
    p.revoke(res.access_token)
    print("ok")
    print("\nYour Plaid keys work. Restart SpendWise and choose Connect account.")
except (PlaidAPIError, LinkError, SyncError) as e:
    sys.exit(f"\nPlaid said: {getattr(e, 'code', '')} {getattr(e, 'message', e)}\n"
             "Check that the keys are the Sandbox ones from https://dashboard.plaid.com/developers/keys")
