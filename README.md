# SpendWise

**A personal finance web app that shows where your money goes, finds your subscriptions and recurring bills, and reminds you three days before they charge.**

SpendWise reads your transactions, from a linked bank or from an uploaded statement, and turns them into a monthly spending picture, a list of everything that renews automatically, and a short weekly summary. Every number and insight is calculated from your own transactions; nothing is guessed or AI-written.

<p align="center">
  <img src="docs/screenshots/home-desktop.png" alt="SpendWise home: spending this month compared with last month, top categories, and subscriptions worth reviewing" width="100%">
</p>

| Subscriptions | Insights | On a phone |
|---|---|---|
| <img src="docs/screenshots/subscriptions-desktop.png" alt="Subscriptions page: monthly totals for subscriptions and bills, a price increase flagged on Netflix, and charges awaiting confirmation"> | <img src="docs/screenshots/insights-desktop.png" alt="Insights page: price increase, subscriptions to review, a category running high, and upcoming charges, each with one action"> | <img src="docs/screenshots/home-mobile.png" alt="Home page on a phone-sized screen" width="260"> |

<sub>Screenshots use the built-in simulated bank data, not real accounts.</sub>

## What it does

- **Spending overview.** This month against the same point last month, by category and by merchant. Transfers between your own accounts and credit-card payments are excluded so nothing is counted twice; refunds reduce the category they belong to.
- **Subscription and bill detection.** Finds weekly, monthly, quarterly and annual charges, gives each a confidence level, separates subscriptions from bills, flags price increases, and tells apart two plans from the same merchant (for example two Apple subscriptions).
- **Charge reminders.** A notification at 9 AM three days before each expected charge. Reminders move when a prediction changes and are never sent twice.
- **Weekly summary.** Every Sunday at 6 PM in your own time zone, correct across daylight-saving changes, and labelled complete, partial or unavailable depending on how fresh the data is.
- **Subscription reviews.** Up to three suggestions at a time to Keep, Decide later or mark as canceled. The app is careful about what it can know: it sees what you pay, not whether you use it.
- **Two ways to bring in data.** Link a bank through Plaid, or upload a statement: CSV from any bank (columns are detected automatically) or a Bank of America PDF. Uploads are previewed before import, re-uploads never create duplicates, and each upload can be undone.
- **Privacy controls.** Disconnect a bank (which revokes access with the provider), delete your data or your whole account, sign out of every device, and sign in with Face ID / Touch ID through passkeys.

## Engineering highlights

- **Recurring-charge detection** ([`recurring.py`](backend/app/recurring.py)) splits each merchant's charges into separate billing series by amount (so two plans stay separate but a price change stays one series), infers the cadence from the median gap between charges, and scores confidence from how many charges there are, how on-schedule they are and how steady the amount is. Confidence drops when an expected charge is overdue or the bank data is stale, and frequently visited merchants need stronger evidence so ordinary shopping isn't mistaken for a subscription. On a simulated persona with known ground truth, high-confidence detections are tested to stay at or above **95% precision**.
- **Reliable sync** ([`ingest.py`](backend/app/ingest.py)) uses cursor-based incremental sync, turns pending transactions into posted ones without double counting (including tips added when a charge posts), quarantines malformed records instead of failing the whole sync, and tracks how fresh each account's data is.
- **Exactly-once notifications** ([`notifications.py`](backend/app/notifications.py)). Every notification has a unique dedupe key per user, and delivery claims an event atomically before sending, so retries and re-planning never produce duplicates.
- **Statement parsing** ([`uploads.py`](backend/app/uploads.py)) finds the header row even when a bank puts account details above it, detects the date, description and amount columns (single amount, or separate debit/credit), works out the sign convention, and extracts transactions from PDF statements across page breaks.
- **Swappable data provider** ([`provider.py`](backend/app/provider.py)). One interface modelled on Plaid's flow (link token, token exchange, `/transactions/sync`, revoke) with two implementations: a deterministic simulator for development and testing, and the real Plaid client.
- **Security**
  - Passwords hashed with scrypt; sessions in httpOnly cookies; a custom request header required on API calls as CSRF protection.
  - Bank access tokens encrypted at rest and never sent to the browser or written to logs.
  - Plaid webhooks verified by ES256 signature, freshness window and body hash.
  - Passkeys (WebAuthn) store only a public key.
  - An audit log records sensitive actions.
- **87 automated tests** named after the product spec's test cases, covering sync edge cases, detection accuracy, notification timing, time zones and daylight saving, uploads, the Plaid flow (against a mocked Plaid server) and security requirements.

## Tech stack

| Layer | Technology |
|---|---|
| Web app | Next.js 16, React 19, TypeScript; mobile-responsive with light and dark themes |
| API | Python, FastAPI, Pydantic |
| Data | SQLite (schema written as plain SQL, ready to move to PostgreSQL) |
| Bank data | Plaid (Transactions product only) or a built-in simulator |
| Statement parsing | Python `csv`, pdfplumber |
| Auth | scrypt password hashing, session cookies, passkeys via `webauthn` |
| Tests | pytest |

```
backend/         FastAPI API: ingestion, categorization, recurring detection, notifications, tests
frontend/        Next.js web app
cli-prototype/   the first version: a command-line tool that imported CSVs and produced an HTML report
docs/            screenshots
```

## Run it locally

You need Python 3.11+ and Node 20+.

```bash
./start.sh
```

The first run installs dependencies. Then open **http://localhost:3000**, create an account, and connect **Sandbox National Bank** and **Sandbox Rewards Card**. These are simulated banks with about 11 months of realistic history, so no real bank account or API key is needed.

To run the two parts separately:

```bash
# API: http://127.0.0.1:8000 (interactive docs at /docs)
cd backend
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/uvicorn app.main:app --port 8000

# Web app: http://localhost:3000
cd frontend
npm install
npm run dev
```

### Demo tools

Reminders and weekly summaries depend on the date, so development mode includes a **simulated clock**. The demo panel lets you jump to the next charge reminder, jump to Sunday 6 PM for the weekly summary, move forward a day so pending transactions post, and preview a lock-screen notification. Set `SPENDWISE_DEV=0` to turn the demo tools and test banks off.

| Test bank | What it shows |
|---|---|
| Sandbox National Bank | Checking and savings: paycheck, rent, bills, transfers to savings, card payments |
| Sandbox Rewards Card | Everyday spending and about 12 subscriptions, including a price increase, two Apple plans and a new charge |
| Flaky Federal Credit Union | A feed that runs about 9 days late and then needs re-login, to show how stale data is handled |
| Broken Bank | Authorization always fails |
| Hometown Credit Union | An unsupported institution |

## Tests

```bash
cd backend && .venv/bin/python -m pytest -q
```

## Status and roadmap

SpendWise is a working prototype that runs locally. It was built against a product requirements document (PRD) whose user stories (US-01 to US-09) and test cases (TC, SEC and EC numbers) are referenced throughout the code and tests.

Next steps toward a hosted version:
- Move from SQLite to PostgreSQL.
- Replace the built-in sign-in with a managed provider that supports two-factor login, and add password reset.
- Move secrets to a managed secret store.
- Replace the in-process job loop with a scheduler and queue workers.
- Send real push notifications through Firebase or web push.
- Add invite-only sign-up and rate limiting for a private beta.

## How the code maps to the product requirements

| Requirement | Where |
|---|---|
| US-01/02 Connect and sync, data freshness | [`provider.py`](backend/app/provider.py), [`ingest.py`](backend/app/ingest.py) |
| US-03/04 Dashboard and categorization | [`insights.py`](backend/app/insights.py), [`categorize.py`](backend/app/categorize.py) |
| US-05 Recurring detection | [`recurring.py`](backend/app/recurring.py) |
| US-06 Three-day charge reminders | [`notifications.py`](backend/app/notifications.py) |
| US-07 Sunday 6 PM summary | `insights.build_weekly_report`, [`notifications.py`](backend/app/notifications.py) |
| US-08 Subscription reviews | `recurring.review_recommendations` |
| US-09 Privacy and control | [`main.py`](backend/app/main.py) |
| Statement upload fallback | [`uploads.py`](backend/app/uploads.py), [`StatementUpload.tsx`](frontend/components/StatementUpload.tsx) |
| Account settings and passkeys | [`main.py`](backend/app/main.py), [`AccountSettings.tsx`](frontend/components/AccountSettings.tsx), [`passkey.ts`](frontend/lib/passkey.ts) |

SEC-03 (encrypted transport) is a deployment setting (HTTPS plus `SPENDWISE_SECURE_COOKIES=1`), so it isn't covered by the tests.

## Connecting real banks with Plaid (optional)

SpendWise uses Plaid when `backend/.env` contains Plaid keys, and the simulated banks otherwise.

1. Create a free account at https://dashboard.plaid.com/signup and copy your `client_id` and **Sandbox** secret from **Developers → Keys**.
2. Run `cp backend/.env.example backend/.env` and fill in `PLAID_CLIENT_ID`, `PLAID_SECRET` and `PLAID_ENV=sandbox`. The example file sets `SPENDWISE_DEV=0`; change it to `1` to keep the demo tools. `.env` is git-ignored.
3. Check the keys: `cd backend && .venv/bin/python scripts/check_plaid.py`
4. Restart, choose **Connect account → Continue to Plaid**, pick any bank and sign in with `user_good` / `pass_good`.

Real banks need Plaid production access (`PLAID_ENV=production`). Banks that sign you in on their own website, such as Chase and Bank of America, also need the app on an HTTPS address with `PLAID_REDIRECT_URI` registered in the Plaid dashboard. Only the Transactions product is requested; balances and account numbers are not.

### Face ID / Touch ID

Passkeys are tied to the site's address, so open the app at **http://localhost:3000** (not 127.0.0.1). On a hosted HTTPS domain, set `SPENDWISE_RP_ID` to the domain and `SPENDWISE_ORIGINS` to its `https://` address.
