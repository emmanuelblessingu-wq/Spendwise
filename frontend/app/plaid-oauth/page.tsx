"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { api } from "@/lib/api";
import { openPlaidLink } from "@/lib/plaidLink";

// Banks that use OAuth (e.g. Chase, Bank of America) send the user here after signing in on the bank's site.
// We reopen Plaid Link with the same link token so it can finish the connection.
export default function PlaidOAuthReturn() {
  const [msg, setMsg] = useState("Finishing your bank connection…");
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    const token = sessionStorage.getItem("plaid_link_token");
    if (!token) {
      // eslint-disable-next-line react-hooks/set-state-in-effect -- one-time check on arrival
      setFailed(true);
      setMsg("This connection link has expired. Please start connecting your bank again from Settings.");
      return;
    }
    openPlaidLink(token, window.location.href)
      .then(async (outcome) => {
        if (!outcome) {
          window.location.replace("/settings");
          return;
        }
        await api("/api/connections", { method: "POST", body: { public_token: outcome.publicToken, provider: "plaid" } });
        sessionStorage.removeItem("plaid_link_token");
        window.location.replace("/");
      })
      .catch((e) => {
        setFailed(true);
        setMsg((e as Error).message);
      });
  }, []);

  return (
    <div className="card" style={{ maxWidth: 520, margin: "40px auto" }} role="status">
      <h1 style={{ fontSize: 20 }}>{failed ? "Bank not connected" : "Almost there"}</h1>
      <p className="sub">{msg}</p>
      {failed && <Link className="btn primary" href="/settings">Back to Settings</Link>}
    </div>
  );
}
