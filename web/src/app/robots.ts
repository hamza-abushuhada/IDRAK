import type { MetadataRoute } from "next";
import { SITE_URL } from "@/components/marketing/copy";

export default function robots(): MetadataRoute.Robots {
  return { rules: { userAgent: "*", allow: "/", disallow: ["/ar/app", "/en/app", "/ar/admin", "/en/admin", "/ar/dev", "/en/dev"] }, sitemap: `${SITE_URL}/sitemap.xml` };
}
