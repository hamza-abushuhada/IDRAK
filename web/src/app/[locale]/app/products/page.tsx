"use client";
import { Suspense, useMemo } from "react";
import dynamic from "next/dynamic";
import { Boxes, Coins, PackageSearch, ShoppingBasket } from "lucide-react";
import { useTx } from "@/i18n";
import { PageHeader } from "@/components/app/kit";
import { useSession } from "@/components/app/session";
import { Skeleton } from "@/components/ui";
import { PageTabs, TabPanel, useTabParam, type TabDef } from "@/components/workspace/PageTabs";
import ProductsTab from "@/components/workspace/products/ProductsTab";

// Only the tab the user opened is mounted, so its queries run then and not
// before — and its code is only downloaded then. The product list is the
// default tab, so it stays in the page's own bundle.
const loading = () => <div className="space-y-3"><Skeleton className="h-9 w-full" /><Skeleton className="h-64 w-full" /></div>;
const InventoryTab = dynamic(() => import("@/components/workspace/products/InventoryTab"), { loading });
const ReorderTab = dynamic(() => import("@/components/workspace/products/ReorderTab"), { loading });
const BasketTab = dynamic(() => import("@/components/workspace/products/BasketTab"), { loading });

const TABS = [
  { value: "products", en: "Products", ar: "الأصناف", icon: PackageSearch },
  { value: "inventory", en: "Inventory", ar: "المخزون", icon: Boxes },
  { value: "reorder", en: "Reorder planner", ar: "مخطط الطلبيات", icon: ShoppingBasket, min: "accountant" },
  { value: "basket", en: "Bought together", ar: "بينباعوا مع بعض", icon: Coins, min: "accountant" },
] as const satisfies readonly TabDef<"products" | "inventory" | "reorder" | "basket">[];

export default function ProductsAndStockPage() {
  return <Suspense fallback={loading()}><ProductsAndStock /></Suspense>;
}

function ProductsAndStock() {
  const tx = useTx();
  const { can } = useSession();
  const finance = can("accountant");
  const tabs = useMemo(() => TABS.filter((t) => finance || !("min" in t)), [finance]);
  const [tab, setTab] = useTabParam(tabs);

  return (
    <div>
      <PageHeader
        eyebrow={tx("Business", "الأعمال")}
        title={tx("Products & stock", "الأصناف والمخزون")}
        subtitle={finance ? tx("What you sell, what's on the shelf, what to order next, and what sells together.",
          "شو بتبيع، شو عالرف، شو لازم تطلب، وشو بينباع مع بعض.")
          : tx("What you sell and what's on the shelf.", "شو بتبيع وشو عالرف.")}
      />
      <PageTabs id="products-tabs" tabs={tabs} value={tab} onChange={setTab} label={tx("Products & stock", "الأصناف والمخزون")} />
      <TabPanel value={tab}>
        {tab === "products" && <ProductsTab />}
        {tab === "inventory" && <InventoryTab />}
        {tab === "reorder" && <ReorderTab />}
        {tab === "basket" && <BasketTab />}
      </TabPanel>
    </div>
  );
}
