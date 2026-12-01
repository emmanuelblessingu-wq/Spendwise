"use client";

import { useCallback, useEffect, useState } from "react";
import { useApp } from "@/components/Shell";
import { api, type Passkey } from "@/lib/api";
import { relative } from "@/lib/format";
import { biometricName, enrollPasskey, platformAuthAvailable } from "@/lib/passkey";

type Msg = { ok: boolean; text: string } | null;

function Notice({ msg }: { msg: Msg }) {
  if (!msg) return null;
  return (
    <p className={msg.ok ? "small" : "error-text"} role={msg.ok ? "status" : "alert"} style={msg.ok ? { color: "var(--good-text)" } : undefined}>
      {msg.ok ? "✓ " : ""}
      {msg.text}
    </p>
  );
}

/** +12035550123 -> (203) 555-0123; other countries stay in +format. */
export function displayPhone(p: string | null | undefined): string {
  if (!p) return "";
  const m = p.match(/^\+1(\d{3})(\d{3})(\d{4})$/);
  return m ? `(${m[1]}) ${m[2]}-${m[3]}` : p;
}

export function ProfileSection() {
  const { me, refreshMe } = useApp();
  const [name, setName] = useState(me?.name ?? "");
  const [email, setEmail] = useState(me?.email ?? "");
  const [phone, setPhone] = useState(displayPhone(me?.phone));
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<Msg>(null);
  if (!me) return null;

  const emailChanged = email.trim().toLowerCase() !== me.email;
  const dirty = name.trim() !== (me.name ?? "") || emailChanged || phone !== displayPhone(me.phone);

  async function save(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setMsg(null);
    try {
      const r = await api<{ email: string; name: string | null; phone: string | null }>("/api/me/profile", {
        method: "PUT",
        body: { name, phone, ...(emailChanged ? { email, current_password: password } : {}) },
      });
      setPhone(displayPhone(r.phone));
      setEmail(r.email);
      setName(r.name ?? "");
      setPassword("");
      await refreshMe();
      setMsg({ ok: true, text: emailChanged ? "Saved. Use your new email next time you sign in." : "Saved." });
    } catch (err) {
      setMsg({ ok: false, text: (err as Error).message });
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="card" aria-labelledby="profile-h">
      <h2 id="profile-h">Profile</h2>
      <div className="sub">Stored only in SpendWise. We don&apos;t send you email or texts in this version.</div>
      <form onSubmit={save} noValidate className="profile-grid">
        <div className="field">
          <label htmlFor="pf-name">Name</label>
          <input id="pf-name" autoComplete="name" maxLength={100} value={name} onChange={(e) => setName(e.target.value)} />
        </div>
        <div className="field">
          <label htmlFor="pf-email">Email</label>
          <input id="pf-email" type="email" autoComplete="email" value={email} onChange={(e) => setEmail(e.target.value)} />
        </div>
        <div className="field">
          <label htmlFor="pf-phone">Phone number</label>
          <input
            id="pf-phone"
            type="tel"
            autoComplete="tel"
            placeholder="(203) 555-0123"
            value={phone}
            onChange={(e) => setPhone(e.target.value)}
            aria-describedby="pf-phone-help"
          />
          <span id="pf-phone-help" className="small muted">US number, or start with + and the country code. Optional.</span>
        </div>
        {emailChanged && (
          <div className="field">
            <label htmlFor="pf-pw">Current password</label>
            <input id="pf-pw" type="password" autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)} aria-describedby="pf-pw-help" />
            <span id="pf-pw-help" className="small muted">Needed to change your email.</span>
          </div>
        )}
        <div className="profile-actions">
          <Notice msg={msg} />
          <button className="btn primary" type="submit" disabled={!dirty || busy || (emailChanged && !password)}>
            {busy ? "Saving…" : "Save changes"}
          </button>
        </div>
      </form>
    </section>
  );
}

export function SecuritySection({ onSignOut }: { onSignOut: (all: boolean) => void }) {
  const { me, refreshMe } = useApp();
  const [pwOpen, setPwOpen] = useState(false);
  const [cur, setCur] = useState("");
  const [next, setNext] = useState("");
  const [again, setAgain] = useState("");
  const [pwBusy, setPwBusy] = useState(false);
  const [pwMsg, setPwMsg] = useState<Msg>(null);

  const [keys, setKeys] = useState<Passkey[] | null>(null);
  const [supported, setSupported] = useState<boolean | null>(null);
  const [bio, setBio] = useState("Face ID / Touch ID");
  const [pkBusy, setPkBusy] = useState(false);
  const [pkMsg, setPkMsg] = useState<Msg>(null);

  const loadKeys = useCallback(() => api<Passkey[]>("/api/passkeys").then(setKeys).catch(() => setKeys([])), []);
  useEffect(() => {
    void loadKeys();
    // eslint-disable-next-line react-hooks/set-state-in-effect -- browser-only capability check
    setBio(biometricName());
    platformAuthAvailable().then(setSupported);
  }, [loadKeys]);

  if (!me) return null;

  async function changePassword(e: React.FormEvent) {
    e.preventDefault();
    if (next !== again) {
      setPwMsg({ ok: false, text: "The new passwords don't match." });
      return;
    }
    setPwBusy(true);
    setPwMsg(null);
    try {
      const r = await api<{ signed_out_sessions: number }>("/api/auth/change-password", {
        method: "POST",
        body: { current_password: cur, new_password: next },
      });
      setCur("");
      setNext("");
      setAgain("");
      setPwOpen(false);
      await refreshMe();
      setPwMsg({
        ok: true,
        text: `Password changed.${r.signed_out_sessions ? ` Signed out ${r.signed_out_sessions} other device${r.signed_out_sessions === 1 ? "" : "s"}.` : ""}`,
      });
    } catch (err) {
      setPwMsg({ ok: false, text: (err as Error).message });
    } finally {
      setPwBusy(false);
    }
  }

  async function enable() {
    setPkBusy(true);
    setPkMsg(null);
    try {
      await enrollPasskey();
      await loadKeys();
      await refreshMe();
      setPkMsg({ ok: true, text: `${bio} is on. Use “Sign in with ${bio}” next time.` });
    } catch (err) {
      setPkMsg({ ok: false, text: (err as Error).message });
    } finally {
      setPkBusy(false);
    }
  }

  async function remove(k: Passkey) {
    setPkBusy(true);
    setPkMsg(null);
    try {
      await api(`/api/passkeys/${encodeURIComponent(k.credential_id)}`, { method: "DELETE" });
      await loadKeys();
      await refreshMe();
      setPkMsg({ ok: true, text: `Removed ${k.label}. You can still sign in with your password.` });
    } catch (err) {
      setPkMsg({ ok: false, text: (err as Error).message });
    } finally {
      setPkBusy(false);
    }
  }

  const on = (keys?.length ?? 0) > 0;

  return (
    <section className="card" aria-labelledby="sec-h">
      <h2 id="sec-h">Sign-in &amp; security</h2>
      <div className="sub">
        Signed in as {me.email} · {me.active_sessions} active session{me.active_sessions === 1 ? "" : "s"}
      </div>

      <div className="list">
        <div className="list-item" style={{ flexWrap: "wrap" }}>
          <div className="grow">
            <div className="title">Password</div>
            <div className="small muted">Changing it signs you out on your other devices.</div>
          </div>
          {!pwOpen && <button className="btn small" onClick={() => { setPwOpen(true); setPwMsg(null); }}>Change password</button>}
          {pwOpen && (
            <form onSubmit={changePassword} noValidate style={{ flexBasis: "100%", maxWidth: 360, marginTop: 10 }}>
              <div className="field">
                <label htmlFor="pw-cur">Current password</label>
                <input id="pw-cur" type="password" autoComplete="current-password" value={cur} onChange={(e) => setCur(e.target.value)} />
              </div>
              <div className="field">
                <label htmlFor="pw-new">New password</label>
                <input id="pw-new" type="password" autoComplete="new-password" minLength={8} value={next} onChange={(e) => setNext(e.target.value)} aria-describedby="pw-new-help" />
                <span id="pw-new-help" className="small muted">At least 8 characters.</span>
              </div>
              <div className="field">
                <label htmlFor="pw-again">Confirm new password</label>
                <input id="pw-again" type="password" autoComplete="new-password" value={again} onChange={(e) => setAgain(e.target.value)} />
              </div>
              <div className="row">
                <button type="button" className="btn" onClick={() => { setPwOpen(false); setPwMsg(null); }}>Cancel</button>
                <button type="submit" className="btn primary" disabled={pwBusy || !cur || next.length < 8 || !again}>
                  {pwBusy ? "Saving…" : "Update password"}
                </button>
              </div>
            </form>
          )}
          <div style={{ flexBasis: "100%" }}><Notice msg={pwMsg} /></div>
        </div>

        <div className="list-item" style={{ flexWrap: "wrap" }}>
          <div className="grow">
            <div className="row" style={{ gap: 8 }}>
              <span className="title">{bio}</span>
              <span className="badge">
                <span className={`dot ${on ? "good" : "neutral"}`} aria-hidden>{on ? "✓" : "–"}</span>
                {on ? "On" : "Off"}
              </span>
            </div>
            <div className="small muted">
              Sign in with your face or fingerprint instead of typing your password. Your biometric data never leaves your
              device; SpendWise only stores a public key.
            </div>
            {supported === false && (
              <div className="small muted" style={{ marginTop: 4 }}>
                This browser or device doesn&apos;t offer Face ID / Touch ID sign-in. Try Safari or Chrome on an iPhone, iPad or Mac.
              </div>
            )}
          </div>
          {supported && (
            <button className="btn small primary" disabled={pkBusy} onClick={enable}>
              {pkBusy ? "Waiting…" : on ? "Add this device" : `Enable ${bio}`}
            </button>
          )}
          {on && (
            <ul className="passkeys">
              {keys!.map((k) => (
                <li key={k.credential_id}>
                  <span>
                    {k.label}
                    <span className="small muted"> · added {relative(k.created_at, me.now)}{k.last_used_at ? ` · last used ${relative(k.last_used_at, me.now)}` : ""}</span>
                  </span>
                  <button className="link-btn small" disabled={pkBusy} onClick={() => remove(k)}>Remove</button>
                </li>
              ))}
            </ul>
          )}
          <div style={{ flexBasis: "100%" }}><Notice msg={pkMsg} /></div>
        </div>

        <div className="list-item" style={{ flexWrap: "wrap" }}>
          <div className="grow">
            <div className="title">Sessions</div>
            <div className="small muted">Sign out here, or on every device where you&apos;re signed in.</div>
          </div>
          <div className="row">
            <button className="btn small" onClick={() => onSignOut(false)}>Sign out</button>
            <button className="btn small" onClick={() => onSignOut(true)}>Sign out everywhere</button>
          </div>
        </div>
      </div>
    </section>
  );
}

export function DeleteAccountSection() {
  const { bumpData } = useApp();
  const [scope, setScope] = useState<"financial_data" | "account" | null>(null);
  const [confirm, setConfirm] = useState("");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  function open(s: "financial_data" | "account") {
    setScope(s);
    setConfirm("");
    setPassword("");
    setError(null);
  }

  async function go() {
    if (!scope) return;
    setBusy(true);
    setError(null);
    try {
      const r = await api<{ retention_notice: string }>("/api/account/delete", {
        method: "POST",
        body: { scope, confirm, ...(scope === "account" ? { password } : {}) },
      });
      setResult(r.retention_notice);
      if (scope === "account") {
        // Full navigation so no signed-in state survives; the sign-in page confirms the deletion.
        window.location.replace("/login?deleted=1");
        return;
      } else {
        bumpData();
        setScope(null);
      }
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  const ready = confirm === "DELETE" && (scope !== "account" || password.length > 0);

  return (
    <section className="card danger-zone" aria-labelledby="del-h">
      <h2 id="del-h">Delete data or account</h2>
      <div className="sub">Remove what SpendWise has stored about your finances, or close your account for good.</div>
      {result && (
        <div className="banner good" role="status">
          <span className="dot good" aria-hidden>✓</span>
          <div className="body"><b>Deletion complete.</b> {result}</div>
        </div>
      )}
      <div className="list">
        <div className="list-item">
          <div className="grow">
            <div className="title">Delete my financial data</div>
            <div className="small muted">Disconnects every bank and deletes transactions, subscriptions, reports and notifications. You stay signed up.</div>
          </div>
          <button className="btn small danger" onClick={() => open("financial_data")}>Delete data</button>
        </div>
        <div className="list-item">
          <div className="grow">
            <div className="title">Delete my account</div>
            <div className="small muted">Everything above, plus your profile, password and Face ID / Touch ID sign-in. This can&apos;t be undone.</div>
          </div>
          <button className="btn small danger" onClick={() => open("account")}>Delete account</button>
        </div>
      </div>
      {scope && (
        <div className="card" style={{ marginTop: 14, background: "var(--surface-2)" }} role="group" aria-label="Confirm deletion">
          <p><b>{scope === "account" ? "Delete your SpendWise account?" : "Delete your financial data?"}</b></p>
          <p className="small muted">
            We keep a minimal security log (event names and times, no financial data) for up to 12 months, then delete it.
          </p>
          {scope === "account" && (
            <div className="field" style={{ maxWidth: 300 }}>
              <label htmlFor="del-pw">Your password</label>
              <input id="del-pw" type="password" autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)} />
            </div>
          )}
          <div className="field" style={{ maxWidth: 300 }}>
            <label htmlFor="confirm-del">Type DELETE to confirm</label>
            <input id="confirm-del" type="text" autoComplete="off" value={confirm} onChange={(e) => setConfirm(e.target.value)} />
          </div>
          {error && <p className="error-text" role="alert">{error}</p>}
          <div className="row">
            <button className="btn" onClick={() => setScope(null)}>Cancel</button>
            <button className="btn danger" disabled={!ready || busy} onClick={go}>
              {busy ? "Deleting…" : scope === "account" ? "Delete account permanently" : "Delete financial data"}
            </button>
          </div>
        </div>
      )}
    </section>
  );
}
