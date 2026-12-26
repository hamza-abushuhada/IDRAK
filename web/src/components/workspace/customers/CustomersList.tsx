"use client";
import { Suspense, useState } from "react";
import { useRouter } from "@/lib/router";
import { useLocale, useTx } from "@/i18n";
import { usePagedQuery } from "@/lib/usePaged";
import { date, num } from "@/lib/format";
import { ErrorBox, Money, N, Pager, Section, Table, useName, type Col } from "@/components/app/kit";
import { ScreenFilters } from "@/components/app/ScreenFilters";
import { Badge } from "@/components/ui";
import { SearchBox, SEGMENT_TONE, useDebounced, useHref, useQueryParams } from "@/components/workspace/common";

type Segment = { key: string; en: string; ar: string; count: number; revenue: number };
type CustomerRow = {
  id: string; full_name: string; full_name_ar: string | null; phone: string | null; area: string | null; loyalty_points: number | null; last_visit: string;
  freq: number; monetary: number; lifetime_tx: number; lifetime: number; recency_days: number; segment: string;
};
type Resp = { segments: Segment[]; items: CustomerRow[]; total: number };

export default function CustomersList() {
  return <Suspense><Customers /></Suspense>;
}

function Customers() {
  const tx = useTx();
  const locale = useLocale();
  const name = useName();
  const href = useHref();
  const router = useRouter();
  const { get, set } = useQueryParams();
  const segment = get("segment");
  const [search, setSearch] = useState("");
  const q = useDebounced(search.trim(), 300);

  const { data, error, refetch, isFetching, paging } = usePagedQuery<Resp>("/ws/customers", { q, segment });
  const segs = data?.segments || [];
  const segName = (k: string) => { const s = segs.find((x) => x.key === k); return s ? tx(s.en, s.ar) : k; };
  const allCount = segs.reduce((a, s) => a + s.count, 0);

  const cols: Col<CustomerRow>[] = [
    { key: "full_name", label: tx("Customer", "الزبون"), render: (c) => <span className="whitespace-nowrap font-medium text-ink">{name(c.full_name, c.full_name_ar)}</span> },
    { key: "phone", label: tx("Phone", "الهاتف"), render: (c) => c.phone ? <span className="num whitespace-nowrap text-ink-2" dir="ltr">{c.phone}</span> : "—" },
    { key: "area", className: "hidden xl:table-cell", label: tx("Area", "المنطقة"), render: (c) => <span className="whitespace-nowrap text-ink-2">{c.area || "—"}</span> },
    { key: "segment", label: tx("Segment", "الفئة"), render: (c) => <Badge tone={SEGMENT_TONE[c.segment] || "neutral"}>{segName(c.segment)}</Badge> },
    {
      key: "recency_days", label: tx("Last visit", "آخر زيارة"), render: (c) => (
        <span className="whitespace-nowrap">
          {c.recency_days == null ? (
            <span className="text-ink-3">{tx("never bought", "ما اشترى بعد")}</span>
          ) : (
            <>
              <span className={`num ${c.recency_days > 30 ? "text-terra" : "text-ink"}`}>
                {c.recency_days === 0 ? tx("today", "اليوم") : tx(`${c.recency_days}d ago`, `قبل ${c.recency_days} يوم`)}
              </span>
              <span className="num block text-[11px] text-ink-3">{date(c.last_visit, locale)}</span>
            </>
          )}
        </span>
      ),
    },
    { key: "freq", label: tx("Visits (90d)", "زيارات (90 يوم)"), render: (c) => <N v={c.freq} /> },
    { key: "monetary", label: tx("Spent (90d)", "صرف (90 يوم)"), render: (c) => <Money v={c.monetary} /> },
    { key: "loyalty_points", className: "hidden xl:table-cell", label: tx("Points", "النقاط"), render: (c) => <N v={c.loyalty_points} /> },
  ];

  return (
    <div>
      <ScreenFilters values={{ segment }} onApply={set} fields={[{ key: "segment", label: tx("Kind of customer", "نوع الزبون"), options: [
        { value: "", label: tx("Everyone", "الكل"), count: data ? allCount : undefined }, ...segs.map((s) => ({ value: s.key, label: tx(s.en, s.ar), count: s.count }))] }]} />
      <div className="mb-4">
        <SearchBox id="customer-search" value={search} onChange={setSearch} placeholder={tx("Name or phone…", "الاسم أو رقم الهاتف…")} />
      </div>

      {error ? <ErrorBox error={error} retry={refetch} /> : (
        <Section
          title={segment ? segName(segment) : tx("All customers", "كل الزبائن")}
          subtitle={data ? tx(`${num(data.total)} customers · sorted by spend`, `${num(data.total)} زبون · مرتّبين حسب الصرف`) : " "}
          action={isFetching && data ? <span className="text-[12px] text-ink-3">{tx("Updating…", "عم نحدّث…")}</span> : undefined}
          bodyClass="p-0"
        >
          <Table<CustomerRow>
            id="customers-table"
            rows={data?.items}
            cols={cols}
            onRow={(c) => router.push(href(`/app/customers/${c.id}`))}
            empty={q || segment ? tx("No customers match.", "ما في زبائن بهالبحث.") : tx("No customers with purchases yet. Customers appear once sales are linked to a name or phone.", "لسا ما في زبائن عندهم مشتريات. بيظهروا لما تنربط المبيعات باسم أو رقم.")}
          />
          <Pager {...paging} />
        </Section>
      )}
    </div>
  );
}
