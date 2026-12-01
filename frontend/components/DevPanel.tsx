"use client";

import { useCallback, useEffect, useState } from "react";
import { api, type DevState } from "@/lib/api";
import { dateTime } from "@/lib/format";
import { useApp } from "./Shell";

// Phase 1 demo tools: a simulated clock to show 3-day alerts and Sunday 6 PM summaries without waiting.
export default function DevPanel() {
  const { me, bumpData } = useApp();
  const [state, setState] = useState<DevState | null>(null);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      setState(await api<DevState>("/api/dev/state", { redirectOn401: false }));
    } catch {
      setState(null);
    }
  }, []);

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- initial load
    void load();
  }, [load]);

  async function act(label: string, fn: () => Promise<unknown>) {
    setBusy(true);
    setMsg(null);
    try {
      const r = (await fn()) as { notifications_processed?: number } | null;
      setMsg(`${label}: done${r && typeof r.notifications_processed === "number" ? ` (${r.notifications_processed} notification(s) processed)` : ""}`);
      await load();
      bumpData();
    } catch (e) {
      setMsg(`${label}: ${(e as Error).message}`);
    } finally {
      setBusy(false);
    }
  }

  const tz = me?.time_zone;
  return (
    <details className="devpanel">
      <summary>
        <span aria-hidden>🧪</span> Demo tools
        <span className="muted small clock" style={{ marginLeft: "auto", fontWeight: 400 }}>
          {state ? dateTime(state.now, tz) : ""}
        </span>
      </summary>
      <div className="content">
        <div className="small muted">
          Prototype only. Simulated clock: <b>{state ? new Date(state.now).toLocaleString("en-US", { timeZone: tz, weekday: "short", month: "short", day: "numeric", hour: "numeric", minute: "2-digit" }) : "…"}</b> ({tz})
        </div>
        <div className="btns">
          <button className="btn small" disabled={busy} onClick={() => act("Background jobs", () => api("/api/dev/run-jobs", { method: "POST" }))}>Run background jobs</button>
          <button className="btn small" disabled={busy} onClick={() => act("Next charge alert", () => api("/api/dev/jump-to-next?kind=charge_alert", { method: "POST" }))}>Jump to next charge alert</button>
          <button className="btn small" disabled={busy} onClick={() => act("Sunday 6 PM", () => api("/api/dev/jump-to-next?kind=weekly_summary", { method: "POST" }))}>Jump to Sunday 6 PM summary</button>
          <button className="btn small" disabled={busy} onClick={() => act("Last week's summary", () => api("/api/dev/sample-report", { method: "POST" }))}>Build last week&apos;s summary</button>
          <button className="btn small" disabled={busy} onClick={() => act("+1 day", () => api("/api/dev/clock", { method: "POST", body: { advance_hours: 24 } }))}>+1 day</button>
          <button className="btn small" disabled={busy} onClick={() => act("Clock reset", () => api("/api/dev/clock", { method: "POST", body: { reset: true } }))}>Reset clock</button>
        </div>
        {msg && <div className="small" role="status">{msg}</div>}
        <div>
          <div className="small" style={{ fontWeight: 600, marginBottom: 4 }}>Simulated push outbox (what a lock screen shows)</div>
          {state && state.push_outbox.length > 0 ? (
            <div className="stack" style={{ gap: 6 }}>
              {[...state.push_outbox].reverse().slice(0, 6).map((m, i) => (
                <div key={i} className="outbox">
                  <div style={{ fontWeight: 600 }}>{m.title}</div>
                  <div className="muted">{m.body}</div>
                </div>
              ))}
            </div>
          ) : (
            <div className="small muted">Nothing sent yet. Push only goes out if you allowed notifications; everything always appears in the Inbox.</div>
          )}
        </div>
      </div>
    </details>
  );
}
