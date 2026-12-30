import type { Metadata } from "next";
import { notFound } from "next/navigation";
import { Alexandria, Fraunces, IBM_Plex_Mono, IBM_Plex_Sans, IBM_Plex_Sans_Arabic } from "next/font/google";
import "../globals.css";
import { dirOf, isLocale, locales } from "@/i18n/config";
import Providers from "@/components/Providers";
import { SITE_URL } from "@/components/marketing/copy";

const fraunces = Fraunces({ subsets: ["latin"], variable: "--font-fraunces", axes: ["opsz"], display: "swap" });
const alexandria = Alexandria({ subsets: ["arabic", "latin"], variable: "--font-alexandria", display: "swap" });
const plex = IBM_Plex_Sans({ subsets: ["latin"], weight: ["400", "500", "600", "700"], variable: "--font-plex", display: "swap" });
const plexAr = IBM_Plex_Sans_Arabic({ subsets: ["arabic"], weight: ["400", "500", "600", "700"], variable: "--font-plex-ar", display: "swap" });
const plexMono = IBM_Plex_Mono({ subsets: ["latin"], weight: ["400", "500", "600"], variable: "--font-plex-mono", display: "swap" });

export function generateStaticParams() {
  return locales.map((locale) => ({ locale }));
}

export async function generateMetadata({ params }: { params: Promise<{ locale: string }> }): Promise<Metadata> {
  const { locale } = await params;
  const ar = locale === "ar";
  return {
    metadataBase: new URL(SITE_URL),
    title: { default: ar ? "إدراك" : "Idrak", template: ar ? "%s · إدراك" : "%s · Idrak" },
    description: ar
      ? "مبيعات محلك وأرباحه ومخزونه بمكان واحد، بالعربي وبالدينار."
      : "Your shop's sales, profit and stock in one place, in Arabic and English.",
    icons: { icon: [{ url: "/favicon.ico", sizes: "32x32" }, { url: "/favicon.svg", type: "image/svg+xml" }], apple: "/apple-touch-icon.png" },
  };
}

export default async function LocaleLayout({ children, params }: { children: React.ReactNode; params: Promise<{ locale: string }> }) {
  const { locale } = await params;
  if (!isLocale(locale)) notFound();
  return (
    <html lang={locale} dir={dirOf(locale)} className={`${fraunces.variable} ${alexandria.variable} ${plex.variable} ${plexAr.variable} ${plexMono.variable}`}>
      <body className="min-h-dvh bg-paper text-ink">
        <Providers locale={locale}>{children}</Providers>
      </body>
    </html>
  );
}
