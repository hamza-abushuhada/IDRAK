// The shape the API hands back for every report. It mirrors
// api/app/services/reports/document.py — one document, rendered here and
// written into the PDF, the workbook and the CSV by the same figures.

export type Txt = { en: string; ar: string };

export type Fmt = "money" | "money0" | "money3" | "int" | "num" | "pct" | "date" | "text" | "qty";

export type ReportId =
  | "business_overview" | "sales_performance" | "profitability" | "inventory"
  | "customers" | "branch_performance" | "employee_performance" | "suppliers"
  | "money_leaks" | "sales_channels";

export type ReportCard = {
  id: ReportId;
  title: Txt;
  blurb: Txt;
  icon: string;
  extras: string[];
  supports_compare: boolean;
  supports_branch: boolean;
  period_scoped: boolean;
};

export type Branch = { id: string; name: string; name_ar: string | null };

export type Catalog = {
  org: { name: string; name_ar: string | null; city: string | null; currency: string };
  branches: Branch[];
  data_range: { first_day: string | null; last_day: string | null } | null;
  reports: ReportCard[];
};

export type Kpi = {
  key: string;
  label: Txt;
  value: number | null;
  format: Fmt;
  delta: number | null;
  inverse: boolean;
  note: Txt | null;
  /** Why there is no number. When set, no value is shown — ever a zero. */
  unavailable: Txt | null;
};

export type Col = {
  key: string;
  label: Txt;
  format: Fmt;
  align: "start" | "end";
  /** Decimals for this whole money column, decided by the API from its rows. */
  decimals?: number | null;
};

export type Cell = string | number | null | Txt;
export type Row = Record<string, Cell | undefined>;

export type Table = {
  columns: Col[];
  rows: Row[];
  total: number;
  page: number;
  page_size: number | null;
  totals_row: Row | null;
};

export type Chart = {
  kind: "line" | "bar" | "hbar" | "donut" | "stacked";
  x: (string | Txt)[];
  series: { name: Txt; data: (number | null)[]; format: Fmt }[];
  x_format: Fmt;
};

export type Finding = {
  title_i18n: Txt;
  body: Txt;
  amount: number | null;
  basis: Txt;
  tone: "high" | "medium" | "low" | string;
  kind?: string;
  link?: string | null;
};

export type Section = {
  key: string;
  title: Txt;
  note: Txt | null;
  chart: Chart | null;
  table: Table | null;
  findings: Finding[];
};

export type ReportDoc = {
  report: ReportId;
  title: Txt;
  org: { name: string; name_ar: string | null; city: string | null; tax_number: string | null; currency: string };
  filters: {
    period: { preset: string; label: Txt; start: string; end: string; days: number };
    compare: { mode: "previous" | "year" | "none"; label: Txt; start: string | null; end: string | null };
    branch: Branch | null;
    anchor: string;
    granularity?: string;
    stock_view?: string;
  };
  generated_at: string;
  currency: string;
  data_range: { first_day: string | null; last_day: string | null } | null;
  summary: Txt[];
  kpis: Kpi[];
  sections: Section[];
  notes: Txt[];
  unavailable: { metric: Txt; why: Txt }[];
};

export type PeriodPreset =
  | "today" | "yesterday" | "last_7" | "last_30" | "this_month" | "last_month"
  | "this_year" | "custom";

export type ReportQuery = {
  period: PeriodPreset;
  start: string;
  end: string;
  compare: "previous" | "year" | "none";
  branch_id: string;
  granularity: string;
  stock_view: string;
  page: number;
};
