import type { NextConfig } from "next";

type Moved = { from: string; to: string; tab?: string; param?: string };
const MOVED: Moved[] = [
  { from: "/app/assistant", to: "/app" },
  { from: "/app", tab: "dashboard", to: "/app/dashboard" },
  { from: "/app", param: "days", to: "/app/dashboard" },
  { from: "/app", param: "start", to: "/app/dashboard" },
  { from: "/app", param: "end", to: "/app/dashboard" },
  { from: "/app", param: "branch_id", to: "/app/dashboard" },
  { from: "/app/goals", to: "/app/dashboard" },
  { from: "/app/insights", tab: "goals", to: "/app/dashboard" },
  { from: "/app/products", tab: "suppliers", to: "/app/suppliers" },
  { from: "/app/products", tab: "reorder", to: "/app/reorder" },
  { from: "/app/insights/reorder", to: "/app/reorder" },
  { from: "/app/insights/basket", to: "/app/products" },
  { from: "/app/insights/simulator", to: "/app/products" },
  { from: "/app/insights/customers", to: "/app/customers" },
  { from: "/app/insights/leaks", to: "/app/insights?tab=leaks" },
  { from: "/app/insights/forecast", to: "/app/insights?tab=forecast" },
  { from: "/app/operations", tab: "employees", to: "/app/insights?tab=employees" },
  { from: "/app/operations", to: "/app/insights?tab=branches" },
  { from: "/app/branches", to: "/app/insights?tab=branches" },
  { from: "/app/employees", to: "/app/insights?tab=employees" },
  { from: "/app/integrations", to: "/app/data?tab=connect" },
  { from: "/app/insights", tab: "alerts", to: "/app/notifications?tab=rules" },
  { from: "/app/alerts", to: "/app/notifications?tab=rules" },
  { from: "/app/compliance", to: "/app/settings" },
  { from: "/app/settings/compliance", to: "/app/settings" },
];

const nextConfig: NextConfig = {
  distDir: process.env.NEXT_DIST_DIR || ".next",
  poweredByHeader: false,
  devIndicators: false,
  async redirects() {
    return MOVED.flatMap(({ from, to, tab, param }) => ["/ar", "/en", ""].map((locale) => ({
      source: `${locale}${from}`,
      destination: `${locale}${to}`,
      permanent: false,
      ...(tab || param ? { has: [{ type: "query" as const, key: param || "tab", value: tab }] } : {}),
    })));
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
