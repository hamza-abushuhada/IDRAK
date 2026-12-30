import clsx from "clsx";
import { Check, Minus } from "lucide-react";
import { Button } from "@/components/ui";
import type { Locale } from "@/i18n/config";
import { getCopy, lh, type Copy } from "./copy";
import { Arrow, Container } from "./primitives";

function Value({ v, P }: { v: string | boolean; P: Copy["pricing"] }) {
  if (typeof v === "string") return <span className={clsx("text-ink", /^[\d,]+$/.test(v) && "num")}>{v}</span>;
  return v
    ? <span className="inline-flex items-center gap-1.5 text-ink"><Check size={16} aria-hidden className="text-olive" /> {P.yes}</span>
    : <span className="inline-flex items-center gap-1.5 text-ink-3"><Minus size={16} aria-hidden /> {P.no}</span>;
}

export function PricingPlans({ locale }: { locale: Locale }) {
  const c = getCopy(locale);
  const P = c.pricing;
  const plans = c.plans.items;
  const price = (n: number) => <span className="inline-flex items-baseline gap-1.5"><span className="num text-[38px] leading-none text-ink">{n}</span><span className="text-[14px] font-normal text-ink-2">{c.common.jd} {c.common.perMonth}</span></span>;
  return (
    <>
      <Container className="-mt-2 pb-20">
        <section aria-labelledby="now" className="grid grid-cols-1 gap-8 rounded-[20px] border border-ink bg-[#FFFCF7] p-7 shadow-[var(--shadow-lift)] sm:p-10 md:grid-cols-2 md:items-center">
          <div>
            <p className="inline-flex rounded-full bg-olive-soft px-3 py-1 text-[13px] font-medium text-[#4F5B28]">{P.nowBadge}</p>
            <h2 id="now" className="mt-4 font-serif text-[30px] text-ink sm:text-[36px] rtl:font-semibold">{P.nowTitle}</h2>
            <p className="mt-2 text-[17px] text-ink-2">{P.nowBody}</p>
            <p className="mt-6 flex items-baseline gap-2"><span className="num text-[64px] leading-none text-ink">{P.nowPrice}</span><span className="text-[17px] text-ink-2">{c.common.jd}</span></p>
          </div>
          <div>
            <ul className="space-y-3">
              {P.nowPoints.map((x) => <li key={x} className="flex gap-3 text-[16.5px] text-ink"><Check size={18} aria-hidden className="mt-1 shrink-0 text-olive" /> {x}</li>)}
            </ul>
            <Button href={lh(locale, "/signup")} size="lg" className="mt-8 w-full sm:w-auto">{P.cta} <Arrow size={15} /></Button>
          </div>
        </section>

        <section aria-labelledby="later" className="mt-20">
          <h2 id="later" className="font-serif text-[30px] text-ink sm:text-[38px] rtl:font-semibold rtl:leading-[1.5]">{P.laterTitle}</h2>
          <p className="mt-3 text-[17px] text-ink-2">{P.laterBody}</p>

          <div className="mt-10 hidden overflow-hidden rounded-[18px] border border-line bg-[#FFFCF7] md:block">
            <table className="w-full table-fixed border-collapse">
              <caption className="sr-only">{P.compareTitle}</caption>
              <thead>
                <tr className="border-b border-ink/70 align-top">
                  <th scope="col" className="w-[31%] px-6 py-7 text-start text-[15px] font-medium text-ink-3">{P.feature}</th>
                  {plans.map((p) => (
                    <th key={p.key} scope="col" className="border-s border-line px-6 py-7 text-start font-normal">
                      <span className="inline-flex rounded-full border border-dashed border-ink-3/60 px-2.5 py-0.5 text-[12.5px] text-ink-2">{P.badge}</span>
                      <span className="mt-3 block font-serif text-[24px] text-ink rtl:font-semibold">{p.name}</span>
                      <span className="mt-2 block">{price(p.monthly)}</span>
                      <span className="mt-3 block text-[14.5px] leading-snug text-ink-2">{p.tagline}</span>
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {P.rows.map((r) => (
                  <tr key={r.label} className="border-b border-line last:border-0">
                    <th scope="row" className="px-6 py-4 text-start text-[15.5px] font-medium text-ink">{r.label}</th>
                    {r.values.map((v, i) => <td key={i} className="border-s border-line px-6 py-4 text-[15.5px]"><Value v={v} P={P} /></td>)}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          <ul className="mt-8 space-y-5 md:hidden">
            {plans.map((p, i) => (
              <li key={p.key} className="rounded-[18px] border border-line bg-[#FFFCF7] p-6">
                <p className="inline-flex rounded-full border border-dashed border-ink-3/60 px-2.5 py-0.5 text-[13px] text-ink-2">{P.badge}</p>
                <h3 className="mt-3 font-serif text-[25px] text-ink rtl:font-semibold">{p.name}</h3>
                <p className="mt-2">{price(p.monthly)}</p>
                <p className="mt-3 text-[15.5px] leading-relaxed text-ink-2">{p.tagline}</p>
                <dl className="mt-5 border-t border-ink/70">
                  {P.rows.map((r) => (
                    <div key={r.label} className="flex items-baseline justify-between gap-4 border-b border-line py-3 text-[15px] last:border-0">
                      <dt className="text-ink-2">{r.label}</dt>
                      <dd className="shrink-0 text-end font-medium"><Value v={r.values[i]} P={P} /></dd>
                    </div>
                  ))}
                </dl>
              </li>
            ))}
          </ul>
          <p className="mt-5 text-[15px] leading-relaxed text-ink-2">{P.note}</p>
        </section>
      </Container>
    </>
  );
}
