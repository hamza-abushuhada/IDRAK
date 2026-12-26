import type { Metadata } from "next";
import type { Locale } from "@/i18n/config";
import { getCopy, type Copy } from "./copy";

export function pageMeta(locale: Locale, key: keyof Copy["meta"], path: string, opts: { absoluteTitle?: boolean } = {}): Metadata {
  const { title, description } = getCopy(locale).meta[key];
  const p = path === "/" ? "" : path;
  return {
    title: opts.absoluteTitle ? { absolute: title } : title,
    description,
    alternates: { canonical: `/${locale}${p}`, languages: { ar: `/ar${p}`, en: `/en${p}` } },
    openGraph: { title, description, locale: locale === "ar" ? "ar_JO" : "en_US", siteName: locale === "ar" ? "إدراك" : "Idrak", type: "website" },
  };
}
