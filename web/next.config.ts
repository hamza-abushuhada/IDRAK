import type { NextConfig } from "next";

// Screens that became a tab of a merged page, or a section of Settings. Every
// old path still resolves: a bookmark, a link in an email digest, a link the
// API built (money-leak "fix it" buttons point at /app/employees?highlight=…)
// and anything Idrak AI navigated to all land on the right tab. Next appends
// the request's own query to the destination, so ?highlight=, ?filter= and
// friends survive the hop.
//
// `permanent: false` (307) on purpose: these are our own product paths, and a
// 308 would be cached in users' browsers past any later change of mind.
const MOVED: [from: string, to: string][] = [
  // → Products & stock
  ["/app/insights/reorder", "/app/products?tab=reorder"],
  ["/app/insights/basket", "/app/products?tab=basket"],
  // The price simulator now lives inside a product, which this path does not
  // name, so it lands on the product list where you pick one.
  ["/app/insights/simulator", "/app/products"],
  // → Customers
  ["/app/insights/customers", "/app/customers?tab=insights"],
  // → Insights
  ["/app/insights/leaks", "/app/insights?tab=leaks"],
  ["/app/insights/forecast", "/app/insights?tab=forecast"],
  ["/app/goals", "/app/insights?tab=goals"],
  ["/app/alerts", "/app/insights?tab=alerts"],
  // → Operations
  ["/app/branches", "/app/operations?tab=branches"],
  ["/app/employees", "/app/operations?tab=employees"],
  // → Settings
  ["/app/compliance", "/app/settings/compliance"],
];

const nextConfig: NextConfig = {
  distDir: process.env.NEXT_DIST_DIR || ".next",
  poweredByHeader: false,
  async redirects() {
    return MOVED.flatMap(([from, to]) => [
      // Both locales, and the locale-less path for anything that linked without one.
      { source: `/ar${from}`, destination: `/ar${to}`, permanent: false },
      { source: `/en${from}`, destination: `/en${to}`, permanent: false },
      { source: from, destination: to, permanent: false },
    ]);
  },
  async headers() {
    return [
      {
        source: "/:path*",
        headers: [
          { key: "X-Content-Type-Options", value: "nosniff" },
          { key: "X-Frame-Options", value: "DENY" },
          { key: "Referrer-Policy", value: "strict-origin-when-cross-origin" },
          { key: "Permissions-Policy", value: "camera=(), microphone=(), geolocation=()" },
        ],
      },
    ];
  },
};

export default nextConfig;
