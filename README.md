# SpendWise: Phase 1 prototype

This is a working prototype of the SpendWise PRD, Phase 1 ("Product Prototype"). It's a web app on the PRD's suggested stack: Next.js, FastAPI and a SQL database. It runs on **simulated bank data**, so no real financial data is needed. The bank-data layer follows the same flow as Plaid, so Phase 2 can add Plaid without changing the rest of the app.

```
backend/         FastAPI API, categorization, recurring detection, scheduling, tests
frontend/        Next.js web app (mobile-responsive)
cli-prototype/   the earlier command-line version (CSV import), kept for reference
```

## Run it

You need Python 3.11+ and Node 20+. The easiest way to start everything is `./start.sh`. To run the two parts separately, use two terminals:

```bash
# 1. API (http://127.0.0.1:8000, docs at /docs)
cd backend
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt   # first time only
.venv/bin/uvicorn app.main:app --port 8000

# 2. Web app (http://localhost:3000)
cd frontend
npm install        # first time only
npm run dev
```

Open http://localhost:3000, create an account and connect **Sandbox National Bank** and **Sandbox Rewards Card**. You'll get about 11 months of realistic history.

### Demo panel (Phase 1 only)

Alerts and summaries depend on time, so the prototype has a **simulated clock**. Use the demo panel in the app to:

- jump to the next 3-day charge alert,
- jump to Sunday 6 PM to get the weekly summary,
- move ahead a day so pending transactions post,
- see what a lock screen would display.

To turn dev tools off, set `SPENDWISE_DEV=0`.

### Test banks

| Bank | Behaviour |
|---|---|
| Sandbox National Bank | Checking and savings: paycheck, rent, bills, transfers to savings, card autopay |
| Sandbox Rewards Card | Everyday spending, about 12 subscriptions (one price increase, two Apple plans, a new ChatGPT charge), refunds, tips added when charges post |
| Flaky Federal Credit Union | Feed runs about 9 days late, then needs re-login after the first sync. Shows the stale/incomplete-data handling |
| Broken Bank | Authorization always fails |
| Hometown Credit Union | Unsupported institution |

## Tests

```bash
cd backend && .venv/bin/python -m pytest -q        # 87 tests
```

Tests are named after PRD test cases. They cover all of TC-01 to TC-24, SEC-01, SEC-02 and SEC-04 to SEC-10, and several edge cases (EC-xx). SEC-03 (encrypted transport) is a deployment setting (HTTPS, plus `SPENDWISE_SECURE_COOKIES=1`), so it isn't tested here. On the simulated persona, high-confidence recurring detection is checked against ground truth and must reach at least 95% precision.

## How it maps to the PRD

| PRD | Where |
|---|---|
| US-01/02 Connect & sync, data freshness | `backend/app/provider.py`, `ingest.py` (cursor sync, pending→posted, duplicate prevention, quarantine for malformed data, freshness checks) |
| US-03/04 Dashboard & categorization | `insights.py`, `categorize.py` (merchant names cleaned up, transfers and card payments excluded, refunds shown, corrections remembered) |
| US-05 Recurring detection | `recurring.py` (weekly/monthly/quarterly/annual; high/medium/low confidence; bills vs subscriptions; separate plans from the same merchant) |
| US-06 3-day alerts | `notifications.py` (9:00 local, three days ahead; duplicate-proof; rescheduled when predictions change; late detections become in-app notices) |
| US-07 Sunday 6 PM summary | `insights.build_weekly_report`, `notifications.py` (IANA time zone, DST-safe, one per week, labelled complete/partial/unavailable) |
| US-08 Review recommendations | `recurring.review_recommendations` (up to 3; Keep/Review/Canceled; never says "unused") |
| US-09 Privacy & control | `main.py` (disconnect + token revoke, data/account deletion with retention notice, notification toggles, sign out everywhere) |
| Statement upload (fallback, PRD 4.2 / EC-02) | `backend/app/uploads.py`, `frontend/app/upload/`, `frontend/components/StatementUpload.tsx` (CSV from any bank, columns auto-detected, preview before import, re-uploads never duplicate, undo per upload, warns when the newest statement gets old) |
| Account settings | Profile (name, email, phone), change password (signs out other devices), Face ID / Touch ID sign-in via passkeys (WebAuthn: only a public key is stored), account deletion with password confirmation. `main.py`, `frontend/components/AccountSettings.tsx`, `frontend/lib/passkey.ts` |

## What's simulated, and what Phase 2 changes

| Phase 1 (this prototype) | Phase 2 pilot |
|---|---|
| `SimulatedProvider` | `PlaidProvider` with the same interface (link token → public token exchange → `/transactions/sync` → `/item/remove`) plus Plaid webhooks |
| SQLite | PostgreSQL. The schema is plain SQL that maps to the PRD's core data entities (section 6.6) |
| Email/password with scrypt-hashed passwords and httpOnly session cookies | A managed auth provider with MFA |
| Provider tokens encrypted with a local key file (`backend/.secret_key`) | A managed secrets store / KMS |
| In-process job loop (every 60 s) | Managed scheduler + queue workers (same functions in `jobs.py`) |
| Simulated push gateway + in-app inbox | Firebase Cloud Messaging or web push |
| Insights are fixed sentences built from calculated numbers | Optional LLM wording, fed only structured, calculated data |

These PRD decisions (section 12) are still open and affect Phase 2. The prototype doesn't depend on them: CSV fallback, provider choice, USD-only, final confidence thresholds, email fallback, a customizable alert time (already supported, default 9 AM), retention periods, and pricing.

### Face ID / Touch ID

Passkeys are tied to the site's address. Open the app at **http://localhost:3000**; it won't work at 127.0.0.1. On a Mac, the browser offers Touch ID. Face ID on an iPhone needs the app served from a real HTTPS domain, so that comes with Phase 2 hosting. For that, set `SPENDWISE_RP_ID` to the domain and `SPENDWISE_ORIGINS` to its `https://` address.

### Uploading a statement instead of connecting

Use this for banks SpendWise can't connect to. Go to **Settings → Upload statement**, or choose **Upload a statement** during setup, and pick a CSV exported from the bank's website. `samples/chase-card-sample.csv` is a sample in Chase's format you can try.

## App structure and design

**Home → Spending → Subscriptions → Insights.** Notifications sit behind the bell and Settings behind the account menu. A "last updated" pill in the header shows on every page whether your data is current.

- **Home** answers "how am I doing, where is it going, what should I do?" It shows this month against the same point last month, the top categories, subscriptions worth a look, upcoming charges marked **Est.**, and up to 3 insights.
- **Spending** has two tabs: Overview (categories, merchants, trend) and Transactions.
- **Subscriptions** gives each item one **Review subscription** action. Your choices are Keep it, Decide later, or I've canceled it myself. The review states plainly that SpendWise can't cancel anything for you.
- **Insights** are calculated from your own transactions (no AI-written advice), and each comes with exactly one next step. Weekly summaries are listed here too.

Palette: warm ivory background, deep teal for navigation and actions, soft mint for good news, and peach or amber for anything that needs attention. Text contrast is checked to be at least 4.5:1. The theme lives in `frontend/app/globals.css`, with a matching dark mode.

## Phase 2: connecting real banks with Plaid

SpendWise uses Plaid when `backend/.env` has Plaid keys, and the simulated test banks when it doesn't. Both can be used at the same time in dev mode.

1. Create a free account at https://dashboard.plaid.com/signup. Then open **Developers → Keys** and copy your `client_id` and the **Sandbox** secret.
2. Run `cp backend/.env.example backend/.env` and fill in `PLAID_CLIENT_ID`, `PLAID_SECRET` and `PLAID_ENV=sandbox`. This file is git-ignored; never share it.
3. Check the keys: `cd backend && .venv/bin/python scripts/check_plaid.py`
4. Restart (`./start.sh`), then choose **Connect account → Continue to Plaid**. In the sandbox, pick any bank and sign in with `user_good` / `pass_good`.

**Real banks:** switch to `PLAID_ENV=production` with your Production secret. New Plaid teams get a free Trial plan with up to 10 real connections. Banks that sign you in on their own website (OAuth, e.g. Chase and Bank of America) also need `PLAID_REDIRECT_URI` set to `https://<your-domain>/plaid-oauth` and registered in the Plaid dashboard. That requires the app on a real HTTPS address.

**Automatic updates:** Plaid can notify SpendWise when new transactions arrive (`PLAID_WEBHOOK_URL=https://<public-address>/api/webhooks/plaid`). Webhooks are signature-verified. Without them, SpendWise checks every 6 hours and whenever you press "Sync now".

What's stored: Plaid's access token, encrypted, and never sent to the browser or written to logs. Only the Transactions product is requested; balances and account numbers are not. Disconnecting calls Plaid's `/item/remove`.
