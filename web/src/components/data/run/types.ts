

type Score = { score: number; dimensions: Record<string, number> };
type Issue = { key: string; kind: "fix" | "flag"; title_en: string; title_ar: string; category: string; count: number; examples: { before: string; after: string; column: string }[] };
export type Identity = Record<string, string[]>;
export type Cluster = { column: string; field: string; canonical: string; variants: { value: string; count: number; identity?: Identity }[]; rows: number };
export type Conflict = { column: string; field: string; value: string; identity: Identity; rows: number; others: string[] };
export type Run = {
  id: string; upload_id: string; file_name: string; status: string; entity: string; score_before: Score; score_after: Score; columns: string[];
  stats: { rows_before: number; rows_after: number; issues: Issue[]; clusters: Cluster[]; conflicts?: Conflict[]; flag_count: number; memory_hits: number; import?: Record<string, number | string[]>; learned_rules?: number;
    skipped?: { count: number; items: { row: number | null; reason: string; reason_ar: string; data: Record<string, string> }[] };
    branches_created?: string[];
    tax?: { receipts: number; value: number; unread: number; unread_sample: string[]; missing?: number; missing_sample?: string[] };
    returns?: { lines: number; invoices: number; value: number; imported?: boolean } };
  rule_status: Record<string, { proposed: number; approved: number; rejected: number }>; totals: { proposed: number; approved: number; rejected: number };
  safety_tiers?: Record<string, string>; imported_at: string | null; reverted_at: string | null; batch_id: string | null;
};
type Cell = { v: string; change: { id: string; new_value: string; rule: string; status: string; confidence: number } | null; flag: string | null };
export type Grid = { columns: string[]; total: number; rows: { i: number; cells: Cell[]; row_change: { rule: string; new_value: string; status: string } | null }[] };
