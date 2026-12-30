import type { Metadata } from "next";
import { Check } from "lucide-react";
import { getCopy, lh, resolveLocale } from "@/components/marketing/copy";
import { pageMeta } from "@/components/marketing/meta";
import { MethodIcon } from "@/components/marketing/method-icon";
import { Arrow, Container, PageHeader } from "@/components/marketing/primitives";
import { ProductShot } from "@/components/marketing/ProductShot";
import { FinalCta } from "@/components/marketing/home/sections";
import { Button } from "@/components/ui";

type P = { params: Promise<{ locale: string }> };

export async function generateMetadata({ params }: P): Promise<Metadata> {
  return pageMeta(await resolveLocale(params), "connect", "/connect");
}

const h3 = "text-[15px] font-semibold text-ink";

function Dashes({ items }: { items: readonly string[] }) {
  return (
    <ul className="mt-2 space-y-2">
      {items.map((x) => (
        <li key={x} className="flex gap-3 text-[16px] leading-relaxed text-ink-2">
          <span aria-hidden className="mt-[13px] h-px w-3.5 shrink-0 bg-terra" /> {x}
        </li>
      ))}
    </ul>
  );
}

export default async function ConnectPage({ params }: P) {
  const locale = await resolveLocale(params);
  const c = getCopy(locale);
  const t = c.connect;
  const L = t.labels;

  return (
    <>
      <PageHeader kicker={t.kicker} title={t.title} sub={t.sub}>
        <div className="mt-9 flex flex-wrap gap-3">
          <Button href={lh(locale, "/signup")} size="lg">{t.ctaPrimary} <Arrow size={16} /></Button>
          <Button href={lh(locale, "/contact")} size="lg" variant="secondary">{t.ctaSecondary}</Button>
        </div>
        <nav aria-label={t.jump} className="mt-12">
          <p className="text-[14px] text-ink-3">{t.jump}</p>
          <ul className="mt-3 flex flex-wrap gap-2">
            {t.methods.map((m) => (
              <li key={m.key}>
                <a href={`#${m.key}`} className="inline-flex min-h-11 items-center gap-2 rounded-full border border-line bg-[#FFFCF7] px-4 text-[14.5px] text-ink transition-colors hover:border-ink/40 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-terra">
                  <MethodIcon method={m.key} size={16} className="text-terra" /> {m.name}
                </a>
              </li>
            ))}
          </ul>
        </nav>
      </PageHeader>

      <section aria-labelledby="steps" className="border-b border-line bg-paper-2">
        <Container className="grid grid-cols-1 items-center gap-12 py-16 sm:py-20 lg:grid-cols-12">
          <div className="lg:col-span-5">
            <h2 id="steps" className="font-serif text-[30px] text-ink sm:text-[36px] rtl:font-semibold rtl:leading-[1.5]">{t.stepsTitle}</h2>
            <ol className="mt-8 border-t border-ink/80">
              {t.steps.map((s, i) => (
                <li key={s.title} className="flex gap-5 border-b border-line py-5">
                  <span className="num pt-1 text-[14px] text-terra">0{i + 1}</span>
                  <div>
                    <h3 className="text-[18px] font-medium text-ink">{s.title}</h3>
                    <p className="mt-1.5 text-[16px] leading-relaxed text-ink-2">{s.body}</p>
                  </div>
                </li>
              ))}
            </ol>
          </div>
          <div className="lg:col-span-7">
            <p className="mb-3 text-center text-[15px] font-medium text-ink sm:text-start">{t.shotTitle}</p>
            <ProductShot shot="connect" locale={locale} alt={t.shotAlt} note={c.common.sample} className="mx-auto max-w-[360px] sm:max-w-none" />
          </div>
        </Container>
      </section>

      {t.methods.map((m, i) => (
        <section key={m.key} id={m.key} aria-labelledby={`${m.key}-title`} className={`scroll-mt-20 border-b border-line ${i % 2 ? "bg-paper-2" : ""}`}>
          <Container className="grid grid-cols-1 gap-10 py-16 sm:py-20 lg:grid-cols-12 lg:gap-14">
            <div className="lg:col-span-4">
              <div className="lg:sticky lg:top-28">
                <span className="inline-flex size-14 items-center justify-center rounded-full bg-terra-soft text-terra-2"><MethodIcon method={m.key} size={25} /></span>
                <p className="mt-5 text-[14px] text-ink-3">{m.kind}</p>
                <h2 id={`${m.key}-title`} className="mt-1 font-serif text-[30px] leading-tight text-ink sm:text-[36px] rtl:font-semibold rtl:leading-[1.45]">{m.name}</h2>
                <p className="mt-4 inline-flex items-center gap-1.5 rounded-full bg-olive-soft px-3 py-1 text-[13px] font-medium text-[#4F5B28]"><Check size={14} aria-hidden /> {m.status}</p>
                <p className="mt-5 max-w-[34ch] text-[18px] leading-[1.6] text-ink-2">{m.short}</p>
              </div>
            </div>
            <div className="lg:col-span-8">
              <div className="grid grid-cols-1 gap-x-10 gap-y-8 border-t border-ink/80 pt-8 sm:grid-cols-2">
                {([[L.fit, m.fit], [L.how, m.how], [L.benefit, m.benefit], [L.needs, m.needs]] as const).map(([k, v]) => (
                  <div key={k}>
                    <h3 className={h3}>{k}</h3>
                    <p className="mt-2 text-[16px] leading-[1.7] text-ink-2">{v}</p>
                  </div>
                ))}
                <div><h3 className={h3}>{L.gets}</h3><Dashes items={m.gets} /></div>
                <div>
                  <h3 className={h3}>{L.tested}</h3>
                  <p className="mt-2 text-[16px] leading-[1.7] text-ink-2">{m.tested}</p>
                </div>
              </div>
              <div className="mt-9 rounded-[14px] border-s-[3px] border-saffron bg-saffron-soft/50 px-5 py-5 sm:px-6">
                <h3 className={h3}>{L.limits}</h3>
                <Dashes items={m.limits} />
              </div>
            </div>
          </Container>
        </section>
      ))}

      <section aria-labelledby="not-title" className="border-b border-line">
        <Container className="grid grid-cols-1 gap-8 py-16 sm:py-20 lg:grid-cols-12">
          <h2 id="not-title" className="font-serif text-[30px] leading-tight text-ink sm:text-[36px] lg:col-span-4 rtl:font-semibold rtl:leading-[1.5]">{t.notTitle}</h2>
          <ul className="border-t border-ink/80 lg:col-span-8">
            {t.not.map((x) => <li key={x} className="border-b border-line py-4 text-[17px] leading-relaxed text-ink-2">{x}</li>)}
          </ul>
        </Container>
      </section>

      <FinalCta locale={locale} title={t.ctaTitle} body={t.ctaBody} primary={t.ctaFile} secondary={t.ctaAsk} secondaryHref={lh(locale, "/contact")} />
    </>
  );
}
