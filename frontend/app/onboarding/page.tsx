"use client";

import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import LinkFlow from "@/components/LinkFlow";
import StatementUpload, { ExportHelp } from "@/components/StatementUpload";
import { useApp } from "@/components/Shell";
import { api, type Connection, type SyncResult } from "@/lib/api";

type Linked = { connection: Connection; sync: SyncResult };

export default function OnboardingPage() {
  const router = useRouter();
  const { refreshMe } = useApp();
  const [step, setStep] = useState<1 | 2 | 3>(1);
  const [linkOpen, setLinkOpen] = useState(false);
  const [uploadOpen, setUploadOpen] = useState(false);
  const [linked, setLinked] = useState<Linked[]>([]);
  // Shell renders this page only on the client, so reading the browser API here is safe.
  const [perm, setPerm] = useState<string>(() => (typeof Notification !== "undefined" ? Notification.permission : "default"));
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    // Pick up accounts linked earlier (e.g. if the user reloads mid-onboarding).
    api<{ connections: Connection[] }>("/api/connections")
      .then((r) => {
        const active = r.connections.filter((c) => c.status !== "disconnected");
        if (active.length) setLinked(active.map((c) => ({ connection: c, sync: { ok: true } })));
      })
      .catch(() => {});
  }, []);

  async function askPermission() {
    let result: NotificationPermission = "denied";
    if (typeof Notification !== "undefined") {
      try {
        result = await Notification.requestPermission();
      } catch {
        result = "denied";
      }
    }
    setPerm(result);
    await api("/api/preferences", { method: "PUT", body: { push_permission: result } }).catch(() => {});
  }

  async function finish() {
    setBusy(true);
    try {
      await api("/api/onboarding/complete", { method: "POST" });
      await refreshMe();
      router.replace("/");
    } finally {
      setBusy(false);
    }
  }

  const steps = ["How it works", "Connect accounts", "Notifications"];

  return (
    <div className="auth-wrap">
      <div className="card" style={{ width: "min(560px, 100%)" }}>
        <div className="brand" style={{ marginBottom: 14 }}>SpendWise</div>
        <div className="steps" aria-label="Setup progress">
          {steps.map((s, i) => (
            <span key={s} aria-current={step === i + 1 ? "step" : undefined}>
              <span className="n">{i + 1}</span>
              {s}
            </span>
          ))}
        </div>

        {step === 1 && (
          <section aria-labelledby="s1">
            <h1 id="s1">Before you connect a bank</h1>
            <p className="sub" style={{ marginTop: 6 }}>Here&apos;s exactly what SpendWise can and can&apos;t do with your data.</p>
            <ul className="checklist">
              <li><span className="dot good" aria-hidden>✓</span><span><b>Read-only access to transactions</b>: amount, date, description and which account. We use them to show spending, find recurring charges and send reminders.</span></li>
              <li><span className="dot good" aria-hidden>✓</span><span><b>You sign in at your bank&apos;s provider, not here.</b> SpendWise never sees or stores your online banking password.</span></li>
              <li><span className="dot good" aria-hidden>✓</span><span><b>We can&apos;t move money</b>, make payments or cancel anything for you.</span></li>
              <li><span className="dot good" aria-hidden>✓</span><span><b>You&apos;re in control.</b> Disconnect any account in Settings at any time, and request deletion of your financial data.</span></li>
            </ul>
            <p className="small muted">This prototype uses simulated banks and made-up transactions. No real financial data is involved.</p>
            <div className="row" style={{ justifyContent: "flex-end", marginTop: 16 }}>
              <button className="btn primary" onClick={() => setStep(2)}>Continue</button>
            </div>
          </section>
        )}

        {step === 2 && (
          <section aria-labelledby="s2">
            <h1 id="s2">Connect your accounts</h1>
            <p className="sub" style={{ marginTop: 6 }}>
              Connect the checking account and credit cards you spend from. More accounts means a more complete picture.
            </p>
            {linked.length > 0 && (
              <div className="stack" style={{ gap: 8, margin: "14px 0" }}>
                {linked.map(({ connection: c, sync }) => (
                  <div key={c.connection_id} className="banner good" style={{ marginBottom: 0 }}>
                    <span className="dot good" aria-hidden>✓</span>
                    <div className="body">
                      <b>{c.institution}</b> connected
                      <div className="small muted">
                        {c.accounts.map((a) => `${a.name} ••${a.mask}`).join(", ")}
                        {typeof sync.added === "number" && ` · ${sync.added} transactions imported`}
                      </div>
                      {!sync.ok && sync.error && <div className="error-text">{sync.error}</div>}
                    </div>
                  </div>
                ))}
              </div>
            )}
            {uploadOpen && (
              <div className="card" style={{ marginTop: 14, background: "var(--surface-2)" }}>
                <div className="row" style={{ marginBottom: 8 }}>
                  <b>Upload a statement</b>
                  <span className="spacer" />
                  <button className="link-btn small" onClick={() => setUploadOpen(false)}>Close</button>
                </div>
                <p className="small muted" style={{ marginTop: 0 }}>For a bank SpendWise can&apos;t connect to: upload a PDF statement or a CSV of its transactions.</p>
                <StatementUpload
                  onImported={async (r) => {
                    const cs = await api<{ connections: Connection[] }>("/api/connections");
                    const c = cs.connections.find((x) => x.accounts.some((a) => a.account_id === r.account_id));
                    if (c) setLinked((prev) => [...prev.filter((p) => p.connection.connection_id !== c.connection_id),
                      { connection: c, sync: { ok: true, added: r.added } as SyncResult }]);
                  }}
                />
                <ExportHelp />
              </div>
            )}
            <div className="row" style={{ marginTop: 14 }}>
              <button className="btn" onClick={() => setLinkOpen(true)}>
                {linked.length ? "+ Connect another account" : "Connect an account"}
              </button>
              {!uploadOpen && <button className="btn" onClick={() => setUploadOpen(true)}>Upload a statement</button>}
              <span className="spacer" />
              <button className="btn" onClick={() => setStep(1)}>Back</button>
              <button className="btn primary" disabled={!linked.length} onClick={() => setStep(3)}>Continue</button>
            </div>
            {!linked.length && <p className="small muted" style={{ marginTop: 10 }}>Connect at least one account to continue.</p>}
          </section>
        )}

        {step === 3 && (
          <section aria-labelledby="s3">
            <h1 id="s3">Get a heads-up before charges</h1>
            <p className="sub" style={{ marginTop: 6 }}>
              SpendWise can remind you 3 days before a recurring charge and send a short summary every Sunday at 6 PM.
              Lock-screen notifications hide amounts and merchant names unless you change that in Settings.
            </p>
            <div className="card" style={{ background: "var(--surface-2)", margin: "14px 0" }}>
              {perm === "granted" && <p className="ok-text" role="status">✓ Notifications are on.</p>}
              {perm === "denied" && (
                <p className="small" role="status">
                  Notifications are blocked in this browser. That&apos;s fine: every reminder and summary also appears in
                  your SpendWise Inbox. You can allow notifications later in your browser&apos;s site settings.
                </p>
              )}
              {perm === "default" && (
                <button className="btn primary" onClick={askPermission}>Allow notifications</button>
              )}
            </div>
            <div className="row">
              <button className="btn" onClick={() => setStep(2)}>Back</button>
              <span className="spacer" />
              <button className="btn primary" onClick={finish} disabled={busy}>
                {perm === "default" ? "Skip for now" : "Go to SpendWise"}
              </button>
            </div>
          </section>
        )}
      </div>
      {linkOpen && (
        <LinkFlow
          onChooseUpload={() => setUploadOpen(true)}
          open
          onClose={() => setLinkOpen(false)}
          onLinked={(r) => {
            setLinked((l) => [...l.filter((x) => x.connection.connection_id !== r.connection.connection_id), r]);
            setLinkOpen(false);
          }}
        />
      )}
    </div>
  );
}
