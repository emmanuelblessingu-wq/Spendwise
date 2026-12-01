"use client";

import { useEffect, useState } from "react";
import ReportView from "@/components/ReportView";
import { api, type Report } from "@/lib/api";

export default function ReportDetail({ id }: { id: string }) {
  const [r, setR] = useState<Report | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    api<Report>(`/api/reports/${encodeURIComponent(id)}`).then(setR).catch((e) => setError((e as Error).message));
  }, [id]);
  if (error) return <p className="error-text" role="alert">{error}</p>;
  if (!r) return <p className="loading">Loading…</p>;
  return <ReportView r={r} />;
}
