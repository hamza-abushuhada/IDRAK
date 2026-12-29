"use client";
import { useMemo } from "react";
import { useParams } from "next/navigation";
import { useRouter } from "@/lib/router";
import type { EChartsCoreOption } from "echarts/core";
import { useLocale, useTx } from "@/i18n";
import { useApiQuery } from "@/lib/useApi";
import { usePagedQuery } from "@/lib/usePaged";
import { date } from "@/lib/format";
import Chart, { warmChart } from "@/components/app/Chart";
import { axisStyle, PALETTE } from "@/components/app/chart-style";
import { ErrorBox, Money, N, PageHeader, Pager, Section, Stat, Table, useName, type Col } from "@/components/app/kit";
import { Badge, Empty } from "@/components/ui";
import { BackLink, DetailSkeleton, KV, useHref } from "@/components/workspace/common";
import { listMargin, type ProductRow } from "@/components/workspace/products";

warmChart();

type Purchase = { id: string; po_number: string; ordered_at: string; received_at: string | null; status: string; total: number; branch: string | null; branch_ar: string | null; emailed_at: string | null };
type Supplier = {
  id: string; name: string; name_ar: string | null; contact_name: string | null; phone: string | null; email: string | null; payment_terms_days: number | null; category: string | null;
  products: number; spent: number; open_orders: number; lead_days: number | null;
  cost_trend: { m: string; avg_cost: number | null }[];
};

const PO_STATUS = {
  draft: { en: "Draft", ar: "مسودة", tone: "neutral" },
  sent: { en: "Sent", ar: "انبعتت", tone: "saffron" },
  received: { en: "Received", ar: "استلمناها", tone: "olive" },
  cancelled: { en: "Cancelled", ar: "ملغاة", tone: "danger" },
} as const;

export default function SupplierDetail() {
  const { id } = useParams<{ id: string }>();
  const tx = useTx();
  const locale = useLocale();
  const name = useName();
  const href = useHref();
  const router = useRouter();
  const { data: s, error, refetch } = useApiQuery<Supplier>(`/ws/suppliers/${id}`);
  const orders = usePagedQuery<{ total: number; items: Purchase[] }>("/ws/purchases", { supplier_id: id }, { size: 10 });
  const supplied = usePagedQuery<{ total: number; items: ProductRow[] }>("/ws/products", { supplier_id: id }, { size: 10 });

  const trend = useMemo(() => (s?.cost_trend || []).filter((c) => c.avg_cost !== null) as { m: string; avg_cost: number }[], [s]);
  const change = trend.length >= 2 ? ((trend[trend.length - 1].avg_cost - trend[0].avg_cost) / trend[0].avg_cost) * 100 : null;

  const trendOpt = useMemo<EChartsCoreOption | null>(() => {
    if (trend.length < 2) return null;
    return {
      legend: { show: false },
      grid: { left: 8, right: 12, top: 20, bottom: 8, containLabel: true },
      tooltip: { trigger: "axis", valueFormatter: (v: unknown) => (typeof v === "number" ? `${v.toFixed(3)}` : "—") },
      xAxis: { type: "category", data: trend.map((t) => date(t.m, locale, { month: "short", year: "2-digit" })), boundaryGap: false, ...axisStyle },
      yAxis: { type: "value", scale: true, ...axisStyle, name: tx("avg JD / unit", "معدّل د.أ / وحدة"), nameTextStyle: { color: "#8A786A", fontSize: 11 } },
      series: [{
        name: tx("Average unit cost", "معدّل كلفة الوحدة"), type: "line", data: trend.map((t) => +t.avg_cost.toFixed(3)), smooth: 0.25, symbolSize: 6,
        lineStyle: { width: 2.2, color: PALETTE[0] }, itemStyle: { color: PALETTE[0] }, areaStyle: { color: "rgba(194,89,58,.08)" },
      }],
    };
  }, [trend, locale, tx]);

  if (error) return <ErrorBox error={error} retry={refetch} />;
  if (!s) return <DetailSkeleton />;

  const poCols: Col<Purchase>[] = [
    { key: "po_number", label: tx("PO", "رقم الطلبية"), render: (p) => <span className="num font-medium">{p.po_number}</span> },
    { key: "ordered_at", label: tx("Ordered", "تاريخ الطلب"), render: (p) => <span className="num whitespace-nowrap">{date(p.ordered_at, locale)}</span> },
    { key: "received_at", label: tx("Received", "تاريخ الاستلام"), render: (p) => <span className="num whitespace-nowrap text-ink-2">{date(p.received_at, locale)}</span> },
    { key: "branch", label: tx("Branch", "الفرع"), render: (p) => name(p.branch || "—", p.branch_ar) },
    { key: "status", label: tx("Status", "الحالة"), render: (p) => { const m = PO_STATUS[p.status as keyof typeof PO_STATUS]; return <Badge tone={m?.tone}>{m ? tx(m.en, m.ar) : p.status}</Badge>; } },
    { key: "total", label: tx("Total", "المجموع"), render: (p) => <Money v={p.total} /> },
  ];
  const prodCols: Col<ProductRow>[] = [
    { key: "name", label: tx("Product", "الصنف"), render: (p) => <span className="text-ink">{name(p.name, p.name_ar)}</span> },
    { key: "cost", label: tx("Cost", "الكلفة"), render: (p) => <Money v={p.cost} /> },
    { key: "price", label: tx("Price", "السعر"), render: (p) => <Money v={p.price} /> },
    { key: "margin", label: tx("Margin", "الهامش"), render: (p) => { const m = listMargin(p.price, p.cost); return <span className={`num ${m !== null && m < 0 ? "text-danger" : "text-ink-2"}`}>{m === null ? "—" : `${m.toFixed(1)}%`}</span>; } },
  ];

  return (
    <div>
      <BackLink href={href("/app/suppliers")}>{tx("All suppliers", "كل الموردين")}</BackLink>
      <PageHeader title={name(s.name, s.name_ar)} meta={[s.category, s.contact_name].filter(Boolean).join(" · ") || undefined} />

      <div className="mb-6 grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <Stat label={tx("All purchases", "كل المشتريات")} value={<Money v={s.spent} compact />} tone="terra" />
        <Stat label={tx("Open orders", "طلبيات مفتوحة")} value={<N v={s.open_orders} />} />
        <Stat label={tx("Average delivery time", "معدّل وقت التوصيل")} value={s.lead_days === null ? "—" : tx(`${s.lead_days.toFixed(1)} days`, `${s.lead_days.toFixed(1)} يوم`)} />
        <Stat label={tx("Unit cost change", "تغيّر كلفة الوحدة")} value={change === null ? "—" : <span className={`num ${change > 0 ? "text-danger" : "text-olive"}`}>{change > 0 ? "+" : ""}{change.toFixed(1)}%</span>} hint={tx("since the first recorded month", "من أول شهر مسجّل")} />
      </div>

      <div className="grid gap-5 lg:grid-cols-3">
        <Section title={tx("Contact & terms", "التواصل والشروط")}>
          <KV k={tx("Contact", "الشخص")} v={s.contact_name || "—"} />
          <KV k={tx("Phone", "الهاتف")} v={s.phone ? <a href={`tel:${s.phone}`} className="num hover:text-terra" dir="ltr">{s.phone}</a> : "—"} />
          <KV k={tx("Email", "الإيميل")} v={s.email ? <a href={`mailto:${s.email}`} className="break-all hover:text-terra">{s.email}</a> : "—"} />
          <KV k={tx("Payment terms", "شروط الدفع")} v={s.payment_terms_days === null ? tx("Not given", "مش محددة") : s.payment_terms_days ? tx(`${s.payment_terms_days} days`, `${s.payment_terms_days} يوم`) : tx("Cash", "كاش")} />
          <KV k={tx("Products supplied", "الأصناف")} v={<N v={s.products} />} />
        </Section>

        <Section id="supplier-cost-trend" className="lg:col-span-2" title={tx("Cost trend", "تطوّر الكلفة")} subtitle={tx("Average unit cost on your purchase orders, per month.", "معدّل كلفة الوحدة بطلبياتك، كل شهر.")}>
          {trendOpt ? <Chart option={trendOpt} height={250} /> : <Empty title={tx("Not enough orders yet", "الطلبيات لسا قليلة")} body={tx("We need at least two months of purchases.", "بدنا شهرين مشتريات على الأقل.")} />}
        </Section>

        <Section id="supplier-orders" className="lg:col-span-2" title={tx("Purchase orders", "طلبيات الشراء")} bodyClass="p-0">
          {orders.error ? <ErrorBox error={orders.error} retry={orders.refetch} /> : <Table rows={orders.data?.items} cols={poCols} dense empty={tx("No purchase orders yet", "لسا ما في طلبيات")} />}
          <Pager {...orders.paging} />
        </Section>

        <Section title={tx("Products", "الأصناف")} bodyClass="p-0">
          {supplied.error ? <ErrorBox error={supplied.error} retry={supplied.refetch} /> : <Table rows={supplied.data?.items} cols={prodCols} dense onRow={(p) => router.push(href(`/app/products/${p.id}`))} empty={tx("No products linked", "ما في أصناف مربوطة")} />}
          <Pager {...supplied.paging} />
        </Section>
      </div>
    </div>
  );
}
