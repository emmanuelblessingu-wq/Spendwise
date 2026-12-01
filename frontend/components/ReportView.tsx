"use client";

import Link from "next/link";
import type { Report } from "@/lib/api";
import { day, dayWithWeekday, FREQ_LABEL, money } from "@/lib/format";

export const COMPLETENESS: Record<Report["data_completeness"], { dot: string; icon: string; label: string; help: string }> = {
  complete: { dot: "good", icon: "✓", label: "Complete data", help: "All connected accounts were up to date." },
  partial: { dot: "warning", icon: "!", label: "Incomplete data", help: "Some accounts were delayed or not syncing, so the real total may be higher." },
  unavailable: { dot: "critical", icon: "✕", label: "No data available", help: "Your accounts didn't sync, so we're not showing totals rather than guess." },
};

export function periodLabel(r: Report): string {
  return `${day(r.dates.start, { weekday: "short", month: "short", day: "numeric" })} – ${day(r.dates.end, { weekday: "short", month: "short", day: "numeric" })}, 6 PM`;
}

export default function ReportView({ r }: { r: Report }) {
  const c = COMPLETENESS[r.data_completeness];
  const diff = r.total !== null && r.previous_total !== null ? r.total - r.previous_total : null;
  return (
    <div className="stack">
      <div className="page-head" style={{ marginBottom: 0 }}>
        <div>
          <div className="small muted"><Link href="/insights">← Insights</Link></div>
          <h1>Week of {day(r.dates.start, { month: "long", day: "numeric" })}</h1>
          <div className="sub">{periodLabel(r)} · {r.period}</div>
        </div>
        <span className="badge">
          <span className={`dot ${c.dot}`} aria-hidden>{c.icon}</span>
          {c.label}
        </span>
      </div>

      {r.data_completeness !== "complete" && (
        <div className={`banner ${r.data_completeness === "unavailable" ? "critical" : ""}`} role="status">
          <span className={`dot ${c.dot}`} aria-hidden>{c.icon}</span>
          <div className="body">
            {c.help}
            {r.data_problems.length > 0 && (
              <ul>{r.data_problems.map((p) => <li key={p.connection_id + p.kind}>{p.institution}: {p.message}</li>)}</ul>
            )}
            <Link href="/settings">Check connections</Link>
          </div>
        </div>
      )}

      <div className="grid tiles" style={{ marginBottom: 0 }}>
        <div className="card tile">
          <div className="label">Spent this week</div>
          <div className="value">{r.total === null ? "–" : money(r.total)}</div>
          <div className="note">
            {r.total === null ? "Not available" : r.data_completeness === "partial" ? "At least this much (incomplete data)" : r.refunds ? `After ${money(r.refunds)} in refunds` : "All connected accounts"}
          </div>
        </div>
        <div className="card tile">
          <div className="label">Week before</div>
          <div className="value">{r.previous_total === null ? "–" : money(r.previous_total)}</div>
          <div className="note">
            {diff === null ? "" : Math.abs(diff) < 1 ? "About the same" : <><span aria-hidden>{diff > 0 ? "▲" : "▼"}</span> {money(Math.abs(diff))} {diff > 0 ? "more" : "less"} this week</>}
          </div>
        </div>
      </div>

      {r.total !== null && (
        <div className="grid halves">
          <section className="card" aria-labelledby="top-h">
            <h2 id="top-h">Top categories</h2>
            {r.top_categories.length ? (
              <table>
                <tbody>
                  {r.top_categories.map((t, i) => (
                    <tr key={t.category}><td className="muted" style={{ width: 24 }}>{i + 1}</td><td>{t.category}</td><td className="num">{money(t.amount)}</td></tr>
                  ))}
                </tbody>
              </table>
            ) : (
              <p className="empty">No spending this week.</p>
            )}
          </section>
          <section className="card" aria-labelledby="ins-h">
            <h2 id="ins-h">What stood out</h2>
            {r.insights.length ? (
              <ul style={{ margin: "6px 0 0", paddingLeft: 18 }}>{r.insights.map((i) => <li key={i} style={{ marginBottom: 6 }}>{i}</li>)}</ul>
            ) : (
              <p className="empty">Not enough data for insights this week.</p>
            )}
          </section>
        </div>
      )}

      {r.recommendations.length > 0 && (
        <section className="card" aria-labelledby="rec-h">
          <h2 id="rec-h">Subscriptions worth a look</h2>
          <div className="sub">We can see what you pay, not how much you use it.</div>
          <div className="list">
            {r.recommendations.map((x) => (
              <div key={x.recurring_id} className="list-item">
                <div className="grow">
                  <div className="title">{x.merchant}</div>
                  <div className="small muted">{x.reason}</div>
                </div>
                <div className="num">
                  {money(x.predicted_amount)} {FREQ_LABEL[x.frequency]}
                  <div className="small muted">≈ {money(x.annual_cost, 0)}/yr (estimate)</div>
                </div>
              </div>
            ))}
          </div>
          <Link href="/subscriptions" className="small">Review subscriptions →</Link>
        </section>
      )}

      {r.upcoming.length > 0 && (
        <section className="card" aria-labelledby="upc-h">
          <h2 id="upc-h">Coming up next week</h2>
          <div className="list">
            {r.upcoming.map((u) => (
              <div key={u.merchant + u.date} className="list-item">
                <div className="grow">{u.merchant}<div className="small muted">{dayWithWeekday(u.date)}</div></div>
                <div className="num">~{money(u.amount)}</div>
              </div>
            ))}
          </div>
        </section>
      )}
    </div>
  );
}
