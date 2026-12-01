"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { api } from "@/lib/api";
import { biometricName, platformAuthAvailable, signInWithPasskey } from "@/lib/passkey";
import { useApp } from "./Shell";

export default function AuthForm({ mode }: { mode: "login" | "register" }) {
  const router = useRouter();
  const { refreshMe } = useApp();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [tz, setTz] = useState("America/New_York");
  const [zones, setZones] = useState<string[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const [bio, setBio] = useState<string | null>(null);
  const [deleted, setDeleted] = useState(false);
  useEffect(() => {
    if (mode !== "login") return;
    // eslint-disable-next-line react-hooks/set-state-in-effect -- read once from the URL on the client
    setDeleted(new URLSearchParams(window.location.search).get("deleted") === "1");
    platformAuthAvailable().then((ok) => setBio(ok ? biometricName() : null));
  }, [mode]);

  async function passkeyLogin() {
    setBusy(true);
    setError(null);
    try {
      await signInWithPasskey();
      await refreshMe();
      router.replace("/");
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }

  useEffect(() => {
    if (mode !== "register") return;
    // eslint-disable-next-line react-hooks/set-state-in-effect -- browser-only default
    setTz(Intl.DateTimeFormat().resolvedOptions().timeZone || "America/New_York");
    api<string[]>("/api/timezones", { redirectOn401: false }).then(setZones).catch(() => setZones([]));
  }, [mode]);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await api(`/api/auth/${mode}`, { method: "POST", body: { email, password, time_zone: tz }, redirectOn401: false });
      await refreshMe();
      router.replace(mode === "register" ? "/onboarding" : "/");
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }

  const zoneOptions = zones.includes(tz) || zones.length === 0 ? zones : [tz, ...zones];

  return (
    <div className="auth-wrap">
      <form className="card auth-card" onSubmit={submit} noValidate>
        <div className="brand" style={{ marginBottom: 18 }}>SpendWise</div>
        <h1>{mode === "login" ? "Sign in" : "Create your account"}</h1>
        <p className="sub" style={{ marginBottom: 18 }}>
          {mode === "login"
            ? "Welcome back."
            : "See where your money goes, get a heads-up before recurring charges, and review subscriptions."}
        </p>
        {deleted && (
          <p className="small" role="status" style={{ color: "var(--good-text)", marginBottom: 14 }}>
            ✓ Your account and its data were deleted.
          </p>
        )}
        <div className="field">
          <label htmlFor="email">Email</label>
          <input id="email" type="email" autoComplete="email" required value={email} onChange={(e) => setEmail(e.target.value)} />
        </div>
        <div className="field">
          <label htmlFor="password">Password</label>
          <input
            id="password"
            type="password"
            autoComplete={mode === "login" ? "current-password" : "new-password"}
            required
            minLength={8}
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            aria-describedby={mode === "register" ? "pw-help" : undefined}
          />
          {mode === "register" && <span id="pw-help" className="small muted">At least 8 characters.</span>}
        </div>
        {mode === "register" && (
          <div className="field">
            <label htmlFor="tz">Time zone</label>
            <select id="tz" value={tz} onChange={(e) => setTz(e.target.value)}>
              {(zoneOptions.length ? zoneOptions : [tz]).map((z) => (
                <option key={z} value={z}>{z.replace(/_/g, " ")}</option>
              ))}
            </select>
            <span className="small muted">Used for Sunday 6 PM summaries and charge reminders.</span>
          </div>
        )}
        {error && <p className="error-text" role="alert">{error}</p>}
        <button className="btn primary block" type="submit" disabled={busy || !email || password.length < (mode === "register" ? 8 : 1)}>
          {busy ? "Please wait…" : mode === "login" ? "Sign in" : "Create account"}
        </button>
        {mode === "login" && bio && (
          <>
            <div className="auth-divider">or</div>
            <button type="button" className="btn block" disabled={busy} onClick={passkeyLogin}>
              Sign in with {bio}
            </button>
            <p className="small muted" style={{ marginTop: 6, textAlign: "center" }}>
              Turn this on in Settings → Sign-in &amp; security.
            </p>
          </>
        )}
        <p className="small muted" style={{ marginTop: 14, textAlign: "center" }}>
          {mode === "login" ? (
            <>New to SpendWise? <Link href="/register">Create an account</Link></>
          ) : (
            <>Already have an account? <Link href="/login">Sign in</Link></>
          )}
        </p>
      </form>
    </div>
  );
}
