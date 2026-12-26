"use client";
import { useState } from "react";
import { useRouter } from "@/lib/router";
import { useTx } from "@/i18n";
import { usePagedQuery } from "@/lib/usePaged";
import { num } from "@/lib/format";
import { ErrorBox, Money, N, Pager, Section, Stat, StatSkeleton, Table, useName, type Col } from "@/components/app/kit";
import { ScreenFilters } from "@/components/app/ScreenFilters";
import { useSession } from "@/components/app/session";
import { Badge } from "@/components/ui";
import { SearchBox, useDebounced, useHref, useQueryParams } from "@/components/workspace/common";
import { productFlags, type ProductRow } from "@/components/workspace/products";

type ProductsResp = {
  items: ProductRow[]; total: number; categories: { id: string; name: string; name_ar: string | null }[];
  counts: Record<string, number>; shelf?: { value: number; stuck: number; untracked: number; uncosted: number };
};

const FILTERS = [
  { v: "below_cost", en: "Selling below cost", ar: "عم ينباع تحت الكلفة" },
  { v: "low_stock", en: "Low stock", ar: "المخزون قليل" },
  { v: "dead", en: "Dead stock", ar: "بضاعة واقفة" },
  { v: "expiring", en: "Expiring in 14 days", ar: "بتنتهي خلال 14 يوم" },
] as const;

export default function ProductsTab() {
  const tx = useTx();
  const name = useName();
  const href = useHref();
  const router = useRouter();
  const { can } = useSession();
  const finance = can("accountant");
  const filters = FILTERS.filter((f) => finance || f.v !== "below_cost");
  const { get, set } = useQueryParams();
  const filter = !finance && get("filter") === "below_cost" ? "" : get("filter");
  const category = get("category");
  const [search, setSearch] = useState("");
  const q = useDebounced(search.trim(), 300);

  const { data, error, refetch, isFetching, paging } = usePagedQuery<ProductsResp>("/ws/products", { q, category_id: category, filter });
  const shelf = data?.shelf;
  const cover = (p: ProductRow) => (p.stock_known === false || p.sold30 <= 0 ? null : p.stock / (p.sold30 / 30));
  const cats = data?.categories || [];

  const cols: Col<ProductRow>[] = [
    {
      key: "name", label: tx("Product", "الصنف"), render: (p) => (
        <div className="min-w-[170px]">
          <span className="font-medium text-ink">{name(p.name, p.name_ar)}</span>
          <span className="num block text-[11.5px] text-ink-3">{[p.category && name(p.category, p.category_ar), p.sku].filter(Boolean).join(" · ")}</span>
          <Flags p={p} />
        </div>
      ),
    },
    {
      key: "stock", label: tx("Stock", "المخزون"), render: (p) => p.stock_known === false ? (
        <span className="text-ink-3">—<span className="block text-[11px]">{tx("not tracked", "ما في جرد")}</span></span>
      ) : (
        <span className={productFlags(p).lowStock ? "font-medium text-danger" : ""}><N v={p.stock} /><span className="num block text-[11px] text-ink-3">{tx("reorder at", "اطلب عند")} {num(p.reorder_level)}</span></span>
      ),
    },
    {
      key: "cover", label: tx("Lasts", "بيكفي"), render: (p) => {
        const c = cover(p);
        if (c === null) return <span className="text-ink-3">—</span>;
        return <span className={`whitespace-nowrap ${c < 7 ? "font-medium text-danger" : c < 14 ? "text-[#8a5d0e]" : ""}`}><N v={c} /> {tx("days", "يوم")}</span>;
      },
    },
    ...(!finance ? [] : [{
      key: "value", label: tx("Stock value", "قيمة المخزون"), className: "hidden xl:table-cell",
      render: (p: ProductRow) => p.stock_known === false ? <span className="text-ink-3">—</span>
        : p.cost_known === false ? <span className="text-[12px] text-ink-3">{tx("no cost", "بلا تكلفة")}</span> : <Money v={Math.max(0, p.stock) * p.cost} />,
    }]),
    {
      key: "sold30", label: tx("Sold 30 days", "مبيع 30 يوم"), render: (p) => (
        <span className="whitespace-nowrap"><N v={p.sold30} /><span className="block text-[11.5px] text-ink-3"><Money v={p.revenue30} /></span></span>
      ),
    },
    !finance ? { key: "price", label: tx("Price", "السعر"), render: (p) => <Money v={p.price} /> }
    : { key: "price", label: tx("Price / cost", "السعر / الكلفة"), render: (p) => <span className="whitespace-nowrap"><Money v={p.price} /><span className="block text-[11.5px] text-ink-3">{p.cost ? <Money v={p.cost} /> : tx("no cost", "بلا تكلفة")}</span></span> },
    ...(!finance ? [] : [{
      key: "margin", label: tx("Margin", "الهامش"), render: (p: ProductRow) => productFlags(p).suspectCost ? (
        <span className="whitespace-nowrap text-[12px] font-medium text-[#8a5d0e]"
          title={tx("The cost is far above the price: usually fils read as dinars, or a carton cost on one unit.",
                    "الكلفة أعلى بكثير من السعر: غالباً فلس انقرأ دينار، أو كلفة كرتونة على حبة وحدة.")}>
          {tx("Check cost", "راجع الكلفة")}
        </span>
      ) : (
        <span className={`num ${p.margin === null ? "text-ink-3" : p.margin < 0 ? "font-medium text-danger" : p.margin < 10 ? "text-[#8a5d0e]" : "text-olive"}`}
          title={p.margin === null ? tx("No cost is recorded for this product, so its margin isn't known.", "ما في تكلفة مسجّلة لهالصنف، فهامشه مش معروف.") : p.margin_realised === false
            ? tx("From the price list: this product didn't sell in the last 30 days, so there is no earned margin yet.",
                 "من قائمة الأسعار: هالصنف ما باع آخر 30 يوم، فما في هامش محقّق بعد.")
            : tx("Earned in the last 30 days: this product's own profit over its own revenue.",
                 "محقّق آخر 30 يوم: ربح هالصنف على إيراده هو.")}>
          {p.margin === null ? "—" : `${p.margin}%`}{p.margin !== null && p.margin_realised === false && <span className="ms-0.5 text-ink-3">*</span>}
        </span>
      ),
    }]),
  ];

  const active = FILTERS.find((f) => f.v === filter);
  return (
    <div>
      {finance && (
        <div className="mb-5 grid gap-3 sm:grid-cols-2">
          {shelf ? (
            <>
              <Stat tone="terra" label={tx("Stock value at cost", "قيمة المخزون بالكلفة")} value={<Money v={shelf.value} compact />}
                hint={shelf.untracked || shelf.uncosted ? [
                  shelf.untracked ? tx(`${num(shelf.untracked)} with no stock count`, `${num(shelf.untracked)} بدون جرد`) : "",
                  shelf.uncosted ? tx(`${num(shelf.uncosted)} with no cost, left out`, `${num(shelf.uncosted)} بلا تكلفة ومش محسوبة`) : "",
                ].filter(Boolean).join(" · ") : undefined} />
              <Stat label={tx("Stuck in items that aren't selling", "واقفة ببضاعة ما عم تنباع")} value={<Money v={shelf.stuck} compact />} />
            </>
          ) : [0, 1].map((i) => <StatSkeleton key={i} />)}
        </div>
      )}
      <ScreenFilters values={{ filter, category }} onApply={set} fields={[
        { key: "filter", label: tx("Show", "اعرض"), options: [{ value: "", label: tx("All products", "كل الأصناف") }, ...filters.map((f) => ({ value: f.v, label: tx(f.en, f.ar), count: data?.counts[f.v] }))] },
        { key: "category", label: tx("Category", "الفئة"), options: [{ value: "", label: tx("All categories", "كل الفئات") }, ...cats.map((c) => ({ value: c.id, label: name(c.name, c.name_ar) }))] },
      ]} />
      <div className="mb-4"><SearchBox id="product-search" value={search} onChange={setSearch} placeholder={tx("Name, SKU or barcode…", "الاسم، الرمز أو الباركود…")} /></div>

      {error ? <ErrorBox error={error} retry={refetch} /> : (
        <Section
          title={active ? tx(active.en, active.ar) : tx("All products", "كل الأصناف")}
          subtitle={data ? tx(`${num(data.total)} products`, `${num(data.total)} صنف`) : " "}
          action={isFetching && data ? <span className="text-[12px] text-ink-3">{tx("Updating…", "عم نحدّث…")}</span> : undefined}
          bodyClass="p-0"
        >
          <Table<ProductRow>
            id="products-table"
            rows={data?.items}
            cols={cols}
            onRow={(p) => router.push(href(`/app/products/${p.id}`))}
            empty={filter || q || category
              ? tx("Nothing here — that's good news, or try another filter.", "ما في إشي هون — يا إما خبر حلو، يا جرّب فلتر ثاني.")
              : tx("No products yet. Upload your product list from Data.", "لسا ما في أصناف. ارفع قائمة الأصناف من صفحة البيانات.")}
          />
          <Pager {...paging} />
        </Section>
      )}
    </div>
  );
}

function Flags({ p }: { p: ProductRow }) {
  const tx = useTx();
  const f = productFlags(p);
  if (!f.suspectCost && !f.belowCost && !f.lowStock && !f.dead && !f.expiring) return null;
  return (
    <span className="mt-1.5 flex flex-wrap gap-1">
      {f.suspectCost ? <Badge tone="saffron">{tx("Check cost", "راجع الكلفة")}</Badge>
        : f.belowCost && <Badge tone="danger">{tx("Below cost", "تحت الكلفة")}</Badge>}
      {f.lowStock && <Badge tone="terra">{tx("Low", "قليل")}</Badge>}
      {f.dead && <Badge tone="neutral">{tx("Not moving", "واقف")}</Badge>}
      {f.expiring && <Badge tone="saffron">{f.expDays !== null && f.expDays < 0 ? tx("Expired", "منتهي") : tx(`${f.expDays}d left`, `باقي ${f.expDays} يوم`)}</Badge>}
    </span>
  );
}
