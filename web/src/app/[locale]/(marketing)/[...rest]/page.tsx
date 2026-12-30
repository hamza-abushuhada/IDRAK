import type { Metadata } from "next";
import { notFound } from "next/navigation";
import { getCopy, resolveLocale } from "@/components/marketing/copy";

export async function generateMetadata({ params }: { params: Promise<{ locale: string }> }): Promise<Metadata> {
  return { ...getCopy(await resolveLocale(params)).meta.notFound, robots: { index: false } };
}

/** Any address nothing else answers, so a mistyped link gets our own page in the reader's language. */
export default function Missing() {
  notFound();
}
