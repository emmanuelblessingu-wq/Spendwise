"use client";

import { useSearchParams } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import { useApp } from "@/components/Shell";
import SpendingTabs from "@/components/SpendingTabs";
import { api, qs, type Account, type Dashboard, type Transaction } from "@/lib/api";
import { day, money, monthLabel } from "@/lib/format";

const KIND_LABEL: Record<Transaction["kind"], string> = {
  spending: "",
  refund: "Refund",
  income: "Income · not spending",
  transfer: "Transfer · not spending",
  card_payment: "Card payment · not spending",
};

export default function TransactionsPage() {
  const { dataVersion } = useApp();
  const [months, setMonths] = useState<string[]>([]);
  // Deep link, e.g. ?month=2026-10 from "See that month's spending" after an upload.
  const searchParams = useSearchParams();
  const linkedMonth = /^\d{4}-\d{2}$/.test(searchParams.get("month") ?? "") ? searchParams.get("month") : null;
  // A category link without a month (e.g. "Needs Review") looks across all months.
  const [month, setMonth] = useState<string>(linkedMonth ?? (searchParams.get("category") ? "all" : ""));
  const [seenLink, setSeenLink] = useState(linkedMonth);
  if (linkedMonth !== seenLink) {
    // A new link while this page is already open (adjusting state during render, per React docs).
    setSeenLink(linkedMonth);
    if (linkedMonth) setMonth(linkedMonth);
  }
  const [account, setAccount] = useState("");
  const linkedCategory = searchParams.get("category") ?? "";
  const [category, setCategory] = useState(linkedCategory);
  const [seenCat, setSeenCat] = useState(linkedCategory);
  if (linkedCategory !== seenCat) {
    setSeenCat(linkedCategory);
    setCategory(linkedCategory);
    if (linkedCategory && !linkedMonth) setMonth("all");
  }
  const [q, setQ] = useState("");
  const [query, setQuery] = useState("");
  const [accounts, setAccounts] = useState<Account[]>([]);
  const [cats, setCats] = useState<string[]>([]);
  const [txs, setTxs] = useState<Transaction[] | null>(null);
  const [applyAll, setApplyAll] = useState(true);
  const [msg, setMsg] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    Promise.all([
      api<Dashboard>("/api/dashboard"),
      api<Account[]>("/api/accounts"),
      api<{ all: string[] }>("/api/categories"),
    ])
      .then(([d, a, c]) => {
        setMonths([...d.months].reverse());
        setMonth((m) => m || d.month);
        setAccounts(a);
        setCats(c.all);
      })
      .catch((e) => setError((e as Error).message));
  }, [dataVersion]);

  useEffect(() => {
    const t = setTimeout(() => setQuery(q), 250);
    return () => clearTimeout(t);
  }, [q]);

  const load = useCallback(async () => {
    if (!month) return;
    try {
      setTxs(await api<Transaction[]>(`/api/transactions${qs({ month: month === "all" ? undefined : month, account_id: account, category, q: query })}`));
    } catch (e) {
      setError((e as Error).message);
    }
  }, [month, account, category, query]);

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- fetch on filter change
    void load();
  }, [load, dataVersion]);

  async function change(t: Transaction, newCat: string) {
    setMsg(null);
    try {
      await api(`/api/transactions/${t.transaction_id}`, { method: "PATCH", body: { category: newCat, apply_to_merchant: applyAll } });
      setMsg(
        applyAll
          ? `${t.merchant} will be categorized as ${newCat} from now on (past transactions updated too).`
          : `This ${t.merchant} transaction is now ${newCat}.`,
      );
      await load();
    } catch (e) {
      setMsg((e as Error).message);
    }
  }

  const needsReview = txs?.filter((t) => t.category === "Needs Review").length ?? 0;

  return (
    <>
      <SpendingTabs />
      <div className="page-head">
        <div>
          <h1>Transactions</h1>
          <div className="sub">Fix a category and SpendWise remembers it for that merchant.</div>
        </div>
      </div>
      <div className="card" style={{ marginBottom: 16 }}>
        <div className="filters" role="group" aria-label="Filters">
          <div className="field">
            <label htmlFor="f-month">Month</label>
            <select id="f-month" value={month} onChange={(e) => setMonth(e.target.value)}>
              <option value="all">All months</option>
              {months.map((m) => <option key={m} value={m}>{monthLabel(m)}</option>)}
            </select>
          </div>
          <div className="field">
            <label htmlFor="f-acct">Account</label>
            <select id="f-acct" value={account} onChange={(e) => setAccount(e.target.value)}>
              <option value="">All accounts</option>
              {accounts.map((a) => <option key={a.account_id} value={a.account_id}>{a.name} ••{a.mask}</option>)}
            </select>
          </div>
          <div className="field">
            <label htmlFor="f-cat">Category</label>
            <select id="f-cat" value={category} onChange={(e) => setCategory(e.target.value)}>
              <option value="">All categories</option>
              {cats.map((c) => <option key={c} value={c}>{c}</option>)}
            </select>
          </div>
          <div className="field" style={{ flex: 1, minWidth: 180 }}>
            <label htmlFor="f-q">Search</label>
            <input id="f-q" type="search" placeholder="Merchant or description" value={q} onChange={(e) => setQ(e.target.value)} />
          </div>
          <label className="check" style={{ marginBottom: 8 }}>
            <input type="checkbox" checked={applyAll} onChange={(e) => setApplyAll(e.target.checked)} />
            Category changes apply to all from that merchant
          </label>
        </div>
      </div>

      {error && <p className="error-text" role="alert">{error}</p>}
      {msg && <div className="banner good" role="status"><span className="dot good" aria-hidden>✓</span><div className="body">{msg}</div></div>}
      {needsReview > 0 && !category && (
        <div className="banner" role="status">
          <span className="dot warning" aria-hidden>?</span>
          <div className="body">
            {needsReview} transaction{needsReview > 1 ? "s" : ""} couldn&apos;t be categorized.{" "}
            <button className="link-btn" onClick={() => setCategory("Needs Review")}>Show them</button>
          </div>
        </div>
      )}

      <div className="card">
        {!txs ? (
          <p className="loading">Loading…</p>
        ) : txs.length === 0 ? (
          <p className="empty">No transactions match these filters.</p>
        ) : (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Date</th>
                  <th>Merchant</th>
                  <th>Account</th>
                  <th>Category</th>
                  <th className="num">Amount</th>
                </tr>
              </thead>
              <tbody>
                {txs.map((t) => (
                  <tr key={t.transaction_id}>
                    <td className="muted" style={{ whiteSpace: "nowrap" }}>{day(t.date)}</td>
                    <td>
                      <div>
                        {t.merchant}{" "}
                        {t.status === "pending" && <span className="badge plain" title="Amount may change when it posts">Pending</span>}
                      </div>
                      <div className="small muted" style={{ maxWidth: 360, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                        {t.description}
                      </div>
                    </td>
                    <td className="small muted" style={{ whiteSpace: "nowrap" }}>{t.account_name} ••{t.mask}</td>
                    <td>
                      <label className="sr-only" htmlFor={`cat-${t.transaction_id}`}>Category for {t.merchant}</label>
                      <select
                        id={`cat-${t.transaction_id}`}
                        value={t.category}
                        onChange={(e) => change(t, e.target.value)}
                        style={{ minHeight: 30, padding: "4px 26px 4px 8px", fontSize: 13 }}
                      >
                        {cats.map((c) => <option key={c} value={c}>{c}</option>)}
                      </select>
                      <div className="small muted">
                        {KIND_LABEL[t.kind]}
                        {t.category_source === "user" ? `${KIND_LABEL[t.kind] ? " · " : ""}set by you` : ""}
                      </div>
                    </td>
                    <td className="num">
                      {t.amount < 0 ? `+${money(-t.amount)}` : money(t.amount)}
                      {t.amount < 0 && <div className="small muted">money in</div>}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </>
  );
}
