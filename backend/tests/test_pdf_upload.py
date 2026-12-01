"""PDF statement upload (Bank of America layout) using a synthetic statement: fake name and transactions."""
import base64
from pathlib import Path

from app import db
from app.uploads import UploadError, parse_pdf_statement

FIXTURE = Path(__file__).parent / "fixtures" / "sample_boa_statement.pdf"


def pdf_b64() -> str:
    return base64.b64encode(FIXTURE.read_bytes()).decode()


def test_parses_every_transaction_with_correct_direction():
    r = parse_pdf_statement(FIXTURE.read_bytes())
    rows = r["rows"]
    assert len(rows) == 16                                   # the $0.00 balance-inquiry fee is ignored
    money_in = sorted(-p["amount"] for p in rows if p["amount"] < 0)
    assert money_in == [5.18, 313.0, 500.0, 1200.0]          # deposits section
    out = {p["description"]: p["amount"] for p in rows if p["amount"] > 0}
    assert out["Monthly Maintenance Fee"] == 4.95            # service fees section
    assert round(sum(out.values()), 2) == 1805.85              # card purchases + other subtractions + fees


def test_wrapped_descriptions_are_joined_and_pages_continue():
    rows = parse_pdf_statement(FIXTURE.read_bytes())["rows"]
    descs = [p["description"] for p in rows]
    assert any(d.endswith("RECURRING") and "LEMONADE" in d for d in descs)
    assert any("COMCAST-XFINITY" in d and d.endswith("PPD") for d in descs)
    assert any(d.startswith("CHECKCARD 1007 YALE DINING") for d in descs)     # after the page break
    assert not any(d.lower().startswith(("total", "beginning", "ending")) for d in descs)


def test_upload_pdf_through_api_categorizes_and_dedupes(client, fake):
    r = client.post("/api/uploads/preview", json={"filename": "eStmt.pdf", "pdf_base64": pdf_b64(), "account_type": "depository"})
    assert r.status_code == 200, r.text
    assert r.json()["row_count"] == 16 and r.json()["columns"] == {"source": "PDF statement"}
    r = client.post("/api/uploads", json={"filename": "eStmt.pdf", "pdf_base64": pdf_b64(),
                                          "new_account_name": "BofA checking", "account_type": "depository"})
    assert r.status_code == 200 and r.json()["added"] == 16
    by_desc = {t["description"]: t for t in client.get("/api/transactions").json()}
    get = lambda frag: next(t for d, t in by_desc.items() if frag in d)
    assert get("UBER * EATS")["category"] == "Food & Dining"
    assert get("transfer from SAV")["kind"] == "transfer"                    # moving your own money: excluded
    assert get("WITHDRWL PAI ATMS NEW HAVEN CT FEE")["category"] == "Fees"
    assert get("COMCAST")["category"] == "Utilities"
    d = client.get("/api/dashboard?month=2026-10").json()
    assert d["excluded"]["transfer"]["count"] == 1
    again = client.post("/api/uploads", json={"filename": "eStmt.pdf", "pdf_base64": pdf_b64(),
                                              "account_id": r.json()["account_id"]}).json()
    assert again["added"] == 0 and again["duplicates"] == 16


def test_bad_pdfs_get_clear_errors(client, fake):
    for data, phrase in ((b"%PDF-1.4 not really a pdf", "Couldn't open"), (b"hello", "isn't a PDF")):
        try:
            parse_pdf_statement(data)
            raise AssertionError("expected an error")
        except UploadError as e:
            assert phrase in str(e)
    r = client.post("/api/uploads", json={"pdf_base64": "!!!notbase64", "new_account_name": "X"})
    assert r.status_code == 400
    assert db.row("SELECT COUNT(*) n FROM bank_connections")["n"] == 0
