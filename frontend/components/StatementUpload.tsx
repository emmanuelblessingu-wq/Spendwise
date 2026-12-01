"use client";

import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { api } from "@/lib/api";
import { day, money } from "@/lib/format";

type UploadAccount = { account_id: string; name: string; account_type: "depository" | "credit" };
type Preview = {
  columns: Record<string, string>;
  sign: { has_single_amount_column: boolean; detected: "negative" | "positive"; used: "negative" | "positive" };
  row_count: number;
  money_out_count: number;
  money_in_count: number;
  date_from: string;
  date_to: string;
  already_imported: number;
  skipped: { line: number; reason: string }[];
  skipped_count: number;
  sample: { date: string; description: string; merchant: string; amount: number; category: string; kind: string }[];
};
export type UploadResult = {
  upload_id: string;
  account_id: string;
  account_name: string;
  row_count: number;
  added: number;
  duplicates: number;
  skipped_count: number;
  date_from: string;
  date_to: string;
};

const MAX_BYTES = 5 * 1024 * 1024;

type Picked = { name: string; content?: string; pdf_base64?: string };

async function toBase64(f: File): Promise<string> {
  const bytes = new Uint8Array(await f.arrayBuffer());
  let bin = "";
  for (let i = 0; i < bytes.length; i += 0x8000) bin += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
  return btoa(bin);
}
const NEW = "__new__";

export default function StatementUpload({ onImported, defaultAccountId }: { onImported?: (r: UploadResult) => void; defaultAccountId?: string }) {
  const [accounts, setAccounts] = useState<UploadAccount[]>([]);
  const [target, setTarget] = useState<string>(defaultAccountId ?? NEW);
  const [newName, setNewName] = useState("");
  const [newType, setNewType] = useState<"credit" | "depository">("credit");
  const [file, setFile] = useState<Picked | null>(null);
  const [sign, setSign] = useState<"auto" | "negative" | "positive">("auto");
  const [preview, setPreview] = useState<Preview | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<UploadResult | null>(null);
  const [drag, setDrag] = useState(false);
  const inputRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    api<{ accounts: UploadAccount[] }>("/api/uploads")
      .then((r) => {
        setAccounts(r.accounts);
        if (defaultAccountId && r.accounts.some((a) => a.account_id === defaultAccountId)) setTarget(defaultAccountId);
        else if (r.accounts.length) setTarget((t) => (t === NEW ? r.accounts[0].account_id : t));   // reuse, don't duplicate
      })
      .catch(() => {});
  }, [defaultAccountId]);

  const accountType = target === NEW ? newType : accounts.find((a) => a.account_id === target)?.account_type ?? "credit";

  async function runPreview(f: Picked, s: typeof sign, t: string) {
    setBusy(true);
    setError(null);
    try {
      const p = await api<Preview>("/api/uploads/preview", {
        method: "POST",
        body: { filename: f.name, content: f.content, pdf_base64: f.pdf_base64, sign: s, account_type: accountType, account_id: t === NEW ? null : t },
      });
      setPreview(p);
    } catch (e) {
      setPreview(null);
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function pick(f: File | undefined) {
    if (!f) return;
    setResult(null);
    setSign("auto");
    if (f.size > MAX_BYTES) {
      setError("That file is larger than 5 MB. Export a shorter date range and try again.");
      return;
    }
    const isPdf = /\.pdf$/i.test(f.name) || f.type === "application/pdf";
    const next: Picked = isPdf ? { name: f.name, pdf_base64: await toBase64(f) } : { name: f.name, content: await f.text() };
    setFile(next);
    await runPreview(next, "auto", target);
  }

  async function flip() {
    if (!file || !preview) return;
    const next = preview.sign.used === "negative" ? "positive" : "negative";
    setSign(next);
    await runPreview(file, next, target);
  }

  async function doImport() {
    if (!file) return;
    setBusy(true);
    setError(null);
    try {
      const r = await api<UploadResult>("/api/uploads", {
        method: "POST",
        body: {
          filename: file.name,
          content: file.content,
          pdf_base64: file.pdf_base64,
          sign,
          account_id: target === NEW ? null : target,
          new_account_name: target === NEW ? newName : null,
          account_type: accountType,
        },
      });
      setResult(r);
      setPreview(null);
      setFile(null);
      if (inputRef.current) inputRef.current.value = "";
      const list = await api<{ accounts: UploadAccount[] }>("/api/uploads");
      setAccounts(list.accounts);
      setTarget(r.account_id);
      onImported?.(r);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  const needsName = target === NEW && !newName.trim();

  return (
    <div className="uploader">
      <div className="upload-grid">
        <div className="field">
          <label htmlFor="up-account">Which account is this statement from?</label>
          <select
            id="up-account"
            value={target}
            onChange={(e) => {
              setTarget(e.target.value);
              if (file) void runPreview(file, sign, e.target.value);
            }}
          >
            {accounts.map((a) => (
              <option key={a.account_id} value={a.account_id}>{a.name}</option>
            ))}
            <option value={NEW}>+ A new account</option>
          </select>
        </div>
        {target === NEW && (
          <>
            <div className="field">
              <label htmlFor="up-name">Account name</label>
              <input id="up-name" placeholder="e.g. Chase Freedom card" maxLength={60} value={newName} onChange={(e) => setNewName(e.target.value)} />
            </div>
            <fieldset className="field" style={{ border: 0, padding: 0, margin: "0 0 14px" }}>
              <legend className="small" style={{ color: "var(--text-secondary)", marginBottom: 6 }}>Account type</legend>
              <div className="row" style={{ gap: 16 }}>
                <label className="check">
                  <input type="radio" name="up-type" checked={newType === "credit"} onChange={() => { setNewType("credit"); }} /> Credit card
                </label>
                <label className="check">
                  <input type="radio" name="up-type" checked={newType === "depository"} onChange={() => { setNewType("depository"); }} /> Checking or savings
                </label>
              </div>
            </fieldset>
          </>
        )}
      </div>

      <label
        className={`dropzone${drag ? " over" : ""}`}
        onDragOver={(e) => { e.preventDefault(); setDrag(true); }}
        onDragLeave={() => setDrag(false)}
        onDrop={(e) => { e.preventDefault(); setDrag(false); void pick(e.dataTransfer.files?.[0]); }}
      >
        <input ref={inputRef} type="file" accept=".csv,text/csv,.pdf,application/pdf" className="sr-only" onChange={(e) => void pick(e.target.files?.[0])} />
        <b>{file ? file.name : "Choose a statement (PDF or CSV)"}</b>
        <span className="small muted">{file ? "Choose a different file" : "or drag it here · up to 5 MB"}</span>
      </label>

      {busy && <p className="small muted" role="status">Reading your file…</p>}
      {error && <p className="error-text" role="alert">{error}</p>}

      {preview && !busy && (
        <div className="preview" aria-live="polite">
          <p>
            <b>{preview.row_count.toLocaleString()} transactions</b> from {day(preview.date_from, { month: "short", day: "numeric", year: "numeric" })} to{" "}
            {day(preview.date_to, { month: "short", day: "numeric", year: "numeric" })}
            <span className="muted">
              {" "}· {preview.money_out_count} money out · {preview.money_in_count} money in
              {preview.already_imported > 0 && ` · ${preview.already_imported} already in SpendWise (won't be added twice)`}
            </span>
          </p>
          <p className="small muted">
            {preview.columns.source
              ? "Read from your PDF statement. Check a few rows below against the statement before importing."
              : `Columns used: ${Object.entries(preview.columns).map(([k, v]) => `${k.replace("_", " ")} = “${v}”`).join(" · ")}`}
          </p>
          {preview.skipped_count > 0 && (
            <details className="small">
              <summary>{preview.skipped_count} row{preview.skipped_count === 1 ? "" : "s"} will be skipped</summary>
              <ul>{preview.skipped.map((s) => <li key={s.line}>Line {s.line}: {s.reason}</li>)}</ul>
            </details>
          )}
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr><th>Date</th><th>Description</th><th>Category</th><th className="num">Money out</th><th className="num">Money in</th></tr>
              </thead>
              <tbody>
                {preview.sample.map((r, i) => (
                  <tr key={i}>
                    <td className="nowrap">{day(r.date)}</td>
                    <td>{r.merchant}<div className="small muted">{r.description}</div></td>
                    <td className="small">{r.category}</td>
                    <td className="num">{r.amount > 0 ? money(r.amount) : ""}</td>
                    <td className="num">{r.amount < 0 ? money(-r.amount) : ""}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {preview.sign.has_single_amount_column && (
            <div className="row small" style={{ marginTop: 8 }}>
              <span>Purchases should be under <b>Money out</b>. Look backwards?</span>
              <button className="btn small" onClick={flip}>Swap money in and out</button>
            </div>
          )}
          <div className="row" style={{ marginTop: 14 }}>
            {target === NEW && (
              <span className="small muted">
                Saving to new account: <b>{newName.trim() || "—"}</b>
              </span>
            )}
            {target !== NEW && (
              <span className="small muted">
                Saving to: <b>{accounts.find((a) => a.account_id === target)?.name}</b>
              </span>
            )}
            <span className="spacer" />
            {needsName && (
              <button
                className="link-btn small"
                onClick={() => {
                  const el = document.getElementById("up-name");
                  el?.scrollIntoView({ behavior: "smooth", block: "center" });
                  el?.focus();
                }}
              >
                Name the account first ↑
              </button>
            )}
            <button className="btn primary" disabled={busy || needsName} onClick={doImport}>
              Import {Math.max(preview.row_count - preview.already_imported, 0).toLocaleString()} transaction
              {preview.row_count - preview.already_imported === 1 ? "" : "s"}
            </button>
          </div>
        </div>
      )}

      {result && (
        <div className="banner good" role="status" style={{ marginTop: 12 }}>
          <span className="dot good" aria-hidden>✓</span>
          <div className="body">
            <b>{result.added.toLocaleString()} new transaction{result.added === 1 ? "" : "s"} added to {result.account_name}.</b>{" "}
            {result.duplicates > 0 && `${result.duplicates.toLocaleString()} were already in SpendWise. `}
            {result.skipped_count > 0 && `${result.skipped_count} row(s) skipped. `}
            Covers {day(result.date_from)} – {day(result.date_to, { month: "short", day: "numeric", year: "numeric" })}.
            <div className="row" style={{ marginTop: 8 }}>
              <Link className="btn small primary" href={`/spending?month=${result.date_to.slice(0, 7)}`}>See that month&apos;s spending</Link>
              <Link className="btn small" href={`/transactions?month=${result.date_to.slice(0, 7)}`}>Review the transactions</Link>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}

export function ExportHelp() {
  return (
    <details className="small export-help">
      <summary>Which file should I upload?</summary>
      <p><b>PDF statement:</b> the monthly statement you download from your bank (e.g. Bank of America “eStmt_….pdf”). Works for text-based PDFs; scanned paper statements can&apos;t be read.</p>
      <p><b>CSV (works with almost every bank):</b> sign in on a computer, open the account&apos;s activity page, and look for <b>Download</b> or <b>Export</b>. Choose <b>CSV</b> (sometimes “Spreadsheet” or “Excel CSV”) and the longest date range offered.</p>
      <ul>
        <li><b>Chase:</b> Account → Activity → download icon → “Spreadsheet (Excel, CSV)”.</li>
        <li><b>Bank of America:</b> Account → Download → “Microsoft Excel format”.</li>
        <li><b>American Express:</b> Statements &amp; Activity → Download → CSV.</li>
        <li><b>Capital One:</b> Account → View transactions → Download → CSV.</li>
        <li><b>Wells Fargo:</b> Account activity → Download account activity → “Comma delimited”.</li>
      </ul>
      <p>Menu names change over time; if you can&apos;t find it, search your bank&apos;s help pages for “export transactions CSV”.</p>
    </details>
  );
}
