"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { createContext, useCallback, useContext, useEffect, useState } from "react";
import { api, type Health, type InboxItem, type Me } from "@/lib/api";
import { relative } from "@/lib/format";
import DevPanel from "./DevPanel";

type AppCtx = {
  me: Me | null;
  refreshMe: () => Promise<void>;
  unread: number;
  refreshUnread: () => Promise<void>;
  // bumped whenever demo/background actions change data, so pages can refetch
  dataVersion: number;
  bumpData: () => void;
};

const Ctx = createContext<AppCtx>({
  me: null,
  refreshMe: async () => {},
  unread: 0,
  refreshUnread: async () => {},
  dataVersion: 0,
  bumpData: () => {},
});

export const useApp = () => useContext(Ctx);

const PUBLIC = ["/login", "/register"];
// Home -> Spending -> Subscriptions -> Insights. Inbox (bell) and Settings (account menu) live on the right.
const NAV = [
  { href: "/", label: "Home", match: (p: string) => p === "/" },
  { href: "/spending", label: "Spending", match: (p: string) => p.startsWith("/spending") || p.startsWith("/transactions") },
  { href: "/subscriptions", label: "Subscriptions", match: (p: string) => p.startsWith("/subscriptions") },
  { href: "/insights", label: "Insights", match: (p: string) => p.startsWith("/insights") || p.startsWith("/reports") },
];

/** "Updated 2 hours ago" with a status dot; amber when something needs attention. */
function SyncStatus({ dataVersion, now }: { dataVersion: number; now: string }) {
  const [health, setHealth] = useState<Health | null>(null);
  useEffect(() => {
    api<{ health: Health }>("/api/connections", { redirectOn401: false })
      .then((r) => setHealth(r.health))
      .catch(() => setHealth(null));
  }, [dataVersion]);
  if (!health) return null;
  let tone = "good";
  let text: string;
  if (!health.has_connections) {
    tone = "neutral";
    text = "No accounts connected";
  } else if (health.problems.some((p) => p.kind === "reauth_required" || p.kind === "error")) {
    tone = "warning";
    text = "Reconnect needed";
  } else if (health.problems.length && health.problems.every((p) => p.kind === "importing")) {
    tone = "neutral";
    text = "Importing history…";
  } else if (health.problems.length) {
    tone = "warning";
    text = health.oldest_successful_sync ? `Updated ${relative(health.oldest_successful_sync, now)} · incomplete` : "Data incomplete";
  } else {
    text = health.oldest_successful_sync ? `Updated ${relative(health.oldest_successful_sync, now)}` : "Not synced yet";
  }
  return (
    <Link href="/settings" className={`sync-pill ${tone}`} title="Account connections and data freshness">
      <span className="sync-dot" aria-hidden />
      {text}
    </Link>
  );
}

function AccountMenu({ me }: { me: Me }) {
  const [open, setOpen] = useState(false);
  const initial = (me.name || me.email).trim().charAt(0).toUpperCase();
  useEffect(() => {
    if (!open) return;
    const close = (e: MouseEvent | KeyboardEvent) => {
      if (e instanceof KeyboardEvent && e.key !== "Escape") return;
      if (e instanceof MouseEvent && (e.target as HTMLElement).closest(".acct-menu")) return;
      setOpen(false);
    };
    document.addEventListener("mousedown", close);
    document.addEventListener("keydown", close);
    return () => {
      document.removeEventListener("mousedown", close);
      document.removeEventListener("keydown", close);
    };
  }, [open]);
  return (
    <div className="acct-menu">
      <button className="avatar" aria-haspopup="menu" aria-expanded={open} aria-label="Account menu" onClick={() => setOpen((o) => !o)}>
        {initial}
      </button>
      {open && (
        <div className="menu" role="menu">
          <div className="menu-head">
            <b>{me.name || "Your account"}</b>
            <span className="small muted">{me.email}</span>
          </div>
          <Link role="menuitem" href="/settings" onClick={() => setOpen(false)}>Settings</Link>
          <Link role="menuitem" href="/upload" onClick={() => setOpen(false)}>Upload a statement</Link>
          <Link role="menuitem" href="/inbox" onClick={() => setOpen(false)}>Notifications</Link>
        </div>
      )}
    </div>
  );
}

export default function Shell({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
  const router = useRouter();
  const [me, setMe] = useState<Me | null>(null);
  const [checked, setChecked] = useState(false);
  const [unread, setUnread] = useState(0);
  const [dataVersion, setDataVersion] = useState(0);
  const isPublic = PUBLIC.includes(pathname);

  const refreshMe = useCallback(async () => {
    try {
      setMe(await api<Me>("/api/me", { redirectOn401: false }));
    } catch {
      setMe(null);
    } finally {
      setChecked(true);
    }
  }, []);

  const refreshUnread = useCallback(async () => {
    try {
      const n = await api<{ inbox: InboxItem[] }>("/api/notifications", { redirectOn401: false });
      setUnread(n.inbox.filter((e) => !e.read).length);
    } catch {
      /* not signed in */
    }
  }, []);

  const bumpData = useCallback(() => {
    setDataVersion((v) => v + 1);
    void refreshUnread();
    void refreshMe();
  }, [refreshUnread, refreshMe]);

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- initial session check
    void refreshMe();
  }, [refreshMe, pathname]);

  useEffect(() => {
    if (!checked) return;
    if (!me && !isPublic) router.replace("/login");
    else if (me && isPublic) router.replace(me.onboarded ? "/" : "/onboarding");
    else if (me && !me.onboarded && pathname !== "/onboarding") router.replace("/onboarding");
  }, [checked, me, isPublic, pathname, router]);

  useEffect(() => {
    if (!me) return;
    // eslint-disable-next-line react-hooks/set-state-in-effect -- load unread badge
    void refreshUnread();
    const t = setInterval(refreshUnread, 60000);
    return () => clearInterval(t);
  }, [me, refreshUnread]);

  const ctx: AppCtx = { me, refreshMe, unread, refreshUnread, dataVersion, bumpData };

  if (isPublic) return <Ctx.Provider value={ctx}>{children}</Ctx.Provider>;
  if (!checked || !me) return <div className="main loading">Loading…</div>;
  if (pathname === "/onboarding")
    return (
      <Ctx.Provider value={ctx}>
        {children}
        {me.dev_mode && <DevPanel />}
      </Ctx.Provider>
    );

  return (
    <Ctx.Provider value={ctx}>
      <a href="#main" className="sr-only">Skip to content</a>
      <header className="topbar">
        <div className="topbar-inner">
          <Link href="/" className="brand">SpendWise</Link>
          <nav className="nav" aria-label="Main">
            {NAV.map((n) => (
              <Link key={n.href} href={n.href} aria-current={n.match(pathname) ? "page" : undefined}>
                {n.label}
              </Link>
            ))}
          </nav>
          <div className="topbar-right">
            <SyncStatus dataVersion={dataVersion} now={me.now} />
            <Link href="/inbox" className="icon-btn" aria-label={unread ? `Notifications, ${unread} unread` : "Notifications"}
                  aria-current={pathname.startsWith("/inbox") ? "page" : undefined}>
              <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden>
                <path d="M6 8a6 6 0 0 1 12 0c0 7 3 9 3 9H3s3-2 3-9" /><path d="M10.3 21a1.94 1.94 0 0 0 3.4 0" />
              </svg>
              {unread > 0 && <span className="count-pill">{unread}</span>}
            </Link>
            <AccountMenu me={me} />
          </div>
        </div>
      </header>
      <main id="main" className="main">{children}</main>
      {me.dev_mode && <DevPanel />}
    </Ctx.Provider>
  );
}
