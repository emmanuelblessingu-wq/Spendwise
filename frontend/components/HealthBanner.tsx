"use client";

import Link from "next/link";
import type { Health } from "@/lib/api";

// Data freshness / completeness (US-02, US-03, EC-01, EC-18). Never lets stale data look current.
export default function HealthBanner({ health, notes = [] }: { health: Health; notes?: string[] }) {
  if (!health.has_connections) {
    return (
      <div className="banner info" role="status">
        <span className="dot info" aria-hidden>i</span>
        <div className="body">
          <b>No accounts connected.</b> Spending figures need at least one connected account.{" "}
          <Link href="/settings">Connect an account</Link>
        </div>
      </div>
    );
  }
  const serious = health.problems.filter((p) => p.kind === "error" || p.kind === "reauth_required");
  const soft = health.problems.filter((p) => p.kind === "stale" || p.kind === "delayed" || p.kind === "upload_outdated" || p.kind === "importing");
  return (
    <>
      {serious.length > 0 && (
        <div className="banner critical" role="alert">
          <span className="dot critical" aria-hidden>!</span>
          <div className="body">
            <b>Some accounts aren&apos;t updating, so recent spending may be missing.</b>
            <ul>
              {serious.map((p) => (
                <li key={p.connection_id + p.kind}>
                  {p.institution}: {p.message}{" "}
                  <Link href={`/settings?reconnect=${p.connection_id}`}>
                    {p.kind === "reauth_required" ? "Reconnect" : "Check connection"}
                  </Link>
                </li>
              ))}
            </ul>
          </div>
        </div>
      )}
      {soft.length > 0 && (
        <div className="banner" role="status">
          <span className="dot warning" aria-hidden>!</span>
          <div className="body">
            <b>Data may be incomplete.</b>
            <ul>
              {soft.map((p) => (
                <li key={p.connection_id + p.kind}>
                  {p.institution}: {p.message}
                  {p.kind === "upload_outdated" && (
                    <>
                      {" "}
                      <Link href={p.account_id ? `/upload?account=${encodeURIComponent(p.account_id)}` : "/upload"}>Upload statement</Link>
                    </>
                  )}
                </li>
              ))}
            </ul>
          </div>
        </div>
      )}
      {notes.length > 0 && (
        <div className="small muted" style={{ margin: "-6px 0 14px" }}>
          {notes.map((n) => (
            <div key={n}>{n}</div>
          ))}
        </div>
      )}
    </>
  );
}
