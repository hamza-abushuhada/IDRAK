"use client";
import { usePathname } from "next/navigation";
import { RoleGate } from "@/components/insights/common";

export default function SettingsLayout({ children }: { children: React.ReactNode }) {
  const own = /^\/(ar|en)\/app\/settings\/?$/.test(usePathname());
  return own ? <>{children}</> : <RoleGate min="accountant">{children}</RoleGate>;
}
