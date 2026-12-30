import Link from "next/link";
import { Button } from "@/components/ui";
import type { Locale } from "@/i18n/config";
import { getCopy, lh } from "../copy";
import { MethodIcon } from "../method-icon";
import { Arrow, Container, Kicker } from "../primitives";
import { ProductShot } from "../ProductShot";

export function Hero({ locale }: { locale: Locale }) {
  const c = getCopy(locale);
  const h = c.hero;
  return (
    <section className="relative border-b border-line">
      <Container className="grid grid-cols-1 items-center gap-x-12 gap-y-14 pb-16 pt-12 sm:pt-16 lg:grid-cols-12 lg:pb-20 lg:pt-16">
        <div className="lg:col-span-8">
          <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
            <Kicker tone="terra">{h.kicker}</Kicker>
            <span aria-hidden className="hidden h-px w-8 bg-line sm:block" />
            <Kicker className="hidden sm:block">{h.place}</Kicker>
          </div>
          <h1 className="mt-7 font-serif text-[42px] font-[360] leading-[1] tracking-[-0.03em] text-ink text-balance sm:text-[64px] lg:text-[76px] rtl:text-[37px] rtl:font-medium rtl:leading-[1.38] rtl:tracking-normal sm:rtl:text-[54px] lg:rtl:text-[62px]">
            {h.titleLead} <span className="scribble whitespace-nowrap">{h.titleMark}</span>
          </h1>
          <p className="mt-7 max-w-[46ch] text-[18px] leading-[1.6] text-ink-2 text-pretty sm:text-[20px] rtl:leading-[1.8]">{h.sub}</p>
          <div className="mt-9 flex flex-wrap items-center gap-3">
            <Button href={lh(locale, "/signup")} size="lg">
              {h.ctaPrimary} <Arrow size={16} />
            </Button>
            <Button href={lh(locale, "/connect")} size="lg" variant="secondary">
              {h.ctaSecondary}
            </Button>
          </div>
          <p className="mt-5 text-[14px] text-ink-3">{h.note}</p>

          <p className="mt-10 text-[14px] text-ink-3">{h.sources}</p>
          <ul className="mt-3 flex flex-wrap gap-2">
            {c.connect.methods.map((m) => (
              <li key={m.key}>
                <Link href={lh(locale, `/connect#${m.key}`)} className="inline-flex min-h-10 items-center gap-2 rounded-full border border-line bg-[#FFFCF7] px-4 text-[14px] text-ink transition-colors hover:border-ink/40 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-terra">
                  <MethodIcon method={m.key} size={15} className="text-terra" /> {m.name}
                </Link>
              </li>
            ))}
          </ul>
        </div>
        <div className="mx-auto w-full max-w-[330px] lg:col-span-4">
          <ProductShot shot="dashboard" locale={locale} alt={h.shotAlt} note={c.common.sample} phone eager />
        </div>
      </Container>
    </section>
  );
}
