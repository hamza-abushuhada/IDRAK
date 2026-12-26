"use client";
import { Suspense } from "react";
import { useTx } from "@/i18n";
import { PageHeader } from "@/components/app/kit";
import ReorderTab from "@/components/workspace/products/ReorderTab";

export default function ReorderPage() {
  const tx = useTx();
  return (
    <div>
      <PageHeader title={tx("Reorder", "الطلبيات")} />
      <Suspense><ReorderTab /></Suspense>
    </div>
  );
}
