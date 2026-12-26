import { RoleGate } from "@/components/insights/common";

export default function ReorderLayout({ children }: { children: React.ReactNode }) {
  return <RoleGate min="accountant">{children}</RoleGate>;
}
