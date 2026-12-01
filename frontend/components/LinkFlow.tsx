"use client";

import { useCallback, useEffect, useState } from "react";
import { api, ApiError, type Connection, type Institution, type SyncResult } from "@/lib/api";
import { openPlaidLink } from "@/lib/plaidLink";

type Linked = { connection: Connection; sync: SyncResult };
type Props = {
  open: boolean;
  onClose: () => void;
  onLinked: (r: Linked) => void;
  // when reconnecting, go straight to this connection (Plaid "update mode" for Plaid connections)
  reconnect?: { connection_id: string; institution_id: string; institution: string; provider?: string };
  // if given, "upload a statement" opens the caller's uploader instead of the /upload page
  onChooseUpload?: () => void;
};

type LinkToken = {
  provider: "plaid" | "simulated";
  link_token: string;
  permissions: string[];
  update_mode: boolean;
  simulated_available: boolean;
  plaid_env: "sandbox" | "production" | null;
};
type Mode = "plaid" | "simulated";
type Step = "loading" | "intro" | "choose" | "consent" | "working" | "error";

// Bank connection window. With Plaid configured, SpendWise explains what it will access, then opens Plaid Link,
// where the user picks their bank and signs in. SpendWise only receives a public token, never a password.
export default function LinkFlow({ open, onClose, onLinked, reconnect, onChooseUpload }: Props) {
  const [mode, setMode] = useState<Mode | null>(null);
  const [token, setToken] = useState<LinkToken | null>(null);
  const [insts, setInsts] = useState<Institution[]>([]);
  const [step, setStep] = useState<Step>("loading");
  const [picked, setPicked] = useState<Institution | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [lastAction, setLastAction] = useState<"plaid" | "sim">("plaid");

  const switchToSimulated = useCallback(async () => {
    setMode("simulated");
    setError(null);
    try {
      const i = await api<Institution[]>("/api/institutions");
      setInsts(i);
      if (reconnect) {
        setPicked(i.find((x) => x.id === reconnect.institution_id) ?? null);
        setStep("consent");
      } else setStep("choose");
    } catch (e) {
      setError((e as Error).message);
      setStep("error");
    }
  }, [reconnect]);

  useEffect(() => {
    if (!open) return;
    let alive = true;
    (async () => {
      try {
        const t = await api<LinkToken>("/api/connections/link-token", {
          method: "POST",
          body: reconnect ? { reconnect_connection_id: reconnect.connection_id } : {},
        });
        if (!alive) return;
        setToken(t);
        if (t.provider === "plaid") {
          setMode("plaid");
          setStep("intro");
        } else {
          await switchToSimulated();
        }
      } catch (e) {
        if (alive) {
          setError((e as Error).message);
          setStep("error");
        }
      }
    })();
    return () => {
      alive = false;
    };
  }, [open, reconnect, switchToSimulated]);

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && step !== "working" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, step, onClose]);

  if (!open) return null;

  async function connectWithPlaid() {
    if (!token) return;
    setLastAction("plaid");
    setError(null);
    try {
      const outcome = await openPlaidLink(token.link_token);
      if (!outcome) return; // closed Plaid without finishing: stay on the intro
      setStep("working");
      const r = token.update_mode && reconnect
        ? await api<Linked>(`/api/connections/${reconnect.connection_id}/reconnected`, { method: "POST" })
        : await api<Linked>("/api/connections", { method: "POST", body: { public_token: outcome.publicToken, provider: "plaid" } });
      sessionStorage.removeItem("plaid_link_token");
      onLinked(r);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Couldn't connect. Please try again.");
      setStep("error");
    }
  }

  async function authorizeSimulated() {
    if (!picked) return;
    setLastAction("sim");
    setStep("working");
    setError(null);
    try {
      const r = await api<Linked>("/api/connections", {
        method: "POST",
        body: {
          public_token: `public-sim-${picked.id}${reconnect ? "-reconnect" : ""}`,
          reconnect_connection_id: reconnect?.connection_id ?? null,
          provider: "simulated",
        },
      });
      onLinked(r);
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Couldn't connect. Please try again.");
      setStep("error");
    }
  }

  const supported = insts.filter((i) => i.supported);
  const unsupported = insts.filter((i) => !i.supported);
  const perms = token?.permissions ?? [];
  const subtitle =
    mode === "plaid"
      ? `Secure connection through Plaid${token?.plaid_env === "sandbox" ? " · sandbox (test banks only)" : ""}`
      : "Simulated test banks (prototype)";

  const uploadHint = (
    <div className="banner info" style={{ marginTop: 16, marginBottom: 0 }}>
      <span className="dot info" aria-hidden>i</span>
      <div className="body small">
        <b>Bank not listed or not supported?</b> Upload a PDF statement or a CSV of transactions from its website instead.{" "}
        {onChooseUpload ? (
          <button className="link-btn small" onClick={() => { onClose(); onChooseUpload(); }}>Upload a statement</button>
        ) : (
          <a href="/upload">Upload a statement</a>
        )}
      </div>
    </div>
  );

  return (
    <div className="modal-backdrop" role="presentation" onClick={(e) => e.target === e.currentTarget && step !== "working" && onClose()}>
      <div className="modal" role="dialog" aria-modal="true" aria-labelledby="link-title">
        <div className="modal-head">
          <span aria-hidden>🔒</span>
          <div>
            <div id="link-title" style={{ fontWeight: 600 }}>
              {reconnect ? `Reconnect ${reconnect.institution}` : "Connect an account"}
            </div>
            {mode && <div className="small muted">{subtitle}</div>}
          </div>
        </div>

        {step === "loading" && <div className="modal-body" role="status"><p className="muted">Getting things ready…</p></div>}

        {step === "intro" && (
          <div className="modal-body">
            {reconnect ? (
              <p>Your bank needs you to sign in again so SpendWise can keep importing transactions. Your history stays as it is.</p>
            ) : (
              <p>Next, Plaid will ask you to choose your bank and sign in. Plaid is the service many finance apps use to connect to banks.</p>
            )}
            <p className="sub">SpendWise asks for read-only access to:</p>
            <ul className="checklist">
              {perms.map((p) => (
                <li key={p}><span className="dot good" aria-hidden>✓</span><span>{p}</span></li>
              ))}
            </ul>
            <p className="small muted">
              SpendWise can&apos;t move money. You can disconnect at any time in Settings, which revokes this access at Plaid.
            </p>
            {token?.plaid_env === "sandbox" && (
              <p className="small banner info" style={{ marginBottom: 0 }}>
                <span className="body">
                  <b>Sandbox mode:</b> pick any test bank (e.g. “First Platypus Bank”) and sign in with username <code>user_good</code>, password{" "}
                  <code>pass_good</code>. No real accounts are used.
                </span>
              </p>
            )}
            {!reconnect && uploadHint}
          </div>
        )}

        {step === "choose" && (
          <div className="modal-body">
            <p className="sub">Choose your bank or card. You&apos;ll sign in on the provider&apos;s screen, not ours.</p>
            {supported.map((i) => (
              <button key={i.id} className="inst" onClick={() => { setPicked(i); setStep("consent"); }}>
                <div className="name">{i.name}</div>
                <div className="small muted">{i.description}</div>
              </button>
            ))}
            {unsupported.length > 0 && (
              <>
                <div className="section-title" style={{ marginTop: 16 }}>Not supported yet</div>
                {unsupported.map((i) => (
                  <button key={i.id} className="inst" disabled aria-describedby={`why-${i.id}`}>
                    <div className="name">{i.name}</div>
                    <div className="small muted" id={`why-${i.id}`}>{i.description}</div>
                  </button>
                ))}
              </>
            )}
            {uploadHint}
          </div>
        )}

        {step === "consent" && picked && (
          <div className="modal-body">
            <h3>{picked.name}</h3>
            <p className="sub">SpendWise is asking for read-only access to:</p>
            <ul className="checklist">
              {perms.map((p) => (
                <li key={p}><span className="dot good" aria-hidden>✓</span><span>{p}</span></li>
              ))}
            </ul>
            <p className="small muted">SpendWise can&apos;t move money. You can disconnect at any time in Settings, which revokes this access.</p>
          </div>
        )}

        {step === "working" && (
          <div className="modal-body" role="status">
            <p>Connecting{picked ? ` to ${picked.name}` : ""} and importing your transaction history…</p>
            <p className="small muted">This can take up to a minute for a real bank.</p>
          </div>
        )}

        {step === "error" && (
          <div className="modal-body">
            <div className="banner critical" role="alert">
              <span className="dot critical" aria-hidden>✕</span>
              <div className="body">
                <b>Not connected.</b>
                <div>{error}</div>
              </div>
            </div>
            <p className="small muted">Nothing was linked. You can try again or choose another option.</p>
          </div>
        )}

        <div className="modal-foot">
          {step === "intro" && (
            <>
              {token?.simulated_available && !reconnect && (
                <button className="link-btn small" onClick={switchToSimulated}>Use simulated test banks</button>
              )}
              <span className="spacer" />
              <button className="btn" onClick={onClose}>Cancel</button>
              <button className="btn primary" onClick={connectWithPlaid}>{reconnect ? "Sign in again with Plaid" : "Continue to Plaid"}</button>
            </>
          )}
          {step === "choose" && (
            <>
              {token?.provider === "plaid" && <button className="link-btn small" onClick={() => setStep("intro")}>← Connect a real bank with Plaid</button>}
              <span className="spacer" />
              <button className="btn" onClick={onClose}>Cancel</button>
            </>
          )}
          {step === "consent" && (
            <>
              {!reconnect && <button className="btn" onClick={() => setStep("choose")}>Back</button>}
              {reconnect && <button className="btn" onClick={onClose}>Cancel</button>}
              <button className="btn primary" onClick={authorizeSimulated}>Allow access</button>
            </>
          )}
          {step === "error" && (
            <>
              <button className="btn" onClick={onClose}>Close</button>
              {mode === "simulated" && !reconnect && (
                <button className="btn" onClick={() => { setStep("choose"); setError(null); }}>Choose another</button>
              )}
              {(lastAction === "plaid" ? token?.provider === "plaid" : !!picked) && (
                <button className="btn primary" onClick={() => (lastAction === "plaid" ? setStep("intro") : authorizeSimulated())}>Try again</button>
              )}
            </>
          )}
        </div>
      </div>
    </div>
  );
}
