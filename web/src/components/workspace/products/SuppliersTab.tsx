"use client";
import { useRouter } from "@/lib/router";
import { useLocale, useTx } from "@/i18n";
import { useApiQuery } from "@/lib/useApi";
import { usePagedRows } from "@/lib/usePaged";
import { date } from "@/lib/format";
import { ErrorBox, Money, N, Pager, Section, Stat, StatSkeleton, Table, useName, type Col } from "@/components/app/kit";
import { Badge } from "@/components/ui";
import { useHref, useQueryParams, useScrollToHighlighted } from "@/components/workspace/common";

type SupplierRow = {
  id: string; name: string; name_ar: string | null; contact_name: string | null; phone: string | null; email: string | null; payment_terms_days: number | null; category: string | null;
  products: number; spend90: number; last_order: string | null; open_orders: number;
};

export default function SuppliersTab() {
  const tx = useTx();
  const locale = useLocale();
  const name = useName();
  const href = useHref();
  const router = useRouter();
  const { get } = useQueryParams();
  const highlight = get("highlight");
  const { data, error, refetch } = useApiQuery<SupplierRow[]>("/ws/suppliers");
  const { page, paging } = usePagedRows(data, { focus: (s) => s.id === highlight });
  useScrollToHighlighted("suppliers-table", highlight, !!data);

  const spend = data?.reduce((a, s) => a + s.spend90, 0) ?? 0;
  const open = data?.reduce((a, s) => a + s.open_orders, 0) ?? 0;

  const cols: Col<SupplierRow>[] = [
    {
      key: "name", label: tx("Supplier", "المورد"), render: (s) => (
        <div className="min-w-[170px]">
          <span className="font-medium text-ink">{name(s.name, s.name_ar)}</span>
          <span className="block text-[11.5px] text-ink-3">{[s.category, s.contact_name].filter(Boolean).join(" · ")}</span>
        </div>
      ),
    },
    { key: "spend90", label: tx("Spend 90d", "مشتريات 90 يوم"), render: (s) => <Money v={s.spend90} className="font-medium" /> },
    { key: "products", label: tx("Products", "الأصناف"), render: (s) => <N v={s.products} /> },
    { key: "open_orders", label: tx("Open orders", "طلبيات مفتوحة"), render: (s) => s.open_orders ? <Badge tone="saffron">{s.open_orders}</Badge> : <span className="text-ink-3">0</span> },
    { key: "last_order", label: tx("Last order", "آخر طلبية"), render: (s) => <span className="num whitespace-nowrap text-ink-2">{date(s.last_order, locale)}</span> },
    { key: "payment_terms_days", className: "hidden xl:table-cell", label: tx("Payment terms", "شروط الدفع"), render: (s) => s.payment_terms_days === null ? <span className="text-ink-3">{tx("Not given", "مش محددة")}</span> : s.payment_terms_days ? <span className="whitespace-nowrap">{tx(`${s.payment_terms_days} days`, `${s.payment_terms_days} يوم`)}</span> : <span className="text-ink-3">{tx("Cash", "كاش")}</span> },
    { key: "phone", className: "hidden xl:table-cell", label: tx("Phone", "الهاتف"), render: (s) => s.phone ? <span className="num whitespace-nowrap text-ink-2" dir="ltr">{s.phone}</span> : "—" },
  ];

  return (
    <div>
      <div className="mb-5 grid gap-3 sm:grid-cols-2">
        {data ? (
          <>
            <Stat label={tx("Purchases, last 90 days", "المشتريات آخر 90 يوم")} value={<Money v={spend} compact />} tone="terra" />
            <Stat label={tx("Open purchase orders", "طلبيات مفتوحة")} value={<N v={open} />} />
          </>
        ) : Array.from({ length: 2 }).map((_, i) => <StatSkeleton key={i} />)}
      </div>

      {error ? <ErrorBox error={error} retry={refetch} /> : (
        <Section title={tx("All suppliers", "كل الموردين")} bodyClass="p-0">
          <Table<SupplierRow>
            id="suppliers-table"
            rows={page}
            cols={cols}
            highlightRow={(s) => s.id === highlight}
            onRow={(s) => router.push(href(`/app/suppliers/${s.id}`))}
            empty={tx("No suppliers yet. They're created when you upload products or purchase files.", "لسا ما في موردين. بينضافوا لما ترفع ملف أصناف أو مشتريات.")}
          />
          <Pager {...paging} />
        </Section>
      )}
    </div>
  );
}
