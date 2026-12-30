import Link from "next/link";
import clsx from "clsx";
import { Check } from "lucide-react";
import { LogoMark } from "@/components/Logo";
import { Button } from "@/components/ui";
import type { Locale } from "@/i18n/config";
import { getCopy, lh } from "../copy";
import { MethodIcon } from "../method-icon";
import { Arrow, Container, linkCls, SectionHead } from "../primitives";

/** The measured answer for our own sample file, right under the drawn example. */
export function LensProof({ locale }: { locale: Locale }) {
  const p = getCopy(locale).lens.proof;
  return (
    <section aria-labelledby="proof-title" className="border-b border-line bg-paper-2">
      <Container className="grid grid-cols-1 items-center gap-8 py-14 lg:grid-cols-12 lg:gap-12">
        <div className="lg:col-span-7">
          <h2 id="proof-title" className="font-serif text-[26px] leading-snug text-ink sm:text-[30px] rtl:font-semibold rtl:leading-[1.5]">{p.title}</h2>
          <p className="mt-3 max-w-[58ch] text-[16.5px] leading-[1.7] text-ink-2">{p.body}</p>
          <Button href={lh(locale, "/health-check")} variant="secondary" size="lg" className="mt-6">{p.cta} <Arrow size={15} /></Button>
        </div>
        <dl className="flex items-center justify-center gap-6 rounded-[18px] border border-line bg-[#FFFCF7] px-6 py-8 sm:gap-10 lg:col-span-5">
          <div className="text-center">
            <dt className="text-[14px] text-ink-3">{p.before}</dt>
            <dd className="num mt-1 text-[52px] leading-none text-terra-2">42</dd>
          </div>
          <Arrow size={26} className="text-ink-3" />
          <div className="text-center">
            <dt className="text-[14px] text-ink-3">{p.after}</dt>
            <dd className="num mt-1 text-[52px] leading-none text-olive">84</dd>
          </div>
        </dl>
      </Container>
    </section>
  );
}

export function WhyIdrak({ locale }: { locale: Locale }) {
  const w = getCopy(locale).why;
  return (
    <section aria-labelledby="why-title" className="border-b border-line">
      <Container className="py-20 sm:py-24">
        <SectionHead id="why-title" kicker={w.kicker} title={w.title} intro={w.intro} />
        <table className="mt-12 hidden w-full border-collapse text-start md:table">
          <thead>
            <tr className="border-b border-ink/80">
              {w.head.map((h, i) => (
                <th key={h} scope="col" className={clsx("px-5 pb-4 text-start text-[15px]", i === 0 ? "ps-0 font-medium text-ink-3" : i === 3 ? "font-semibold text-terra-2" : "font-medium text-ink-2")}>{h}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {w.rows.map((r) => (
              <tr key={r.q} className="border-b border-line">
                <th scope="row" className="w-[31%] py-5 pe-5 text-start text-[16.5px] font-medium leading-snug text-ink">{r.q}</th>
                {r.cells.map((cell, i) => (
                  <td key={i} className={clsx("px-5 py-5 text-[15.5px] leading-snug", i === 2 ? "bg-terra-soft/40 font-medium text-ink" : "text-ink-2")}>{cell}</td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
        <ul className="mt-10 space-y-4 md:hidden">
          {w.rows.map((r) => (
            <li key={r.q} className="rounded-[16px] border border-line bg-[#FFFCF7] p-5">
              <h3 className="text-[17px] font-medium leading-snug text-ink">{r.q}</h3>
              <dl className="mt-4 space-y-2.5">
                {[2, 0, 1].map((i) => (
                  <div key={i} className={clsx("grid grid-cols-[6.5rem_1fr] gap-3 rounded-lg px-3 py-2 text-[15px]", i === 2 ? "bg-terra-soft/50" : "")}>
                    <dt className={i === 2 ? "font-semibold text-terra-2" : "text-ink-3"}>{w.head[i + 1]}</dt>
                    <dd className={i === 2 ? "font-medium text-ink" : "text-ink-2"}>{r.cells[i]}</dd>
                  </div>
                ))}
              </dl>
            </li>
          ))}
        </ul>
      </Container>
    </section>
  );
}

export function TwoWays({ locale }: { locale: Locale }) {
  const w = getCopy(locale).ways;
  return (
    <section aria-labelledby="ways-title" className="border-b border-line bg-paper-2">
      <Container className="py-20 sm:py-24">
        <SectionHead id="ways-title" kicker={w.kicker} title={w.title} />
        <ul className="mt-12 grid grid-cols-1 gap-5 md:grid-cols-2">
          {w.items.map((it) => (
            <li key={it.key} className="flex flex-col rounded-[18px] border border-line bg-[#FFFCF7] p-7 sm:p-8">
              <h3 className="font-serif text-[25px] text-ink rtl:font-semibold">{it.name}</h3>
              <p className="mt-3 text-[16.5px] leading-relaxed text-ink-2">{it.when}</p>
              <ul className="mt-6 space-y-3 border-t border-line pt-6">
                {it.points.map((p) => (
                  <li key={p} className="flex gap-3 text-[15.5px] leading-relaxed text-ink">
                    <span aria-hidden className="mt-[10px] h-px w-4 shrink-0 bg-terra" /> {p}
                  </li>
                ))}
              </ul>
              <Link href={lh(locale, it.href)} className={clsx(linkCls, "mt-auto inline-flex w-fit items-center gap-2 pt-7 text-[15.5px] font-medium text-ink")}>{it.cta} <Arrow size={15} /></Link>
            </li>
          ))}
        </ul>
      </Container>
    </section>
  );
}

export function TestResults({ locale }: { locale: Locale }) {
  const r = getCopy(locale).results;
  return (
    <section id="tests" aria-labelledby="tests-title" className="scroll-mt-20 border-b border-line">
      <Container className="py-20 sm:py-24">
        <SectionHead id="tests-title" kicker={r.kicker} title={r.title} intro={r.intro} size="lg" />
        <p className="mt-6 inline-flex rounded-full border border-dashed border-ink-3/60 px-4 py-1.5 text-[14px] text-ink-2">{r.date}</p>
        <ul className="mt-10 grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3">
          {r.items.map((it) => (
            <li key={it.key} className="flex flex-col rounded-[16px] border border-line bg-[#FFFCF7] p-6">
              <h3 className="flex items-center gap-2.5 text-[16px] font-medium text-ink"><MethodIcon method={it.key} size={18} className="text-terra" /> {it.name}</h3>
              <p className="mt-5 text-[25px] leading-tight text-ink"><bdi className={/^[\d. =]+$/.test(it.value) ? "num" : "font-medium"}>{it.value}</bdi></p>
              <p className="mt-1.5 text-[14px] text-ink-3">{it.unit}</p>
              <p className="mt-4 text-[15.5px] leading-relaxed text-ink-2">{it.body}</p>
              {it.caveat && (
                <p className="mt-4 rounded-[10px] bg-saffron-soft/60 px-4 py-3 text-[14.5px] leading-relaxed text-ink"><strong className="font-semibold">{r.caveatLabel}: </strong>{it.caveat}</p>
              )}
            </li>
          ))}
        </ul>
      </Container>
    </section>
  );
}

export function PricingTeaser({ locale }: { locale: Locale }) {
  const c = getCopy(locale);
  const t = c.pricingTeaser;
  const P = c.pricing;
  return (
    <section aria-labelledby="pt-title" className="border-b border-line bg-paper-2">
      <Container className="py-20 sm:py-24">
        <SectionHead id="pt-title" kicker={t.kicker} title={t.title} intro={t.body} />
        <div className="mt-12 grid grid-cols-1 gap-5 lg:grid-cols-12">
          <div className="rounded-[18px] border border-ink bg-[#FFFCF7] p-7 shadow-[var(--shadow-lift)] sm:p-8 lg:col-span-4">
            <p className="inline-flex rounded-full bg-olive-soft px-3 py-1 text-[13px] font-medium text-[#4F5B28]">{P.nowBadge}</p>
            <h3 className="mt-4 font-serif text-[24px] text-ink rtl:font-semibold">{P.nowTitle}</h3>
            <p className="mt-3 flex items-baseline gap-2"><span className="num text-[48px] leading-none text-ink">{P.nowPrice}</span><span className="text-[15px] text-ink-2">{c.common.jd}</span></p>
            <ul className="mt-5 space-y-2">
              {P.nowPoints.map((x) => <li key={x} className="flex gap-2.5 text-[15px] text-ink-2"><Check size={16} aria-hidden className="mt-1 shrink-0 text-olive" /> {x}</li>)}
            </ul>
            <Button href={lh(locale, "/signup")} size="lg" className="mt-7 w-full">{P.cta} <Arrow size={15} /></Button>
          </div>
          <ul className="grid grid-cols-1 gap-3 sm:grid-cols-3 lg:col-span-8">
            {c.plans.items.map((p) => (
              <li key={p.key} className="flex flex-col rounded-[18px] border border-dashed border-ink-3/50 p-6">
                <p className="text-[13px] text-ink-3">{t.badge}</p>
                <h3 className="mt-3 font-serif text-[21px] text-ink rtl:font-semibold">{p.name}</h3>
                <p className="mt-3 flex items-baseline gap-1.5"><span className="num text-[34px] leading-none text-ink">{p.monthly}</span><span className="text-[14px] text-ink-2">{c.common.jd} {c.common.perMonth}</span></p>
                <p className="mt-3 text-[15px] leading-relaxed text-ink-2">{p.tagline}</p>
              </li>
            ))}
          </ul>
        </div>
        <Link href={lh(locale, "/pricing")} className={clsx(linkCls, "mt-10 inline-flex items-center gap-2 text-[15.5px] font-medium text-ink")}>{t.seeAll} <Arrow size={15} /></Link>
      </Container>
    </section>
  );
}

export function FinalCta({ locale, title, body, primary, secondary, primaryHref, secondaryHref }: {
  locale: Locale; title?: string; body?: string; primary?: string; secondary?: string; primaryHref?: string; secondaryHref?: string;
}) {
  const c = getCopy(locale).cta;
  return (
    <section aria-labelledby="cta-title" className="bg-terra text-paper">
      <Container className="relative py-20 sm:py-24">
        <LogoMark size={44} color="currentColor" className="text-paper/90" />
        <h2 id="cta-title" className="mt-8 max-w-[16ch] font-serif text-[40px] font-[360] leading-[1.02] tracking-[-0.025em] text-balance sm:text-[60px] rtl:max-w-[20ch] rtl:font-semibold rtl:leading-[1.35] rtl:tracking-normal">
          {title ?? c.title}
        </h2>
        <p className="mt-6 max-w-[44ch] text-[18px] leading-relaxed text-paper">{body ?? c.body}</p>
        <div className="mt-10 flex flex-wrap gap-3">
          <Link href={primaryHref ?? lh(locale, "/health-check")} className="inline-flex h-12 items-center gap-2 rounded-full bg-paper px-7 text-[15px] font-medium text-ink transition-colors hover:bg-sand focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-paper">
            {primary ?? c.primary} <Arrow size={16} />
          </Link>
          <Link href={secondaryHref ?? lh(locale, "/signup")} className="inline-flex h-12 items-center rounded-full border border-paper/60 px-7 text-[15px] font-medium text-paper transition-colors hover:bg-paper/10 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-paper">
            {secondary ?? c.secondary}
          </Link>
        </div>
      </Container>
    </section>
  );
}

export function AnalysisList({ locale }: { locale: Locale }) {
  const a = getCopy(locale).assistant;
  return (
    <section aria-labelledby="analysis-title" className="border-b border-line bg-paper-2">
      <Container className="py-16 sm:py-20">
        <h2 id="analysis-title" className="font-serif text-[26px] text-ink sm:text-[32px] rtl:font-semibold">{a.analysisTitle}</h2>
        <ul className="mt-9 grid grid-cols-1 gap-x-8 gap-y-8 border-t border-ink/80 pt-8 sm:grid-cols-2 lg:grid-cols-4">
          {a.analysis.map((x) => (
            <li key={x.title}>
              <h3 className="text-[18px] font-medium text-ink">{x.title}</h3>
              <p className="mt-2 text-[15.5px] leading-relaxed text-ink-2">{x.body}</p>
            </li>
          ))}
        </ul>
      </Container>
    </section>
  );
}
