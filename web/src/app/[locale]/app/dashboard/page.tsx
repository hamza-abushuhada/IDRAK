"use client";
import { Suspense } from "react";
import { useTx } from "@/i18n";
import { PageHeader } from "@/components/app/kit";
import Dashboard from "@/components/home/Dashboard";

export default function DashboardPage() {
  const tx = useTx();
  return (
    <div>
      <PageHeader title={tx("Dashboard", "لوحة التحكم")} />
      <Suspense><Dashboard /></Suspense>
    </div>
  );
}
