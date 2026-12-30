import type { Metadata } from "next";
import type { Locale } from "@/i18n/config";
import { getCopy, type Copy } from "./copy";

export function pageMeta(locale: Locale, key: keyof Copy["meta"], path: string, opts: { absoluteTitle?: boolean } = {}): Metadata {
  const { title, description } = getCopy(locale).meta[key];
  const p = path === "/" ? "" : path;
  return {
    title: opts.absoluteTitle ? { absolute: title } : title,
    description,
    alternates: { canonical: `/${locale}${p}`, languages: { ar: `/ar${p}`, en: `/en${p}`, "x-default": `/ar${p}` } },
    ...share(locale, title, description, `/${locale}${p}`),
  };
}

/** The card people see when a link is shared. */
export function share(locale: Locale, title: string, description: string, url: string, type: "website" | "article" = "website"): Pick<Metadata, "openGraph" | "twitter"> {
  const image = `/og-${locale}.png`;
  return {
    openGraph: { title, description, url, type, locale: locale === "ar" ? "ar_JO" : "en_US", siteName: locale === "ar" ? "إدراك" : "Idrak", images: [{ url: image, width: 1200, height: 630 }] },
    twitter: { card: "summary_large_image", title, description, images: [image] },
  };
}
