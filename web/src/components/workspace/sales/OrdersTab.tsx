"use client";
import { useState } from "react";
import { ClipboardPaste } from "lucide-react";
import { useLocale, useTx } from "@/i18n";
import { usePagedQuery } from "@/lib/usePaged";
import { num, timeAgo } from "@/lib/format";
import { ErrorBox, Money, Pager, Table, useName, type Col } from "@/components/app/kit";
import { ScreenFilters } from "@/components/app/ScreenFilters";
import { useSession } from "@/components/app/session";
import { WhatsAppIcon } from "@/components/app/WhatsApp";
import { useWhatsApp } from "@/components/app/connect/WhatsAppConnect";
import { Badge, Button, Card } from "@/components/ui";
import { SearchBox, useDebounced, useHref, useQueryParams } from "@/components/workspace/common";
import OrderDrawer from "./OrderDrawer";
import { PasteOrder } from "./PasteOrder";
import { TimeToAnswer } from "./TimeToAnswer";
import { isReading, ORDER_STATUSES, senderName, type OrderRow } from "./orders";

type Resp = { items: OrderRow[]; total: number; all: number; waiting: number; counts: Partial<Record<string, number>> };

export default function OrdersTab() {
  const tx = useTx();
  const locale = useLocale();
  const name = useName();
  const href = useHref();
  const { can } = useSession();
  const { get, set } = useQueryParams();
  const status = get("order_status"), openId = get("order");
  const [search, setSearch] = useState("");
  const q = useDebounced(search.trim(), 300);
  const [pasting, setPasting] = useState(false);
  const { data, error, refetch, paging } = usePagedQuery<Resp>("/whatsapp/orders", { q, status }, { refetchInterval: 15000, refetchOnWindowFocus: true });
  const linked = useWhatsApp().data;
  const nothing = !!data && !data.total && !q && !status;
  const aside = data?.counts.ignored ?? 0;

  const what = (o: OrderRow) => isReading(o) ? <span className="idrak-shimmer text-[13px]">{tx("Idrak is reading it", "إدراك عم يقرأه")}</span> : (
    <span className="block max-w-[340px]">
      <span dir="auto" className="block truncate text-ink-2">{o.last_text || tx("Photo or voice note", "صورة أو رسالة صوتية")}</span>
      <span className="mt-0.5 flex flex-wrap items-center gap-1.5 text-[12px] text-ink-3">
        {o.waiting && <Badge tone="terra">{tx("Waiting for you", "بانتظار ردك")}</Badge>}
        {(o.waiting || o.status === "new" || o.status === "accepted") && <TimeToAnswer o={o} />}
        {o.items > 0 && <span>{tx(`${num(o.items)} items`, `${num(o.items)} أصناف`)}</span>}
        {o.status === "new" && o.unsure > 0 && <Badge tone="saffron">{tx(`Check ${o.unsure}`, `تأكّد من ${o.unsure}`)}</Badge>}
        {o.read_state === "failed" && <Badge tone="danger">{tx("Couldn't read it", "ما انقرأ")}</Badge>}
      </span>
    </span>
  );
  const cols: Col<OrderRow>[] = [
    { key: "who", label: tx("Customer", "الزبون"), render: (o) => (
      <span className="block min-w-[110px]">
        <span className="block font-medium text-ink"><bdi>{senderName(o, name) || o.phone || tx("Unknown", "غير معروف")}</bdi></span>
        {o.phone && senderName(o, name) && <span className="num block text-[12px] text-ink-3" dir="ltr">{o.phone}</span>}
        <span className="mt-0.5 block max-w-[118px] text-[13px] sm:hidden">{what(o)}</span>
      </span>
    ) },
    { key: "what", label: tx("Order", "الطلب"), className: "hidden sm:table-cell", render: what },
    { key: "total", label: tx("Total", "المجموع"), render: (o) => o.total == null ? <span className="text-ink-3">—</span> : <Money decimals={3} v={o.total} className="whitespace-nowrap font-medium" /> },
    { key: "status", label: tx("Status", "الحالة"), render: (o) => { const s = ORDER_STATUSES.find((x) => x.v === o.status)!; return <Badge tone={s.tone}>{tx(s.en, s.ar)}</Badge>; } },
    { key: "when", label: tx("When", "متى"), className: "hidden sm:table-cell", render: (o) => <span className="whitespace-nowrap text-ink-3">{timeAgo(o.last_message_at, locale)}</span> },
  ];
  const add = <Button onClick={() => setPasting(true)} data-basira="paste-order"><ClipboardPaste size={16} />{tx("Add from a message", "ضيف من رسالة")}</Button>;

  return (
    <div>
      <ScreenFilters values={{ order_status: status }} onApply={set} fields={[{ key: "order_status", label: tx("Status", "الحالة"), options: [
        { value: "", label: tx("All", "الكل"), count: data?.all }, { value: "waiting", label: tx("Waiting for you", "بانتظار ردك"), count: data?.waiting }, ...ORDER_STATUSES.map((s) => ({ value: s.v, label: tx(s.en, s.ar), count: data ? data.counts[s.v] ?? 0 : undefined }))] }]} />
      {error ? <ErrorBox error={error} retry={refetch} /> : nothing ? (
        <Card className="idrak-rise flex flex-col items-center px-6 py-14 text-center">
          <span className="grid size-20 place-items-center rounded-full bg-olive-soft text-olive"><WhatsAppIcon size={38} /></span>
          <p className="mt-6 font-serif text-[24px] text-ink">{tx("Turn a WhatsApp message into an order", "حوّل رسالة واتساب لطلب")}</p>
          <p className="mt-2 max-w-[440px] text-[14px] leading-relaxed text-ink-2">{tx("Paste what the customer wrote, or add their photo, voice note or file. Idrak finds the products and the quantities.", "الصق شو كتب الزبون، أو ضيف الصورة أو التسجيل أو الملف. إدراك بيلاقي الأصناف والكميات.")}</p>
          <div className="mt-6 flex flex-wrap justify-center gap-2.5">
            {add}
            {aside > 0 && <Button variant="secondary" onClick={() => set({ order_status: "ignored" })}>{tx(`Messages that aren't orders (${num(aside)})`, `رسائل مش طلبات (${num(aside)})`)}</Button>}
            {linked && !linked.connection && can("manager") && <Button variant="secondary" href={href("/app/data?tab=connect")}><WhatsAppIcon />{tx("Receive them by themselves", "خلّيها توصل لحالها")}</Button>}
          </div>
        </Card>
      ) : (
        <>
          <div className="mb-4 flex flex-col gap-3 sm:flex-row sm:items-center">
            <SearchBox className="sm:flex-1" value={search} onChange={setSearch} placeholder={tx("Name, phone or message…", "اسم، رقم أو رسالة…")} />
            {add}
          </div>
          <Card data-basira="whatsapp-orders" className="overflow-hidden">
            <Table<OrderRow> rows={data?.items} cols={cols} onRow={(o) => set({ order: o.id })} empty={tx("No orders match.", "ما في طلبات بهالبحث.")} />
            <Pager {...paging} />
          </Card>
        </>
      )}
      <PasteOrder open={pasting} onOpenChange={setPasting} onAdded={(o) => { setPasting(false); set({ order: o.id }); }} />
      {openId && <OrderDrawer key={openId} id={openId} onClose={() => set({ order: null })} />}
    </div>
  );
}
