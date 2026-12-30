import type { MetadataRoute } from "next";
import { SITE_URL, SOLUTION_SLUGS } from "@/components/marketing/copy";
import { ARTICLES } from "@/components/marketing/content/blog";
import { locales } from "@/i18n/config";

const PAGES = ["", "/connect", "/health-check", "/pricing", "/solutions", ...SOLUTION_SLUGS.map((s) => `/solutions/${s}`),
  "/about", "/blog", ...ARTICLES.map((a) => `/blog/${a.slug}`), "/contact", "/changelog", "/privacy", "/terms"];

export default function sitemap(): MetadataRoute.Sitemap {
  return PAGES.flatMap((p) => locales.map((l) => ({
    url: `${SITE_URL}/${l}${p}`,
    alternates: { languages: Object.fromEntries(locales.map((x) => [x, `${SITE_URL}/${x}${p}`])) },
  })));
}
