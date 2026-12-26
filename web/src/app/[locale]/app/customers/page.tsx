"use client";
import { useTx } from "@/i18n";
import { PageHeader } from "@/components/app/kit";
import CustomersList from "@/components/workspace/customers/CustomersList";
import CustomersOverview from "@/components/workspace/customers/CustomersOverview";

export default function CustomersPage() {
  const tx = useTx();
  return (
    <div>
      <PageHeader title={tx("Customers", "الزبائن")} />
      <CustomersOverview />
      <CustomersList />
    </div>
  );
}
