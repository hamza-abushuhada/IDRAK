import { RoleGate } from "@/components/insights/common";

export default function IntegrationsLayout({ children }: { children: React.ReactNode }) {
  return <RoleGate min="accountant">{children}</RoleGate>;
}
