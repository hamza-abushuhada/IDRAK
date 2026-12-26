"use client";
import { Suspense } from "react";
import { useTx } from "@/i18n";
import { PageHeader } from "@/components/app/kit";
import SuppliersTab from "@/components/workspace/products/SuppliersTab";

export default function SuppliersPage() {
  const tx = useTx();
  return (
    <div>
      <PageHeader title={tx("Suppliers", "الموردين")} />
      <Suspense><SuppliersTab /></Suspense>
    </div>
  );
}
