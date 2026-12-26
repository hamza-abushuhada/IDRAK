"use client";
import { Suspense, useMemo, useState } from "react";
import dynamic from "next/dynamic";
import { ReceiptText } from "lucide-react";
import { useLocale, useTx } from "@/i18n";
import { useApiQuery } from "@/lib/useApi";
import { usePagedQuery } from "@/lib/usePaged";
import { dateTime, num } from "@/lib/format";
import { ErrorBox, Money, N, PageHeader, Pager, Section, Table, useName, type Col } from "@/components/app/kit";
import { ScreenFilters } from "@/components/app/ScreenFilters";
import { useSession } from "@/components/app/session";
import { Badge, Skeleton } from "@/components/ui";
import { WhatsAppIcon } from "@/components/app/WhatsApp";
import { PageTabs, TabPanel, useTabParam, type TabDef } from "@/components/workspace/PageTabs";
import { Drawer, KV, PAYMENTS, SALE_STATUSES, SearchBox, useDebounced, useQueryParams } from "@/components/workspace/common";

const OrdersTab = dynamic(() => import("@/components/workspace/sales/OrdersTab"), { loading: () => <Skeleton className="h-64 w-full" /> });

type SaleRow = {
  id: string; invoice_number: string; sold_at: string; total: number; net: number; discount: number; tax: number; payment_method: string; status: string;
  branch: string | null; branch_ar: string | null; cashier: string | null; cashier_ar: string | null; customer: string | null; customer_ar: string | null; items: number;
};
type SaleLine = { id: string; name: string | null; name_ar: string | null; quantity: number; unit_price: number; unit_cost: number; cost_known: boolean; discount: number; line_total: number };
type SaleDetail = SaleRow & { subtotal: number; net: number; discounts: number; collected: number; shipping: number; fees: number; charges_tax: number; customer_phone: string | null; buyer_tax_number: string | null; lines: SaleLine[]; payments?: { method: string; amount: number }[] };
type OrgBranches = {
  branches: { id: string; name: string; name_ar: string | null }[];
  data_range?: { first_day: string | null; last_day: string | null };
};

export default function SalesPage() {
  return <Suspense><Sales /></Suspense>;
}

const TABS = [
  { value: "invoices", en: "Invoices", ar: "الفواتير", icon: ReceiptText },
  { value: "whatsapp", en: "WhatsApp orders", ar: "طلبات واتساب", icon: WhatsAppIcon, min: "accountant" },
] as const satisfies readonly TabDef<"invoices" | "whatsapp">[];

function Sales() {
  const tx = useTx();
  const { can } = useSession();
  const finance = can("accountant");
  const tabs = useMemo(() => TABS.filter((t) => finance || !("min" in t)), [finance]);
  const [tab, setTab] = useTabParam(tabs);
  return (
    <div>
      <PageHeader title={tx("Sales", "المبيعات")} />
      {tabs.length > 1 && <PageTabs id="sales-tabs" tabs={tabs} value={tab} onChange={setTab} label={tx("Sales", "المبيعات")} />}
      <TabPanel value={tab}>{tab === "whatsapp" ? <OrdersTab /> : <Invoices />}</TabPanel>
    </div>
  );
}

function Invoices() {
  const tx = useTx();
  const locale = useLocale();
  const name = useName();
  const { get, set } = useQueryParams();
  const [search, setSearch] = useState("");
  const q = useDebounced(search, 350);
  const branch = get("branch_id"), status = get("status"), payment = get("payment"), start = get("start"), end = get("end");
  const [openId, setOpenId] = useState<string | null>(null);
  const [openRow, setOpenRow] = useState<SaleRow | null>(null);

  const org = useApiQuery<OrgBranches>("/org");
  const { data, error, refetch, isFetching, paging } = usePagedQuery<{ total: number; items: SaleRow[] }>("/ws/sales",
    { q, branch_id: branch, status, payment, start, end }, { refetchInterval: 60000, refetchOnWindowFocus: true });
  const detail = useApiQuery<SaleDetail>(openId ? `/ws/sales/${openId}` : null);

  const hasFilters = !!(branch || status || payment || start || end || q);
  const statusMeta = (s: string) => SALE_STATUSES.find((x) => x.v === s);
  const payLabel = (p: string) => { const x = PAYMENTS.find((i) => i.v === p); return x ? tx(x.en, x.ar) : p; };

  const cols: Col<SaleRow>[] = [
    { key: "invoice_number", label: tx("Invoice", "الفاتورة"), render: (r) => <span className="num whitespace-nowrap font-medium text-ink">{r.invoice_number}<span className="block text-[11.5px] font-normal text-ink-3">{dateTime(r.sold_at, locale)}</span></span> },
    { key: "total", label: tx("Total paid", "المدفوع"), render: (r) => (
      <span className="whitespace-nowrap">
        <Money decimals={3} v={r.total} className="font-medium" />
        <span className="block text-[11.5px] text-ink-3">{r.tax ? <>{tx("incl. tax", "منها ضريبة")} <Money decimals={3} v={r.tax} /></> : tx("no tax", "بدون ضريبة")}</span>
        {!!r.discount && <span className="block text-[11.5px] text-terra">{tx("discount", "خصم")} <Money decimals={3} v={r.discount} /></span>}
      </span>
    ) },
    { key: "branch", label: tx("Branch and cashier", "الفرع والكاشير"), render: (r) => <span className="whitespace-nowrap">{name(r.branch, r.branch_ar)}<span className="block text-[11px] text-ink-3">{name(r.cashier, r.cashier_ar)}</span></span> },
    { key: "customer", label: tx("Customer", "الزبون"), render: (r) => r.customer ? <span className="whitespace-nowrap">{name(r.customer, r.customer_ar)}</span> : <span className="text-ink-3">{tx("Walk-in", "زبون عابر")}</span> },
    { key: "items", label: tx("Items", "الأصناف"), className: "hidden xl:table-cell", render: (r) => <N v={r.items} /> },
    { key: "payment_method", className: "hidden xl:table-cell", label: tx("Payment", "الدفع"), render: (r) => <Badge>{payLabel(r.payment_method)}</Badge> },
    { key: "status", label: tx("Status", "الحالة"), render: (r) => { const m = statusMeta(r.status); return <Badge tone={m?.tone}>{m ? tx(m.en, m.ar) : r.status}</Badge>; } },
  ];

  const total = data?.total ?? 0;

  return (
    <div>
      <ScreenFilters values={{ branch_id: branch, status, payment, start, end }} onApply={set} fields={[
        { kind: "dates", label: tx("Dates", "التواريخ"), min: org.data?.data_range?.first_day, max: org.data?.data_range?.last_day },
        { key: "status", label: tx("Status", "الحالة"), options: [{ value: "", label: tx("Any", "أي حالة") }, ...SALE_STATUSES.map((x) => ({ value: x.v, label: tx(x.en, x.ar) }))] },
        { key: "payment", label: tx("Payment", "الدفع"), options: [{ value: "", label: tx("Any", "أي طريقة") }, ...PAYMENTS.map((x) => ({ value: x.v, label: tx(x.en, x.ar) }))] },
        ...((org.data?.branches.length ?? 0) > 1 ? [{ key: "branch_id", label: tx("Branch", "الفرع"), options: [{ value: "", label: tx("All branches", "كل الفروع") }, ...org.data!.branches.map((b) => ({ value: b.id, label: name(b.name, b.name_ar) }))] }] : []),
      ]} />
      <div className="mb-4"><SearchBox id="sales-search" value={search} onChange={setSearch} placeholder={tx("Invoice, customer or cashier…", "رقم فاتورة، زبون أو كاشير…")} /></div>

      {error ? <ErrorBox error={error} retry={refetch} /> : (
        <Section
          title={tx("Invoices", "الفواتير")}
          subtitle={data ? tx(`${num(total)} invoices${hasFilters ? " match your filters" : ""}`, `${num(total)} فاتورة${hasFilters ? " حسب الفلترة" : ""}`) : " "}
          bodyClass="p-0"
          action={isFetching && data ? <span className="text-[12px] text-ink-3">{tx("Updating…", "عم نحدّث…")}</span> : undefined}
        >
          <Table<SaleRow>
            id="sales-table"
            rows={data?.items}
            cols={cols}
            onRow={(r) => { setOpenId(r.id); setOpenRow(r); }}
            empty={hasFilters ? tx("No invoices match these filters. Try widening the dates.", "ما في فواتير بهالفلترة. جرّب توسّع التاريخ.") : tx("No sales yet — upload a sales file from the Data hub.", "لسا ما في مبيعات — ارفع ملف مبيعات من صفحة البيانات.")}
          />
          <Pager {...paging} />
        </Section>
      )}

      <Drawer
        open={!!openId}
        onOpenChange={(o) => { if (!o) { setOpenId(null); setOpenRow(null); } }}
        title={<span className="num">{openRow?.invoice_number || tx("Invoice", "فاتورة")}</span>}
        subtitle={openRow && <span className="num">{dateTime(openRow.sold_at, locale)} · {name(openRow.branch, openRow.branch_ar)}</span>}
      >
        {detail.error ? <ErrorBox error={detail.error} retry={detail.refetch} /> : !detail.data ? (
          <div className="space-y-2">{Array.from({ length: 6 }).map((_, i) => <Skeleton key={i} className="h-8 w-full" />)}</div>
        ) : (
          <SaleDetailBody s={detail.data} row={openRow} payLabel={payLabel} />
        )}
      </Drawer>
    </div>
  );
}

function SaleDetailBody({ s, row, payLabel }: { s: SaleDetail; row: SaleRow | null; payLabel: (p: string) => string }) {
  const tx = useTx();
  const locale = useLocale();
  const name = useName();
  const { can } = useSession();
  const m = SALE_STATUSES.find((x) => x.v === s.status);
  const costed = !!s.lines.length && s.lines.every((l) => l.cost_known && l.unit_cost > 0);
  const profit = costed ? s.net - s.lines.reduce((a, l) => a + l.unit_cost * l.quantity, 0) : null;
  const extras = (s.shipping || 0) + (s.fees || 0);
  return (
    <div className="space-y-6">
      <div>
        <KV k={tx("Status", "الحالة")} v={<Badge tone={m?.tone}>{m ? tx(m.en, m.ar) : s.status}</Badge>} />
        <KV k={tx("Date", "التاريخ")} v={<span className="num">{dateTime(s.sold_at, locale)}</span>} />
        <KV k={tx("Cashier", "الكاشير")} v={row ? name(row.cashier, row.cashier_ar) : s.cashier || "—"} />
        <KV k={tx("Customer", "الزبون")} v={row?.customer ? <span>{name(row.customer, row.customer_ar)}{s.customer_phone && <span className="num ms-2 text-ink-3" dir="ltr">{s.customer_phone}</span>}</span> : tx("Walk-in", "زبون عابر")} />
        <KV k={tx("Payment", "الدفع")} v={payLabel(s.payment_method)} />
        {s.payments?.map((p) => <KV key={p.method} k={<span className="ps-3 text-ink-3">{payLabel(p.method)}</span>} v={<Money decimals={3} v={p.amount} />} />)}
        {s.buyer_tax_number && <KV k={tx("Buyer tax no.", "الرقم الضريبي للمشتري")} v={<span className="num">{s.buyer_tax_number}</span>} />}
      </div>

      <div>
        <h4 className="mb-2 font-serif text-[15.5px] text-ink">{tx("Lines", "البنود")} <span className="num text-[13px] text-ink-3">({s.lines.length})</span></h4>
        <div className="overflow-x-auto rounded-xl border border-line">
          <table className="idrak-cells w-full text-[13px]">
            <thead>
              <tr className="border-b border-line bg-paper-2 text-[12px] text-ink-3">
                <th className="px-3 py-2 font-medium">{tx("Product", "الصنف")}</th>
                <th className="px-3 py-2 font-medium">{tx("Qty", "الكمية")}</th>
                <th className="px-3 py-2 font-medium">{tx("Price", "السعر")}</th>
                <th className="px-3 py-2 font-medium">{tx("Total", "المجموع")}</th>
              </tr>
            </thead>
            <tbody>
              {s.lines.map((l) => {
                const belowCost = l.cost_known && l.unit_price < l.unit_cost;
                return (
                  <tr key={l.id} className="border-b border-line/60 last:border-0">
                    <td className="px-3 py-2">
                      <span className="text-ink">{name(l.name, l.name_ar)}</span>
                      {belowCost && <Badge tone="danger" className="ms-2">{tx("Below cost", "تحت الكلفة")}</Badge>}
                      {l.discount > 0 && <span className="block text-[11.5px] text-terra">{tx("Discount", "خصم")} <Money decimals={3} v={l.discount} /></span>}
                    </td>
                    <td className="px-3 py-2"><N v={l.quantity} d={2} /></td>
                    <td className="px-3 py-2"><Money decimals={3} v={l.unit_price} /></td>
                    <td className="px-3 py-2 font-medium"><Money decimals={3} v={l.line_total} /></td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </div>

      <div className="rounded-xl bg-paper-2 px-4 py-3">
        {!!s.discounts && <KV k={tx("Discount given (already taken off)", "الخصم (مخصوم أصلاً)")} v={<Money decimals={3} v={s.discounts} className="text-terra" />} />}
        <KV k={tx("Sales before tax", "المبيعات قبل الضريبة")} v={<Money decimals={3} v={s.net} />} />
        {!!extras && <KV k={tx("Delivery and fees", "التوصيل والرسوم")} v={<Money decimals={3} v={extras} />} />}
        <KV k={tx("Sales tax", "ضريبة المبيعات")} v={<Money decimals={3} v={s.tax + (s.charges_tax || 0)} />} />
        <KV k={<span className="font-medium text-ink">{s.status === "returned" ? tx("Total refunded", "إجمالي المسترجع") : tx("Total paid", "إجمالي المدفوع")}</span>} v={<Money decimals={3} v={s.collected} className="font-serif text-[18px]" />} />
        {can("accountant") && <KV k={s.status === "returned" ? tx("Profit given back with this return", "الربح يلي راح مع هالمرتجع") : tx("Gross profit on this invoice", "الربح الإجمالي بهالفاتورة")} v={profit === null
          ? <span className="text-[12.5px] text-ink-3">{tx("Unknown: no cost recorded", "غير معروف: ما في تكلفة مسجّلة")}</span>
          : <Money decimals={3} v={profit} className={s.status === "returned" ? "text-ink" : profit < 0 ? "text-danger" : "text-olive"} />} />}
      </div>
    </div>
  );
}
