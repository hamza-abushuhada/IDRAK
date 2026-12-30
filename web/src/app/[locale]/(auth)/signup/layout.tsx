import type { Metadata } from "next";
import { resolveLocale } from "@/components/marketing/copy";
import { pageMeta } from "@/components/marketing/meta";

export async function generateMetadata({ params }: { params: Promise<{ locale: string }> }): Promise<Metadata> {
  return pageMeta(await resolveLocale(params), "signup", "/signup");
}

export default function Layout({ children }: { children: React.ReactNode }) {
  return children;
}
