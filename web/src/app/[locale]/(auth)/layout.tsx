"use client";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { useLocale, useTx } from "@/i18n";
import { Logo } from "@/components/Logo";
import { getCopy } from "@/components/marketing/copy";

export default function AuthLayout({ children }: { children: React.ReactNode }) {
  const locale = useLocale();
  const tx = useTx();
  const a = getCopy(locale).auth;
  const pathname = usePathname();
  const other = locale === "ar" ? "en" : "ar";
  return (
    <div className="site grain grid min-h-dvh lg:grid-cols-[1fr_1.05fr]">
      <div className="flex flex-col px-6 py-6 sm:px-12">
        <div className="flex items-center justify-between">
          <Link href={`/${locale}`} aria-label={getCopy(locale).nav.home}><Logo locale={locale} /></Link>
          <Link href={pathname.replace(/^\/(ar|en)/, `/${other}`)} onClick={() => { document.cookie = `basira_locale=${other};path=/;max-age=31536000`; }}
            lang={other} hrefLang={other} className="text-[15px] text-ink-2 hover:text-terra">{locale === "ar" ? "English" : "العربية"}</Link>
        </div>
        <main className="mx-auto flex w-full max-w-[420px] flex-1 flex-col justify-center py-10">{children}</main>
        <p className="text-xs text-ink-3">{tx("© 2026 Idrak · Made in Amman", "© 2026 إدراك · انعمل بعمّان")}</p>
      </div>
      <aside className="relative hidden overflow-hidden border-s border-line bg-paper-2 lg:block">
        <div className="absolute inset-0 flex flex-col justify-center px-16">
          <p className="text-[13px] font-medium uppercase tracking-[.16em] text-terra rtl:text-[15px] rtl:tracking-normal">{a.kicker}</p>
          <p className="mt-5 max-w-lg font-serif text-[34px] leading-[1.25] text-ink rtl:leading-[1.6]">{a.title}</p>
          <ul className="mt-9 max-w-lg space-y-3 border-t border-line pt-7">
            {a.points.map((x) => (
              <li key={x} className="flex gap-3 text-[17px] text-ink-2"><span aria-hidden className="mt-[13px] h-px w-4 shrink-0 bg-terra" /> {x}</li>
            ))}
          </ul>
          <p className="mt-8 text-[15px] text-ink-3">{a.note}</p>
        </div>
      </aside>
    </div>
  );
}
