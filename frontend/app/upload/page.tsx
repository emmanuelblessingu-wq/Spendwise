"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { useApp } from "@/components/Shell";
import StatementUpload, { ExportHelp } from "@/components/StatementUpload";
import { api } from "@/lib/api";
import { day, relative } from "@/lib/format";

type UploadRow = {
  upload_id: string;
  account_name: string | null;
  filename: string;
  row_count: number;
  added: number;
  duplicates: number;
  skipped: number;
  date_from: string;
  date_to: string;
  created_at: string;
  undone_at: string | null;
  still_present: number;
};

export default function UploadPage() {
  const { me, bumpData } = useApp();
  const [history, setHistory] = useState<UploadRow[] | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const [accountId, setAccountId] = useState<string | undefined>(undefined);

  const load = useCallback(() => api<{ uploads: UploadRow[] }>("/api/uploads").then((r) => setHistory(r.uploads)), []);
  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- read deep link once on the client
    setAccountId(new URLSearchParams(window.location.search).get("account") ?? undefined);
    void load();
  }, [load]);

  async function undo(u: UploadRow) {
    setBusy(u.upload_id);
    setMsg(null);
    try {
      const r = await api<{ removed: number }>(`/api/uploads/${u.upload_id}/undo`, { method: "POST" });
      setMsg(`Removed ${r.removed} transaction${r.removed === 1 ? "" : "s"} added by ${u.filename}.`);
      await load();
      bumpData();
    } catch (e) {
      setMsg((e as Error).message);
    } finally {
      setBusy(null);
    }
  }

  return (
    <>
      <div className="page-head">
        <div>
          <h1>Upload a statement</h1>
          <p className="sub">
            For accounts SpendWise can&apos;t connect to. Upload a PDF statement or a CSV of transactions, and it&apos;s added
            to your spending, subscriptions and reminders like any connected account. Your file is read on this computer
            and isn&apos;t kept; only the transactions are saved.
          </p>
        </div>
      </div>
      <div className="stack">
        <section className="card" aria-label="Upload">
          <StatementUpload
            defaultAccountId={accountId}
            onImported={() => {
              void load();
              bumpData();
            }}
          />
          <ExportHelp />
          <p className="small muted" style={{ marginTop: 10 }}>
            Uploading the same statement twice, or statements that overlap, won&apos;t create duplicates. Uploaded accounts
            only update when you upload again, so SpendWise will remind you when the newest statement gets old.{" "}
            <Link href="/settings">Connect a bank instead</Link>
          </p>
        </section>

        <section className="card" aria-labelledby="hist-h">
          <h2 id="hist-h">Past uploads</h2>
          {msg && <p className="small" role="status">{msg}</p>}
          {history === null && <p className="loading">Loading…</p>}
          {history?.length === 0 && <p className="empty">No uploads yet.</p>}
          {history && history.length > 0 && (
            <div className="table-wrap">
              <table className="table">
                <thead>
                  <tr><th>File</th><th>Account</th><th>Covers</th><th className="num">Added</th><th>Uploaded</th><th /></tr>
                </thead>
                <tbody>
                  {history.map((u) => (
                    <tr key={u.upload_id}>
                      <td>{u.filename}</td>
                      <td>{u.account_name ?? <span className="muted">removed</span>}</td>
                      <td className="nowrap small">{day(u.date_from)} – {day(u.date_to, { month: "short", day: "numeric", year: "numeric" })}</td>
                      <td className="num">
                        {u.added}
                        {u.duplicates > 0 && <div className="small muted">{u.duplicates} duplicate{u.duplicates === 1 ? "" : "s"} skipped</div>}
                      </td>
                      <td className="small muted nowrap">{relative(u.created_at, me?.now)}</td>
                      <td className="num">
                        {u.undone_at ? (
                          <span className="small muted">Undone</span>
                        ) : u.still_present > 0 ? (
                          <button className="btn small" disabled={busy === u.upload_id} onClick={() => undo(u)}>
                            {busy === u.upload_id ? "Removing…" : "Undo"}
                          </button>
                        ) : null}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>
      </div>
    </>
  );
}
