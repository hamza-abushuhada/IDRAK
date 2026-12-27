"use client";
import { useState } from "react";
import Link from "next/link";
import clsx from "clsx";
import { Check, CheckCheck, CircleAlert, Clock, Mic, PackageCheck, Paperclip, Plus, RefreshCw, Search, Send, Trash2, X } from "lucide-react";
import { useLocale, useTx } from "@/i18n";
import { useApiMutation, useApiQuery } from "@/lib/useApi";
import { dateTime, jd, num, timeAgo } from "@/lib/format";
import { openLater, waLink } from "@/lib/whatsapp";
import { toast } from "@/components/ui/toast";
import { ErrorBox, Money, useName } from "@/components/app/kit";
import { useSession } from "@/components/app/session";
import { WhatsAppIcon } from "@/components/app/WhatsApp";
import { Badge, Button, Field, Input, Skeleton, Textarea } from "@/components/ui";
import { Drawer, PAYMENTS, useDebounced, useHref } from "@/components/workspace/common";
import { CustomerPicker, type PickedCustomer } from "@/components/workspace/customers/CustomerPicker";
import { OrderFile } from "./OrderFile";
import { TimeToAnswer } from "./TimeToAnswer";
import { isOnItsWay, isReading, ORDER_STATUSES, senderName, type Order, type OrderMessage, type OrderStatus } from "./orders";

type Line = { key: string; said: string; product_id: string | null; quantity: string; price: string; sure: boolean; name: string | null; name_ar: string | null; size: string | null };
type Draft = { customer_id: string | null; sender_name: string; phone: string; address: string; wanted_at: string; notes: string; lines: Line[] };
type Found = { id: string; name: string; name_ar: string | null; size?: string | null; price: number };

const draftOf = (o: Order, sender: string): Draft => ({
  customer_id: o.customer_id, sender_name: sender, phone: o.phone || "", address: o.address || "", wanted_at: o.wanted_at || "", notes: o.notes || "",
  lines: o.lines.map((l) => ({ key: l.id, said: l.said, product_id: l.product_id, quantity: String(l.quantity), price: l.unit_price == null ? "" : String(l.unit_price), sure: l.sure, name: l.name, name_ar: l.name_ar, size: l.size })),
});
const amount = (l: Line) => (l.price === "" ? 0 : Math.round(Number(l.quantity) * Number(l.price) * 1000) / 1000);
const goodLine = (l: Line) => Number(l.quantity) > 0 && Number(l.quantity) <= 10000 && (l.price === "" || Number(l.price) >= 0);

export default function OrderDrawer({ id, onClose }: { id: string; onClose: () => void }) {
  const tx = useTx();
  const locale = useLocale();
  const nm = useName();
  const q = useApiQuery<Order>(`/whatsapp/orders/${id}`, { refetchInterval: (query) => (isReading(query.state.data as Order | undefined) || isOnItsWay(query.state.data as Order | undefined) ? 3000 : 20000) });
  const o = q.data;
  const s = o && ORDER_STATUSES.find((x) => x.v === o.status);
  return (
    <Drawer open onOpenChange={(open) => { if (!open) onClose(); }}
      title={<bdi>{o ? senderName(o, nm) || o.phone || tx("WhatsApp order", "طلب واتساب") : tx("WhatsApp order", "طلب واتساب")}</bdi>}
      subtitle={o && s && <span className="flex flex-wrap items-center gap-2"><Badge tone={s.tone}>{tx(s.en, s.ar)}</Badge>{o.waiting && <Badge tone="terra">{tx("Waiting for you", "بانتظار ردك")}</Badge>}<span className="num">{dateTime(o.created_at, locale)}</span></span>}>
      {q.error ? <ErrorBox error={q.error} retry={q.refetch} /> : !o ? <div className="space-y-3">{[0, 1, 2, 3].map((i) => <Skeleton key={i} className="h-14" />)}</div> : <Body o={o} onClose={onClose} />}
    </Drawer>
  );
}

function Body({ o, onClose }: { o: Order; onClose: () => void }) {
  const tx = useTx();
  const locale = useLocale();
  const nm = useName();
  const href = useHref();
  const [draft, setDraft] = useState<Draft | null>(null);
  const [selling, setSelling] = useState(false);
  const d = draft ?? draftOf(o, senderName(o, nm));
  const editable = !o.sale_id && (o.status === "new" || o.status === "accepted") && !isReading(o);
  const edit = (patch: Partial<Draft>) => setDraft({ ...d, ...patch });
  const setLine = (key: string, patch: Partial<Line>) => edit({ lines: d.lines.map((l) => (l.key === key ? { ...l, ...patch } : l)) });
  const total = d.lines.reduce((a, l) => a + (goodLine(l) ? amount(l) : 0), 0);
  const valid = d.lines.every(goodLine);
  const customer = d.customer_id || d.sender_name || d.phone ? { id: d.customer_id, name: d.sender_name, phone: d.phone } : null;
  const setCustomer = (c: PickedCustomer | null) => edit({ customer_id: c?.id ?? null, sender_name: c?.name ?? "", phone: o.source === "whatsapp" && o.phone ? o.phone : c?.phone ?? "" });
  const unclear = d.lines.filter((l) => !l.product_id || !l.sure).length;

  const invalidate = ["/whatsapp/orders", "/notifications"];
  const save = useApiMutation<object, Order>("PATCH", `/whatsapp/orders/${o.id}`, { invalidate, errorTitle: tx("Couldn't save", "ما قدرنا نحفظ") });
  const move = useApiMutation<{ status: OrderStatus }, Order>("POST", `/whatsapp/orders/${o.id}/status`, { invalidate: [...invalidate, "/ws/customers"], errorTitle: tx("Couldn't change the order", "ما قدرنا نغيّر الطلب") });
  const again = useApiMutation<undefined, Order>("POST", `/whatsapp/orders/${o.id}/read`, { invalidate, errorTitle: tx("Couldn't read it", "ما انقرأ") });
  const keep = async () => {
    if (!draft) return;
    await save.mutateAsync({
      customer_id: d.customer_id, sender_name: d.sender_name, phone: d.phone, address: d.address, wanted_at: d.wanted_at, notes: d.notes,
      lines: d.lines.map((l) => ({ said: l.said || l.name || "—", product_id: l.product_id, quantity: Number(l.quantity), unit_price: l.price === "" ? null : Number(l.price), sure: l.sure })),
    });
    setDraft(null);
  };
  const go = async (status: OrderStatus) => { try { await keep(); await move.mutateAsync({ status }); } catch { } };
  const busy = save.isPending || move.isPending;
  const lineName = (l: Line) => (l.name ? `${nm(l.name, l.name_ar)}${l.size && !l.name.includes(l.size) ? ` ${l.size}` : ""}` : "");
  const summary = d.lines.map((l) => `• ${num(Number(l.quantity) || 0, 3)} × ${lineName(l) || l.said}`).join("\n");
  const confirmText = [
    d.sender_name ? tx(`Hi ${d.sender_name}, we received your order:`, `أهلاً ${d.sender_name}، وصلنا طلبك:`) : tx("Hi, we received your order:", "أهلاً، وصلنا طلبك:"),
    summary, total > 0 ? tx(`Total: ${jd(total, "en", { decimals: 3 })}`, `المجموع: ${jd(total, "ar", { decimals: 3 })}`) : "",
  ].filter(Boolean).join("\n");

  return (
    <div className="space-y-7 pb-4">
      <section aria-label={tx("Messages", "الرسائل")} className="max-h-64 space-y-2 overflow-y-auto rounded-2xl bg-paper-2 p-3.5">
        {o.messages.map((m) => (
          <div key={m.id} className={clsx("w-fit max-w-[88%] rounded-2xl px-3.5 py-2.5 text-[14px] leading-relaxed", m.direction === "in" ? "rounded-ss-sm bg-white text-ink" : "ms-auto rounded-se-sm bg-olive-soft text-ink")}>
            {m.has_file && m.file_kind && <div className={m.body ? "mb-2" : ""}><OrderFile orderId={o.id} m={m} /></div>}
            {m.body ? <p dir="auto" className="whitespace-pre-wrap text-start [overflow-wrap:anywhere]">{m.body}</p>
              : m.has_file ? null : m.file_name ? <p className="flex items-center gap-1.5 text-ink-3"><Paperclip size={14} /><bdi>{m.file_name}</bdi></p>
              : <p className="flex items-center gap-1.5 text-ink-3"><Mic size={14} />{tx("A photo, voice note or file. Open it on your phone.", "صورة أو صوت أو ملف. افتحه من تلفونك.")}</p>}
            <p className="mt-0.5 flex flex-wrap items-center gap-x-2 text-[11px] text-ink-3">{timeAgo(m.sent_at, locale)}{m.delivery && <Delivery state={m.delivery} />}</p>
            {m.delivery === "failed" && m.problem && <p role="alert" className="mt-1 text-[12.5px] text-danger">{tx(m.problem.en, m.problem.ar)}</p>}
          </div>
        ))}
      </section>
      {o.wrote_in && (
        <p className="-mt-4 text-[13px] text-ink-2">{tx("This customer has written since, in another message. ", "هالزبون كتبلك بعدها برسالة ثانية. ")}
          <Link href={href(`/app/sales?tab=whatsapp&order=${o.wrote_in}`)} className="font-medium text-terra underline-offset-4 hover:underline">{tx("Open it", "افتحها")}</Link>
        </p>
      )}

      {isReading(o) ? (
        <p role="status" className="flex items-center gap-2 text-[14px] text-ink-2"><span className="idrak-shimmer">{tx("Idrak is reading the order", "إدراك عم يقرأ الطلب")}</span><span className="idrak-dots"><i /><i /><i /></span></p>
      ) : (
        <>
          {o.read_state === "failed" && (
            <div role="alert" className="flex flex-wrap items-center justify-between gap-3 rounded-2xl bg-saffron-soft px-4 py-3 text-[13.5px] text-ink">
              <span>{tx("Idrak couldn't read this message. Try again, or add the products yourself.", "إدراك ما قدر يقرأ الرسالة. جرّب مرة ثانية، أو ضيف الأصناف بنفسك.")}</span>
              {(o.status === "new" || o.status === "ignored") && <Button size="sm" variant="secondary" loading={again.isPending} onClick={() => again.mutate(undefined)}><RefreshCw size={14} />{tx("Read again", "اقرأ من جديد")}</Button>}
            </div>
          )}
          <section>
            <div className="mb-2.5 flex items-center justify-between gap-3">
              <h3 className="font-serif text-[17px] text-ink">{tx("Products", "الأصناف")}</h3>
              {editable && unclear > 0 && <Badge tone="saffron">{tx(`Check ${unclear}`, `تأكّد من ${unclear}`)}</Badge>}
            </div>
            <ul className="space-y-2.5">
              {d.lines.map((l) => <LineRow key={l.key} l={l} title={lineName(l)} editable={editable} set={(p) => setLine(l.key, p)} remove={() => edit({ lines: d.lines.filter((x) => x.key !== l.key) })} />)}
            </ul>
            {!d.lines.length && <p className="text-[13.5px] text-ink-3">{tx("No products in this order yet.", "لسا ما في أصناف بهالطلب.")}</p>}
            {editable && d.lines.length < 60 && (
              <Button size="sm" variant="ghost" className="mt-2" onClick={() => edit({ lines: [...d.lines, { key: crypto.randomUUID(), said: "", product_id: null, quantity: "1", price: "", sure: false, name: null, name_ar: null, size: null }] })}>
                <Plus size={15} />{tx("Add a product", "ضيف صنف")}
              </Button>
            )}
            {d.lines.length > 0 && <p className="mt-3 flex items-baseline justify-between border-t border-line pt-3 text-[14px] text-ink-2">{tx("Total", "المجموع")}<Money decimals={3} v={total} className="font-serif text-[21px] text-ink" /></p>}
          </section>

          <section>
            <div className="mb-2.5 flex items-center justify-between gap-3">
              <h3 className="font-serif text-[17px] text-ink">{tx("Customer", "الزبون")}</h3>
              {d.customer_id && <Link href={href(`/app/customers/${d.customer_id}`)} className="text-[13px] text-terra underline-offset-4 hover:underline">{tx("Open their page", "افتح صفحته")}</Link>}
            </div>
            <CustomerPicker value={customer} onChange={setCustomer} disabled={!editable} />
            <div className="mt-3 grid gap-3 sm:grid-cols-2">
              <Field label={tx("Address", "العنوان")}><Input dir="auto" value={d.address} maxLength={400} disabled={!editable} onChange={(e) => edit({ address: e.target.value })} /></Field>
              <Field label={tx("Wanted at", "بدّه إياه")}><Input dir="auto" value={d.wanted_at} maxLength={120} disabled={!editable} onChange={(e) => edit({ wanted_at: e.target.value })} /></Field>
            </div>
            {(editable || d.notes) && <div className="mt-3"><Field label={tx("Note", "ملاحظة")}><Textarea dir="auto" rows={2} value={d.notes} maxLength={600} disabled={!editable} onChange={(e) => edit({ notes: e.target.value })} /></Field></div>}
          </section>

          <section className="flex flex-wrap gap-2 border-t border-line pt-5">
            {o.status === "new" && <Button loading={busy} disabled={!valid || !d.lines.length} onClick={() => go("accepted")}><Check size={16} />{tx("Accept the order", "اقبل الطلب")}</Button>}
            {o.status === "accepted" && <Button loading={busy} disabled={!valid} onClick={() => go("delivered")}><PackageCheck size={16} />{tx("Delivered", "توصّل")}</Button>}
            {draft && <Button variant="secondary" loading={save.isPending} disabled={!valid} onClick={() => void keep().catch(() => {})}>{tx("Save changes", "احفظ التعديل")}</Button>}
            {(o.status === "cancelled" || o.status === "ignored") && <Button variant="secondary" loading={busy} onClick={() => go("new")}>{tx("Open it again", "افتحه من جديد")}</Button>}
            {!o.sale_id && (o.status === "accepted" || o.status === "delivered") && !selling && <Button variant="secondary" disabled={!!draft} onClick={() => setSelling(true)}>{tx("Add to sales", "ضيفه للمبيعات")}</Button>}
            {o.status === "new" && <Button variant="ghost" disabled={busy} onClick={() => { setDraft(null); move.mutate({ status: "ignored" }); }}>{tx("Not an order", "مش طلب")}</Button>}
            {!o.sale_id && (o.status === "new" || o.status === "accepted") && <Button variant="ghost" disabled={busy} onClick={() => { setDraft(null); move.mutate({ status: "cancelled" }); }}>{tx("Cancel order", "الغي الطلب")}</Button>}
            {o.sale_id && <Badge tone="olive"><Check size={12} />{tx("In your sales", "ضمن مبيعاتك")}</Badge>}
          </section>
          {selling && !o.sale_id && <ToSale id={o.id} onDone={() => setSelling(false)} />}
          <Reply key={`${o.status}:${o.phone}`} o={o} text={confirmText} details={confirmText.split("\n").slice(1).join(" ")} phone={d.phone} />
        </>
      )}
      <DeleteForever o={o} onDone={onClose} />
    </div>
  );
}

function DeleteForever({ o, onDone }: { o: Order; onDone: () => void }) {
  const tx = useTx();
  const { can } = useSession();
  const [asking, setAsking] = useState(false);
  // The list only: asking for this conversation again would answer that it doesn't exist.
  const del = useApiMutation<undefined>("DELETE", `/whatsapp/orders/${o.id}`, {
    invalidate: ["/whatsapp/orders?", "/notifications"], errorTitle: tx("Couldn't delete it", "ما قدرنا نحذفها"),
    onSuccess: () => { toast(tx("Deleted for good", "انحذفت نهائياً")); onDone(); },
  });
  if (!can("manager")) return null;
  if (!asking) return (
    <div className="border-t border-line pt-5">
      <Button size="sm" variant="ghost" className="text-danger" onClick={() => setAsking(true)} data-basira="delete-conversation"><Trash2 size={15} />{tx("Delete this conversation", "احذف المحادثة")}</Button>
    </div>
  );
  return (
    <section role="alertdialog" aria-label={tx("Delete this conversation", "احذف المحادثة")} className="idrak-rise space-y-3 rounded-2xl border border-danger/30 bg-danger/5 p-4">
      <p className="font-medium text-ink">{tx("Delete this conversation for good?", "تحذف المحادثة نهائياً؟")}</p>
      <p className="text-[13.5px] leading-relaxed text-ink-2">
        {tx("Its messages, files and products will be removed from Idrak, and this can't be undone. The customer keeps the messages on their phone.", "الرسائل والملفات والأصناف اللي فيها بتنمسح من إدراك، وما في تراجع بعدها. الرسائل بتضل على تلفون الزبون.")}
        {o.sale_id && ` ${tx("The invoice stays in your sales.", "الفاتورة بتضل بمبيعاتك.")}`}
      </p>
      {o.waiting && <p className="text-[13.5px] font-medium text-danger">{tx("This customer is still waiting for your answer.", "هالزبون لسا بيستنى ردك.")}</p>}
      <div className="flex flex-wrap gap-2">
        <Button size="sm" variant="danger" loading={del.isPending} onClick={() => del.mutate(undefined)}><Trash2 size={15} />{tx("Delete forever", "احذف نهائياً")}</Button>
        <Button size="sm" variant="ghost" disabled={del.isPending} onClick={() => setAsking(false)}>{tx("Keep it", "خلّيها")}</Button>
      </div>
    </section>
  );
}

function Delivery({ state }: { state: NonNullable<OrderMessage["delivery"]> }) {
  const tx = useTx();
  const [Icon, text, color] = {
    accepted: [Clock, tx("On its way", "بالطريق"), ""],
    sent: [Check, tx("Sent, not on their phone yet", "انبعثت، لسا ما وصلت تلفونه"), ""],
    delivered: [CheckCheck, tx("Arrived", "وصلت"), "text-olive"],
    read: [CheckCheck, tx("Read", "انقرأت"), "text-olive"],
    failed: [CircleAlert, tx("Didn't arrive", "ما وصلت"), "font-medium text-danger"],
  }[state] as [typeof Clock, string, string];
  return <span className={clsx("inline-flex items-center gap-1", color)}><Icon size={12} />{text}</span>;
}

function LineRow({ l, title, editable, set, remove }: { l: Line; title: string; editable: boolean; set: (p: Partial<Line>) => void; remove: () => void }) {
  const tx = useTx();
  const [picking, setPicking] = useState(!l.said && !l.product_id);
  const unclear = !l.product_id || !l.sure;
  return (
    <li className={clsx("rounded-2xl border p-3.5", editable && unclear ? "border-saffron/50 bg-saffron-soft/50" : "border-line bg-[#FFFCF7]")}>
      <div className="flex items-start gap-2">
        <div className="min-w-0 flex-1">
          <p className={clsx("text-[14.5px]", title ? "font-medium text-ink" : "text-ink-3")}>{title || tx("Choose the product", "اختار الصنف")}</p>
          {l.said && l.said !== title && <p dir="auto" className="mt-0.5 text-start text-[12.5px] text-ink-3">“{l.said}”</p>}
        </div>
        {editable && (
          <>
            {l.product_id && !l.sure && <Button size="sm" variant="secondary" onClick={() => set({ sure: true })}><Check size={13} />{tx("Right", "صح")}</Button>}
            <Button size="sm" variant="ghost" onClick={() => setPicking((p) => !p)}>{l.product_id ? tx("Change", "غيّر") : tx("Choose", "اختار")}</Button>
            <button type="button" onClick={remove} aria-label={`${tx("Remove", "شيل")} ${title || l.said}`} className="grid size-8 shrink-0 place-items-center rounded-full text-ink-3 hover:bg-danger/10 hover:text-danger"><Trash2 size={15} /></button>
          </>
        )}
      </div>
      {picking && editable && <PickProduct start={l.said} onClose={() => setPicking(false)} onPick={(p) => { set({ product_id: p.id, name: p.name, name_ar: p.name_ar, size: p.size ?? null, price: String(p.price), sure: true }); setPicking(false); }} />}
      <div className="mt-2.5 flex items-center gap-2 text-[13px] text-ink-3">
        <span className="w-20"><Input type="number" inputMode="decimal" min={0} step="any" value={l.quantity} disabled={!editable} onChange={(e) => set({ quantity: e.target.value })} className="num h-9" aria-label={tx("Quantity", "الكمية")} aria-invalid={!(Number(l.quantity) > 0)} /></span>
        <span>×</span>
        <span className="w-24"><Input type="number" inputMode="decimal" min={0} step="any" value={l.price} disabled={!editable} onChange={(e) => set({ price: e.target.value })} className="num h-9" aria-label={tx("Price", "السعر")} /></span>
        <span className="ms-auto">{l.price === "" ? tx("no price", "بلا سعر") : <Money decimals={3} v={amount(l) || 0} className="font-medium text-ink" />}</span>
      </div>
    </li>
  );
}

function PickProduct({ start, onPick, onClose }: { start: string; onPick: (p: Found) => void; onClose: () => void }) {
  const tx = useTx();
  const nm = useName();
  const [text, setText] = useState(start);
  const q = useDebounced(text.trim(), 250);
  const { data, isFetching } = useApiQuery<{ items: Found[] }>(`/ws/products?limit=8${q ? `&q=${encodeURIComponent(q)}` : ""}`, { placeholderData: (p) => p });
  return (
    <div className="idrak-rise mt-2.5 overflow-hidden rounded-xl border border-line bg-paper">
      <label className="flex items-center gap-2 border-b border-line px-3">
        <Search size={15} className="shrink-0 text-ink-3" />
        <input autoFocus dir="auto" value={text} onChange={(e) => setText(e.target.value)} placeholder={tx("Search your products", "دوّر بأصنافك")} aria-label={tx("Search your products", "دوّر بأصنافك")} className="h-10 w-full bg-transparent text-[14px] text-ink outline-none placeholder:text-ink-3" />
        <button type="button" onClick={onClose} aria-label={tx("Close", "إغلاق")} className="grid size-7 shrink-0 place-items-center rounded-full text-ink-3 hover:bg-sand"><X size={14} /></button>
      </label>
      <ul className={clsx("max-h-56 overflow-y-auto p-1", isFetching && "opacity-60")}>
        {data?.items.map((p) => (
          <li key={p.id}><button type="button" onClick={() => onPick(p)} className="flex min-h-10 w-full items-center justify-between gap-3 rounded-lg px-3 py-2 text-start text-[14px] text-ink outline-none hover:bg-sand focus-visible:bg-sand">
            <span className="min-w-0">{nm(p.name, p.name_ar)}</span><Money decimals={3} v={p.price} className="shrink-0 text-[12.5px] text-ink-3" />
          </button></li>
        ))}
        {data && !data.items.length && <li className="px-3 py-5 text-center text-[13px] text-ink-3">{tx("Nothing found. Try one word.", "ما في نتائج. جرّب كلمة وحدة.")}</li>}
      </ul>
    </div>
  );
}

function ToSale({ id, onDone }: { id: string; onDone: () => void }) {
  const tx = useTx();
  const nm = useName();
  const org = useApiQuery<{ branches: { id: string; name: string; name_ar: string | null }[] }>("/org");
  const branches = org.data?.branches || [];
  const [branch, setBranch] = useState("");
  const [payment, setPayment] = useState("cash");
  const chosen = branch || branches[0]?.id || "";
  const add = useApiMutation<{ branch_id: string; payment_method: string }, Order>("POST", `/whatsapp/orders/${id}/sale`, {
    invalidate: ["/whatsapp/orders", "/ws/", "/insights", "/reports"], errorTitle: tx("Couldn't add it to sales", "ما قدرنا نضيفه للمبيعات"),
    onSuccess: () => { toast(tx("Added to your sales", "انضاف لمبيعاتك")); onDone(); },
  });
  const pill = (on: boolean) => clsx("min-h-9 rounded-full border px-3.5 text-[13.5px] transition", on ? "border-terra bg-terra text-paper" : "border-line bg-[#FFFCF7] text-ink-2 hover:border-sand-2");
  return (
    <section className="idrak-rise space-y-4 rounded-2xl border border-line bg-paper-2/60 p-4">
      <p className="text-[13.5px] leading-relaxed text-ink">{tx("If your cashier already rang this order up, don't add it: it would count twice.", "إذا الكاشير سجّل هالطلب من قبل، لا تضيفه: رح ينحسب مرتين.")}</p>
      {branches.length > 1 && (
        <div><p className="mb-2 text-[13px] text-ink-3">{tx("Branch", "الفرع")}</p><div role="radiogroup" className="flex flex-wrap gap-2">{branches.map((b) => <button key={b.id} type="button" role="radio" aria-checked={chosen === b.id} onClick={() => setBranch(b.id)} className={pill(chosen === b.id)}>{nm(b.name, b.name_ar)}</button>)}</div></div>
      )}
      <div><p className="mb-2 text-[13px] text-ink-3">{tx("Payment", "الدفع")}</p><div role="radiogroup" className="flex flex-wrap gap-2">
        {PAYMENTS.filter((p) => ["cash", "card", "cliq", "wallet", "online"].includes(p.v)).map((p) => <button key={p.v} type="button" role="radio" aria-checked={payment === p.v} onClick={() => setPayment(p.v)} className={pill(payment === p.v)}>{tx(p.en, p.ar)}</button>)}
      </div></div>
      <div className="flex gap-2"><Button size="sm" loading={add.isPending} disabled={!chosen} onClick={() => add.mutate({ branch_id: chosen, payment_method: payment })}>{tx("Add to sales", "ضيفه للمبيعات")}</Button><Button size="sm" variant="ghost" onClick={onDone}>{tx("Cancel", "إلغاء")}</Button></div>
    </section>
  );
}

const FIRST_MOST = 600;

function Reply({ o, text, details, phone }: { o: Order; text: string; details: string; phone: string }) {
  const tx = useTx();
  const first = o.can_answer ? null : o.first;
  const moved = phone !== (o.phone || "");
  const [typed, setTyped] = useState<string | null>(null);
  const value = typed ?? (o.lines.length && o.status !== "ignored" && o.status !== "cancelled" ? (first ? details : text) : "");
  const send = useApiMutation<{ text: string; first?: boolean }, { sent: boolean; url?: string }>("POST", `/whatsapp/orders/${o.id}/reply`, {
    invalidate: ["/whatsapp/orders"], errorTitle: tx("Couldn't send", "ما قدرنا نبعث"),
    onSuccess: (r) => { if (r.sent) { setTyped(""); toast(tx("Handed to WhatsApp", "استلمها واتساب"), tx("Whether it arrived shows under the message.", "بيبيّن تحت الرسالة إذا وصلت الزبون."), "info"); } else if (r.url) window.location.href = r.url; },
  });
  return (
    <section className="border-t border-line pt-5">
      <div className="mb-2.5 flex flex-wrap items-center justify-between gap-x-3 gap-y-1">
        <h3 className="font-serif text-[17px] text-ink">{tx("Answer the customer", "رد على الزبون")}</h3>
        {o.can_answer && <TimeToAnswer o={o} />}
      </div>
      <Textarea dir="auto" rows={Math.min(8, Math.max(3, value.split("\n").length + 1))} maxLength={first ? FIRST_MOST : 2000} value={value} onChange={(e) => setTyped(e.target.value)} aria-label={tx("Answer the customer", "رد على الزبون")} />
      {o.can_answer ? (
        <Button variant="olive" className="mt-3" loading={send.isPending} disabled={!value.trim()} onClick={() => send.mutate({ text: value.trim() })}><Send size={15} />{tx("Send on WhatsApp", "ابعث على واتساب")}</Button>
      ) : first ? (
        <div className="mt-3 space-y-3">
          {value.trim() && <div className="rounded-2xl bg-olive-soft px-3.5 py-2.5 text-[13.5px] leading-relaxed text-ink"><p className="mb-1 text-[12px] text-ink-3">{tx("The customer will read", "الزبون رح يقرأ")}</p><p dir="auto" className="text-start [overflow-wrap:anywhere]">{first[/[\u0600-\u06FF]/.test(value) ? "ar" : "en"].replace("{{2}}", () => value.trim().replace(/\s+/g, " "))}</p></div>}
          <p className="text-[12.5px] leading-relaxed text-ink-3">{tx("This customer hasn't written to your number in the last 24 hours, so WhatsApp only allows this wording, and Meta may charge for it. Send it only to someone who agreed to hear from you. Once they reply, you can write freely.", "هالزبون ما راسل رقمك بآخر 24 ساعة، فواتساب بيسمح بهالصيغة بس، وMeta ممكن تحاسبك عليها. ابعثها بس لزبون موافق تراسله. لما يرد، بتكتبله اللي بدك.")}</p>
          {moved && <p className="text-[12.5px] text-danger">{tx("Save the new phone number first.", "احفظ رقم التلفون الجديد أول.")}</p>}
          <Button variant="olive" loading={send.isPending} disabled={!value.trim() || moved} onClick={() => send.mutate({ text: value.trim(), first: true })}><Send size={15} />{tx("Send from Idrak", "ابعث من إدراك")}</Button>
        </div>
      ) : (        <Button variant="olive" className="mt-3" disabled={!value.trim()} onClick={() => { const url = waLink(value.trim(), phone); if (!openLater()(url)) window.location.href = url; }}><WhatsAppIcon size={15} />{tx("Open in WhatsApp", "افتح بواتساب")}</Button>
      )}
    </section>
  );
}
