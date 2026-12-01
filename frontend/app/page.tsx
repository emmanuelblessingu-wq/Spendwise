"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { useApp } from "@/components/Shell";
import { api, type Dashboard, type Insight, type Recommendation } from "@/lib/api";
import { dayWithWeekday, money, money0, monthLabel } from "@/lib/format";

// Home answers three questions in about two minutes:
//   1. How much have I spent, and is that normal?   2. Where is it going?   3. What should I do next?

function greeting(name: string | null | undefined): string {
  const h = new Date().getHours();
  const part = h < 12 ? "Good morning" : h < 18 ? "Good afternoon" : "Good evening";
  const first = name?.trim().split(/\s+/)[0];
  return first ? `${part}, ${first}` : part;
}

const TONE_ICON: Record<Insight["tone"], string> = { attention: "!", positive: "✓", neutral: "i" };

export default function HomePage() {
  const { me, dataVersion } = useApp();
  const [dash, setDash] = useState<Dashboard | null>(null);
  const [recs, setRecs] = useState<Recommendation[]>([]);
  const [insights, setInsights] = useState<Insight[]>([]);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    Promise.all([
      api<Dashboard>("/api/dashboard"),
      api<{ recommendations: Recommendation[] }>("/api/recurring"),
      api<Insight[]>("/api/insights"),
    ])
      .then(([d, r, i]) => {
        setDash(d);
        setRecs(r.recommendations);
        setInsights(i);
        setError(null);
      })
      .catch((e) => setError((e as Error).message));
  }, [dataVersion]);

  if (error) return <p className="error-text" role="alert">{error}</p>;
  if (!dash || !me) return <p className="loading">Loading…</p>;

  const health = dash.data_health;
  if (!health.has_connections) {
    return (
      <div className="home">
        <h1 className="home-greet">{greeting(me.name)}</h1>
        <section className="card hero-empty">
          <h2>Let&apos;s see where your money goes</h2>
          <p className="sub">Connect a bank or card, or upload a statement. SpendWise does the sorting for you.</p>
          <div className="row" style={{ marginTop: 14 }}>
            <Link className="btn primary" href="/settings">Connect an account</Link>
            <Link className="btn" href="/upload">Upload a statement</Link>
          </div>
        </section>
      </div>
    );
  }

  const diff = dash.total - dash.previous.total;
  const hasCompare = dash.previous.total > 0;
  const calmThreshold = Math.max(25, dash.previous.total * 0.05);
  const pace = !hasCompare ? "none" : Math.abs(diff) < calmThreshold ? "same" : diff > 0 ? "more" : "less";
  const cats = dash.categories.filter((c) => c.net > 0);
  const topCats = cats.slice(0, 4);
  const maxCat = Math.max(...topCats.map((c) => Math.max(c.net, c.previous)), 1);
  const otherTotal = cats.slice(4).reduce((s, c) => s + c.net, 0);
  const upcoming = dash.upcoming.slice(0, 4);
  const incomplete = !health.complete;
  // Don't repeat a subscription that "Worth a look" already shows.
  const shown = new Set(recs.map((r) => r.recurring_id));
  const topInsights = insights.filter((i) => !shown.has(i.action.href.split("review=")[1] ?? "")).slice(0, 3);
  const scaleMax = Math.max(dash.total, dash.previous.total, 1);

  return (
    <div className="home">
      <div className="home-head">
        <div>
          <h1 className="home-greet">{greeting(me.name)}</h1>
          <p className="sub">
            Here&apos;s {monthLabel(dash.month)} so far{dash.is_current ? `, through ${dayWithWeekday(dash.through)}` : ""}.
          </p>
        </div>
      </div>

      {/* 1. How much, and is that normal? */}
      <section className="card hero" aria-labelledby="hero-h">
        <div className="hero-main">
          <div className="label" id="hero-h">Spent this month</div>
          <div className="hero-value">{money0(dash.total)}</div>
          {pace === "none" && <p className="hero-line">This is your first month in SpendWise, so there&apos;s nothing to compare yet.</p>}
          {pace === "same" && <p className="hero-line">About the same as this point last month. Steady.</p>}
          {pace !== "none" && pace !== "same" && (
            <p className="hero-line">
              <span className={`chip ${pace === "less" ? "mint" : "peach"}`}>
                <span aria-hidden>{pace === "less" ? "▼" : "▲"}</span> {money0(Math.abs(diff))} {pace}
              </span>{" "}
              than this point last month ({money0(dash.previous.total)}).
            </p>
          )}
          {incomplete && (
            <p className="small hero-note">
              Some accounts aren&apos;t fully up to date, so this may be missing recent spending. <Link href="/settings">Check accounts</Link>
            </p>
          )}
        </div>
        {hasCompare && (
          <div className="hero-compare" aria-label="This month compared with last month at the same point">
            <div className="cmp-row">
              <span className="cmp-label">This month</span>
              <span className="cmp-track"><span className="cmp-bar now" style={{ width: `${(100 * dash.total) / scaleMax}%` }} /></span>
              <span className="num">{money0(dash.total)}</span>
            </div>
            <div className="cmp-row">
              <span className="cmp-label">Last month, same point</span>
              <span className="cmp-track"><span className="cmp-bar then" style={{ width: `${(100 * dash.previous.total) / scaleMax}%` }} /></span>
              <span className="num">{money0(dash.previous.total)}</span>
            </div>
          </div>
        )}
      </section>

      <div className="home-grid">
        {/* 2. Where is it going? */}
        <section className="card" aria-labelledby="where-h">
          <div className="card-head">
            <h2 id="where-h">Where it&apos;s going</h2>
            <Link href="/spending" className="small">All spending →</Link>
          </div>
          {topCats.length === 0 ? (
            <p className="empty">No spending yet this month.</p>
          ) : (
            <ul className="simple-bars">
              {topCats.map((c) => (
                <li key={c.category}>
                  <Link href={`/transactions?month=${dash.month}&category=${encodeURIComponent(c.category)}`} className="sb-link">
                    <span className="sb-name">{c.category}</span>
                    <span className="sb-amt num">{money0(c.net)}</span>
                    <span className="sb-track" aria-hidden>
                      <span className="sb-bar" style={{ width: `${(100 * c.net) / maxCat}%` }} />
                    </span>
                    <span className="sb-note small">
                      {Math.round((100 * c.net) / Math.max(dash.total, 1))}% of this month
                      {c.previous > 0 && Math.abs(c.net - c.previous) >= 20 &&
                        ` · ${money0(Math.abs(c.net - c.previous))} ${c.net > c.previous ? "more" : "less"} than last month`}
                    </span>
                  </Link>
                </li>
              ))}
            </ul>
          )}
          {otherTotal > 0 && <p className="small muted" style={{ marginTop: 10 }}>Plus {money0(otherTotal)} in {cats.length - 4} other categories.</p>}
        </section>

        {/* 3. What should I do? */}
        <section className="card" aria-labelledby="look-h">
          <div className="card-head">
            <h2 id="look-h">Worth a look</h2>
            <Link href="/subscriptions" className="small">All subscriptions →</Link>
          </div>
          {recs.length === 0 ? (
            <p className="empty">Nothing needs your attention right now.</p>
          ) : (
            <>
              <p className="sub" style={{ marginTop: -6 }}>
                SpendWise sees what you pay, not whether you use it. You decide what&apos;s worth keeping.
              </p>
              <ul className="look-list">
                {recs.map((r) => (
                  <li key={r.recurring_id}>
                    <div className="grow">
                      <div className="title">{r.merchant}</div>
                      <div className="small muted">{r.reason}</div>
                      <div className="small">
                        {money(r.predicted_amount)} {r.frequency} · about {money0(r.annual_cost)} a year
                      </div>
                    </div>
                    <Link className="btn small primary" href={`/subscriptions?review=${r.recurring_id}`}>Review subscription</Link>
                  </li>
                ))}
              </ul>
            </>
          )}
        </section>

        <section className="card" aria-labelledby="up-h">
          <div className="card-head">
            <h2 id="up-h">Coming up</h2>
            <span className="small muted">Next 14 days · estimates</span>
          </div>
          {upcoming.length === 0 ? (
            <p className="empty">No regular charges expected in the next two weeks.</p>
          ) : (
            <ul className="upcoming-list">
              {upcoming.map((u) => (
                <li key={u.recurring_id + u.date}>
                  <div className="up-date">
                    <span>{dayWithWeekday(u.date).split(",")[0]}</span>
                    <b>{new Date(u.date + "T00:00").getDate()}</b>
                  </div>
                  <div className="grow">
                    <div className="title">{u.merchant}</div>
                    <div className="small muted">{u.confidence === "high" ? "Usually charges around this date" : "Possible repeat charge, not confirmed"}</div>
                  </div>
                  <div className="up-amt">
                    <span className="est">Est.</span> <span className="num">~{money(u.amount)}</span>
                  </div>
                </li>
              ))}
            </ul>
          )}
          {dash.upcoming.length > upcoming.length && (
            <p className="small muted">+{dash.upcoming.length - upcoming.length} more · <Link href="/subscriptions">See all</Link></p>
          )}
        </section>

        <section className="card" aria-labelledby="ins-h">
          <div className="card-head">
            <h2 id="ins-h">Insights</h2>
            <Link href="/insights" className="small">All insights →</Link>
          </div>
          {topInsights.length === 0 ? (
            <p className="empty">You&apos;re all caught up.</p>
          ) : (
            <ul className="insight-list">
              {topInsights.map((i) => (
                <li key={i.key} className={`insight ${i.tone}`}>
                  <span className={`ins-icon ${i.tone}`} aria-hidden>{TONE_ICON[i.tone]}</span>
                  <div className="grow">
                    <div className="title">{i.title}</div>
                    <div className="small">{i.body}</div>
                  </div>
                  <Link className="btn small" href={i.action.href}>{i.action.label}</Link>
                </li>
              ))}
            </ul>
          )}
        </section>
      </div>
    </div>
  );
}
