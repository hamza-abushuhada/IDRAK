import { RoleGate } from "@/components/insights/common";

export default function InsightsLayout({ children }: { children: React.ReactNode }) {
  return <RoleGate min="accountant">{children}</RoleGate>;
}
