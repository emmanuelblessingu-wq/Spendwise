"use client";

import { useEffect, useRef, useState } from "react";
import type { Recurring, UserStatus } from "@/lib/api";
import { day, dayWithWeekday, FREQ_LABEL, money } from "@/lib/format";

type Choice = { status: UserStatus; title: string; detail: (m: string) => string };

const CHOICES: Choice[] = [
  { status: "keep", title: "Keep it", detail: () => "We won't bring it up again unless the price goes up." },
  { status: "review", title: "Decide later", detail: () => "It stays on your list to think about. Nothing changes." },
  {
    status: "canceled",
    title: "I've canceled it myself",
    detail: (m) =>
      `SpendWise can't cancel subscriptions for you. Cancel with ${m} first, then mark it here. We'll stop reminders and tell you if it charges again.`,
  },
];

/** One place to review a subscription. It never implies SpendWise cancels anything; it records your decision. */
export default function ReviewDialog({
  r,
  onClose,
  onUpdate,
}: {
  r: Recurring;
  onClose: () => void;
  onUpdate: (id: string, body: Record<string, unknown>) => Promise<void>;
}) {
  const [busy, setBusy] = useState(false);
  const [done, setDone] = useState<string | null>(null);
  const firstRef = useRef<HTMLButtonElement>(null);
  const needsConfirm = r.confidence === "medium" && !r.user_confirmed;

  useEffect(() => {
    firstRef.current?.focus();
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [onClose]);

  async function choose(body: Record<string, unknown>, message: string) {
    setBusy(true);
    try {
      await onUpdate(r.recurring_id, body);
      setDone(message);
    } finally {
      setBusy(false);
    }
  }

  const priceUp = r.previous_amount && r.predicted_amount > r.previous_amount;
  const current = CHOICES.find((c) => c.status === r.user_status);

  return (
    <div className="modal-backdrop" role="presentation" onClick={(e) => e.target === e.currentTarget && onClose()}>
      <div className="modal review" role="dialog" aria-modal="true" aria-labelledby="rv-title">
        <div className="modal-head">
          <b id="rv-title">Review {r.merchant}</b>
          <button className="link-btn small" onClick={onClose} aria-label="Close">Close</button>
        </div>
        <div className="modal-body">
          <div className="rv-facts">
            <div>
              <div className="rv-big"><span className="est">Est.</span> {money(r.predicted_amount)}</div>
              <div className="small muted">{FREQ_LABEL[r.frequency]} · about {money(r.annual_cost, 0)} a year</div>
            </div>
            <ul className="small rv-list">
              <li>{r.charge_count} charges since {day(r.first_charge_date, { month: "short", year: "numeric" })}, last on {day(r.last_charge_date)}</li>
              {r.predicted_date && !(r.user_status === "canceled" && !r.charged_after_cancel) && (
                <li>Next one expected around {dayWithWeekday(r.predicted_date)}</li>
              )}
              {priceUp && (
                <li className="rv-flag">
                  <span className="chip peach">▲ price up</span> from {money(r.previous_amount!)}
                  {r.price_changed_on ? ` in ${day(r.price_changed_on, { month: "short", year: "numeric" })}` : ""}
                </li>
              )}
              {r.charged_after_cancel && (
                <li className="rv-flag"><span className="chip peach">! charged again</span> after you marked it canceled. Check with {r.merchant} or your bank.</li>
              )}
            </ul>
          </div>

          {done ? (
            <div className="banner good" role="status" style={{ marginBottom: 0 }}>
              <span className="dot good" aria-hidden>✓</span>
              <div className="body">{done}</div>
            </div>
          ) : needsConfirm ? (
            <>
              <p className="rv-q">Is this a regular charge?</p>
              <p className="small muted">
                We&apos;ve seen {r.charge_count} similar charges ({r.confidence_reasons.join(", ") || "limited history"}). Confirming turns on a
                reminder 3 days before the next one.
              </p>
              <div className="row">
                <button ref={firstRef} className="btn primary" disabled={busy}
                        onClick={() => choose({ confirmed: true }, "Got it. We'll remind you 3 days before the next charge.")}>
                  Yes, it repeats
                </button>
                <button className="btn" disabled={busy}
                        onClick={() => choose({ confirmed: false }, "Okay, we've hidden it. You can undo this under Hidden & inactive.")}>
                  No, it was a one-off
                </button>
              </div>
            </>
          ) : (
            <>
              <p className="rv-q">Is {r.merchant} still worth about {money(r.annual_cost, 0)} a year to you?</p>
              {current && <p className="small muted">Your last choice: <b>{current.title}</b></p>}
              <div className="rv-choices" role="group" aria-label="Your decision">
                {CHOICES.map((c, idx) => (
                  <button
                    key={c.status}
                    ref={idx === 0 ? firstRef : undefined}
                    className={`rv-choice${r.user_status === c.status ? " selected" : ""}`}
                    aria-pressed={r.user_status === c.status}
                    disabled={busy}
                    onClick={() =>
                      choose(
                        { user_status: c.status },
                        c.status === "keep"
                          ? `Kept. We'll only mention ${r.merchant} again if the price goes up.`
                          : c.status === "review"
                            ? `Saved for later. ${r.merchant} stays on your review list.`
                            : `Marked as canceled. Reminders are off, and we'll flag it if ${r.merchant} charges again. Estimated savings: ${money(r.annual_cost, 0)} a year once no more charges appear.`,
                      )
                    }
                  >
                    <b>{c.title}</b>
                    <span className="small">{c.detail(r.merchant)}</span>
                  </button>
                ))}
              </div>
            </>
          )}
        </div>
        <div className="modal-foot rv-foot">
          {!done && (
            <span className="small">
              <button className="link-btn" disabled={busy} onClick={() => choose({ kind: r.kind === "bill" ? "subscription" : "bill" },
                r.kind === "bill" ? "Moved to subscriptions." : "Moved to bills. We won't suggest canceling it.")}>
                {r.kind === "bill" ? "This is a subscription" : "This is a bill, not a subscription"}
              </button>
            </span>
          )}
          <span className="spacer" />
          <button className="btn" onClick={onClose}>{done ? "Done" : "Cancel"}</button>
        </div>
      </div>
    </div>
  );
}
