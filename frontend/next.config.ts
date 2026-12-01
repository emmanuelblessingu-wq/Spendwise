import type { NextConfig } from "next";

const BACKEND = process.env.SPENDWISE_API_URL ?? "http://127.0.0.1:8000";

const nextConfig: NextConfig = {
  cacheComponents: true,
  partialPrefetching: true,
  // Let phones on the same Wi-Fi use the dev server: this Mac's .local name (stable) and its current IP.
  allowedDevOrigins: ["*.local", "10.0.0.245"],
  // Proxy the FastAPI backend so the session cookie stays same-origin.
  async rewrites() {
    return [{ source: "/api/:path*", destination: `${BACKEND}/api/:path*` }];
  },
};

export default nextConfig;
