"use client";

import { useSearchParams } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import ReviewDialog from "@/components/ReviewDialog";
import { useApp } from "@/components/Shell";
import { api, type Recommendation, type Recurring, type UserStatus } from "@/lib/api";
import { day, dayWithWeekday, FREQ_LABEL, money } from "@/lib/format";

export default function SubscriptionsPage() {
  const { dataVersion, refreshUnread } = useApp();
  const [items, setItems] = useState<Recurring[] | null>(null);
  const [recs, setRecs] = useState<Recommendation[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [showHidden, setShowHidden] = useState(false);
  // ?review=<id> (from Home or Insights) opens the review for that subscription.
  const searchParams = useSearchParams();
  const linked = searchParams.get("review");
  const [reviewId, setReviewId] = useState<string | null>(linked);
  const [seenLink, setSeenLink] = useState(linked);
  if (linked !== seenLink) {
    setSeenLink(linked);
    setReviewId(linked);
  }

  const load = useCallback(async () => {
    try {
      const r = await api<{ items: Recurring[]; recommendations: Recommendation[] }>("/api/recurring");
      setItems(r.items);
      setRecs(r.recommendations);
    } catch (e) {
      setError((e as Error).message);
    }
  }, []);

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- initial fetch
    void load();
  }, [load, dataVersion]);

  async function update(id: string, body: Record<string, unknown>) {
    try {
      await api(`/api/recurring/${id}`, { method: "PATCH", body });
      await load();
      void refreshUnread();
    } catch (e) {
      setError((e as Error).message);
    }
  }
  const reviewing = reviewId ? items?.find((x) => x.recurring_id === reviewId) : undefined;

  if (error) return <p className="error-text" role="alert">{error}</p>;
  if (!items) return <p className="loading">Loading…</p>;

  // Uncertain predictions are never shown as confirmed subscriptions (US-05).
  const visible = items.filter((r) => r.active && r.confidence !== "low" && r.user_status !== "dismissed");
  const toConfirm = visible.filter((r) => r.confidence === "medium" && !r.user_confirmed);
  const confirmed = visible.filter((r) => !(r.confidence === "medium" && !r.user_confirmed));
  const subs = confirmed.filter((r) => r.kind === "subscription");
  const bills = confirmed.filter((r) => r.kind === "bill");
  const hidden = items.filter((r) => r.user_status === "dismissed" || !r.active);

  const activeSubs = subs.filter((r) => r.user_status !== "canceled");
  const subMonthly = activeSubs.reduce((s, r) => s + r.monthly_equivalent, 0);
  const reviewSet = subs.filter((r) => r.user_status === "review");
  const reviewYearly = reviewSet.reduce((s, r) => s + r.annual_cost, 0);
  const canceledPending = subs.filter((r) => r.user_status === "canceled");

  return (
    <>
      <div className="page-head">
        <div>
          <h1>Subscriptions &amp; recurring charges</h1>
          <div className="sub">
            Found automatically from repeating charges. Amounts and dates are estimates based on your history.
          </div>
        </div>
      </div>

      <div className="grid tiles">
        <div className="card tile">
          <div className="label">Subscriptions</div>
          <div className="value">{money(subMonthly, 0)}<small> /mo</small></div>
          <div className="note">Estimated · about {money(subMonthly * 12, 0)} a year · {activeSubs.length} active</div>
        </div>
        <div className="card tile">
          <div className="label">Bills</div>
          <div className="value">{money(bills.reduce((s, r) => s + r.monthly_equivalent, 0), 0)}<small> /mo</small></div>
          <div className="note">{bills.length} recurring bills (rent, phone, utilities…)</div>
        </div>
        <div className="card tile">
          <div className="label">Deciding later</div>
          <div className="value">{reviewSet.length}</div>
          <div className="note">
            {reviewSet.length ? `Estimated savings if you cancel them: ${money(reviewYearly, 0)}/yr` : "Subscriptions you want to think about"}
          </div>
        </div>
        <div className="card tile">
          <div className="label">Need your confirmation</div>
          <div className="value">{toConfirm.length}</div>
          <div className="note">Possible recurring charges we&apos;re not sure about</div>
        </div>
      </div>

      {recs.length > 0 && (
        <section className="card" style={{ marginBottom: 16 }} aria-labelledby="recs-h">
          <h2 id="recs-h">Worth a look</h2>
          <div className="sub">
            Up to three subscriptions to reconsider. We can see what you pay, not whether you use it. That&apos;s your call.
          </div>
          <div className="grid" style={{ gridTemplateColumns: "repeat(auto-fit, minmax(220px, 1fr))", gap: 12 }}>
            {recs.map((r) => (
              <div key={r.recurring_id} className="rec">
                <div className="row" style={{ justifyContent: "space-between" }}>
                  <b>{r.merchant}</b>
                  <span className="amt">{money(r.predicted_amount)} {FREQ_LABEL[r.frequency]}</span>
                </div>
                <p className="small" style={{ margin: "6px 0" }}>{r.reason}</p>
                <div className="small muted">About {money(r.annual_cost, 0)} a year (estimate)</div>
                <div className="row" style={{ marginTop: 10 }}>
                  <button className="btn small primary" onClick={() => setReviewId(r.recurring_id)}>Review subscription</button>
                </div>
              </div>
            ))}
          </div>
        </section>
      )}

      {toConfirm.length > 0 && (
        <section className="card" style={{ marginBottom: 16 }} aria-labelledby="conf-h">
          <h2 id="conf-h">Needs your confirmation</h2>
          <div className="sub">These look like they might repeat, but we don&apos;t have enough evidence yet. No reminders are sent until you confirm.</div>
          {toConfirm.map((r) => (
            <div key={r.recurring_id} className="sub-row">
              <div>
                <div className="title">{r.merchant}</div>
                <div className="small muted">{r.category} · {r.charge_count} similar charges since {day(r.first_charge_date)}</div>
                <ul className="flags">
                  <li><span className="dot warning" aria-hidden>?</span>Medium confidence: {r.confidence_reasons.join(", ") || "limited history"}</li>
                </ul>
              </div>
              <div>
                <div className="amount">~{money(r.predicted_amount)}</div>
                <div className="small muted">{FREQ_LABEL[r.frequency]}, if it repeats</div>
              </div>
              <div className="actions">
                <div className="row">
                  <button className="btn small primary" onClick={() => update(r.recurring_id, { confirmed: true })}>Yes, it&apos;s recurring</button>
                  <button className="btn small" onClick={() => update(r.recurring_id, { confirmed: false })}>Not recurring</button>
                </div>
              </div>
            </div>
          ))}
        </section>
      )}

      <section className="card" style={{ marginBottom: 16 }} aria-labelledby="subs-h">
        <h2 id="subs-h">Subscriptions</h2>
        <div className="sub">Review each one to tell SpendWise whether you&apos;re keeping it. SpendWise never cancels anything for you.</div>
        {subs.length ? subs.map((r) => <SubRow key={r.recurring_id} r={r} onUpdate={update} onReview={setReviewId} />) : <p className="empty">No subscriptions found yet.</p>}
        {canceledPending.length > 0 && (
          <p className="small muted" style={{ marginTop: 10 }}>
            Savings from canceled subscriptions are estimates until no further charges appear.
          </p>
        )}
      </section>

      <section className="card" style={{ marginBottom: 16 }} aria-labelledby="bills-h">
        <h2 id="bills-h">Bills</h2>
        <div className="sub">Recurring essentials. We&apos;ll remind you before they&apos;re due but won&apos;t suggest canceling them.</div>
        {bills.length ? bills.map((r) => <SubRow key={r.recurring_id} r={r} onUpdate={update} onReview={setReviewId} />) : <p className="empty">No recurring bills found.</p>}
      </section>

      {hidden.length > 0 && (
        <section className="card" aria-labelledby="hidden-h">
          <div className="card-head">
            <div>
              <h2 id="hidden-h">Hidden &amp; inactive</h2>
              <div className="sub">Marked “not recurring”, or no charge seen recently.</div>
            </div>
            <button className="btn small" aria-expanded={showHidden} onClick={() => setShowHidden((v) => !v)}>
              {showHidden ? "Hide" : `Show ${hidden.length}`}
            </button>
          </div>
          {showHidden &&
            hidden.map((r) => (
              <div key={r.recurring_id} className="list-item">
                <div className="grow">
                  <div className="title">{r.merchant}</div>
                  <div className="small muted">
                    {r.user_status === "dismissed" ? "You said this isn't recurring" : `Last charged ${day(r.last_charge_date)}`}
                  </div>
                </div>
                {r.user_status === "dismissed" && (
                  <button className="btn small" onClick={() => update(r.recurring_id, { user_status: "unreviewed" })}>Undo</button>
                )}
              </div>
            ))}
        </section>
      )}
      {reviewing && <ReviewDialog r={reviewing} onClose={() => setReviewId(null)} onUpdate={update} />}
    </>
  );
}

const STATUS: { key: UserStatus; label: string }[] = [
  { key: "keep", label: "Keeping" },
  { key: "review", label: "Deciding later" },
  { key: "canceled", label: "You canceled it" },
];

function SubRow({ r, onUpdate, onReview }: { r: Recurring; onUpdate: (id: string, body: Record<string, unknown>) => void; onReview: (id: string) => void }) {
  const [editTrial, setEditTrial] = useState(false);
  const [trial, setTrial] = useState(r.trial_ends_on ?? "");
  const flags: { level: "critical" | "warning" | "info" | "good"; icon: string; text: string }[] = [];
  if (r.charged_after_cancel)
    flags.push({ level: "critical", icon: "!", text: "Charged again after you marked it canceled. Check with the merchant or your bank." });
  if (r.previous_amount && r.predicted_amount > r.previous_amount)
    flags.push({ level: "warning", icon: "▲", text: `Price went up from ${money(r.previous_amount)} to ${money(r.predicted_amount)}${r.price_changed_on ? ` (${day(r.price_changed_on)})` : ""}` });
  if (r.previous_amount && r.predicted_amount < r.previous_amount)
    flags.push({ level: "info", icon: "▼", text: `Price went down from ${money(r.previous_amount)}` });
  if (r.trial_ends_on) flags.push({ level: "info", icon: "i", text: `You noted a free trial ending ${day(r.trial_ends_on)}` });
  if (r.user_status === "canceled" && !r.charged_after_cancel)
    flags.push({ level: "good", icon: "✓", text: `Marked canceled${r.status_changed_at ? ` on ${day(r.status_changed_at.slice(0, 10))}` : ""}. Reminders are off. Estimated savings: ${money(r.annual_cost, 0)}/yr once no more charges appear.` });

  const showNext = r.predicted_date && !(r.user_status === "canceled" && !r.charged_after_cancel);
  return (
    <div className="sub-row">
      <div>
        <div className="row" style={{ gap: 6 }}>
          <span className="title">{r.merchant}</span>
          <span className="badge" title={r.confidence_reasons.join(", ")}>
            <span className={`dot ${r.confidence === "high" ? "good" : "warning"}`} aria-hidden>{r.confidence === "high" ? "✓" : "?"}</span>
            {r.confidence === "high" ? "High confidence" : "Medium confidence"}
          </span>
          {r.user_confirmed && <span className="badge plain">Confirmed by you</span>}
        </div>
        <div className="small muted">
          {r.category} · {r.charge_count} charges since {day(r.first_charge_date, { month: "short", year: "numeric" })}
        </div>
        {flags.length > 0 && (
          <ul className="flags">
            {flags.map((f) => (
              <li key={f.text}><span className={`dot ${f.level === "info" ? "info" : f.level}`} aria-hidden>{f.icon}</span>{f.text}</li>
            ))}
          </ul>
        )}
      </div>
      <div>
        <div className="amount">~{money(r.predicted_amount)} <span className="small muted" style={{ fontWeight: 400 }}>{FREQ_LABEL[r.frequency]}</span></div>
        <div className="small muted">
          ≈ {money(r.monthly_equivalent)}/mo · ≈ {money(r.annual_cost, 0)}/yr
        </div>
        {showNext && (
          <div className="small" style={{ marginTop: 4 }}>
            <span className="est">Est.</span> next ~{dayWithWeekday(r.predicted_date)}
            {r.alert_eligible ? <span className="muted"> · reminder 3 days before</span> : <span className="muted"> · no reminder</span>}
          </div>
        )}
      </div>
      <div className="actions">
        {r.kind === "subscription" && (
          <div className="row" style={{ justifyContent: "flex-end" }}>
            <span className="badge plain" title="Your decision">{STATUS.find((s) => s.key === r.user_status)?.label ?? "Not reviewed yet"}</span>
            <button className={`btn small${r.user_status === "unreviewed" ? " primary" : ""}`} onClick={() => onReview(r.recurring_id)}>
              Review subscription
            </button>
          </div>
        )}
        {r.kind === "bill" && r.user_status === "canceled" && (
          <button className="btn small" onClick={() => onUpdate(r.recurring_id, { user_status: "unreviewed" })}>Undo canceled</button>
        )}
        <div className="row small">
          <button className="link-btn" onClick={() => onUpdate(r.recurring_id, { kind: r.kind === "bill" ? "subscription" : "bill" })}>
            {r.kind === "bill" ? "This is a subscription" : "This is a bill"}
          </button>
          <span className="muted">·</span>
          <button className="link-btn" onClick={() => onUpdate(r.recurring_id, { confirmed: false })}>Not recurring</button>
          {r.kind === "subscription" && (
            <>
              <span className="muted">·</span>
              <button className="link-btn" onClick={() => setEditTrial((v) => !v)}>Trial date</button>
            </>
          )}
        </div>
        {editTrial && (
          <form
            className="row"
            onSubmit={(e) => {
              e.preventDefault();
              onUpdate(r.recurring_id, { trial_ends_on: trial });
              setEditTrial(false);
            }}
          >
            <label className="sr-only" htmlFor={`trial-${r.recurring_id}`}>Free trial ends on</label>
            <input id={`trial-${r.recurring_id}`} type="date" value={trial} onChange={(e) => setTrial(e.target.value)} />
            <button className="btn small" type="submit">Save</button>
          </form>
        )}
      </div>
    </div>
  );
}
