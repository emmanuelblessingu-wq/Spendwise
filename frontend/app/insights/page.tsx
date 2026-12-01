"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { COMPLETENESS, periodLabel } from "@/components/ReportView";
import { useApp } from "@/components/Shell";
import { api, type Insight, type Prefs, type Report } from "@/lib/api";
import { money } from "@/lib/format";

const TONE: Record<Insight["tone"], { icon: string; label: string }> = {
  attention: { icon: "!", label: "Needs attention" },
  positive: { icon: "✓", label: "Good news" },
  neutral: { icon: "i", label: "Good to know" },
};

export default function InsightsPage() {
  const { me, dataVersion } = useApp();
  const [insights, setInsights] = useState<Insight[] | null>(null);
  const [reports, setReports] = useState<Report[] | null>(null);
  const [prefs, setPrefs] = useState<Prefs | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    Promise.all([api<Insight[]>("/api/insights?limit=10"), api<Report[]>("/api/reports"), api<Prefs>("/api/preferences")])
      .then(([i, r, p]) => {
        setInsights(i);
        setReports(r);
        setPrefs(p);
      })
      .catch((e) => setError((e as Error).message));
  }, [dataVersion]);

  if (error) return <p className="error-text" role="alert">{error}</p>;
  if (!insights || !reports) return <p className="loading">Loading…</p>;

  return (
    <>
      <div className="page-head">
        <div>
          <h1>Insights</h1>
          <div className="sub">Worked out from your own transactions. Each one has a single next step.</div>
        </div>
      </div>

      <div className="stack">
        <section className="card" aria-labelledby="now-h">
          <h2 id="now-h">Right now</h2>
          {insights.length === 0 ? (
            <p className="empty">You&apos;re all caught up. Nothing needs your attention.</p>
          ) : (
            <ul className="insight-list">
              {insights.map((i) => (
                <li key={i.key}>
                  <span className={`ins-icon ${i.tone}`} aria-hidden>{TONE[i.tone].icon}</span>
                  <div className="grow">
                    <span className="sr-only">{TONE[i.tone].label}: </span>
                    <div className="title">{i.title}</div>
                    <div className="small">{i.body}</div>
                  </div>
                  <Link className="btn small primary" href={i.action.href}>{i.action.label}</Link>
                </li>
              ))}
            </ul>
          )}
        </section>

        <section className="card" aria-labelledby="weekly-h">
          <h2 id="weekly-h">Weekly summaries</h2>
          <div className="sub">
            Every Sunday at 6 PM ({me?.time_zone.replace(/_/g, " ")}), covering Monday through Sunday.
            {prefs && !prefs.summary_enabled && <> Summaries are currently <b>off</b>. <Link href="/settings">Turn on</Link></>}
          </div>
          {reports.length === 0 ? (
            <p className="empty">Your first summary arrives this Sunday at 6 PM.</p>
          ) : (
            <div className="list">
              {reports.map((r) => {
                const c = COMPLETENESS[r.data_completeness];
                return (
                  <Link key={r.report_id} href={`/reports/${r.report_id}`} className="list-item" style={{ color: "inherit", textDecoration: "none" }}>
                    <div className="grow">
                      <div className="title">{periodLabel(r)}</div>
                      <div className="small muted">{r.top_categories.map((t) => t.category).join(", ") || "No category data"}</div>
                    </div>
                    <div className="num">
                      <div style={{ fontWeight: 600 }}>{r.total === null ? "–" : money(r.total)}</div>
                      <span className="badge"><span className={`dot ${c.dot}`} aria-hidden>{c.icon}</span>{c.label}</span>
                    </div>
                  </Link>
                );
              })}
            </div>
          )}
        </section>
      </div>
    </>
  );
}
