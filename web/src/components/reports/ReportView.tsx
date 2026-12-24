"use client";
import { Suspense, lazy } from "react";
import clsx from "clsx";
import { AlertTriangle, ChevronLeft, ChevronRight, Info } from "lucide-react";
import { useLocale, useTx } from "@/i18n";
import { date, dateTime } from "@/lib/format";
import { Badge, Button, Card, Skeleton } from "@/components/ui";
import { Delta } from "@/components/app/kit";
import { formatValue, isolate, isTxt, pick } from "./format";
import "./print.css";
import type { Col, ReportDoc, Row, Section, Table as TableSpec } from "./types";

// ECharts is the heaviest thing on this page by far, and a report of tables
// does not need it at all. It arrives only when a report actually draws one.
const ReportChart = lazy(() => import("./ReportChart"));

export default function ReportView({ doc, onPage }: { doc: ReportDoc; onPage?: (page: number) => void }) {
  const tx = useTx();
  const locale = useLocale();
  const orgName = (locale === "ar" ? doc.org.name_ar || doc.org.name : doc.org.name) || "";
  const p = doc.filters.period;
  const b = doc.filters.branch;
  const branchName = b ? (locale === "ar" ? b.name_ar || b.name : b.name) : tx("All branches", "كل الفروع");

  return (
    <article data-basira="report-sheet" className="report-sheet rounded-[var(--radius-card)] border border-line bg-[#FFFCF7] p-5 shadow-[var(--shadow-paper)] sm:p-8">
      {/* Every report opens the same way: whose business, which report, which
          period, which branches, and when it was prepared. */}
      <header className="report-block border-b-2 border-ink pb-4">
        <p className="text-[11.5px] font-medium uppercase tracking-[.14em] text-terra">IDRAK · إدراك</p>
        <h2 className="mt-1 font-serif text-[26px] leading-tight text-ink sm:text-[30px]">{orgName}</h2>
        <p className="mt-0.5 font-serif text-[17px] text-ink-2">{pick(doc.title, locale)}</p>
        <dl className="mt-3 flex flex-wrap gap-x-6 gap-y-1 text-[12.5px] text-ink-3">
          <Meta label={tx("Period", "الفترة")}>
            <span className="num">{isolate(`${date(p.start, locale)} – ${date(p.end, locale)}`)}</span>
            {" "}({pick(p.label, locale)})
          </Meta>
          <Meta label={tx("Branches", "الفروع")}>{branchName}</Meta>
          {doc.filters.compare.start && (
            <Meta label={tx("Compared with", "مقارنة بـ")}>
              <span className="num">{isolate(`${date(doc.filters.compare.start, locale)} – ${date(doc.filters.compare.end!, locale)}`)}</span>
            </Meta>
          )}
          <Meta label={tx("Prepared", "أُعدّ في")}>
            <span className="num">{isolate(dateTime(doc.generated_at, locale))}</span>
          </Meta>
          {doc.org.tax_number && (
            <Meta label={tx("Tax number", "الرقم الضريبي")}><span className="num">{doc.org.tax_number}</span></Meta>
          )}
        </dl>
      </header>

      {!!doc.summary.length && (
        <section className="report-block mt-5">
          <H>{tx("Executive summary", "الملخص التنفيذي")}</H>
          <div className="max-w-3xl space-y-1 text-[14.5px] leading-relaxed text-ink">
            {doc.summary.map((s, i) => <p key={i}>{pick(s, locale)}</p>)}
          </div>
        </section>
      )}

      {!!doc.kpis.length && (
        <section className="report-block report-kpis mt-6 grid grid-cols-2 gap-px overflow-hidden rounded-lg border border-line bg-line sm:grid-cols-3 print:grid-cols-3">
          {doc.kpis.map((k) => (
            <div key={k.key} className="report-kpi bg-[#FFFCF7] px-4 py-3">
              <p className="text-[11.5px] text-ink-3">{pick(k.label, locale)}</p>
              {k.unavailable || k.value === null ? (
                <p className="mt-1.5 text-[12px] leading-snug text-ink-3">
                  {k.unavailable ? pick(k.unavailable, locale) : tx("Not available", "غير متوفر")}
                </p>
              ) : (
                <>
                  <p className="mt-1 font-serif text-[21px] leading-none text-ink">
                    <span className="num">{formatValue(k.value, k.format, locale)}</span>
                  </p>
                  <div className="mt-1 flex flex-wrap items-center gap-x-2 text-[11px] text-ink-3">
                    {k.delta !== null && <Delta v={k.delta} inverse={k.inverse} />}
                    {k.note && <span>{pick(k.note, locale)}</span>}
                  </div>
                </>
              )}
            </div>
          ))}
        </section>
      )}

      {doc.sections.map((s) => <SectionBlock key={s.key} section={s} onPage={onPage} />)}

      {!!doc.unavailable.length && (
        <section className="report-block mt-8">
          <H>{tx("Not available from this data", "غير متوفر من هذه البيانات")}</H>
          <ul className="space-y-2.5">
            {doc.unavailable.map((u, i) => (
              <li key={i} className="flex gap-2.5 text-[13px]">
                <Info size={15} className="mt-0.5 shrink-0 text-ink-3" />
                <span>
                  <span className="font-medium text-ink">{pick(u.metric, locale)}</span>
                  <span className="mt-0.5 block text-ink-2">{pick(u.why, locale)}</span>
                </span>
              </li>
            ))}
          </ul>
        </section>
      )}

      {!!doc.notes.length && (
        <footer className="mt-8 border-t border-line pt-4 text-[11.5px] leading-relaxed text-ink-3">
          <ul className="space-y-1.5">
            {doc.notes.map((n, i) => <li key={i}>• {pick(n, locale)}</li>)}
          </ul>
          <p className="mt-3 text-end">Idrak · إدراك</p>
        </footer>
      )}
    </article>
  );
}

function Meta({ label, children }: { label: string; children: React.ReactNode }) {
  return <div><dt className="inline text-ink-3">{label}: </dt><dd className="inline text-ink-2">{children}</dd></div>;
}

function H({ children }: { children: React.ReactNode }) {
  return <h3 className="mb-2.5 font-serif text-[17px] text-ink">{children}</h3>;
}

function SectionBlock({ section, onPage }: { section: Section; onPage?: (page: number) => void }) {
  const tx = useTx();
  const locale = useLocale();
  return (
    <section className="mt-8">
      <H>{pick(section.title, locale)}</H>
      {section.note && <p className="report-section-note mb-3 max-w-3xl text-[12.5px] leading-relaxed text-ink-3">{pick(section.note, locale)}</p>}

      {section.chart && (
        <Suspense fallback={<Skeleton className="h-[260px] w-full" />}>
          <div className="mb-4"><ReportChart spec={section.chart} /></div>
        </Suspense>
      )}

      {!!section.findings.length && (
        <ol className="mb-4 divide-y divide-line/70 border-y border-line/70">
          {section.findings.map((f, i) => (
            <li key={i} className="flex items-start gap-3 py-3">
              <span className="num w-5 shrink-0 font-serif text-[15px] text-terra">{i + 1}</span>
              <span className="min-w-0 flex-1">
                <span className="block text-[13.5px] font-medium text-ink">{pick(f.title_i18n, locale)}</span>
                <span className="mt-0.5 block text-[12.5px] text-ink-2">{pick(f.body, locale)}</span>
              </span>
              {f.amount !== null && (
                <span className="shrink-0 text-end">
                  <span className="num block text-[14px] font-medium text-ink">{formatValue(f.amount, "money0", locale)}</span>
                  <span className="block text-[11px] text-ink-3">{pick(f.basis, locale)}</span>
                </span>
              )}
              {f.tone === "high" && <Badge tone="danger">{tx("High", "عالية")}</Badge>}
            </li>
          ))}
        </ol>
      )}

      {section.table && <DataTable table={section.table} onPage={onPage} />}
    </section>
  );
}

function cellContent(row: Row, col: Col, locale: "ar" | "en") {
  const v = row[col.key];
  if (isTxt(v)) return pick(v, locale);
  if (col.format === "date" && typeof v === "string") return isolate(date(v, locale));
  return formatValue(v, col.format, locale, col.decimals);
}

function DataTable({ table, onPage }: { table: TableSpec; onPage?: (page: number) => void }) {
  const tx = useTx();
  const locale = useLocale();
  if (!table.rows.length) {
    return <p className="py-6 text-center text-[13px] text-ink-3">{tx("No rows for this period.", "لا توجد سطور لهذه الفترة.")}</p>;
  }
  const size = table.page_size || table.rows.length;
  const pages = size ? Math.ceil(table.total / size) : 1;
  const first = (table.page - 1) * size + 1;
  const last = first + table.rows.length - 1;

  return (
    <>
      <div className="report-table overflow-x-auto">
        <table className="w-full border-collapse text-[13px]">
          <thead>
            <tr className="border-b border-ink/70 text-[11.5px] text-ink-3">
              {table.columns.map((c) => (
                <th key={c.key} className={clsx("whitespace-nowrap py-2 ps-4 font-medium first:ps-0", c.align === "end" ? "text-end" : "text-start")}>
                  {pick(c.label, locale)}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {table.rows.map((r, i) => (
              <tr key={i} className="border-b border-line/70 last:border-0">
                {table.columns.map((c) => (
                  <td key={c.key} className={clsx("py-2 ps-4 align-middle first:ps-0",
                    c.align === "end" ? "num text-end" : "text-start text-ink")}>
                    {cellContent(r, c, locale)}
                  </td>
                ))}
              </tr>
            ))}
            {table.totals_row && (
              <tr className="border-t-2 border-ink/60 font-medium">
                {table.columns.map((c) => (
                  <td key={c.key} className={clsx("py-2 ps-4 first:ps-0", c.align === "end" ? "num text-end" : "text-start")}>
                    {cellContent(table.totals_row!, c, locale)}
                  </td>
                ))}
              </tr>
            )}
          </tbody>
        </table>
      </div>

      {pages > 1 && onPage && (
        <div className="no-print mt-3 flex items-center justify-between gap-3 text-[12.5px] text-ink-3">
          <span className="num">{tx(`${first}–${last} of ${table.total.toLocaleString("en-US")}`,
            `${first}–${last} من ${table.total.toLocaleString("en-US")}`)}</span>
          <span className="flex items-center gap-1.5">
            <Button variant="secondary" size="sm" disabled={table.page <= 1} onClick={() => onPage(table.page - 1)}>
              {locale === "ar" ? <ChevronRight size={14} /> : <ChevronLeft size={14} />}{tx("Previous", "السابق")}
            </Button>
            <Button variant="secondary" size="sm" disabled={table.page >= pages} onClick={() => onPage(table.page + 1)}>
              {tx("Next", "التالي")}{locale === "ar" ? <ChevronLeft size={14} /> : <ChevronRight size={14} />}
            </Button>
          </span>
        </div>
      )}
      {pages > 1 && (
        <>
          <p className="report-screen-only mt-2 flex items-center gap-1.5 text-[11.5px] text-ink-3">
            <AlertTriangle size={12} />
            {tx("Print and exported files carry every row, not just this page.",
              "الطباعة والملفات المصدَّرة تحتوي كل السطور، لا هذه الصفحة فقط.")}
          </p>
          <p className="report-print-only mt-2 text-[11.5px] text-ink-3">
            {tx(`Rows ${first}–${last} of ${table.total.toLocaleString("en-US")}. Use the Print button in Idrak to print them all.`,
              `السطور ${first}–${last} من ${table.total.toLocaleString("en-US")}. استعمل زر الطباعة بإدراك لطباعتها كلها.`)}
          </p>
        </>
      )}
    </>
  );
}

export function ReportSkeleton() {
  return (
    <Card className="p-8">
      <Skeleton className="h-7 w-64" />
      <Skeleton className="mt-3 h-4 w-44" />
      <div className="mt-6 grid grid-cols-2 gap-3 sm:grid-cols-3">
        {Array.from({ length: 6 }).map((_, i) => <Skeleton key={i} className="h-16 w-full" />)}
      </div>
      <Skeleton className="mt-6 h-64 w-full" />
    </Card>
  );
}
