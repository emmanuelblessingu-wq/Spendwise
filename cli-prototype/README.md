# Spendwise

A private spending tracker that runs on your own computer. It shows where your money goes each month and finds subscriptions you're paying for but not using.

No accounts or bank logins, and nothing to install beyond Python 3. Your data stays in `spendwise.db` in this folder.

## Try it

```bash
python3 spendwise.py demo --open
```

## Use it with your own data

1. **Download your transactions as CSV** from each bank or credit card website. Look for "Download" or "Export" on the activity page. Pull as many months as they allow, since subscription detection needs about 3 months.
2. **Import them** (safe to re-run, because duplicates are skipped):
   ```bash
   python3 spendwise.py import ~/Downloads/Chase*.csv --account "Chase card"
   python3 spendwise.py import ~/Downloads/checking.csv --account "Checking"
   ```
3. **See the report:**
   ```bash
   python3 spendwise.py report --open
   ```
4. **Tell it which subscriptions you still use** (about 1 minute):
   ```bash
   python3 spendwise.py review
   ```

Repeat steps 1–3 once a month. Run `review` every few months.

## What it flags

| Flag | Meaning |
|---|---|
| ✕ You said you don't use this | You marked it unused and it's still charging. Cancel it. |
| ✕ Charged after you cancelled | You marked it cancelled, but a charge came in afterwards. Dispute it. |
| ! Price went up | The charge is higher than when it started. |
| ! New recurring charge | Started in the last 45 days. Often a free trial that converted. |
| ! Not reviewed / not confirmed in 90 days | It isn't known whether you still use it. |
| ! N streaming services | You pay for 3 or more streaming services at once. |

A bank statement shows what you pay, not what you use, so the "unused" check depends on your answers in `review`.

## Other commands

```bash
python3 spendwise.py summary --month 2026-10        # terminal breakdown for a month
python3 spendwise.py subs                           # list all recurring charges
python3 spendwise.py mark "Netflix" unused           # or: used / essential / cancelled / clear
python3 spendwise.py mark "Hulu" cancelled --date 2026-09-01
python3 spendwise.py uncategorized                  # merchants it couldn't place
python3 spendwise.py categorize "Joes Pizza" Dining  # fix a category permanently
```

Categories and merchant-name cleanup live in `rules.json`. Edit the keyword lists there; changes apply to all past transactions.

If an import gets money-in and money-out reversed, re-import with `--spending-sign negative` (purchases are negative numbers in the file) or `--spending-sign positive`.
