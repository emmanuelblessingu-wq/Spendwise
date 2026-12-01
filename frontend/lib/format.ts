export function money(v: number | null | undefined, digits = 2, currency = "USD"): string {
  if (v === null || v === undefined || Number.isNaN(v)) return "–";
  const s = Math.abs(v).toLocaleString("en-US", { minimumFractionDigits: digits, maximumFractionDigits: digits });
  const sym = currency === "USD" ? "$" : "";
  const suffix = currency === "USD" ? "" : ` ${currency}`;
  return `${v < 0 ? "-" : ""}${sym}${s}${suffix}`;
}

export function money0(v: number | null | undefined): string {
  return money(v, 0);
}

// Dates from the API are plain YYYY-MM-DD calendar dates; parse them as local dates (no TZ shift).
export function parseDay(s: string): Date {
  const [y, m, d] = s.slice(0, 10).split("-").map(Number);
  return new Date(y, m - 1, d);
}

export function day(s: string | null | undefined, opts: Intl.DateTimeFormatOptions = { month: "short", day: "numeric" }): string {
  if (!s) return "–";
  return parseDay(s).toLocaleDateString("en-US", opts);
}

export function dayWithWeekday(s: string | null | undefined): string {
  return day(s, { weekday: "short", month: "short", day: "numeric" });
}

export function monthLabel(m: string, long = true): string {
  const [y, mo] = m.split("-").map(Number);
  return new Date(y, mo - 1, 1).toLocaleDateString("en-US", long ? { month: "long", year: "numeric" } : { month: "short" });
}

// Timestamps (UTC ISO) shown in the user's configured time zone.
export function dateTime(iso: string | null | undefined, timeZone?: string): string {
  if (!iso) return "never";
  return new Date(iso).toLocaleString("en-US", {
    timeZone,
    month: "short",
    day: "numeric",
    hour: "numeric",
    minute: "2-digit",
  });
}

export function relative(iso: string | null | undefined, nowIso?: string): string {
  if (!iso) return "never";
  const now = nowIso ? new Date(nowIso).getTime() : Date.now();
  const diff = Math.round((now - new Date(iso).getTime()) / 60000);
  if (Math.abs(diff) < 1) return "just now";
  if (diff < 0) return "in the future";
  if (diff < 60) return `${diff} min ago`;
  if (diff < 60 * 24) return `${Math.round(diff / 60)} h ago`;
  return `${Math.round(diff / 1440)} days ago`;
}

export const FREQ_LABEL: Record<string, string> = {
  weekly: "weekly",
  monthly: "monthly",
  quarterly: "every 3 months",
  annual: "yearly",
};

export function hourLabel(h: number): string {
  const ampm = h < 12 ? "AM" : "PM";
  const hh = h % 12 === 0 ? 12 : h % 12;
  return `${hh}:00 ${ampm}`;
}
