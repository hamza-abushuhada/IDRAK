"use client";
import { useCallback, useMemo } from "react";
import { useTx } from "@/i18n";
import { api } from "@/lib/api";
import { useApiQuery } from "@/lib/useApi";
import { ErrorBox } from "@/components/app/kit";
import { useSetParams, useParamState } from "@/components/insights/common";
import ExportMenu from "./ExportMenu";
import ReportFilters, { type FilterPatch } from "./Filters";
import ReportView, { ReportSkeleton } from "./ReportView";
import { usePrintReport } from "./usePrintReport";
import type { Catalog, ReportCard, ReportDoc, ReportQuery } from "./types";

// One report, open. The filter state lives in the URL, so a report a merchant
// sends to their accountant as a link opens on exactly the same figures, and
// the export menu hands the API that same query string — which is why the file
// and the screen cannot disagree about what period they cover.

function useQueryState(spec: ReportCard): [ReportQuery, (p: FilterPatch) => void] {
  const setParams = useSetParams();
  const [period] = useParamState("period", "last_30");
  const [start] = useParamState("start", "");
  const [end] = useParamState("end", "");
  const [compare] = useParamState("compare", "previous");
  const [branch] = useParamState("branch_id", "");
  const [granularity] = useParamState("granularity", "day");
  const [stockView] = useParamState("stock_view", "all");
  const [page] = useParamState("page", "1");

  const value = useMemo<ReportQuery>(() => ({
    period: (period || "last_30") as ReportQuery["period"],
    start, end,
    compare: (spec.supports_compare ? compare : "none") as ReportQuery["compare"],
    branch_id: spec.supports_branch ? branch : "",
    granularity: granularity || "day",
    stock_view: stockView || "all",
    page: Math.max(1, Number(page) || 1),
  }), [period, start, end, compare, branch, granularity, stockView, page, spec]);

  const set = useCallback((patch: FilterPatch) => {
    const next: Record<string, string> = {};
    for (const [k, v] of Object.entries(patch)) next[k] = v === undefined || v === null ? "" : String(v);
    if (next.page === "1") next.page = "";
    setParams(next);
  }, [setParams]);

  return [value, set];
}

/** The query string the API gets — and the exact one the export menu reuses. */
function toSearch(q: ReportQuery, spec: ReportCard, forExport: boolean): string {
  const p = new URLSearchParams();
  p.set("period", q.period);
  if (q.period === "custom") {
    if (q.start) p.set("start", q.start);
    if (q.end) p.set("end", q.end);
  }
  p.set("compare", spec.supports_compare ? q.compare : "none");
  if (spec.supports_branch && q.branch_id) p.set("branch_id", q.branch_id);
  if (spec.extras.includes("granularity")) p.set("granularity", q.granularity);
  if (spec.extras.includes("stock_view")) p.set("stock_view", q.stock_view);
  // A file is never one page of a table, so the page number is left off it.
  if (!forExport && q.page > 1) p.set("page", String(q.page));
  return p.toString();
}

export default function ReportScreen({ spec, catalog }: { spec: ReportCard; catalog: Catalog }) {
  const tx = useTx();
  const [query, setQuery] = useQueryState(spec);

  const incomplete = query.period === "custom" && !(query.start && query.end);
  const search = toSearch(query, spec, false);
  const exportSearch = toSearch(query, spec, true);

  const q = useApiQuery<ReportDoc>(incomplete ? null : `/reports/view/${spec.id}?${search}`,
                                   { staleTime: 60_000, placeholderData: (p) => p });
  const loadFull = useCallback(() => api<ReportDoc>(`/reports/view/${spec.id}?${exportSearch}&full=true`), [spec.id, exportSearch]);
  const { shown, print, printing } = usePrintReport(q.data, loadFull);

  return (
    <div>
      <div className="no-print mb-4 flex flex-wrap items-end justify-between gap-3">
        <div className="min-w-0">
          <p className="mb-1 text-[11.5px] font-medium uppercase tracking-[.14em] text-terra">
            {tx("Report", "تقرير")}
          </p>
          <h1 className="font-serif text-[26px] leading-tight text-ink sm:text-[30px]">
            {tx(spec.title.en, spec.title.ar)}
          </h1>
        </div>
        <ExportMenu reportId={spec.id} query={exportSearch} disabled={!q.data} onPrint={print} printing={printing} />
      </div>

      <ReportFilters spec={spec} value={query} onChange={setQuery}
        branches={catalog.branches} dataRange={catalog.data_range} disabled={q.isFetching && !q.data} />

      {incomplete ? (
        <p className="py-10 text-center text-[13.5px] text-ink-3">
          {tx("Pick a start and an end date to run this report.",
            "اختر تاريخ بداية ونهاية لتشغيل هذا التقرير.")}
        </p>
      ) : q.error ? (
        <ErrorBox error={q.error} retry={() => q.refetch()} />
      ) : !shown ? (
        <ReportSkeleton />
      ) : (
        <div className={q.isFetching ? "opacity-60 transition-opacity" : undefined}>
          <ReportView doc={shown} onPage={(page) => setQuery({ page })} />
        </div>
      )}
    </div>
  );
}
