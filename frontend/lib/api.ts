// Typed fetch helper for the SpendWise FastAPI backend (proxied at /api by next.config rewrites).

export class ApiError extends Error {
  status: number;
  code?: string;
  constructor(status: number, message: string, code?: string) {
    super(message);
    this.status = status;
    this.code = code;
  }
}

const PUBLIC_PATHS = ["/login", "/register"];

function detailMessage(detail: unknown): { message: string; code?: string } {
  if (!detail) return { message: "Something went wrong." };
  if (typeof detail === "string") return { message: detail };
  if (Array.isArray(detail)) {
    // FastAPI validation errors
    const first = detail[0] as { msg?: string; loc?: string[] } | undefined;
    const field = first?.loc?.[first.loc.length - 1];
    const msg = (first?.msg ?? "Invalid input").replace(/^Value error, /, "");
    return { message: field && field !== "body" ? `${field}: ${msg}` : msg };
  }
  if (typeof detail === "object") {
    const d = detail as { message?: string; code?: string };
    return { message: d.message ?? "Something went wrong.", code: d.code };
  }
  return { message: String(detail) };
}

export async function api<T = unknown>(
  path: string,
  opts: { method?: "GET" | "POST" | "PUT" | "PATCH" | "DELETE"; body?: unknown; redirectOn401?: boolean } = {},
): Promise<T> {
  const method = opts.method ?? "GET";
  const headers: Record<string, string> = { Accept: "application/json" };
  if (method !== "GET") {
    headers["X-SpendWise"] = "1";
    headers["Content-Type"] = "application/json";
  }
  let res: Response;
  try {
    res = await fetch(path, {
      method,
      headers,
      credentials: "same-origin",
      body: opts.body === undefined ? (method === "GET" ? undefined : "{}") : JSON.stringify(opts.body),
      cache: "no-store",
    });
  } catch {
    throw new ApiError(0, "Can't reach SpendWise. Is the backend running?");
  }
  if (res.status === 401 && opts.redirectOn401 !== false && typeof window !== "undefined") {
    // Plain module (no router access): a full navigation also clears any stale client state after sign-out.
    // eslint-disable-next-line @next/next/no-location-assign-relative-destination
    if (!PUBLIC_PATHS.includes(window.location.pathname)) window.location.assign("/login");
  }
  const text = await res.text();
  let data: unknown = null;
  try {
    data = text ? JSON.parse(text) : null;
  } catch {
    data = text;
  }
  if (!res.ok) {
    const { message, code } = detailMessage((data as { detail?: unknown } | null)?.detail ?? data);
    throw new ApiError(res.status, message, code);
  }
  return data as T;
}

export function qs(params: Record<string, string | string[] | undefined | null>): string {
  const sp = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) {
    if (v === undefined || v === null || v === "") continue;
    if (Array.isArray(v)) v.forEach((x) => sp.append(k, x));
    else sp.set(k, v);
  }
  const s = sp.toString();
  return s ? `?${s}` : "";
}

// ------------------------------------------------------------------ types (mirror backend/app/main.py)
export type Me = {
  user_id: string;
  email: string;
  name: string | null;
  phone: string | null;
  passkeys: number;
  time_zone: string;
  account_status: string;
  onboarded: boolean;
  created_at: string;
  active_sessions: number;
  dev_mode: boolean;
  now: string;
};

export type Institution = { id: string; name: string; supported: boolean; description: string };

export type Account = {
  account_id: string;
  name: string;
  mask: string | null;
  account_type: string;
  subtype: string | null;
  currency: string;
  institution?: string;
  connection_status?: string;
};

export type Connection = {
  connection_id: string;
  provider: string;
  institution_id: string;
  institution: string;
  status: "active" | "syncing" | "error" | "reauth_required" | "disconnected";
  error_message: string | null;
  last_sync: string | null;
  last_attempt: string | null;
  history_start: string | null;
  created_at: string;
  accounts: Account[];
};

export type HealthProblem = {
  connection_id: string;
  institution: string;
  kind: "error" | "reauth_required" | "stale" | "delayed" | "upload_outdated" | "importing";
  message: string;
  account_id?: string | null;
};

export type Health = {
  has_connections: boolean;
  complete: boolean;
  oldest_successful_sync: string | null;
  problems: HealthProblem[];
  history_start: string | null;
};

export type SyncResult = {
  ok: boolean;
  added?: number;
  modified?: number;
  removed?: number;
  quarantined?: number;
  error?: string;
  status?: string;
};

export type CategoryRow = { category: string; spent: number; refunds: number; net: number; previous: number };

export type Dashboard = {
  month: string;
  is_current: boolean;
  through: string;
  months: string[];
  total: number;
  gross: number;
  refunds: number;
  previous: { month: string; start: string; end: string; total: number };
  categories: CategoryRow[];
  merchants: { merchant: string; total: number; count: number; category: string }[];
  excluded: Partial<Record<"transfer" | "card_payment" | "income", { total: number; count: number }>>;
  trend: { month: string; total: number; partial: boolean }[];
  notes: string[];
  data_health: Health;
  upcoming: { recurring_id: string; merchant: string; amount: number; date: string; confidence: Confidence }[];
};

export type Transaction = {
  transaction_id: string;
  date: string;
  description: string;
  merchant: string;
  amount: number;
  currency: string;
  category: string;
  kind: "spending" | "refund" | "income" | "transfer" | "card_payment";
  category_source: "rules" | "user" | "provider";
  status: "pending" | "posted";
  account_id: string;
  account_name: string;
  mask: string | null;
};

export type Confidence = "high" | "medium" | "low";
export type UserStatus = "unreviewed" | "keep" | "review" | "canceled" | "dismissed";

export type Recurring = {
  recurring_id: string;
  merchant: string;
  category: string;
  kind: "subscription" | "bill";
  kind_source: string;
  frequency: "weekly" | "monthly" | "quarterly" | "annual";
  predicted_amount: number;
  previous_amount: number | null;
  price_changed_on: string | null;
  currency: string;
  predicted_date: string | null;
  last_charge_date: string;
  first_charge_date: string;
  charge_count: number;
  confidence: Confidence;
  confidence_reasons: string[];
  user_status: UserStatus;
  user_confirmed: boolean;
  status_changed_at: string | null;
  keep_amount: number | null;
  charged_after_cancel: boolean;
  trial_ends_on: string | null;
  active: boolean;
  monthly_equivalent: number;
  annual_cost: number;
  alert_eligible: boolean;
};

export type Recommendation = {
  recurring_id: string;
  merchant: string;
  reason: string;
  predicted_amount: number;
  frequency: string;
  monthly_equivalent: number;
  annual_cost: number;
};

export type InboxItem = {
  event_id: string;
  event_type: "charge_alert" | "upcoming_notice" | "confirm_recurring" | "weekly_summary" | "sync_problem";
  recurring_id: string | null;
  report_id: string | null;
  scheduled_time: string;
  delivery_status: string;
  title: string;
  body: string;
  push_title: string | null;
  push_body: string | null;
  read: boolean;
  delivered_at: string | null;
};

export type ScheduledItem = {
  event_id: string;
  event_type: string;
  recurring_id: string | null;
  scheduled_time: string;
  title: string;
  push_title: string | null;
  push_body: string | null;
};

export type Report = {
  report_id: string;
  period: string;
  created_at: string;
  data_completeness: "complete" | "partial" | "unavailable";
  total_spending: number | null;
  start_local: string;
  end_local: string;
  dates: { start: string; end: string };
  total: number | null;
  refunds: number | null;
  previous_total: number | null;
  top_categories: { category: string; amount: number }[];
  insights: string[];
  recommendations: Recommendation[];
  upcoming: { merchant: string; amount: number; date: string }[];
  data_problems: HealthProblem[];
};

export type Prefs = {
  user_id: string;
  charge_alert_enabled: boolean;
  summary_enabled: boolean;
  privacy_setting: "hide_details" | "show_details";
  alert_hour: number;
  push_permission: "default" | "granted" | "denied";
  time_zone: string;
};

export type DevState = {
  now: string;
  local_today: string;
  push_outbox: { user_id: string; title: string; body: string; event_id: string }[];
  scheduled: ScheduledItem[];
};

export type Passkey = { credential_id: string; label: string; created_at: string; last_used_at: string | null };

export type Insight = {
  key: string;
  tone: "attention" | "positive" | "neutral";
  title: string;
  body: string;
  action: { label: string; href: string };
};
