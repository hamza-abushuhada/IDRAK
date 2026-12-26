"use client";
import { useRouter } from "@/lib/router";
import { useState } from "react";
import Link from "next/link";
import { AlertTriangle, Brain, ChevronDown, FileSpreadsheet, Trash2 } from "lucide-react";
import { useLocale, useTx } from "@/i18n";
import { api } from "@/lib/api";
import { MAX_FILE_MB, sendFile } from "@/lib/upload";
import { useApiMutation, useApiQuery } from "@/lib/useApi";
import { usePagedQuery } from "@/lib/usePaged";
import { useQueryClient } from "@tanstack/react-query";
import { date, timeAgo } from "@/lib/format";
import { Pager, Table } from "@/components/app/kit";
import { Badge, Button, Card, Input } from "@/components/ui";
import { Drawer } from "@/components/workspace/common";
import { toast } from "@/components/ui/toast";
import { useSession } from "@/components/app/session";
import UploadStage, { type Sending } from "./UploadStage";

type Upload = { id: string; batch_id: string | null; file_name: string; source: string; entity: string; row_count: number; status: string; health_before: number | null; health_after: number | null; imported_rows: number | null; created_at: string; uploaded_by_name: string | null; last_run_id: string | null; has_data: boolean };
type Rule = { id: string; column_kind: string; match_value: string; replace_value: string; times_applied: number; created_by_name: string | null; created_at: string };
type FieldName = { key: string; en: string; ar: string };

const RULE_KINDS: Record<string, [string, string]> = {
  column: ["Column heading", "عنوان عمود"], product: ["Item name", "اسم صنف"], person: ["Person's name", "اسم شخص"],
  company: ["Supplier name", "اسم مورد"], branch: ["Branch name", "اسم فرع"], category: ["Category", "فئة"],
  payment: ["Payment method", "طريقة دفع"], city: ["City", "مدينة"], area: ["Area", "منطقة"], gender: ["Gender", "الجنس"],
  payment_method: ["Payment method", "طريقة دفع"], cashier: ["Person's name", "اسم شخص"],
};


export default function DataHub() {
  const tx = useTx();
  const locale = useLocale();
  const router = useRouter();
  const { can } = useSession();
  const [sending, setSending] = useState<Sending | null>(null);
  const uploads = usePagedQuery<{ total: number; items: Upload[] }>("/data/uploads", {}, { size: 10 });
  const rules = usePagedQuery<{ total: number; items: Rule[] }>("/data/rules", {}, { size: 10 });
  const names = useApiQuery<{ fields: FieldName[] }>("/data/fields");
  const written = (r: Rule) => {
    if (r.column_kind !== "column") return r.replace_value;
    if (!r.replace_value) return tx("Not used", "غير مستخدم");
    const f = names.data?.fields.find((x) => x.key === r.replace_value);
    return f ? tx(f.en, f.ar) : r.replace_value;
  };
  const delRule = useApiMutation<string>("DELETE", (id) => `/data/rules/${id}`, { invalidate: ["/data/rules"] });
  const [pending, setPending] = useState<Upload | null>(null);
  const [deleting, setDeleting] = useState(false);
  const [typed, setTyped] = useState("");
  const qc = useQueryClient();

  async function confirmDelete() {
    if (!pending) return;
    setDeleting(true);
    try {
      const res = await api<{ deleted: { sales: number; customers: number; products: number } }>(
        `/data/uploads/${pending.id}`, { method: "DELETE" });
      const d = res.deleted;
      toast(tx("Deleted for good", "انحذف نهائياً"),
        tx(`${d.sales} sales, ${d.customers} customers, ${d.products} products removed`,
           `انحذفت ${d.sales} عملية بيع، ${d.customers} زبون، ${d.products} صنف`), "info");
      setPending(null);
      setTyped("");
      qc.invalidateQueries();
    } catch (e) {
      toast(tx("Couldn't delete", "ما قدرنا نحذف"), (e as Error).message, "error");
    } finally { setDeleting(false); }
  }

  async function send(files: File[]) {
    if (!files.length) return;
    if (!can("manager")) return toast(tx("Managers and owners can upload data", "رفع البيانات للمدير والمالك بس"), undefined, "info");
    if (files.length > 8) return toast(tx("Choose up to 8 files", "اختار لحد 8 ملفات"), undefined, "error");
    if (files.some((f) => f.size > MAX_FILE_MB * 1024 * 1024)) return toast(tx(`Each file must be ${MAX_FILE_MB} MB or smaller`, `كل ملف لازم يكون ${MAX_FILE_MB} ميغا أو أقل`), undefined, "error");
    const show = (i: number) => (pct: number) => setSending({ name: files[i].name, at: i + 1, of: files.length, pct });
    show(0)(0);
    try {
      if (files.length === 1) {
        const u = await sendFile<{ id: string }>(files[0], { onProgress: show(0) });
        return router.push(`/${locale}/app/data/uploads/${u.id}`);
      }
      const batch = await api<{ id: string }>("/data/batches", { method: "POST" });
      for (let i = 0; i < files.length; i += 1) {
        show(i)(0);
        await sendFile(files[i], { batchId: batch.id, onProgress: show(i) });
      }
      await api(`/data/batches/${batch.id}/finalize`, { method: "POST" });
      router.push(`/${locale}/app/data/batches/${batch.id}`);
    } catch (e) {
      toast(tx("Upload failed", "فشل الرفع"), (e as Error).message, "error");
      setSending(null);
    }
  }

  const status = (s: string) => ({ mapped: [tx("Mapped", "تم الربط"), "sky"], cleaned: [tx("Cleaned · review", "منظّف · للمراجعة"), "saffron"], imported: [tx("Imported", "تم الاستيراد"), "olive"], uploaded: [tx("Uploaded", "مرفوع"), "neutral"] } as Record<string, [string, "sky" | "saffron" | "olive" | "neutral"]>)[s] || [s, "neutral"];

  const fileType = (e: string) => ({ sales: tx("Sales", "مبيعات"), customers: tx("Customers", "زبائن"), products: tx("Products", "أصناف"), supplier_prices: tx("Supplier prices", "أسعار مورد"), purchases: tx("Purchases", "مشتريات") } as Record<string, string>)[e] || tx("Not recognised", "غير معروف");
  return (
    <div>
      <UploadStage sending={sending} onFiles={send} />

      {!!uploads.data?.total && (
        <section data-basira="upload-history" className="mt-9">
          <h2 className="mb-3 font-serif text-[19px] text-ink">{tx("Your files", "ملفاتك")}</h2>
          <Card className="overflow-hidden">
            <ul>
              {uploads.data.items.map((u) => {
                const to = u.batch_id ? `/data/batches/${u.batch_id}` : u.last_run_id ? `/data/runs/${u.last_run_id}` : u.has_data ? `/data/uploads/${u.id}` : null;
                const [label, tone] = status(u.status);
                const row = (
                  <>
                    <span className="grid size-11 shrink-0 place-items-center rounded-xl bg-olive-soft text-olive"><FileSpreadsheet size={20} /></span>
                    <span className="min-w-0 flex-1">
                      <span dir="ltr" className="block truncate text-[14.5px] font-medium text-ink rtl:text-right">{u.file_name}</span>
                      <span className="block text-[12.5px] text-ink-3" title={date(u.created_at, locale)}>{fileType(u.entity)} · <span className="num">{u.row_count.toLocaleString()}</span> {tx("rows", "صف")} · {timeAgo(u.created_at, locale)}</span>
                      <span className="mt-1.5 block sm:hidden"><Badge tone={tone}>{label}</Badge></span>
                    </span>
                    {u.health_before != null && u.health_after != null && (
                      <span className="hidden w-32 shrink-0 sm:block" title={tx("How clean the file was, and is", "قديش كان الملف نظيف، وقديش صار")}>
                        <span className="num block text-end text-[12px] text-ink-3">{u.health_before.toFixed(0)} → <span className="font-medium text-olive">{u.health_after.toFixed(0)}</span></span>
                        <span className="relative mt-1 block h-1.5 overflow-hidden rounded-full bg-sand">
                          <span className="absolute inset-y-0 start-0 rounded-full bg-olive/45" style={{ width: `${u.health_after}%` }} />
                          <span className="absolute inset-y-0 start-0 rounded-full bg-olive" style={{ width: `${u.health_before}%` }} />
                        </span>
                      </span>
                    )}
                    <span className="hidden sm:block"><Badge tone={tone}>{label}</Badge></span>
                  </>
                );
                const cls = "flex min-w-0 flex-1 items-center gap-3.5 px-4 py-3.5 sm:px-5";
                return (
                  <li key={u.id} className="flex items-center border-b border-line/70 last:border-0">
                    {to ? <Link href={`/${locale}/app${to}`} className={`${cls} outline-none transition hover:bg-paper-2 focus-visible:bg-paper-2`}>{row}</Link> : <div className={cls}>{row}</div>}
                    {can("manager") && (
                      <button type="button" onClick={() => { setPending(u); setTyped(""); }} title={tx("Delete permanently", "حذف نهائي")} aria-label={`${tx("Delete permanently", "حذف نهائي")}: ${u.file_name}`}
                        className="me-2 grid size-10 shrink-0 place-items-center rounded-full text-ink-3 transition hover:bg-danger/10 hover:text-danger"><Trash2 size={16} /></button>
                    )}
                  </li>
                );
              })}
            </ul>
            <Pager {...uploads.paging} />
          </Card>
        </section>
      )}

      {!!rules.data?.total && (
        <details data-basira="cleaning-memory" className="group mt-6 overflow-hidden rounded-[var(--radius-card)] border border-line bg-[#FFFCF7]">
          <summary className="flex cursor-pointer list-none items-center gap-3 px-5 py-4 outline-none hover:bg-paper-2 focus-visible:bg-paper-2 [&::-webkit-details-marker]:hidden">
            <Brain size={18} className="text-terra" />
            <span className="flex-1 font-serif text-[16.5px] text-ink">{tx("What Idrak remembers from cleaning", "شو بيتذكر إدراك من التنظيف")}</span>
            <span className="num text-[13px] text-ink-3">{rules.data.total}</span>
            <ChevronDown size={17} className="text-ink-3 transition-transform group-open:rotate-180" />
          </summary>
          <div className="border-t border-line">
            <Table rows={rules.data.items} dense cols={[
              { key: "kind", label: tx("About", "عن شو"), render: (r) => <Badge>{RULE_KINDS[r.column_kind] ? tx(...RULE_KINDS[r.column_kind]) : r.column_kind}</Badge> },
              { key: "from", label: tx("When we see", "لما نشوف"), render: (r) => <bdi className="text-ink-2">{r.match_value}</bdi> },
              { key: "to", label: tx("We write", "منكتب"), render: (r) => <bdi className="font-medium text-olive">{written(r)}</bdi> },
              { key: "n", label: tx("Applied", "انطبقت"), render: (r) => <span className="num">{r.times_applied}×</span> },
              { key: "x", label: "", render: (r) => can("manager") ? <button type="button" aria-label={tx("Forget this", "انسى هاي")} onClick={(e) => { e.stopPropagation(); delRule.mutate(r.id); }} className="p-1.5 text-ink-3 hover:text-danger"><Trash2 size={15} /></button> : null },
            ]} />
            <Pager {...rules.paging} />
          </div>
        </details>
      )}

      <Drawer open={!!pending} onOpenChange={(o) => { if (!o) { setPending(null); setTyped(""); } }}
        title={tx("Delete permanently?", "حذف نهائي؟")}
        subtitle={tx("This cannot be undone. Read what will be removed.", "هذا الحذف ما بينتراجع عنه. اقرأ شو رح ينحذف.")}
        footer={
          <div className="flex items-center justify-end gap-2">
            <Button variant="ghost" onClick={() => { setPending(null); setTyped(""); }} disabled={deleting}>{tx("Cancel", "إلغاء")}</Button>
            <Button variant="danger" loading={deleting} disabled={typed !== "DELETE"} onClick={confirmDelete}>
              <Trash2 size={15} />{tx("Delete forever", "احذف نهائياً")}
            </Button>
          </div>
        }>
        {pending && (
          <div className="space-y-4 text-[13.5px] text-ink-2">
            <Card className="border-danger/30 bg-saffron-soft/50 p-4">
              <p className="flex items-start gap-2 font-medium text-danger"><AlertTriangle size={16} className="mt-0.5 shrink-0" />
                {tx("Everything below is erased right away and cannot be recovered.", "كل شي تحت بينحذف فوراً وما بينرجع.")}</p>
            </Card>
            <div>
              <p className="mb-1 text-[12px] font-medium uppercase tracking-wide text-ink-3">{tx("File", "الملف")}</p>
              <p className="font-mono text-[13px] text-ink break-all"><bdi>{pending.file_name}</bdi></p>
              <p className="mt-1 text-[12.5px] text-ink-3">
                <span className="num">{pending.row_count.toLocaleString()}</span> {tx("rows", "صف")} · {fileType(pending.entity)}
              </p>
            </div>
            <div>
              <p className="mb-1.5 text-[12px] font-medium uppercase tracking-wide text-ink-3">{tx("What will be removed", "شو رح ينحذف")}</p>
              <ul className="list-disc space-y-1 ps-5 text-[13px]">
                <li>{tx("The uploaded file and its preview rows", "الملف المرفوع وصفوفه في المعاينة")}</li>
                <li>{tx("Every row this file imported (sales / customers / products created by it)", "كل صفّ استورده هذا الملف (مبيعات / زبائن / أصناف أنشأها)")}</li>
                <li>{tx("The cleaning run, its changes and the skipped-rows log", "سجلّ التنظيف وتعديلاته وقائمة الصفوف المتخطّاة")}</li>
              </ul>
              <p className="mt-2 rounded-md bg-sand px-3 py-2 text-[12.5px] text-ink-3">
                {tx("Kept: cleaning rules already learned, and products/sales that came from other files.",
                    "بينحفظ: قواعد التنظيف المتعلّمة، والأصناف/المبيعات اللي إجت من ملفات تانية.")}
              </p>
            </div>
            <div>
              <p className="mb-1.5 text-[12.5px] text-ink-2">
                {tx("To confirm, type", "للتأكيد، اكتب")} <code className="rounded bg-ink px-1.5 py-0.5 font-mono text-[12px] text-paper">DELETE</code>
              </p>
              <Input value={typed} onChange={(e) => setTyped(e.target.value)} placeholder="DELETE" dir="ltr" />
            </div>
          </div>
        )}
      </Drawer>
    </div>
  );
}
