type Branch = { id: string; name: string; name_ar: string | null };
export type OrgDetail = { id: string; name: string; name_ar: string | null; tax_number: string | null; monthly_rent: number; branches: Branch[]; data_range?: { first_day: string | null; last_day: string | null } };

type Kpis = { revenue: number; gross_sales?: number; gross_profit?: number | null; returns_profit?: number | null; tx: number; discounts: number; voids: number; returns?: number; returns_value?: number; customers: number; profit: number | null; units: number; basket: number; margin: number | null; units_per_tx: number;
  tax?: number; shipping?: number; fees?: number; collected?: number;
  profit_incomplete?: number; cost_coverage_pct?: number | null;
  lines_without_cost?: number; cost_lines?: number; revenue_without_cost?: number };
type Deltas = Partial<Record<"revenue" | "profit" | "tx" | "basket" | "margin" | "customers" | "discounts", number | null>>;
export type Dashboard = {
  range: { start: string; end: string; days: number };
  kpis: Kpis;
  deltas: Deltas;
  series: { d: string; revenue: number; tx: number; profit: number | null }[];
  top_products: { id: string; name: string; name_ar: string | null; qty: number; revenue: number; profit: number | null; margin: number | null }[];
  categories: { name: string; name_ar: string | null; revenue: number; profit: number | null; margin: number | null }[];
  heatmap: { dow: number; h: number; n: number }[];
  payments: { m: string; n: number; revenue: number }[];
  branches: { id: string; name: string; name_ar: string | null; revenue: number; tx: number; prev_revenue: number; basket: number; growth: number | null }[];
  goals: { branch_id: string; name: string; name_ar: string | null; target: number; actual: number; pace: number }[];
  channels?: { channel: string; tx: number; revenue: number; profit: number | null }[];
};

export type LeakKind = "dead_stock" | "below_cost" | "cashier_anomaly" | "shrinkage" | "expiring" | "supplier_price" | "stockout" | "returns";
export type LeakItem = Record<string, string | number | null | undefined>;
export type Leak = { kind: LeakKind; severity: "high" | "medium" | "low"; amount_jod: number | null; title: string; title_ar: string; body: string; body_ar: string; link: string; items: LeakItem[] };
export type Leaks = { items: Leak[]; total_monthly: number; tied_up: number; checked?: boolean };

type Named = { id: string; name: string; name_ar: string | null };
export type ForecastBasis = { history_days: number; selling_days: number; units: number; min_history_days: number; min_selling_days: number };
export type Forecast = {
  actual: { d: string; q: number; ramadan: boolean }[];
  forecast: { d: string; q: number; low: number; high: number; ramadan: boolean }[];
  sufficient: boolean; basis: ForecastBasis;
  uplift_ramadan: number | null; avg_daily: number | null; next30_qty: number | null; next30_revenue: number | null; unit_price: number | null;
  events: { d: string; en: string; ar: string; in_days: number }[];
  ramadan_in_days: number | null;
  today: string; data_end: string;
  ramadan_movers: { id: string; name: string; name_ar: string | null; ram_daily: number; base_daily: number; uplift: number }[];
  products: Named[];
  categories: Named[];
};

export type Urgency = "critical" | "soon" | "planned";
export type ReorderLine = {
  product_id: string; name: string; name_ar: string | null; branch_id: string; branch: string; branch_ar: string | null;
  stock: number; daily: number; on_order: number; suggested_qty: number; cover_days: number | null; urgency: Urgency; amount: number; cost: number; cost_known?: boolean;
};
export type ReorderGroup = { supplier_id: string | null; supplier: string | null; supplier_ar: string | null; email: string | null; phone: string | null; total: number; critical: number; lines: ReorderLine[] };
export type Reorder = { groups: ReorderGroup[]; total: number; lines: number; critical: number; ramadan_in_days: number;
  lines_without_cost?: number; history_days?: number; min_history_days?: number; sufficient?: boolean };
export type EmailResult = { ok: boolean; error?: string; delivered_to?: string[] };
export type POResult = { ok: boolean; purchase_orders: { id: string; po_number: string; total: number; email: EmailResult; branch: string; branch_ar: string | null; text: string; whatsapp_url: string }[] };

type Segment = { key: string; en: string; ar: string; count: number; revenue: number };
type RfmCoverage = { total: number; active: number; qualifies_for_segments: boolean; min_customers_for_segments: number };
export type Rfm = { segments: Segment[]; coverage?: RfmCoverage };

export type Goal = { id: string; branch_id: string; branch: string | null; branch_ar: string | null; metric: string; period_month: string; target: number; actual: number; pace: number };

export type AlertMetric = "stock_below_reorder" | "daily_sales_drop_pct" | "discount_rate_pct" | "expiring_items" | "revenue_below";
export type AlertRule = {
  id: string; name: string; metric: AlertMetric; operator: ">" | "<"; threshold: number; channel: string; phone: string | null; sent?: { email?: boolean; whatsapp?: boolean };
  is_active: boolean; current: number | null; triggered: boolean; last_triggered_at: string | null;
};

export type ComplianceIssue = { key: string; severity: "high" | "medium" | "low"; en: string; ar: string; count: number; items?: Record<string, unknown>[]; link?: string };
export type Compliance = { score: number; invoices_checked: number; days: number; issues: ComplianceIssue[]; tax_number: string | null; checklist: { en: string; ar: string; ok: boolean }[] };
