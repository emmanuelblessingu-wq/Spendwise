import type { Metadata, Viewport } from "next";
import { Suspense } from "react";
import Shell from "@/components/Shell";
import "./globals.css";

export const metadata: Metadata = {
  title: "SpendWise",
  description: "See where your money goes, get warned before recurring charges, and review subscriptions.",
};

export const viewport: Viewport = {
  width: "device-width",
  initialScale: 1,
  themeColor: [
    { media: "(prefers-color-scheme: light)", color: "#f6f4ef" },
    { media: "(prefers-color-scheme: dark)", color: "#111816" },
  ],
};

export default function RootLayout({ children }: LayoutProps<"/">) {
  return (
    <html lang="en">
      <body>
        {/* Shell reads the pathname (client-side auth/onboarding routing), so it sits inside Suspense. */}
        <Suspense fallback={<div className="main loading">Loading…</div>}>
          <Shell>{children}</Shell>
        </Suspense>
      </body>
    </html>
  );
}
