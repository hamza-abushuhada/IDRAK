"use client";
import { Suspense } from "react";
import { useTx } from "@/i18n";
import { PageHeader } from "@/components/app/kit";
import ProductsTab from "@/components/workspace/products/ProductsTab";

export default function ProductsPage() {
  const tx = useTx();
  return (
    <div>
      <PageHeader title={tx("Products", "الأصناف")} />
      <Suspense><ProductsTab /></Suspense>
    </div>
  );
}
