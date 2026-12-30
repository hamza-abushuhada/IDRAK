import Link from "next/link";
import type { Locale } from "@/i18n/config";
import { getCopy, lh } from "../copy";
import { MethodIcon } from "../method-icon";
import { Arrow, Container, SectionHead } from "../primitives";
import { Button } from "@/components/ui";

export function ConnectHome({ locale }: { locale: Locale }) {
  const c = getCopy(locale);
  const t = c.connectHome;
  return (
    <section aria-labelledby="connect-title" className="border-b border-line bg-paper-2">
      <Container className="py-20 sm:py-24">
        <SectionHead id="connect-title" kicker={t.kicker} title={t.title} intro={t.intro} size="lg" />
        <ul className="mt-10 grid sm:mt-12 grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3">
          {c.connect.methods.map((m) => (
            <li key={m.key}>
              <Link href={lh(locale, `/connect#${m.key}`)} className="group flex h-full flex-col rounded-[16px] border border-line bg-[#FFFCF7] p-5 sm:p-6 transition-colors hover:border-ink/40 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-terra">
                <span className="flex items-center justify-between gap-3">
                  <span className="inline-flex size-11 items-center justify-center rounded-full bg-terra-soft text-terra-2"><MethodIcon method={m.key} /></span>
                  <span className="text-[13px] text-ink-3">{m.kind}</span>
                </span>
                <span className="mt-3 block font-serif text-[21px] sm:mt-5 leading-snug text-ink rtl:font-semibold">{m.name}</span>
                <span className="mt-2 block text-[15.5px] leading-relaxed text-ink-2">{m.short}</span>
                <span className="mt-auto hidden items-center gap-2 pt-5 sm:inline-flex text-[14px] font-medium text-terra-2">
                  {c.common.learnMore} <Arrow size={14} className="transition-transform group-hover:translate-x-0.5 rtl:group-hover:-translate-x-0.5" />
                </span>
              </Link>
            </li>
          ))}
        </ul>
        <Button href={lh(locale, "/connect")} size="lg" variant="secondary" className="mt-10">{t.cta} <Arrow size={15} /></Button>
      </Container>
    </section>
  );
}
