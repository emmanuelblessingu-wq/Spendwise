"""Statement upload: the fallback for banks that can't be connected (PRD 4.2, EC-02)."""
from datetime import datetime

from app import db

from conftest import NY, link, set_now

CHASE_CARD = """Transaction Date,Post Date,Description,Category,Type,Amount,Memo
10/26/2026,10/27/2026,NETFLIX.COM 866,Entertainment,Sale,-15.49,
09/26/2026,09/27/2026,NETFLIX.COM 866,Entertainment,Sale,-15.49,
08/26/2026,08/27/2026,NETFLIX.COM 866,Entertainment,Sale,-15.49,
07/26/2026,07/27/2026,NETFLIX.COM 866,Entertainment,Sale,-15.49,
10/20/2026,10/20/2026,PAYMENT THANK YOU,,Payment,500.00,
10/14/2026,10/15/2026,TST* SHAKE SHACK 1234,Food & Drink,Sale,-23.10,
10/14/2026,10/15/2026,TST* SHAKE SHACK 1234,Food & Drink,Sale,-23.10,
10/02/2026,10/03/2026,AMAZON MKTPLACE PMTS*A1,Shopping,Return,12.00,
"""

BANK_WITH_PREAMBLE = """Account Name : Everyday Checking
Account Number : XXXX1111
Date Range : 10/01/2026 - 10/31/2026

Date,Description,Withdrawals,Deposits,Balance
10/01/2026,RENT PAYMENT - PARKVIEW APTS,"1,650.00",,3000.00
10/15/2026,ACME PAYROLL DIRECT DEP,,"2,650.00",5650.00
10/20/2026,CARD AUTOPAY PAYMENT,500.00,,5150.00
10/21/2026,CORNER DELI,(12.50),,5137.50
"""

AMEX = """Date,Description,Amount
2026-10-03,STARBUCKS STORE 123,6.25
2026-10-04,TARGET 001,42.00
2026-10-09,ONLINE PAYMENT - THANK YOU,-48.25
"""


def up(client, content, **kw):
    body = {"filename": "statement.csv", "content": content, **kw}
    return client.post("/api/uploads", json=body)


def test_preview_detects_columns_and_sign_without_saving(client, fake):
    r = client.post("/api/uploads/preview", json={"content": CHASE_CARD, "account_type": "credit"})
    assert r.status_code == 200, r.text
    p = r.json()
    assert p["columns"]["date"] == "Transaction Date" and p["columns"]["amount"] == "Amount"
    assert p["sign"]["detected"] == "negative"          # Chase: purchases are negative
    assert p["row_count"] == 8 and p["date_from"] == "2026-07-26" and p["date_to"] == "2026-10-26"
    first = p["sample"][0]
    assert first["merchant"] == "Netflix" and first["amount"] == 15.49 and first["category"] == "Subscriptions"
    assert db.row("SELECT COUNT(*) n FROM transactions")["n"] == 0


def test_import_card_csv_categorizes_and_detects_subscription(client, fake):
    set_now(datetime(2026, 11, 1, 12, 0, tzinfo=NY))
    r = up(client, CHASE_CARD, new_account_name="Chase Freedom", account_type="credit")
    assert r.status_code == 200, r.text
    res = r.json()
    assert res["added"] == 8 and res["duplicates"] == 0       # two identical Shake Shack charges both kept
    d = client.get("/api/dashboard?month=2026-10").json()
    assert d["total"] == round(15.49 + 46.20 - 12.00, 2)      # card payment excluded, return subtracted
    items = client.get("/api/recurring").json()["items"]
    assert [r["merchant"] for r in items] == ["Netflix"]
    conns = client.get("/api/connections").json()["connections"]
    assert conns[0]["provider"] == "upload" and conns[0]["institution"] == "Chase Freedom"


def test_reupload_and_overlapping_statement_do_not_duplicate(client, fake):
    res = up(client, CHASE_CARD, new_account_name="Chase Freedom").json()
    again = up(client, CHASE_CARD, account_id=res["account_id"]).json()
    assert again["added"] == 0 and again["duplicates"] == 8
    newer = CHASE_CARD + "11/03/2026,11/04/2026,CHIPOTLE 2231,Food & Drink,Sale,-14.00,\n"
    p = client.post("/api/uploads/preview", json={"content": newer, "account_id": res["account_id"]}).json()
    assert p["already_imported"] == 8
    assert up(client, newer, account_id=res["account_id"]).json()["added"] == 1
    assert db.row("SELECT COUNT(*) n FROM transactions")["n"] == 9


def test_bank_csv_with_preamble_and_debit_credit_columns(client, fake):
    r = up(client, BANK_WITH_PREAMBLE, new_account_name="Credit union checking", account_type="depository")
    assert r.status_code == 200, r.text
    txs = {t["description"]: t for t in client.get("/api/transactions").json()}
    assert txs["RENT PAYMENT - PARKVIEW APTS"]["amount"] == 1650.0 and txs["RENT PAYMENT - PARKVIEW APTS"]["category"] == "Housing"
    assert txs["ACME PAYROLL DIRECT DEP"]["kind"] == "income" and txs["ACME PAYROLL DIRECT DEP"]["amount"] == -2650.0
    assert txs["CORNER DELI"]["amount"] == 12.5


def test_uploaded_checking_and_card_payment_matched(client, fake):
    up(client, BANK_WITH_PREAMBLE, new_account_name="Checking", account_type="depository")
    up(client, CHASE_CARD, new_account_name="Card", account_type="credit")
    d = client.get("/api/dashboard?month=2026-10").json()
    assert d["excluded"]["card_payment"]["count"] == 2


def test_manual_sign_override(client, fake):
    p = client.post("/api/uploads/preview", json={"content": AMEX}).json()
    assert p["sign"]["detected"] == "positive" and p["money_out_count"] == 2
    p = client.post("/api/uploads/preview", json={"content": AMEX, "sign": "negative"}).json()
    assert p["money_out_count"] == 1


def test_undo_upload(client, fake):
    res = up(client, AMEX, new_account_name="Amex").json()
    assert db.row("SELECT COUNT(*) n FROM transactions")["n"] == 3
    assert client.post(f"/api/uploads/{res['upload_id']}/undo").json()["removed"] == 3
    assert db.row("SELECT COUNT(*) n FROM transactions")["n"] == 0
    assert client.get("/api/uploads").json()["uploads"][0]["undone_at"]


def test_bad_files_rejected_clearly_and_create_nothing(client, fake):
    for content in ("%PDF-1.4 binary junk", "Name,Notes\nfoo,bar\n", "Date,Description,Amount\n"):
        r = up(client, content, new_account_name="X")
        assert r.status_code == 400 and r.json()["detail"]
    assert db.row("SELECT COUNT(*) n FROM bank_connections")["n"] == 0
    r = up(client, "Date,Description,Amount\nnot-a-date,FOO,1.00\n2026-10-01,BAR,abc\n", new_account_name="X")
    assert r.status_code == 400   # nothing usable
    r = up(client, "Date,Description,Amount\nnot-a-date,FOO,1.00\n2026-10-01,BAR,2.00\n", new_account_name="X")
    assert r.status_code == 200 and r.json()["skipped_count"] == 1


def test_cannot_upload_into_a_bank_linked_account(client, fake):
    link(client)
    linked = client.get("/api/accounts").json()[0]["account_id"]
    r = up(client, AMEX, account_id=linked)
    assert r.status_code == 400 and "updates automatically" in r.json()["detail"]


def test_uploaded_accounts_are_not_synced_and_show_freshness(client, fake):
    set_now(datetime(2026, 11, 20, 12, 0, tzinfo=NY))
    up(client, AMEX, new_account_name="Amex")
    cid = client.get("/api/connections").json()["connections"][0]["connection_id"]
    assert client.post(f"/api/connections/{cid}/sync").status_code == 400
    from app.jobs import run_for_user
    run_for_user(client.user_id, force_sync=True)
    c = client.get("/api/connections").json()
    assert c["connections"][0]["status"] == "active"
    assert c["health"]["problems"][0]["kind"] == "upload_outdated"      # statement ends Oct 9


def test_other_user_cannot_touch_uploads(client, fake):
    res = up(client, AMEX, new_account_name="Amex").json()
    from conftest import make_client
    other = make_client()
    other.post("/api/auth/register", json={"email": "o@example.com", "password": "password123"})
    assert other.post(f"/api/uploads/{res['upload_id']}/undo").status_code == 400
    assert up(other, AMEX, account_id=res["account_id"]).status_code == 400
    assert other.get("/api/uploads").json() == {"accounts": [], "uploads": []}
