"use client";
import { useMemo, useState } from "react";
import { useRouter } from "@/lib/router";
import { useLocale, useTx } from "@/i18n";
import { useApiQuery } from "@/lib/useApi";
import { date, num } from "@/lib/format";
import { AskIdrak, Chip, ErrorBox, Money, N, Section, Stat, StatSkeleton, Table, useName, type Col } from "@/components/app/kit";
import { useSession } from "@/components/app/session";
import { Badge, Select } from "@/components/ui";
import { qs, SearchBox, useDebounced, useHref, useQueryParams } from "@/components/workspace/common";
import { productFlags, type ProductRow } from "@/components/workspace/products";
import type { ProductsResp } from "./ProductsTab";

const FILTERS = [
  { v: "low_stock", en: "Low stock", ar: "المخزون قليل", id: "filter-low-stock" },
  { v: "dead", en: "Dead stock", ar: "بضاعة واقفة", id: "filter-dead" },
  { v: "expiring", en: "Expiring in 14 days", ar: "بتنتهي خلال 14 يوم", id: "filter-expiring" },
] as const;

/**
 * The same catalogue read as stock on the shelf: how much is there, how long it
 * lasts at the current rate of sale, and what it is worth at cost. Every figure
 * is a sum over the rows `/ws/products` already returns — nothing new is
 * computed on the server.
 */
export default function InventoryTab() {
  const tx = useTx();
  const locale = useLocale();
  const name = useName();
  const href = useHref();
  const router = useRouter();
  const { can } = useSession();
  const finance = can("accountant");   // what the stock is worth is a cost
  const { get, set } = useQueryParams();
  const filter = get("filter");
  const category = get("category");
  const [search, setSearch] = useState("");
  const q = useDebounced(search.trim(), 300);

  const { data, error, refetch, isFetching } = useApiQuery<ProductsResp>(`/ws/products${qs({ q, category_id: category, filter })}`, { placeholderData: (p) => p });
  const all = useApiQuery<ProductsResp>("/ws/products");

  const totals = useMemo(() => {
    const t = { value: 0, tracked: 0, untracked: 0, uncosted: 0, low: 0, dead: 0, expiring: 0, deadValue: 0 };
    for (const p of all.data?.items || []) {
      const f = productFlags(p);
      if (p.stock_known === false) t.untracked++;
      else {
        t.tracked++;
        if (p.cost_known === false && p.stock > 0) t.uncosted++;
        t.value += Math.max(0, p.stock) * p.cost;
        if (f.dead) t.deadValue += Math.max(0, p.stock) * p.cost;
      }
      if (f.lowStock) t.low++;
      if (f.dead) t.dead++;
      if (f.expiring) t.expiring++;
    }
    return t;
  }, [all.data]);

  const cats = data?.categories || all.data?.categories || [];

  // Days of stock left at the last 30 days' rate of sale. Null when the product
  // did not sell: there is no rate to divide by, and "infinite cover" would read
  // as good news when it is the opposite.
  const cover = (p: ProductRow) => (p.stock_known === false || p.sold30 <= 0 ? null : (p.stock / (p.sold30 / 30)));

  const cols: Col<ProductRow>[] = [
    {
      key: "name", label: tx("Product", "الصنف"), render: (p) => (
        <div className="min-w-[200px]">
          <span className="font-medium text-ink">{name(p.name, p.name_ar)}</span>
          <span className="num block text-[11.5px] text-ink-3">{[p.sku, p.brand, p.size].filter(Boolean).join(" · ")}</span>
        </div>
      ),
    },
    { key: "category", label: tx("Category", "الفئة"), render: (p) => <span className="whitespace-nowrap text-ink-2">{name(p.category, p.category_ar)}</span> },
    {
      key: "stock", label: tx("On hand", "الموجود"), align: "end", render: (p) => p.stock_known === false ? (
        <span className="text-ink-3">—<span className="block text-[11px]">{tx("not tracked", "ما في جرد")}</span></span>
      ) : <span className={productFlags(p).lowStock ? "font-medium text-danger" : ""}><N v={p.stock} /></span>,
    },
    { key: "reorder_level", label: tx("Reorder at", "اطلب عند"), align: "end", render: (p) => <N v={p.reorder_level} /> },
    {
      key: "cover", label: tx("Days of cover", "بيكفي لـ"), align: "end", render: (p) => {
        const c = cover(p);
        if (c === null) return <span className="text-ink-3">—</span>;
        return <span className={`num ${c < 7 ? "font-medium text-danger" : c < 14 ? "text-[#8a5d0e]" : ""}`}>{num(c, 1)}</span>;
      },
    },
    { key: "sold30", label: tx("Sold 30d", "مبيع 30 يوم"), align: "end", render: (p) => <N v={p.sold30} /> },
    ...(!finance ? [] : [{
      key: "value", label: tx("Value at cost", "القيمة بالكلفة"), align: "end" as const,
      render: (p: ProductRow) => p.stock_known === false ? <span className="text-ink-3">—</span>
        // Goods on the shelf whose cost nobody recorded are not worth nothing.
        : p.cost_known === false ? <span className="text-[12px] text-ink-3">{tx("no cost", "بلا تكلفة")}</span> : <Money v={Math.max(0, p.stock) * p.cost} />,
    }]),
    { key: "next_expiry", label: tx("Next expiry", "أقرب انتهاء"), render: (p) => p.next_expiry ? <span className="num whitespace-nowrap">{date(p.next_expiry, locale)}</span> : <span className="text-ink-3">—</span> },
    {
      key: "flags", label: "", render: (p) => {
        const f = productFlags(p);
        return (
          <div className="flex flex-wrap gap-1">
            {f.lowStock && <Badge tone="terra">{tx("Low", "قليل")}</Badge>}
            {f.dead && <Badge tone="neutral">{tx("Not moving", "واقف")}</Badge>}
            {f.expiring && <Badge tone="saffron">{f.expDays !== null && f.expDays < 0 ? tx("Expired", "منتهي") : tx(`${f.expDays}d left`, `باقي ${f.expDays} يوم`)}</Badge>}
          </div>
        );
      },
    },
  ];

  const active = FILTERS.find((f) => f.v === filter);

  return (
    <div>
      <div className="mb-5 grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        {all.data ? (
          <>
            {!finance ? (
              <Stat tone="terra" label={tx("Products with a stock count", "أصناف عليها جرد")} value={<N v={totals.tracked} />}
                hint={totals.untracked ? tx(`${num(totals.untracked)} with no stock count`, `${num(totals.untracked)} بدون جرد`) : undefined} />
            ) : <Stat tone="terra" label={tx("Stock value at cost", "قيمة المخزون بالكلفة")} value={<Money v={totals.value} compact />}
              hint={tx(`${num(totals.tracked)} tracked products${totals.untracked ? ` · ${num(totals.untracked)} with no stock count` : ""}${totals.uncosted ? ` · ${num(totals.uncosted)} with no cost, left out` : ""}`,
                       `${num(totals.tracked)} صنف عليه جرد${totals.untracked ? ` · ${num(totals.untracked)} بدون جرد` : ""}${totals.uncosted ? ` · ${num(totals.uncosted)} بلا تكلفة ومش محسوبة` : ""}`)} />}
            <Stat label={tx("At or below reorder level", "وصلت حد إعادة الطلب")} value={<span className={totals.low ? "text-danger" : ""}><N v={totals.low} /></span>}
              hint={tx("order these before they run out", "اطلبها قبل ما تخلص")} />
            <Stat label={tx("No sales in 30 days", "ما انباعت من 30 يوم")} value={<N v={totals.dead} />}
              hint={finance ? <>{tx("worth ", "قيمتها ")}<Money v={totals.deadValue} compact /></> : undefined} />
            <Stat label={tx("Expiring in 14 days", "بتنتهي خلال 14 يوم")} value={<span className={totals.expiring ? "text-[#8a5d0e]" : ""}><N v={totals.expiring} /></span>} />
          </>
        ) : Array.from({ length: 4 }).map((_, i) => <StatSkeleton key={i} />)}
      </div>

      <div className="mb-4 flex flex-wrap items-center gap-2.5">
        <SearchBox id="inventory-search" value={search} onChange={setSearch} placeholder={tx("Name, SKU or barcode…", "الاسم، الرمز أو الباركود…")} />
        <Select value={category} onChange={(e) => set({ category: e.target.value })} aria-label={tx("Category", "الفئة")}>
          <option value="">{tx("All categories", "كل الفئات")}</option>
          {cats.map((c) => <option key={c.id} value={c.id}>{name(c.name, c.name_ar)}</option>)}
        </Select>
        <AskIdrak q={tx("Which items am I about to run out of, and how much cash is stuck in stock that isn't moving?",
                        "شو الأصناف اللي قرّبت تخلص، وقديش مصاري واقفة ببضاعة ما بتتحرك؟")} min="accountant" className="ms-auto" />
      </div>
      <div className="mb-5 flex flex-wrap gap-2">
        <Chip active={!filter} onClick={() => set({ filter: null })}>{tx("All stock", "كل المخزون")}</Chip>
        {FILTERS.map((f) => (
          <Chip key={f.v} id={f.id} active={filter === f.v} onClick={() => set({ filter: filter === f.v ? null : f.v })}
            count={f.v === "expiring" ? (all.data ? totals.expiring : undefined) : all.data ? (f.v === "low_stock" ? totals.low : totals.dead) : undefined}>
            {tx(f.en, f.ar)}
          </Chip>
        ))}
      </div>

      {error ? <ErrorBox error={error} retry={refetch} /> : (
        <Section
          title={active ? tx(active.en, active.ar) : tx("Stock on hand", "الموجود بالمخزون")}
          subtitle={data ? tx(`${num(data.items.length)} products · days of cover from the last 30 days of sales`,
                              `${num(data.items.length)} صنف · أيام التغطية محسوبة من مبيعات آخر 30 يوم`) : " "}
          action={isFetching && data ? <span className="text-[12px] text-ink-3">{tx("Updating…", "عم نحدّث…")}</span> : undefined}
          bodyClass="p-0"
        >
          <Table<ProductRow>
            id="inventory-table"
            rows={data?.items}
            cols={cols}
            onRow={(p) => router.push(href(`/app/products/${p.id}`))}
            empty={filter || q || category
              ? tx("Nothing here — that's good news, or try another filter.", "ما في إشي هون — يا إما خبر حلو، يا جرّب فلتر ثاني.")
              : tx("No stock counts yet. Upload a stock file from the Data hub.", "لسا ما في جرد. ارفع ملف المخزون من صفحة البيانات.")}
          />
        </Section>
      )}
    </div>
  );
}
