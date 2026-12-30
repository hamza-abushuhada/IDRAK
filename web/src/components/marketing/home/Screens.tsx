"use client";
import { useRef, useState } from "react";
import clsx from "clsx";
import { useCopy } from "../use-copy";
import { Container, SectionHead } from "../primitives";
import { ProductShot, type Shot } from "../ProductShot";

export function Screens() {
  const { c, locale } = useCopy();
  const s = c.screens;
  const [on, setOn] = useState(0);
  const tabs = useRef<(HTMLButtonElement | null)[]>([]);
  const last = s.items.length - 1;

  function move(e: React.KeyboardEvent) {
    const step = { ArrowRight: 1, ArrowLeft: -1 }[e.key];
    const to = e.key === "Home" ? 0 : e.key === "End" ? last
      : step ? (on + (locale === "ar" ? -step : step) + s.items.length) % s.items.length : -1;
    if (to < 0) return;
    e.preventDefault();
    setOn(to);
    tabs.current[to]?.focus();
  }

  return (
    <section id="product" aria-labelledby="screens-title" className="scroll-mt-20 border-b border-line">
      <Container className="py-20 sm:py-24">
        <SectionHead id="screens-title" kicker={s.kicker} title={s.title} intro={s.intro} size="lg" />
        <div role="tablist" aria-label={s.tabsLabel} onKeyDown={move} className="mt-10 grid grid-cols-2 gap-2 sm:flex sm:flex-wrap">
          {s.items.map((it, i) => (
            <button
              key={it.key} type="button" role="tab" id={`tab-${it.key}`} aria-controls={`panel-${it.key}`} aria-selected={i === on} tabIndex={i === on ? 0 : -1}
              ref={(el) => { tabs.current[i] = el; }}
              onClick={() => setOn(i)}
              className={clsx("min-h-11 rounded-full border px-5 text-[15px] transition-colors focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-terra",
                i === on ? "border-ink bg-ink text-paper" : "border-line bg-[#FFFCF7] text-ink-2 hover:border-ink/40 hover:text-ink")}
            >
              {it.tab}
            </button>
          ))}
        </div>
        {s.items.map((it, i) => (
          <div key={it.key} role="tabpanel" id={`panel-${it.key}`} aria-labelledby={`tab-${it.key}`} hidden={i !== on} tabIndex={0} className="mt-8 rounded-[18px] focus-visible:outline-2 focus-visible:outline-offset-4 focus-visible:outline-terra">
            <div className="grid grid-cols-1 items-start gap-8 lg:grid-cols-12 lg:gap-12">
              <div className="lg:col-span-4 lg:pt-8">
                <h3 className="font-serif text-[26px] leading-[1.2] text-ink sm:text-[30px] rtl:font-semibold rtl:leading-[1.5]">{it.title}</h3>
                <p className="mt-4 text-[17px] leading-[1.7] text-ink-2">{it.body}</p>
              </div>
              <ProductShot shot={it.key as Shot} locale={locale} alt={it.alt} note={c.common.sample} className="mx-auto w-full max-w-[380px] sm:max-w-none lg:col-span-8" />
            </div>
          </div>
        ))}
      </Container>
    </section>
  );
}
