"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";

/** Spending has two views: the overview (categories, merchants, trend) and the full transaction list. */
export default function SpendingTabs() {
  const pathname = usePathname();
  const tabs = [
    { href: "/spending", label: "Overview" },
    { href: "/transactions", label: "Transactions" },
  ];
  return (
    <nav className="tabs" aria-label="Spending views">
      {tabs.map((t) => (
        <Link key={t.href} href={t.href} aria-current={pathname.startsWith(t.href) ? "page" : undefined}>
          {t.label}
        </Link>
      ))}
    </nav>
  );
}
