"use client";
import { useMemo, useState } from "react";
import { useLocale, useTx } from "@/i18n";
import { useApiQuery } from "@/lib/useApi";
import { dateTime, timeAgo } from "@/lib/format";
import { AskIdrak, ErrorBox, PageHeader, Section, Table, type Col } from "@/components/app/kit";
import { useSession } from "@/components/app/session";
import { Badge, Card, Empty, Select } from "@/components/ui";
import SettingsNav from "@/components/workspace/SettingsNav";
import { SearchBox } from "@/components/workspace/common";

type Entry = { id: string; action: string; entity: string | null; entity_id: string | null; details: Record<string, unknown> | null; created_at: string; full_name: string | null };

const ACTIONS: Record<string, [string, string]> = {
  "org.created": ["Business created", "انعمل المشروع"],
  "settings.updated": ["Settings changed", "تغيّرت الإعدادات"],
  "branch.created": ["Branch added", "انضاف فرع"],
  "branch.renamed": ["Branch renamed", "تغيّر اسم فرع"],
  "team.invited": ["Invited a teammate", "دعوة عضو"],
  "team.joined": ["Joined the team", "انضم للفريق"],
  "team.role_changed": ["Role changed", "تغيّرت صلاحية"],
  "team.removed": ["Removed from team", "انشال من الفريق"],
  "team.invite_revoked": ["Invitation revoked", "انلغت دعوة"],
  "product.updated": ["Product edited", "تعديل صنف"],
  "purchase.emailed": ["Supplier order emailed", "انبعتت طلبية لمورد"],
  "insight.dismissed": ["Insight dismissed", "تجاهل ملاحظة"],
  "report.viewed": ["Report viewed", "عرض تقرير"],
  "report.exported": ["Report exported", "تصدير تقرير"],
  "digest.sent": ["Weekly digest sent", "انبعت الملخص الأسبوعي"],
  "alert.created": ["Alert added", "انضاف تنبيه"],
  "org.cleared": ["Business data cleared", "انمسحت بيانات المشروع"],
  "branch.deleted": ["Branch removed", "انشال فرع"],
  "branch.merged": ["Branches merged", "اندمجت فروع"],
  "upload.created": ["File uploaded", "انرفع ملف"],
  "upload.deleted": ["File removed", "انشال ملف"],
  "batch.started": ["Import started", "بدأ استيراد"],
  "batch.finalized": ["Import finished", "خلص استيراد"],
  "batch.deleted": ["Import removed", "انشال استيراد"],
  "cleaning.run": ["Data checked", "انفحصت البيانات"],
  "cleaning.applied": ["Data cleaned", "انتظفت البيانات"],
  "cleaning.undone": ["Cleaning undone", "تراجع عن تنظيف"],
  "pos.connected": ["System connected", "انربط نظام"],
  "pos.reconnected": ["System reconnected", "انربط نظام من جديد"],
  "pos.disconnected": ["System disconnected", "انفصل نظام"],
  "pos.removed": ["Connection removed", "انشال ربط"],
  "pos.renamed": ["Connection renamed", "تغيّر اسم ربط"],
  "pos.purge_refused": ["Removal refused", "انرفض حذف"],
  "pos.sync": ["Sales updated", "تحدّثت المبيعات"],
  "pos.sync_requested": ["Update requested", "طلب تحديث"],
  "pos.reconciled": ["Records checked", "انفحصت السجلات"],
  "pos.store_mapped": ["Store matched to a branch", "ربط متجر بفرع"],
  "pos.stores_mapped": ["Stores matched to branches", "ربط متاجر بفروع"],
  "pos.product_matched": ["Product matched", "ربط صنف"],
  "pos.conflict_resolved": ["Question answered", "انجاب على سؤال"],
  "pos.conflict_dismissed": ["Question dismissed", "تجاهل سؤال"],
  "pos.inventory_authority_set": ["Stock source chosen", "تحدد مصدر المخزون"],
  "pos.inventory_authority_cleared": ["Stock source cleared", "انشال مصدر المخزون"],
  "pos.webhook_health": ["Live updates checked", "انفحصت التحديثات المباشرة"],
  "pos.catalog_sync": ["Products updated", "تحدّثت الأصناف"],
  "pos.inventory_sync": ["Stock updated", "تحدّث المخزون"],
  "pos.loyverse_connected": ["Loyverse connected", "انربط Loyverse"],
  "pos.woocommerce_connected": ["WooCommerce connected", "انربط WooCommerce"],
  "pos.store_key_connected": ["Online store connected", "انربط متجر إلكتروني"],
  "pos.lab_paired": ["Idrak Lab paired", "انربط Idrak Lab"],
};
/** What a line of detail, or the thing it happened to, is called. A technical name nobody listed is shown as it is. */
const WORDS: Record<string, [string, string]> = {
  from: ["from", "من"], to: ["to", "إلى"], name: ["name", "الاسم"], name_ar: ["Arabic name", "الاسم بالعربي"],
  sales: ["sales", "المبيعات"], customers: ["customers", "الزبائن"], products: ["products", "الأصناف"], categories: ["categories", "الفئات"],
  employees: ["employees", "الموظفين"], goals: ["goals", "الأهداف"], branches: ["branches", "الفروع"], files: ["files", "الملفات"], uploads: ["files", "الملفات"],
  file: ["file", "الملف"], rows: ["rows", "الأسطر"], before: ["before", "قبل"], after: ["after", "بعد"], kept: ["kept", "ضل"],
  imported: ["new", "جديد"], updated: ["updated", "تحدّث"], skipped: ["skipped", "انترك"], failed: ["failed", "ما زبط"],
  member: ["person", "الشخص"], role: ["role", "الصلاحية"], email_ok: ["email sent", "انبعت الإيميل"], supplier: ["supplier", "المورد"], error: ["problem", "المشكلة"], ok: ["sent", "انبعت"],
  price: ["price", "السعر"], cost: ["cost", "التكلفة"], reorder_level: ["reorder level", "حد الطلب"], is_active: ["active", "فعّال"],
  industry: ["industry", "القطاع"], city: ["city", "المدينة"], tax_number: ["tax number", "الرقم الضريبي"], locale: ["language", "اللغة"],
  format: ["format", "الصيغة"], period: ["period", "الفترة"], start: ["from", "من"], end: ["to", "لـ"],
  provider: ["system", "النظام"], display_name: ["name", "الاسم"], store: ["store", "المتجر"], stores: ["stores", "المتاجر"], currency: ["currency", "العملة"],
  mapped: ["matched", "انربط"], added: ["added", "انضاف"], sales_kept: ["sales kept", "مبيعات ضلّت"], status: ["result", "النتيجة"], state: ["state", "الحالة"],
  note: ["note", "ملاحظة"], reason: ["reason", "السبب"], kind: ["type", "النوع"], trigger: ["started by", "بلّش من"],
  alert: ["alert", "تنبيه"], batch: ["import", "استيراد"], import_batch: ["import", "استيراد"], branch: ["branch", "فرع"], invitation: ["invitation", "دعوة"],
  membership: ["team member", "عضو بالفريق"], organization: ["business", "المشروع"], product: ["product", "صنف"], purchase: ["supplier order", "طلبية مورد"],
  report: ["report", "تقرير"], upload: ["file", "ملف"], pos_connection: ["connection", "ربط"], pos_conflict: ["question", "سؤال"], lab_shop: ["Idrak Lab", "Idrak Lab"],
};
const toneFor = (a: string): "terra" | "olive" | "sky" | "saffron" | "neutral" =>
  a.startsWith("team.") ? "sky" : a.startsWith("settings.") || a.startsWith("org.") || a.startsWith("branch.") ? "terra" : a.startsWith("product.") || a.startsWith("purchase.") ? "saffron" : a.startsWith("clean") || a.startsWith("upload") ? "olive" : "neutral";

function Details({ d }: { d: Record<string, unknown> | null }) {
  const tx = useTx();
  const known = d && typeof d === "object" ? Object.entries(d).filter(([, v]) => v !== null && v !== "") : [];
  if (!known.length) return <span className="text-ink-3">—</span>;
  return (
    <span className="flex flex-wrap gap-x-3 gap-y-0.5 text-[12px] text-ink-2">
      {known.slice(0, 6).map(([k, v]) => (
        <span key={k}><span className="text-ink-3">{WORDS[k] ? tx(...WORDS[k]) : k.replace(/_/g, " ")}:</span> <span className="num">{typeof v === "object" ? JSON.stringify(v) : String(v)}</span></span>
      ))}
    </span>
  );
}

export default function AuditPage() {
  const tx = useTx();
  const locale = useLocale();
  const { can } = useSession();
  const allowed = can("manager");
  const { data, error, refetch } = useApiQuery<Entry[]>(allowed ? "/audit" : null);
  const [q, setQ] = useState("");
  const [action, setAction] = useState("");

  const label = (a: string) => (ACTIONS[a] ? tx(ACTIONS[a][0], ACTIONS[a][1]) : a);
  const word = (w: string | null) => (w && WORDS[w] ? tx(...WORDS[w]) : w || "");
  const actions = useMemo(() => Array.from(new Set((data || []).map((e) => e.action))).sort(), [data]);
  const rows = useMemo(() => {
    const ql = q.trim().toLowerCase();
    return data?.filter((e) => (!action || e.action === action) && (!ql || [e.full_name, e.entity, e.action, JSON.stringify(e.details || {})].some((s) => (s || "").toLowerCase().includes(ql))));
  }, [data, q, action]);

  const cols: Col<Entry>[] = [
    { key: "created_at", label: tx("Time", "الوقت"), render: (e) => <span className="whitespace-nowrap"><span className="num text-ink">{dateTime(e.created_at, locale)}</span><span className="block text-[11px] text-ink-3">{timeAgo(e.created_at, locale)}</span></span> },
    { key: "full_name", label: tx("User", "المستخدم"), render: (e) => <span className="whitespace-nowrap">{e.full_name || <span className="text-ink-3">{tx("System", "النظام")}</span>}</span> },
    { key: "action", label: tx("Action", "الإجراء"), render: (e) => <Badge tone={toneFor(e.action)}>{label(e.action)}</Badge> },
    { key: "entity", label: tx("On", "على"), render: (e) => <span className="block max-w-[260px] truncate text-ink-2" title={word(e.entity)}>{word(e.entity) || "—"}{e.entity_id && e.entity_id.length < 16 && <span className="num ms-1 text-ink-3">· {e.entity_id}</span>}</span> },
    { key: "details", label: tx("Details", "التفاصيل"), render: (e) => <Details d={e.details} /> },
  ];

  return (
    <div>
      <PageHeader
        eyebrow={tx("Admin · Settings", "الإدارة · الإعدادات")}
        title={tx("Audit log", "سجل النشاط")}
        subtitle={tx("Who changed what, and when — the last 200 actions. Automatic checks that found nothing new are left out.", "مين غيّر شو، وإمتى — آخر 200 إجراء. الفحوصات التلقائية اللي ما لقت إشي جديد مش معروضة.")}
        actions={<AskIdrak q={tx("Summarise what changed in my business settings and prices this week.", "لخّصلي شو تغيّر بإعدادات المشروع والأسعار هالأسبوع.")} />}
      />
      <SettingsNav />

      {!allowed ? (
        <Card><Empty title={tx("Managers and owners only", "للمدير والمالك بس")} body={tx("Ask the owner if you need to see the activity history.", "اطلب من المالك إذا بدك تشوف سجل النشاط.")} /></Card>
      ) : error ? <ErrorBox error={error} retry={refetch} /> : (
        <>
          <div className="mb-4 flex flex-wrap items-center gap-2.5">
            <SearchBox value={q} onChange={setQ} placeholder={tx("Search user, item or detail…", "دوّر على مستخدم، عنصر أو تفصيل…")} />
            <Select value={action} onChange={(e) => setAction(e.target.value)} aria-label={tx("Action", "الإجراء")}>
              <option value="">{tx("All actions", "كل الإجراءات")}</option>
              {actions.map((a) => <option key={a} value={a}>{label(a)}</option>)}
            </Select>
          </div>
          <Section title={tx("Activity", "النشاط")} subtitle={rows ? tx(`${rows.length} entries`, `${rows.length} إجراء`) : " "} bodyClass="p-0">
            <Table<Entry> id="audit-table" rows={rows} cols={cols} dense empty={q || action ? tx("No entries match.", "ما في نتائج.") : tx("Nothing recorded yet.", "لسا ما في إشي مسجّل.")} />
          </Section>
        </>
      )}
    </div>
  );
}
