"use client";

import { useSearchParams } from "next/navigation";
import Link from "next/link";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import HealthBanner from "@/components/HealthBanner";
import SpendingTabs from "@/components/SpendingTabs";
import { useApp } from "@/components/Shell";
import { useTooltip } from "@/components/Tooltip";
import { api, qs, type Account, type Dashboard, type Recurring } from "@/lib/api";
import { day, dayWithWeekday, money, money0, monthLabel } from "@/lib/format";

export default function SpendingPage() {
  const { dataVersion } = useApp();
  // Deep link, e.g. ?month=2026-10 from "See that month's spending" after an upload.
  const searchParams = useSearchParams();
  const linkedMonth = /^\d{4}-\d{2}$/.test(searchParams.get("month") ?? "") ? searchParams.get("month") : null;
  const [month, setMonth] = useState<string | null>(linkedMonth ?? null);
  const [seenLink, setSeenLink] = useState(linkedMonth);
  if (linkedMonth !== seenLink) {
    // A new link while this page is already open (adjusting state during render, per React docs).
    setSeenLink(linkedMonth);
    if (linkedMonth) setMonth(linkedMonth);
  }
  const [accounts, setAccounts] = useState<Account[]>([]);
  const [selected, setSelected] = useState<string[]>([]);
  const [data, setData] = useState<Dashboard | null>(null);
  const [recurring, setRecurring] = useState<Recurring[]>([]);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      const [d, a, r] = await Promise.all([
        api<Dashboard>(`/api/dashboard${qs({ month: month ?? undefined, account_id: selected })}`),
        api<Account[]>("/api/accounts"),
        api<{ items: Recurring[] }>("/api/recurring"),
      ]);
      setData(d);
      setAccounts(a);
      setRecurring(r.items);
      setError(null);
    } catch (e) {
      setError((e as Error).message);
    }
  }, [month, selected]);

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- fetch on filter change
    void load();
  }, [load, dataVersion]);

  const subsMonthly = useMemo(
    () =>
      recurring
        .filter((r) => r.kind === "subscription" && r.active && (r.confidence === "high" || r.user_confirmed))
        .filter((r) => r.user_status !== "canceled" && r.user_status !== "dismissed")
        .reduce((s, r) => s + r.monthly_equivalent, 0),
    [recurring],
  );

  if (error) return <p className="error-text" role="alert">{error}</p>;
  if (!data) return <p className="loading">Loading your spending…</p>;

  const top = data.categories.find((c) => c.net > 0);
  const diff = data.total - data.previous.total;
  const prevRange = `${day(data.previous.start)}–${day(data.previous.end)}`;
  const allAccounts = selected.length === 0;

  return (
    <>
      <SpendingTabs />
      <div className="page-head">
        <div>
          <h1>Where your money went</h1>
          <div className="sub">
            {monthLabel(data.month)}
            {data.is_current ? ` · so far, through ${day(data.through)}` : ""}
            {!allAccounts && ` · ${selected.length} of ${accounts.length} accounts`}
          </div>
        </div>
        <div className="filters" role="group" aria-label="Filters">
          <div className="field">
            <label htmlFor="month">Month</label>
            <select id="month" value={data.month} onChange={(e) => setMonth(e.target.value)}>
              {[...data.months].reverse().map((m) => (
                <option key={m} value={m}>{monthLabel(m)}</option>
              ))}
            </select>
          </div>
          <AccountFilter accounts={accounts} selected={selected} onChange={setSelected} />
        </div>
      </div>

      <HealthBanner health={data.data_health} notes={data.notes} />

      <div className="grid tiles">
        <div className="card tile">
          <div className="label">Spent {data.is_current ? "so far" : `in ${monthLabel(data.month, false)}`}</div>
          <div className="value">{money0(data.total)}</div>
          <div className="note">
            {data.previous.total > 0 || data.total > 0 ? (
              <>
                <span aria-hidden>{diff >= 0 ? "▲" : "▼"}</span> {money0(Math.abs(diff))} {diff >= 0 ? "more" : "less"} than{" "}
                {data.is_current ? prevRange : monthLabel(data.previous.month, false)} ({money0(data.previous.total)})
              </>
            ) : (
              "No spending recorded"
            )}
          </div>
        </div>
        <div className="card tile">
          <div className="label">Biggest category</div>
          <div className="value" style={{ fontSize: 24 }}>{top ? top.category : "–"}</div>
          <div className="note">{top ? `${money0(top.net)} · ${Math.round((100 * top.net) / Math.max(data.total, 1))}% of spending` : ""}</div>
        </div>
        <div className="card tile">
          <div className="label">Subscriptions</div>
          <div className="value">{money0(subsMonthly)}<small> /mo</small></div>
          <div className="note">Estimated · about {money0(subsMonthly * 12)} a year · <Link href="/subscriptions">Review</Link></div>
        </div>
        <div className="card tile">
          <div className="label">Upcoming charges</div>
          <div className="value">{data.upcoming.length}</div>
          <div className="note">
            {data.upcoming.length
              ? `Next 14 days · about ${money0(data.upcoming.reduce((s, u) => s + u.amount, 0))}`
              : "None predicted in the next 14 days"}
          </div>
        </div>
      </div>

      <div className="grid two">
        <section className="card" aria-labelledby="cat-h">
          <div className="card-head">
            <div>
              <h2 id="cat-h">By category</h2>
              <div className="sub">
                Bar = this {data.is_current ? "month so far" : "month"} · tick = {data.is_current ? prevRange : monthLabel(data.previous.month, false)}
              </div>
            </div>
          </div>
          <CategoryBars data={data} />
          <ExcludedLine data={data} />
        </section>

        <section className="card" aria-labelledby="merch-h">
          <h2 id="merch-h">Top merchants</h2>
          <div className="sub">Where most of {monthLabel(data.month, false)}&apos;s money went</div>
          {data.merchants.length ? (
            <div className="table-wrap">
              <table>
                <thead>
                  <tr><th>Merchant</th><th className="num">Visits</th><th className="num">Total</th></tr>
                </thead>
                <tbody>
                  {data.merchants.map((m) => (
                    <tr key={m.merchant}>
                      <td>
                        {m.merchant}
                        <div className="small muted">{m.category}</div>
                      </td>
                      <td className="num muted">{m.count}</td>
                      <td className="num">{money(m.total)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : (
            <p className="empty">No spending this month.</p>
          )}
        </section>
      </div>

      <div className="grid two">
        <section className="card" aria-labelledby="trend-h">
          <h2 id="trend-h">Last 6 months</h2>
          <div className="sub">Total spending per month. Transfers, card payments and income are excluded. Click a month to view it.</div>
          <TrendChart data={data} onPick={setMonth} />
        </section>
        <section className="card" aria-labelledby="up-h">
          <h2 id="up-h">Coming up</h2>
          <div className="sub">Predicted recurring charges in the next 14 days (estimates)</div>
          {data.upcoming.length ? (
            <div className="list">
              {data.upcoming.map((u) => (
                <div key={u.recurring_id + u.date} className="list-item">
                  <div className="grow">
                    <div className="title">{u.merchant}</div>
                    <div className="small muted">{dayWithWeekday(u.date)}</div>
                  </div>
                  <div className="num">
                    ~{money(u.amount)}
                    <div>
                      <span className="badge plain">{u.confidence === "high" ? "Likely" : "Possible – confirm"}</span>
                    </div>
                  </div>
                </div>
              ))}
            </div>
          ) : (
            <p className="empty">Nothing predicted.</p>
          )}
          <Link href="/subscriptions" className="small">All recurring charges →</Link>
        </section>
      </div>
    </>
  );
}

function AccountFilter({ accounts, selected, onChange }: { accounts: Account[]; selected: string[]; onChange: (s: string[]) => void }) {
  const ref = useRef<HTMLDetailsElement>(null);
  useEffect(() => {
    const close = (e: MouseEvent) => {
      if (ref.current && !ref.current.contains(e.target as Node)) ref.current.open = false;
    };
    document.addEventListener("click", close);
    return () => document.removeEventListener("click", close);
  }, []);
  const label = selected.length === 0 ? "All accounts" : `${selected.length} selected`;
  return (
    <div className="field" style={{ position: "relative" }}>
      <span className="small" style={{ color: "var(--text-secondary)" }} id="acct-label">Accounts</span>
      <details ref={ref} style={{ position: "relative" }}>
        <summary className="btn" aria-labelledby="acct-label" style={{ listStyle: "none", minWidth: 150, justifyContent: "space-between" }}>
          {label} <span aria-hidden>▾</span>
        </summary>
        <div className="card" style={{ position: "absolute", right: 0, top: 40, zIndex: 30, width: 280, padding: 12, boxShadow: "var(--shadow)" }}>
          <label className="check" style={{ marginBottom: 8 }}>
            <input type="checkbox" checked={selected.length === 0} onChange={() => onChange([])} />
            All accounts
          </label>
          {accounts.map((a) => (
            <label key={a.account_id} className="check" style={{ display: "flex", marginBottom: 6 }}>
              <input
                type="checkbox"
                checked={selected.includes(a.account_id)}
                onChange={(e) =>
                  onChange(e.target.checked ? [...selected, a.account_id] : selected.filter((x) => x !== a.account_id))
                }
              />
              <span>
                {a.name} ••{a.mask}
                <div className="small muted">{a.institution}</div>
              </span>
            </label>
          ))}
        </div>
      </details>
    </div>
  );
}

function CategoryBars({ data }: { data: Dashboard }) {
  const { bind, node } = useTooltip();
  const cats = data.categories.filter((c) => c.net > 0 || c.previous > 0);
  const max = Math.max(1, ...cats.map((c) => Math.max(c.net, c.previous)));
  if (!cats.length) return <p className="empty">No spending in this period.</p>;
  return (
    <div className="bars">
      {cats.map((c) => {
        const d = c.net - c.previous;
        const share = data.total > 0 ? Math.round((100 * c.net) / data.total) : 0;
        const rows: [string, string][] = [
          ["This period", money(c.net)],
          ["Previous period", money(c.previous)],
          ["Share of spending", `${share}%`],
        ];
        if (c.refunds > 0) rows.push(["Refunds included", `-${money(c.refunds)}`]);
        return (
          <div
            key={c.category}
            className="bar-row"
            tabIndex={0}
            aria-label={`${c.category}: ${money(c.net)}, previous period ${money(c.previous)}`}
            {...bind({ title: c.category, rows })}
          >
            <div className="name">{c.category}</div>
            <div className="track">
              <div className="fill" style={{ width: `${(100 * Math.max(c.net, 0)) / max}%` }} />
              {c.previous > 0 && <div className="prev-tick" style={{ left: `calc(${(100 * c.previous) / max}% - 1px)` }} aria-hidden />}
            </div>
            <div className="num">{money0(c.net)}</div>
            <div className="num delta">
              {Math.abs(d) < 1 ? "same" : <><span aria-hidden>{d > 0 ? "▲" : "▼"}</span> {money0(Math.abs(d))}</>}
            </div>
          </div>
        );
      })}
      {node}
    </div>
  );
}

function ExcludedLine({ data }: { data: Dashboard }) {
  const parts: string[] = [];
  const ex = data.excluded;
  if (ex.transfer) parts.push(`${money0(ex.transfer.total)} in transfers between your accounts`);
  if (ex.card_payment) parts.push(`${money0(ex.card_payment.total)} in credit-card payments`);
  if (ex.income) parts.push(`${money0(ex.income.total)} income`);
  return (
    <p className="small muted" style={{ marginTop: 14, marginBottom: 0 }}>
      {data.refunds > 0 && <>Refunds of {money(data.refunds)} are subtracted from their categories. </>}
      {parts.length > 0 && <>Not counted as spending: {parts.join(", ")}.</>}
    </p>
  );
}

function niceMax(v: number) {
  const p = Math.pow(10, Math.floor(Math.log10(v || 1)));
  for (const s of [1, 1.5, 2, 2.5, 3, 4, 5, 6, 8, 10]) if (s * p >= v) return s * p;
  return 10 * p;
}

function TrendChart({ data, onPick }: { data: Dashboard; onPick: (m: string) => void }) {
  const { bind, node } = useTooltip();
  // Measure the real width so text and bars stay crisp at any screen size (no viewBox scaling).
  const boxRef = useRef<HTMLDivElement>(null);
  const [W, setW] = useState(560);
  useEffect(() => {
    const el = boxRef.current;
    if (!el) return;
    const ro = new ResizeObserver(([e]) => setW(Math.max(260, Math.round(e.contentRect.width))));
    ro.observe(el);
    return () => ro.disconnect();
  }, []);
  const H = 200, padL = 48, padB = 24, padT = 8;
  const items = data.trend;
  if (!items.length) return <p className="empty">Not enough history yet.</p>;
  const top = niceMax(Math.max(...items.map((i) => i.total), 1));
  const plotW = W - padL, plotH = H - padB - padT, slot = plotW / items.length, bw = Math.min(44, slot - 10);
  const y = (v: number) => padT + plotH - (plotH * Math.max(0, v)) / top;
  return (
    <div className="trend" ref={boxRef}>
      <svg viewBox={`0 0 ${W} ${H}`} width={W} height={H} role="img" aria-label="Monthly spending, last 6 months">
        {[0, 1, 2, 3, 4].map((k) => {
          const v = (top * k) / 4, yy = y(v);
          return (
            <g key={k}>
              <line className={k ? "gridline" : "base"} x1={padL} x2={W} y1={yy} y2={yy} />
              <text x={padL - 8} y={yy + 4} textAnchor="end">{money0(v)}</text>
            </g>
          );
        })}
        {items.map((it, k) => {
          const cx = padL + slot * k + slot / 2, yy = y(it.total), h = padT + plotH - yy, r = Math.min(4, h);
          const x0 = cx - bw / 2, x1 = cx + bw / 2, base = padT + plotH;
          const path = h > 0 ? `M${x0},${base} V${yy + r} Q${x0},${yy} ${x0 + r},${yy} H${x1 - r} Q${x1},${yy} ${x1},${yy + r} V${base} Z` : "";
          const sel = it.month === data.month;
          return (
            <g
              key={it.month}
              tabIndex={0}
              role="button"
              aria-label={`${monthLabel(it.month)}: ${money0(it.total)}${it.partial ? " so far" : ""}. View month.`}
              onClick={() => onPick(it.month)}
              onKeyDown={(e) => (e.key === "Enter" || e.key === " ") && onPick(it.month)}
              {...bind({ title: monthLabel(it.month) + (it.partial ? " (so far)" : ""), rows: [["Spent", money(it.total)]] })}
            >
              <rect className="hit" x={cx - slot / 2} y={padT} width={slot} height={plotH} />
              {path && <path className={`bar${sel ? " sel" : ""}`} d={path} pointerEvents="none" />}
              <text x={cx} y={H - 6} textAnchor="middle" style={sel ? { fill: "var(--text-primary)", fontWeight: 600 } : undefined}>
                {monthLabel(it.month, false)}{it.partial ? "*" : ""}
              </text>
            </g>
          );
        })}
      </svg>
      {items.some((i) => i.partial) && <div className="small muted">* month in progress</div>}
      {node}
    </div>
  );
}
