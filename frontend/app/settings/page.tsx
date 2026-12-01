"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import { DeleteAccountSection, ProfileSection, SecuritySection } from "@/components/AccountSettings";
import LinkFlow from "@/components/LinkFlow";
import { useApp } from "@/components/Shell";
import { api, type Connection, type Health, type Prefs } from "@/lib/api";
import { dateTime, hourLabel, relative } from "@/lib/format";

const STATUS: Record<Connection["status"], { dot: string; icon: string; label: string }> = {
  active: { dot: "good", icon: "✓", label: "Connected" },
  syncing: { dot: "info", icon: "↻", label: "Syncing" },
  error: { dot: "critical", icon: "!", label: "Error" },
  reauth_required: { dot: "critical", icon: "!", label: "Needs reconnect" },
  disconnected: { dot: "neutral", icon: "–", label: "Disconnected" },
};

export default function SettingsPage() {
  const router = useRouter();
  const { me, refreshMe, bumpData } = useApp();
  const [conns, setConns] = useState<Connection[] | null>(null);
  const [health, setHealth] = useState<Health | null>(null);
  const [prefs, setPrefs] = useState<Prefs | null>(null);
  const [zones, setZones] = useState<string[]>([]);
  const [linkOpen, setLinkOpen] = useState(false);
  const [reconnect, setReconnect] = useState<Connection | null>(null);
  const [disconnecting, setDisconnecting] = useState<Connection | null>(null);
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);
  const [busy, setBusy] = useState<string | null>(null);

  const load = useCallback(async () => {
    const [c, p] = await Promise.all([
      api<{ connections: Connection[]; health: Health }>("/api/connections"),
      api<Prefs>("/api/preferences"),
    ]);
    setConns(c.connections);
    setHealth(c.health);
    setPrefs(p);
    return c.connections;
  }, []);

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- initial fetch
    load()
      .then((cs) => {
        // Deep link from a banner: /settings?reconnect=<connection_id>
        const id = new URLSearchParams(window.location.search).get("reconnect");
        const target = id ? cs.find((c) => c.connection_id === id) : undefined;
        if (target && (target.status === "reauth_required" || target.status === "error")) setReconnect(target);
      })
      .catch((e) => setMsg({ ok: false, text: (e as Error).message }));
    api<string[]>("/api/timezones").then(setZones).catch(() => {});
  }, [load]);

  async function savePrefs(patch: Partial<Prefs>) {
    if (!prefs) return;
    setPrefs({ ...prefs, ...patch });
    try {
      setPrefs(await api<Prefs>("/api/preferences", { method: "PUT", body: patch }));
      setMsg({ ok: true, text: "Saved." });
      if (patch.time_zone) await refreshMe();
      bumpData();
    } catch (e) {
      setMsg({ ok: false, text: (e as Error).message });
      void load();
    }
  }

  async function requestPush() {
    let result: NotificationPermission = "denied";
    if (typeof Notification !== "undefined") {
      try {
        result = await Notification.requestPermission();
      } catch {
        /* unsupported */
      }
    }
    await savePrefs({ push_permission: result });
  }

  async function syncNow(c: Connection) {
    setBusy(c.connection_id);
    try {
      const r = await api<{ ok: boolean; added?: number; error?: string }>(`/api/connections/${c.connection_id}/sync`, { method: "POST" });
      setMsg(r.ok ? { ok: true, text: `${c.institution} is up to date (${r.added ?? 0} new).` } : { ok: false, text: `${c.institution}: ${r.error}` });
      await load();
      bumpData();
    } catch (e) {
      setMsg({ ok: false, text: (e as Error).message });
    } finally {
      setBusy(null);
    }
  }

  async function doDisconnect(c: Connection, deleteData: boolean) {
    setBusy(c.connection_id);
    try {
      await api(`/api/connections/${c.connection_id}/disconnect`, { method: "POST", body: { delete_data: deleteData } });
      setMsg({ ok: true, text: `${c.institution} disconnected. SpendWise can no longer access it${deleteData ? ", and its data was deleted" : ""}.` });
      setDisconnecting(null);
      await load();
      bumpData();
    } catch (e) {
      setMsg({ ok: false, text: (e as Error).message });
    } finally {
      setBusy(null);
    }
  }

  async function signOut(all: boolean) {
    await api(all ? "/api/auth/logout-all" : "/api/auth/logout", { method: "POST", redirectOn401: false }).catch(() => {});
    await refreshMe();
    router.replace("/login");
  }

  if (!conns || !prefs || !me) return <p className="loading">Loading…</p>;
  const tz = me.time_zone;
  const visible = conns.filter((c) => c.status !== "disconnected");
  const past = conns.filter((c) => c.status === "disconnected");
  const pushSupported = typeof Notification !== "undefined";

  return (
    <>
      <div className="page-head">
        <h1>Settings</h1>
      </div>
      {msg && (
        <div className={`banner ${msg.ok ? "good" : "critical"}`} role={msg.ok ? "status" : "alert"}>
          <span className={`dot ${msg.ok ? "good" : "critical"}`} aria-hidden>{msg.ok ? "✓" : "!"}</span>
          <div className="body">{msg.text}</div>
          <button className="link-btn small" onClick={() => setMsg(null)} aria-label="Dismiss message">Dismiss</button>
        </div>
      )}

      <div className="stack">
        <ProfileSection />
        <SecuritySection onSignOut={signOut} />

        <section className="card" aria-labelledby="acc-h">
          <div className="card-head">
            <div>
              <h2 id="acc-h">Connected accounts</h2>
              <div className="sub">
                {health?.oldest_successful_sync ? `Last updated ${relative(health.oldest_successful_sync, me.now)}. ` : ""}
                SpendWise has read-only access and checks for new transactions every few hours.
              </div>
            </div>
            <div className="row">
              <Link className="btn" href="/upload">Upload statement</Link>
              <button className="btn primary" onClick={() => setLinkOpen(true)}>+ Connect account</button>
            </div>
          </div>
          {visible.length === 0 && <p className="empty">No accounts connected.</p>}
          <div className="list">
            {visible.map((c) => {
              const s = STATUS[c.status];
              const uploaded = c.provider === "upload";
              return (
                <div key={c.connection_id} className="list-item" style={{ flexWrap: "wrap" }}>
                  <div className="grow">
                    <div className="row" style={{ gap: 8 }}>
                      <span className="title">{c.institution}</span>
                      {uploaded ? (
                        <span className="badge"><span className="dot neutral" aria-hidden>↑</span>Uploaded statements</span>
                      ) : (
                        <span className="badge"><span className={`dot ${s.dot}`} aria-hidden>{s.icon}</span>{s.label}</span>
                      )}
                    </div>
                    {uploaded ? (
                      <div className="small muted">
                        {c.accounts[0]?.account_type === "credit" ? "Credit card" : "Checking or savings"} · last upload {dateTime(c.last_sync, tz)}
                        {c.history_start && ` · history from ${c.history_start}`}
                      </div>
                    ) : (
                      <>
                        <div className="small muted">{c.accounts.map((a) => `${a.name} ••${a.mask}`).join(" · ")}</div>
                        <div className="small muted">
                          Last successful update: {dateTime(c.last_sync, tz)}
                          {c.history_start && ` · history from ${c.history_start}`}
                        </div>
                      </>
                    )}
                    {c.error_message && <div className="error-text">{c.error_message}</div>}
                  </div>
                  <div className="row">
                    {(c.status === "reauth_required" || c.status === "error") && (
                      <button className="btn small primary" onClick={() => setReconnect(c)}>Reconnect</button>
                    )}
                    {uploaded ? (
                      <Link className="btn small" href={`/upload?account=${encodeURIComponent(c.accounts[0]?.account_id ?? "")}`}>Upload newer statement</Link>
                    ) : c.status !== "reauth_required" && (
                      <button className="btn small" disabled={busy === c.connection_id} onClick={() => syncNow(c)}>
                        {busy === c.connection_id ? "Syncing…" : "Sync now"}
                      </button>
                    )}
                    <button className="btn small danger" onClick={() => setDisconnecting(c)}>{uploaded ? "Remove" : "Disconnect"}</button>
                  </div>
                </div>
              );
            })}
          </div>
          {past.length > 0 && (
            <p className="small muted" style={{ marginTop: 10 }}>
              Disconnected (history kept until you delete it): {past.map((c) => c.institution).join(", ")}
            </p>
          )}
        </section>

        <section className="card" aria-labelledby="notif-h">
          <h2 id="notif-h">Notifications</h2>
          <div className="sub">Everything also appears in your Inbox.</div>
          <div className="stack" style={{ gap: 14 }}>
            <label className="check">
              <input type="checkbox" checked={prefs.charge_alert_enabled} onChange={(e) => savePrefs({ charge_alert_enabled: e.target.checked })} />
              <span>
                Upcoming-charge reminders
                <div className="small muted">3 days before a recurring charge we&apos;re confident about.</div>
              </span>
            </label>
            <div className="field" style={{ marginLeft: 24, maxWidth: 260 }}>
              <label htmlFor="hour">Reminder time</label>
              <select id="hour" value={prefs.alert_hour} disabled={!prefs.charge_alert_enabled} onChange={(e) => savePrefs({ alert_hour: Number(e.target.value) })}>
                {Array.from({ length: 24 }, (_, h) => <option key={h} value={h}>{hourLabel(h)}</option>)}
              </select>
            </div>
            <label className="check">
              <input type="checkbox" checked={prefs.summary_enabled} onChange={(e) => savePrefs({ summary_enabled: e.target.checked })} />
              <span>
                Weekly summary
                <div className="small muted">Sundays at 6 PM in your time zone.</div>
              </span>
            </label>
            <fieldset style={{ border: 0, padding: 0, margin: 0 }}>
              <legend className="small" style={{ color: "var(--text-secondary)", marginBottom: 6 }}>On your lock screen</legend>
              <label className="check" style={{ display: "flex", marginBottom: 6 }}>
                <input type="radio" name="privacy" checked={prefs.privacy_setting === "hide_details"} onChange={() => savePrefs({ privacy_setting: "hide_details" })} />
                Hide amounts and merchants (recommended)
              </label>
              <label className="check" style={{ display: "flex" }}>
                <input type="radio" name="privacy" checked={prefs.privacy_setting === "show_details"} onChange={() => savePrefs({ privacy_setting: "show_details" })} />
                Show details
              </label>
            </fieldset>
            <div>
              <div className="small" style={{ color: "var(--text-secondary)" }}>Push notifications in this browser</div>
              <div className="row" style={{ marginTop: 4 }}>
                <span className="badge">
                  <span className={`dot ${prefs.push_permission === "granted" ? "good" : prefs.push_permission === "denied" ? "critical" : "neutral"}`} aria-hidden>
                    {prefs.push_permission === "granted" ? "✓" : prefs.push_permission === "denied" ? "✕" : "–"}
                  </span>
                  {prefs.push_permission === "granted" ? "Allowed" : prefs.push_permission === "denied" ? "Blocked" : "Not asked yet"}
                </span>
                {prefs.push_permission !== "granted" && pushSupported && (
                  <button className="btn small" onClick={requestPush}>Allow notifications</button>
                )}
              </div>
              {prefs.push_permission === "denied" && (
                <p className="small muted" style={{ marginTop: 6 }}>
                  Your browser is blocking notifications. To turn them on, allow notifications for this site in your browser&apos;s
                  site settings, then click “Allow notifications”. Your Inbox keeps working either way.
                </p>
              )}
            </div>
          </div>
        </section>

        <section className="card" aria-labelledby="tz-h">
          <h2 id="tz-h">Time zone</h2>
          <div className="sub">Summaries and reminders follow this time zone, even when you travel, until you change it.</div>
          <div className="field" style={{ maxWidth: 360 }}>
            <label htmlFor="tz">Time zone</label>
            <select id="tz" value={tz} onChange={(e) => savePrefs({ time_zone: e.target.value })}>
              {(zones.includes(tz) ? zones : [tz, ...zones]).map((z) => <option key={z} value={z}>{z.replace(/_/g, " ")}</option>)}
            </select>
          </div>
        </section>

        <DeleteAccountSection />
      </div>

      {linkOpen && (
        <LinkFlow
          open
          onClose={() => setLinkOpen(false)}
          onLinked={async (r) => {
            setLinkOpen(false);
            setMsg({ ok: true, text: `${r.connection.institution} connected · ${r.sync.added ?? 0} transactions imported.` });
            await load();
            bumpData();
          }}
        />
      )}
      {reconnect && (
        <LinkFlow
          open
          reconnect={{ connection_id: reconnect.connection_id, institution_id: reconnect.institution_id, institution: reconnect.institution, provider: reconnect.provider }}
          onClose={() => setReconnect(null)}
          onLinked={async (r) => {
            setReconnect(null);
            setMsg({ ok: true, text: `${r.connection.institution} reconnected. No history was duplicated.` });
            await load();
            bumpData();
          }}
        />
      )}
      {disconnecting && (
        <DisconnectDialog
          c={disconnecting}
          busy={busy === disconnecting.connection_id}
          onCancel={() => setDisconnecting(null)}
          onConfirm={(del) => doDisconnect(disconnecting, del)}
        />
      )}
    </>
  );
}

function DisconnectDialog({ c, busy, onCancel, onConfirm }: { c: Connection; busy: boolean; onCancel: () => void; onConfirm: (deleteData: boolean) => void }) {
  const [del, setDel] = useState(false);
  return (
    <div className="modal-backdrop" role="presentation" onClick={(e) => e.target === e.currentTarget && onCancel()}>
      <div className="modal" role="dialog" aria-modal="true" aria-labelledby="dc-title">
        <div className="modal-head"><b id="dc-title">{c.provider === "upload" ? "Remove" : "Disconnect"} {c.institution}?</b></div>
        <div className="modal-body">
          {c.provider === "upload" ? (
            <p>You won&apos;t be able to upload more statements to this account.</p>
          ) : (
            <p>SpendWise will revoke its access and stop importing new transactions from {c.accounts.map((a) => a.name).join(", ")}.</p>
          )}
          <label className="check">
            <input type="checkbox" checked={del} onChange={(e) => setDel(e.target.checked)} />
            Also delete this account&apos;s transactions from SpendWise
          </label>
          <p className="small muted" style={{ marginTop: 8 }}>
            {del ? "Its spending will disappear from your spending and summaries." : "Past transactions stay visible but won't update."}
          </p>
        </div>
        <div className="modal-foot">
          <button className="btn" onClick={onCancel}>Cancel</button>
          <button className="btn danger" disabled={busy} onClick={() => onConfirm(del)}>{busy ? "Working…" : c.provider === "upload" ? "Remove" : "Disconnect"}</button>
        </div>
      </div>
    </div>
  );
}
