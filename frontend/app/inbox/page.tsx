"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { useApp } from "@/components/Shell";
import { api, type InboxItem, type ScheduledItem } from "@/lib/api";
import { dateTime } from "@/lib/format";

const TYPE: Record<string, { label: string; dot: string; icon: string }> = {
  charge_alert: { label: "Upcoming charge", dot: "info", icon: "$" },
  upcoming_notice: { label: "Upcoming charge", dot: "info", icon: "$" },
  confirm_recurring: { label: "Please confirm", dot: "warning", icon: "?" },
  weekly_summary: { label: "Weekly summary", dot: "good", icon: "✓" },
  sync_problem: { label: "Connection problem", dot: "critical", icon: "!" },
};

const DELIVERY: Record<string, string> = {
  delivered: "Sent as a push notification",
  in_app_only: "In-app only",
  failed: "Push failed; shown here",
};

export default function InboxPage() {
  const { me, dataVersion, refreshUnread } = useApp();
  const [inbox, setInbox] = useState<InboxItem[] | null>(null);
  const [sched, setSched] = useState<ScheduledItem[]>([]);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      const r = await api<{ inbox: InboxItem[]; scheduled: ScheduledItem[] }>("/api/notifications");
      setInbox(r.inbox);
      setSched(r.scheduled);
    } catch (e) {
      setError((e as Error).message);
    }
  }, []);

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- initial fetch
    void load();
  }, [load, dataVersion]);

  async function read(id: string) {
    await api(`/api/notifications/${id}/read`, { method: "POST" }).catch(() => {});
    setInbox((x) => x?.map((e) => (e.event_id === id ? { ...e, read: true } : e)) ?? null);
    void refreshUnread();
  }

  async function readAll() {
    await api("/api/notifications/read-all", { method: "POST" }).catch(() => {});
    setInbox((x) => x?.map((e) => ({ ...e, read: true })) ?? null);
    void refreshUnread();
  }

  const tz = me?.time_zone;
  if (error) return <p className="error-text" role="alert">{error}</p>;
  if (!inbox) return <p className="loading">Loading…</p>;
  const unread = inbox.filter((e) => !e.read).length;

  return (
    <>
      <div className="page-head">
        <div>
          <h1>Inbox</h1>
          <div className="sub">Every reminder and summary lands here, even if push notifications are off.</div>
        </div>
        {unread > 0 && <button className="btn" onClick={readAll}>Mark all as read</button>}
      </div>
      <div className="grid two">
        <section className="card" aria-labelledby="inbox-h">
          <h2 id="inbox-h" className="sr-only">Notifications</h2>
          {inbox.length === 0 ? (
            <p className="empty">Nothing yet. Reminders arrive 3 days before predicted charges, and summaries on Sundays at 6 PM.</p>
          ) : (
            <div className="list">
              {inbox.map((e) => {
                const t = TYPE[e.event_type] ?? { label: e.event_type, dot: "neutral", icon: "•" };
                return (
                  <article key={e.event_id} className={`list-item${e.read ? "" : " unread"}`}>
                    <span className={`dot ${t.dot}`} aria-hidden style={{ marginTop: 2 }}>{t.icon}</span>
                    <div className="grow">
                      <div className="small muted">
                        {t.label} · {dateTime(e.delivered_at ?? e.scheduled_time, tz)}
                        {!e.read && <span className="sr-only"> (unread)</span>}
                      </div>
                      <div className="title">{e.title}</div>
                      {e.body && <p className="small" style={{ margin: "2px 0 4px", color: "var(--text-secondary)" }}>{e.body}</p>}
                      <div className="row small">
                        {e.event_type === "weekly_summary" && e.report_id && (
                          <Link href={`/reports/${e.report_id}`} onClick={() => read(e.event_id)}>Open summary →</Link>
                        )}
                        {(e.event_type === "confirm_recurring" || e.event_type === "charge_alert" || e.event_type === "upcoming_notice") && (
                          <Link href="/subscriptions" onClick={() => read(e.event_id)}>Manage subscriptions →</Link>
                        )}
                        {e.event_type === "sync_problem" && (
                          <Link href="/settings" onClick={() => read(e.event_id)}>Fix connection →</Link>
                        )}
                        <span className="muted">{DELIVERY[e.delivery_status] ?? e.delivery_status}</span>
                        {!e.read && <button className="link-btn" onClick={() => read(e.event_id)}>Mark read</button>}
                      </div>
                    </div>
                  </article>
                );
              })}
            </div>
          )}
        </section>

        <section className="card" aria-labelledby="sched-h">
          <h2 id="sched-h">Scheduled</h2>
          <div className="sub">What&apos;s queued, and exactly what your lock screen would show.</div>
          {sched.length === 0 ? (
            <p className="empty">Nothing scheduled. Check notification settings.</p>
          ) : (
            <div className="stack" style={{ gap: 10 }}>
              {sched.slice(0, 8).map((s) => (
                <div key={s.event_id}>
                  <div className="small muted">{dateTime(s.scheduled_time, tz)} · {TYPE[s.event_type]?.label ?? s.event_type}</div>
                  <div className="small" style={{ margin: "2px 0 4px" }}>{s.title}</div>
                  <div className="lockscreen" aria-label="Lock-screen preview">
                    <div className="app">Lock screen</div>
                    <div style={{ fontWeight: 600 }}>{s.push_title || "SpendWise"}</div>
                    <div className="muted">{s.push_body || "Your weekly summary is ready."}</div>
                  </div>
                </div>
              ))}
              {sched.length > 8 && <div className="small muted">+{sched.length - 8} more</div>}
            </div>
          )}
          <p className="small muted" style={{ marginTop: 12 }}>
            Change what lock screens show in <Link href="/settings">Settings</Link>.
          </p>
        </section>
      </div>
    </>
  );
}
