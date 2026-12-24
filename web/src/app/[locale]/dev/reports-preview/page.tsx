"use client";
/**
 * The Reports Centre rendered from invented data, for looking at.
 *
 * Development only — it returns nothing in a production build. It exists so the
 * centre and the ten reports can be photographed in both languages without a
 * database and without anyone's real figures: it renders the SAME components
 * the signed-in centre uses, fed by `api/tools/report_preview_server.py`.
 *
 *   cd api && python tools/report_preview_server.py
 *   cd web && npm run dev
 *   open /en/dev/reports-preview  and  /ar/dev/reports-preview
 *
 * It holds no logic of its own worth trusting: the authenticated page at
 * /app/reports is the real one, and the figures here are fiction.
 */
import { Suspense, lazy, useCallback, useEffect, useMemo, useState } from "react";
import { useTx } from "@/i18n";
import { Button } from "@/components/ui";
import { PageSkeleton } from "@/components/insights/common";
import CatalogGrid from "@/components/reports/CatalogGrid";
import ReportFilters from "@/components/reports/Filters";
import ReportView, { ReportSkeleton } from "@/components/reports/ReportView";
import { usePrintReport } from "@/components/reports/usePrintReport";
import type { Catalog, ReportCard, ReportDoc, ReportQuery } from "@/components/reports/types";

const PREVIEW_API = process.env.NEXT_PUBLIC_PREVIEW_API_URL || "http://127.0.0.1:8099";
const ExportMenu = lazy(() => import("@/components/reports/ExportMenu"));

const BLANK: ReportQuery = {
  period: "last_30", start: "", end: "", compare: "previous",
  branch_id: "", granularity: "day", stock_view: "all", page: 1,
};

export default function Preview() {
  if (process.env.NODE_ENV === "production") return null;
  return <Suspense fallback={<PageSkeleton />}><Harness /></Suspense>;
}

function Harness() {
  const tx = useTx();
  const [catalog, setCatalog] = useState<Catalog | null>(null);
  const [openId, setOpenId] = useState("");
  const [query, setQuery] = useState<ReportQuery>(BLANK);
  const [doc, setDoc] = useState<ReportDoc | null>(null);
  const [error, setError] = useState("");

  const spec = useMemo<ReportCard | null>(
    () => catalog?.reports.find((r) => r.id === openId) || null, [catalog, openId]);

  useEffect(() => {
    fetch(`${PREVIEW_API}/reports/catalog`)
      .then((r) => r.json()).then(setCatalog)
      .catch(() => setError("Start the preview API: cd api && python tools/report_preview_server.py"));
  }, []);

  const search = useMemo(() => {
    const p = new URLSearchParams({ period: query.period, compare: query.compare });
    if (query.period === "custom" && query.start && query.end) {
      p.set("start", query.start); p.set("end", query.end);
    }
    if (query.branch_id) p.set("branch_id", query.branch_id);
    if (spec?.extras.includes("granularity")) p.set("granularity", query.granularity);
    if (spec?.extras.includes("stock_view")) p.set("stock_view", query.stock_view);
    if (query.page > 1) p.set("page", String(query.page));
    return p.toString();
  }, [query, spec]);

  useEffect(() => {
    if (!openId) return;
    let alive = true;
    fetch(`${PREVIEW_API}/reports/view/${openId}?${search}`)
      .then((r) => r.json()).then((d) => { if (alive) setDoc(d); })
      .catch(() => setError("The preview API stopped answering."));
    return () => { alive = false; };
  }, [openId, search]);

  const loadFull = useCallback(() => fetch(`${PREVIEW_API}/reports/view/${openId}?${search}&full=true`).then((r) => r.json() as Promise<ReportDoc>), [openId, search]);
  const { shown, print, printing } = usePrintReport(doc, loadFull);

  if (error) return <p className="p-8 font-mono text-[13px] text-danger">{error}</p>;
  if (!catalog) return <PageSkeleton />;

  return (
    <main className="mx-auto max-w-6xl px-5 py-8 print:max-w-none print:p-0">
      <p className="no-print mb-5 rounded-lg border border-saffron/40 bg-saffron-soft px-3 py-1.5 text-[12px] text-ink-2">
        Development preview — invented figures, no database. The real page is /app/reports.
      </p>

      {spec && shown ? (
        <>
          <div className="no-print mb-4 flex flex-wrap items-end justify-between gap-3">
            <Button variant="ghost" size="sm" onClick={() => { setOpenId(""); setDoc(null); setQuery(BLANK); }}>
              {tx("All reports", "كل التقارير")}
            </Button>
            <Suspense fallback={null}>
              <ExportMenu reportId={spec.id} query={search} onPrint={print} printing={printing} />
            </Suspense>
          </div>
          <ReportFilters spec={spec} value={query}
            onChange={(patch) => setQuery((q) => ({ ...q, ...patch, page: patch.page ?? 1 }))}
            branches={catalog.branches} dataRange={catalog.data_range} />
          <ReportView doc={shown} onPage={(page) => setQuery((q) => ({ ...q, page }))} />
        </>
      ) : spec ? (
        <ReportSkeleton />
      ) : (
        <>
          <h1 className="mb-1 font-serif text-[30px] text-ink">{tx("Reports", "التقارير")}</h1>
          <p className="mb-6 text-[14px] text-ink-2">
            {tx("Ten reports on your business, ready to read, print, or hand to your accountant, your partner or the bank.",
              "عشرة تقارير عن شغلك، جاهزة للقراءة أو الطباعة أو التسليم لمحاسبك أو شريكك أو البنك.")}
          </p>
          <CatalogGrid reports={catalog.reports}
            onOpen={(id) => { setDoc(null); setOpenId(id); setQuery(BLANK); }} />
        </>
      )}
    </main>
  );
}
