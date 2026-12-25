import { RoleGate } from "@/components/insights/common";

export default function ReportsLayout({ children }: { children: React.ReactNode }) {
  return <RoleGate min="accountant">{children}</RoleGate>;
}
