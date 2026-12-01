"use client";

import { useRouter } from "next/navigation";
import { useEffect } from "react";

// Weekly summaries now live on the Insights page.
export default function ReportsRedirect() {
  const router = useRouter();
  useEffect(() => router.replace("/insights"), [router]);
  return <p className="loading">Opening Insights…</p>;
}
