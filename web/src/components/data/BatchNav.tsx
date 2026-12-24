"use client";
import { ArrowLeft, ArrowRight, CheckCircle2, Files } from "lucide-react";
import { useLocale, useTx } from "@/i18n";
import { useApiQuery } from "@/lib/useApi";
import { Button } from "@/components/ui";

export type BatchFile = { id: string; file_name: string; entity: string; row_count: number; status: string; last_run_id?: string | null };
type Batch = { link_report: { recommended_order?: string[] }; uploads: BatchFile[] };

/** Where a file of a batch continues from: its review page once cleaned, its column mapping before that. */
export const batchFileHref = (locale: string, f: BatchFile) =>
  f.last_run_id && (f.status === "cleaned" || f.status === "imported")
    ? `/${locale}/app/data/runs/${f.last_run_id}`
    : `/${locale}/app/data/uploads/${f.id}`;

export const inImportOrder = (files: BatchFile[], order: string[] = []) =>
  [...files].sort((a, z) => order.indexOf(a.id) - order.indexOf(z.id));

/** The way from one file to the rest: without it a finished file is a dead end. */
export default function BatchNav({ batchId, uploadId, done }: { batchId?: string | null; uploadId: string; done: boolean }) {
  const tx = useTx();
  const locale = useLocale();
  const batch = useApiQuery<Batch>(batchId ? `/data/batches/${batchId}` : null);
  const files = batch.data ? inImportOrder(batch.data.uploads, batch.data.link_report.recommended_order) : [];
  const next = files.find((f) => f.id !== uploadId && f.status !== "imported");
  const imported = files.filter((f) => f.status === "imported").length;
  const arrow = locale === "ar" ? <ArrowLeft size={15} /> : <ArrowRight size={15} />;

  return (
    <div className="no-print mb-4 flex flex-wrap items-center gap-3 rounded-[var(--radius-card)] border border-line bg-paper px-5 py-3">
      <Files size={16} className="text-ink-3" />
      <p className="min-w-0 flex-1 text-[13.5px] text-ink-2">
        {files.length === 0 ? tx("Your other files", "باقي ملفاتك")
          : next ? tx(`${imported} of ${files.length} files imported`, `انستورد ${imported} من ${files.length} ملفات`)
            : imported === files.length
              ? <span className="inline-flex items-center gap-1.5 text-olive"><CheckCircle2 size={15} />{tx("Every file in this batch is imported", "كل ملفات الدفعة انستوردت")}</span>
              : tx("This is the last file left in the batch", "هاد آخر ملف ضايل بالدفعة")}
      </p>
      <Button size="sm" variant="secondary" href={batchId ? `/${locale}/app/data/batches/${batchId}` : `/${locale}/app/data`}>
        {batchId ? tx("All files in this batch", "كل ملفات الدفعة") : tx("All files", "كل الملفات")}
      </Button>
      {next && (
        <Button size="sm" variant={done ? "primary" : "secondary"} href={batchFileHref(locale, next)}>
          <span className="max-w-[240px] truncate">{tx("Next file", "الملف التالي")}: <bdi>{next.file_name}</bdi></span>{arrow}
        </Button>
      )}
    </div>
  );
}
