"use client";
import { Suspense, useState } from "react";
import clsx from "clsx";
import { Check, ChevronDown, Mail, Moon, Send } from "lucide-react";
import { useLocale, useTx } from "@/i18n";
import { useApiMutation, useApiQuery } from "@/lib/useApi";
import { usePagedRows } from "@/lib/usePaged";
import { num } from "@/lib/format";
import { toast } from "@/components/ui/toast";
import { ErrorBox, LinkCell, Money, N, Pager, Stat, StatSkeleton, useName } from "@/components/app/kit";
import { ScreenFilters } from "@/components/app/ScreenFilters";
import { WhatsAppIcon } from "@/components/app/WhatsApp";
import { Modal } from "@/components/ui/Modal";
import { useSession } from "@/components/app/session";
import { Badge, Button, Card, Empty, Input, Skeleton } from "@/components/ui";
import { PageSkeleton, oneOf, useParamState } from "@/components/insights/common";
import type { POResult, Reorder, ReorderGroup, ReorderLine, Urgency } from "@/components/insights/types";

const COVERS = ["7", "14", "21", "30"] as const;
type Edit = { qty: number; on: boolean };
const lineKey = (l: ReorderLine) => `${l.product_id}|${l.branch_id}`;

export default function ReorderTab() {
  return <Suspense fallback={<PageSkeleton />}><ReorderScreen /></Suspense>;
}

function ReorderScreen() {
  const tx = useTx();
  const [cRaw, setCover] = useParamState("cover_days", "14");
  const cover = oneOf(cRaw, COVERS, "14");
  const q = useApiQuery<Reorder>(`/insights/reorder?cover_days=${cover}`);
  const d = q.data;
  const [messages, setMessages] = useState<POResult["purchase_orders"] | null>(null);

  return (
    <div>
      <ScreenFilters values={{ cover_days: cover }} onApply={(v) => setCover(v.cover_days)} fields={[
        { key: "cover_days", base: "14", label: tx("Order enough for", "اطلب كمية تكفي"), options: COVERS.map((c) => ({ value: c, label: tx(`${c} days`, `${c} يوم`) })) }]} />

      {q.error ? <ErrorBox error={q.error} retry={() => q.refetch()} /> : (
        <>
          <div data-basira="reorder-summary" className="grid grid-cols-2 gap-3 sm:gap-4 lg:grid-cols-4">
            {!d ? [0, 1, 2, 3].map((i) => <StatSkeleton key={i} />) : (<>
              <Stat tone="terra" label={tx("Suggested order value", "قيمة الطلبيات المقترحة")} value={<Money v={d.total} />} hint={d.lines_without_cost ? tx(`${d.lines_without_cost} item(s) have no cost and aren't in it`, `${d.lines_without_cost} صنف بلا تكلفة ومش داخل بالقيمة`) : tx("at cost", "بسعر التكلفة")} />
              <Stat label={tx("Items to order", "أصناف للطلب")} value={<N v={d.lines} />} hint={tx(`from ${d.groups.length} suppliers`, `من ${d.groups.length} مورد`)} />
              <Stat label={tx("Critical", "عاجلة")} value={<span className={d.critical ? "text-danger" : ""}><N v={d.critical} /></span>} hint={tx("out of stock or < 2 days left", "خلصت أو باقي أقل من يومين")} />
              <Card className="relative overflow-hidden px-5 py-4">
                <span className="absolute inset-y-0 start-0 w-1 bg-saffron" />
                <p className="flex items-center gap-1.5 text-[12.5px] text-ink-3"><Moon size={13} className="text-saffron" />{tx("Ramadan", "رمضان")}</p>
                <p className="mt-1.5 font-serif text-[26px] leading-none text-ink">{d.ramadan_in_days === 0 ? tx("Now", "هلأ") : d.ramadan_in_days < 999 ? <>{tx("in ", "بعد ")}<span className="num">{d.ramadan_in_days}</span>{tx(" days", " يوم")}</> : "—"}</p>
                <p className="mt-1.5 text-[12px] text-ink-3">{d.ramadan_in_days <= 45 ? tx("Order Ramadan items early this round", "اطلب أصناف رمضان بكير هالمرة") : tx("Normal ordering for now", "طلب عادي هلأ")}</p>
              </Card>
            </>)}
          </div>

          {!!d?.lines && d.sufficient === false && (
            <p className="mt-4 rounded-lg bg-saffron-soft/60 px-4 py-2.5 text-[13px] text-ink-2" role="note">
              <span className="font-medium text-ink">{tx("Treat these as a first estimate.", "اعتبرها تقدير أولي.")}</span>{" "}
              {tx(`You have ${d.history_days} day(s) of sales; the selling pace is normally read from ${d.min_history_days}.`,
                `عندك مبيعات ${d.history_days} يوم؛ وسرعة البيع بتنحسب عادة من ${d.min_history_days} يوم.`)}
            </p>
          )}

          <div data-basira="reorder-suppliers" className="mt-6 space-y-4">
            {!d ? [0, 1].map((i) => <Card key={i} className="p-5"><Skeleton className="h-5 w-56" /><Skeleton className="mt-4 h-24 w-full" /></Card>) :
              !d.groups.length && d.history_days === 0 ? <Card><Empty title={tx("No sales to plan from yet", "لسا ما في مبيعات نخطّط منها")} body={tx("Orders are worked out from how fast each item sells. Upload your sales or connect your till first.", "الطلبيات بتنحسب من سرعة بيع كل صنف. ارفع مبيعاتك أو اربط الكاشير أول.")} /></Card> :
              !d.groups.length ? <Card><Empty title={tx("Nothing to order right now", "ما في إشي لازم ينطلب هلأ")} body={tx("Stock covers the chosen period at every branch.", "المخزون بكفي للفترة المختارة بكل الفروع.")} /></Card> :
                <Groups key={cover} groups={d.groups} onMessages={setMessages} />}
          </div>
        </>
      )}
      <Modal open={!!messages} onOpenChange={(o) => { if (!o) setMessages(null); }} title={tx("The order is ready", "الطلبية جاهزة")}>
        <div className="space-y-4">
          {messages?.map((p) => (
            <div key={p.id} className="idrak-rise">
              <p dir="auto" className="max-h-64 overflow-y-auto whitespace-pre-wrap rounded-2xl rounded-ss-md bg-olive-soft px-4 py-3 text-[13.5px] leading-relaxed text-ink">{p.text}</p>
              <a href={p.whatsapp_url} target="_blank" rel="noopener noreferrer" className="mt-2.5 flex h-10 items-center justify-center gap-2 rounded-full bg-olive text-sm font-medium text-paper hover:brightness-95">
                <WhatsAppIcon />{messages.length > 1 ? tx(`Open in WhatsApp: ${p.branch}`, `افتح بواتساب: ${p.branch_ar || p.branch}`) : tx("Open in WhatsApp", "افتح بواتساب")}
              </a>
            </div>
          ))}
          {messages?.some((p) => p.whatsapp_url?.includes("wa.me/?")) && <p className="text-[12.5px] text-ink-3">{tx("This supplier has no phone saved, so choose the chat in WhatsApp.", "هالمورد ما إله رقم مسجّل، فاختار المحادثة من واتساب.")}</p>}
        </div>
      </Modal>
    </div>
  );
}

function Groups({ groups, onMessages }: { groups: ReorderGroup[]; onMessages: (pos: POResult["purchase_orders"]) => void }) {
  const [edits, setEdits] = useState<Record<string, Edit>>({});
  const [sent, setSent] = useState<Record<string, string[]>>({});
  const { page, paging } = usePagedRows(groups, { size: 10 });
  return (
    <>
      {page?.map((g, i) => (
        <SupplierCard key={g.supplier_id || `none-${i}`} g={g} first={i === 0} defaultOpen={paging.offset + i < 3} edits={edits}
          setEdit={(k, e) => setEdits((s) => ({ ...s, [k]: e }))} sent={g.supplier_id ? sent[g.supplier_id] : undefined}
          onSent={(pos) => g.supplier_id && setSent((s) => ({ ...s, [g.supplier_id as string]: pos }))} onMessages={onMessages} />
      ))}
      <Pager {...paging} className="rounded-[var(--radius-card)] border bg-paper" />
    </>
  );
}

function UrgencyBadge({ u }: { u: Urgency }) {
  const tx = useTx();
  if (u === "critical") return <Badge tone="danger">{tx("Critical", "عاجل")}</Badge>;
  if (u === "soon") return <Badge tone="saffron">{tx("Soon", "قريباً")}</Badge>;
  return <Badge tone="neutral">{tx("Planned", "مخطط")}</Badge>;
}

function SupplierCard({ g, first, defaultOpen, edits, setEdit, sent, onSent, onMessages }: {
  g: ReorderGroup; first: boolean; defaultOpen: boolean; edits: Record<string, Edit>; setEdit: (k: string, e: Edit) => void; sent?: string[]; onSent: (pos: string[]) => void; onMessages: (pos: POResult["purchase_orders"]) => void;
}) {
  const tx = useTx();
  const locale = useLocale();
  const nm = useName();
  const { can } = useSession();
  const [open, setOpen] = useState(defaultOpen);
  const [note, setNote] = useState("");
  const [confirming, setConfirming] = useState<"email" | "whatsapp" | null>(null);
  const { page, paging } = usePagedRows(g.lines, { size: 10 });
  const get = (l: ReorderLine): Edit => edits[lineKey(l)] ?? { qty: l.suggested_qty, on: true };
  const chosen = g.lines.filter((l) => get(l).on && get(l).qty > 0);
  const total = chosen.reduce((a, l) => a + get(l).qty * l.cost, 0);
  const branches = new Set(chosen.map((l) => l.branch_id)).size;
  const allowed = can("manager");

  const send = useApiMutation<{ whatsapp: boolean }, POResult>("POST", "/insights/reorder/send", {
    invalidate: ["/insights/reorder", "/insights/leaks"],
    errorTitle: tx("Couldn't create the purchase order", "ما قدرنا نعمل الطلبية"),
    onSuccess: (r, asked) => {
      setConfirming(null);
      const pos = r.purchase_orders || [];
      onSent(pos.map((p) => p.po_number));
      if (asked.whatsapp) return onMessages(pos);
      const failed = pos.filter((p) => !p.email?.ok);
      const nums = pos.map((p) => p.po_number).join(tx(", ", "، "));
      if (!failed.length) {
        const to = pos[0]?.email?.delivered_to?.join(", ") || g.email || "";
        toast(tx(`Sent ${nums}`, `انبعتت ${nums}`), tx(`Emailed to ${to}`, `انبعتت عالإيميل ${to}`));
      } else {
        const err = failed[0].email?.error || "";
        toast(tx(`PO saved: ${nums}`, `الطلبية انحفظت: ${nums}`),
          tx(`Email couldn't be delivered: ${err}. You can forward the PO yourself.`, `بس الإيميل ما وصل: ${err}. فيك تبعتها للمورد بنفسك.`), "info");
      }
    },
  });

  const doSend = (whatsapp: boolean) => send.mutate({
    supplier_id: g.supplier_id, note: note || null, send_email: !whatsapp, whatsapp, locale,
    lines: chosen.map((l) => ({ product_id: l.product_id, branch_id: l.branch_id, quantity: get(l).qty })),
  } as { whatsapp: boolean });

  const supplierName = nm(g.supplier, g.supplier_ar) || tx("No supplier set", "بدون مورد");
  const disabledReason = !allowed ? tx("Only a manager or the owner can send purchase orders", "بس المدير أو صاحب المحل بيقدر يبعث طلبيات")
    : !g.supplier_id ? tx("Set a supplier for these products first", "حدد مورد لهالأصناف أول")
      : !chosen.length ? tx("Select at least one item", "اختار صنف واحد عالأقل") : undefined;

  return (
    <Card className={clsx("overflow-hidden", sent && "border-olive/40")}>
      <button onClick={() => setOpen((o) => !o)} aria-expanded={open} className="flex w-full flex-wrap items-center gap-x-4 gap-y-2 px-5 py-4 text-start hover:bg-paper-2/60">
        <div className="min-w-0 flex-1">
          <p className="flex flex-wrap items-center gap-2">
            {g.supplier_id ? <span className="font-serif text-[17px] text-ink">{supplierName}</span> : <span className="font-serif text-[17px] text-ink-3">{supplierName}</span>}
            {g.critical > 0 && <Badge tone="danger"><span className="num">{g.critical}</span> {tx("critical", "عاجل")}</Badge>}
            {sent && <Badge tone="olive"><Check size={12} />{tx("Sent", "انبعتت")} · <span className="num">{sent.join(", ")}</span></Badge>}
          </p>
          <p className="mt-0.5 flex items-center gap-1.5 truncate text-[12.5px] text-ink-3">{g.email && <><Mail size={12} />{g.email}</>}{g.phone && <span dir="ltr" className="num ms-2 first:ms-0">{g.phone}</span>}{!g.email && !g.phone && tx("No email or phone saved", "ما في إيميل ولا تلفون مسجّل")}</p>
        </div>
        <div className="text-end">
          <Money v={total} className="font-serif text-[20px] text-ink" />
          <p className="text-[12px] text-ink-3"><span className="num">{chosen.length}</span>/<span className="num">{g.lines.length}</span> {tx("items", "صنف")}</p>
        </div>
        <ChevronDown size={16} className={clsx("text-ink-3 transition-transform", open && "rotate-180")} />
      </button>

      {open && (
        <div className="border-t border-line/70">
          <div className="overflow-x-auto">
            <table className="idrak-cells w-full min-w-[720px] border-collapse text-[13.5px]">
              <thead>
                <tr className="border-b border-line text-[12px] text-ink-3">
                  <th className="w-10 px-4 py-2.5" />
                  <th className="px-2 py-2.5 font-medium">{tx("Item", "الصنف")}</th>
                  <th className="px-3 py-2.5 font-medium">{tx("Branch", "الفرع")}</th>
                  <th className="px-3 py-2.5 font-medium">{tx("In stock", "الموجود")}</th>
                  <th className="px-3 py-2.5 font-medium">{tx("Sells / day", "بيع باليوم")}</th>
                  <th className="px-3 py-2.5 font-medium">{tx("Days left", "بكفي لـ")}</th>
                  <th className="px-3 py-2.5 font-medium">{tx("Urgency", "الأولوية")}</th>
                  <th className="px-3 py-2.5 font-medium">{tx("Order qty", "كمية الطلب")}</th>
                  <th className="px-4 py-2.5 font-medium">{tx("Amount", "المبلغ")}</th>
                </tr>
              </thead>
              <tbody>
                {page?.map((l) => {
                  const e = get(l);
                  const k = lineKey(l);
                  return (
                    <tr key={k} className={clsx("border-b border-line/60 last:border-0", !e.on && "opacity-50")}>
                      <td className="px-4 py-2">
                        <input type="checkbox" checked={e.on} onChange={(ev) => setEdit(k, { ...e, on: ev.target.checked })} className="size-4 accent-[#C2593A]"
                          aria-label={tx("Include", "ضمّن")} />
                      </td>
                      <td className="px-2 py-2"><LinkCell href={`/${locale}/app/products/${l.product_id}`}>{nm(l.name, l.name_ar)}</LinkCell></td>
                      <td className="px-3 py-2 text-ink-2">{nm(l.branch, l.branch_ar)}</td>
                      <td className={clsx("px-3 py-2", l.stock <= 0 && "text-danger")}><N v={l.stock} /></td>
                      <td className="px-3 py-2"><N v={l.daily} d={1} /></td>
                      <td className="px-3 py-2">{l.cover_days === null ? "—" : <span className={clsx("num", l.cover_days < 2 && "font-medium text-danger")}>{num(l.cover_days, 1)}</span>}</td>
                      <td className="px-3 py-2"><UrgencyBadge u={l.urgency} /></td>
                      <td className="px-3 py-2">
                        <Input type="number" min={0} step={1} inputMode="numeric" value={Number.isFinite(e.qty) ? e.qty : ""} disabled={!e.on}
                          onChange={(ev) => setEdit(k, { ...e, qty: Math.max(0, Math.round(Number(ev.target.value) || 0)) })}
                          className="num mx-auto h-8 w-20 text-center" aria-label={tx("Quantity", "الكمية")} />
                        {l.on_order > 0 && <p className="mt-0.5 text-[11px] text-ink-3">+<span className="num">{num(l.on_order)}</span> {tx("on order", "مطلوب")}</p>}
                      </td>
                      <td className="px-4 py-2">{l.cost_known === false ? <span className="text-[12px] text-ink-3">{tx("no cost", "بلا تكلفة")}</span> : <Money v={e.on ? e.qty * l.cost : 0} />}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
          <Pager {...paging} />

          <div className="no-print flex flex-col gap-3 border-t border-line/70 bg-paper-2/50 px-5 py-4 sm:flex-row sm:items-center">
            <Input value={note} onChange={(e) => setNote(e.target.value)} placeholder={tx("Note to supplier (optional) — e.g. deliver before Thursday", "ملاحظة للمورد (اختياري) — مثلاً التوصيل قبل الخميس")} className="sm:flex-1" />
            {confirming ? (
              <div className="flex flex-wrap items-center gap-2">
                <span className="text-[12.5px] text-ink-2">
                  {tx(`Send ${chosen.length} items (${branches} ${branches === 1 ? "branch" : "branches"}) by ${confirming === "email" ? "email" : "WhatsApp"}?`, `تبعث ${chosen.length} صنف (${branches} فرع) ${confirming === "email" ? "بالإيميل" : "بواتساب"}؟`)}
                </span>
                <Button size="sm" variant="ghost" onClick={() => setConfirming(null)}>{tx("Cancel", "إلغاء")}</Button>
                <Button size="sm" loading={send.isPending} variant={confirming === "email" ? "primary" : "olive"} onClick={() => doSend(confirming === "whatsapp")}><Send size={14} />{tx("Yes, send", "أيوه، ابعث")}</Button>
              </div>
            ) : (
              <span title={disabledReason} className="flex flex-wrap gap-2">
                <Button size="sm" disabled={!!disabledReason || !g.email} title={g.email ? undefined : tx("This supplier has no email saved", "هالمورد ما إله إيميل مسجّل")} onClick={() => setConfirming("email")} data-basira={first ? "send-po-button" : undefined}>
                  <Mail size={14} />{tx("Send by email", "ابعث بالإيميل")}
                </Button>
                <Button size="sm" variant="olive" disabled={!!disabledReason} onClick={() => setConfirming("whatsapp")} data-basira={first ? "send-po-whatsapp" : undefined}>
                  <WhatsAppIcon size={14} />{tx("Send by WhatsApp", "ابعث بواتساب")}
                </Button>
              </span>
            )}
          </div>
          {!allowed && <p className="px-5 pb-3 text-[12px] text-ink-3">{disabledReason}</p>}
        </div>
      )}
    </Card>
  );
}
