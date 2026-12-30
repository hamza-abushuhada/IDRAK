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
  { from: "/waitlist", to: "/signup" },
];

const origin = (url?: string) => { try { return url ? new URL(url).origin : ""; } catch { return ""; } };
const supabase = origin(process.env.NEXT_PUBLIC_SUPABASE_URL);
const dev = process.env.NODE_ENV !== "production";

/** Only reported in the browser's console for now, never blocked: turn it on once real visits show nothing is missing. */
const PAGE_RULES = [
  "default-src 'self'",
  `script-src 'self' 'unsafe-inline'${dev ? " 'unsafe-eval'" : ""}`,
  "style-src 'self' 'unsafe-inline'",
  "img-src 'self' data: blob: https:",
  "font-src 'self' data:",
  "media-src 'self' blob:",
  "worker-src 'self' blob:",
  ["connect-src 'self'", origin(process.env.NEXT_PUBLIC_API_URL) || "http://localhost:8000", origin(process.env.NEXT_PUBLIC_PREVIEW_API_URL),
    supabase, supabase.replace(/^http/, "ws"), origin(process.env.NEXT_PUBLIC_LAB_URL), dev ? "ws:" : ""].filter(Boolean).join(" "),
  "form-action 'self'",
].join("; ");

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
          { key: "Content-Security-Policy", value: "frame-ancestors 'none'; object-src 'none'; base-uri 'self'" },
          { key: "Content-Security-Policy-Report-Only", value: PAGE_RULES },
          { key: "Referrer-Policy", value: "strict-origin-when-cross-origin" },
          { key: "Permissions-Policy", value: "camera=(), microphone=(), geolocation=()" },
        ],
      },
    ];
  },
};

export default nextConfig;
