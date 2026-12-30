"use client";
import { useEffect, useLayoutEffect, useRef, useState } from "react";
import clsx from "clsx";
import gsap from "gsap";
import { ScrollTrigger } from "gsap/ScrollTrigger";
import type { Copy } from "../copy";
import { Container, Kicker } from "../primitives";
import { Chart, CleanTable, FIXES, LensRing, MESSY, MessyCell, Sentence } from "./lens-parts";

const useIsoLayoutEffect = typeof window !== "undefined" ? useLayoutEffect : useEffect;

function centerIn(el: HTMLElement, stage: HTMLElement) {
  let x = el.offsetWidth / 2;
  let y = el.offsetHeight / 2;
  let n: HTMLElement | null = el;
  while (n && n !== stage) {
    x += n.offsetLeft;
    y += n.offsetTop;
    n = n.offsetParent as HTMLElement | null;
  }
  return { x, y };
}

export default function LensStoryMoving({ l }: { l: Copy["lens"] }) {
  const root = useRef<HTMLElement>(null);
  const [step, setStep] = useState(0);

  useIsoLayoutEffect(() => {
    gsap.registerPlugin(ScrollTrigger);
    const el = root.current;
    if (!el) return;
    const ctx = gsap.context(() => {
      const q = gsap.utils.selector(el);
      const stage = q(".lens-stage")[0] as HTMLElement;
      const ring = q(".lens-ring")[0] as HTMLElement;
      const counter = q(".lens-count")[0] as HTMLElement;
      const cells = q(".lens-cell") as HTMLElement[];
      const rows = q(".lens-clean .lens-row") as HTMLElement[];
      const titles = q(".lens-step") as HTMLElement[];
      const lensC = () => centerIn(ring, stage);
      const dx = (n: HTMLElement) => () => lensC().x - centerIn(n, stage).x;
      const dy = (n: HTMLElement) => () => lensC().y - centerIn(n, stage).y;

      gsap.set(titles.slice(1), { autoAlpha: 0, y: 14 });
      gsap.set(q(".lens-clean"), { autoAlpha: 0 });
      gsap.set(rows, { autoAlpha: 0 });
      gsap.set(q(".lens-chart-wrap, .lens-sentence-wrap"), { autoAlpha: 0 });
      gsap.set(q(".lens-bar"), { scaleX: 0 });

      const tl = gsap.timeline({
        defaults: { ease: "none" },
        scrollTrigger: {
          trigger: el,
          start: "top 68px",
          end: () => "+=" + Math.round(window.innerHeight * 3.4),
          pin: true,
          scrub: 0.7,
          invalidateOnRefresh: true,
          onUpdate: (self) => {
            const p = self.progress;
            setStep(p < 0.1 ? 0 : p < 0.46 ? 1 : p < 0.74 ? 2 : 3);
          },
        },
      });

      const swap = (from: number, to: number, at: number) => {
        tl.to(titles[from], { autoAlpha: 0, y: -14, duration: 0.35 }, at);
        tl.fromTo(titles[to], { autoAlpha: 0, y: 14 }, { autoAlpha: 1, y: 0, duration: 0.35, immediateRender: false }, at + 0.25);
      };

      cells.forEach((c, i) => {
        const at = 0.5 + i * 0.17;
        tl.to(c, { x: dx(c), y: dy(c), rotate: 0, scale: 0.35, duration: 1.1, ease: "power1.in" }, at);
        tl.to(c, { autoAlpha: 0, duration: 0.35 }, at + 0.8);
      });
      const count = { v: 0 };
      tl.to(count, { v: FIXES, duration: 3.2, onUpdate: () => { counter.textContent = String(Math.round(count.v)); } }, 0.6);
      tl.to(q(".lens-clean"), { autoAlpha: 1, duration: 0.4 }, 1.1);
      rows.forEach((r, i) => {
        tl.fromTo(r, { x: dx(r), y: dy(r), scale: 0.4, autoAlpha: 0 }, { x: 0, y: 0, scale: 1, autoAlpha: 1, duration: 1, ease: "power2.out", immediateRender: false }, 1.2 + i * 0.42);
      });
      tl.to(q(".lens-messy-label"), { autoAlpha: 0, duration: 0.4 }, 3.4);
      swap(0, 1, 0.9);

      tl.to(q(".lens-clean"), { autoAlpha: 0, y: -16, duration: 0.5 }, 4.7);
      tl.to(ring, { autoAlpha: 0, scale: 0.85, duration: 0.5 }, 4.7);
      tl.to(q(".lens-axis"), { scaleX: 0, duration: 0.5 }, 4.7);
      tl.fromTo(q(".lens-chart-wrap"), { autoAlpha: 0, y: 18 }, { autoAlpha: 1, y: 0, duration: 0.5, immediateRender: false }, 5.0);
      tl.to(q(".lens-bar"), { scaleX: 1, duration: 0.7, stagger: 0.18, ease: "power2.out" }, 5.3);
      swap(1, 2, 4.8);

      tl.to(q(".lens-chart-wrap"), { autoAlpha: 0, y: -18, duration: 0.5 }, 7.6);
      tl.fromTo(q(".lens-sentence-wrap"), { autoAlpha: 0, y: 20 }, { autoAlpha: 1, y: 0, duration: 0.6, immediateRender: false }, 7.95);
      swap(2, 3, 7.6);
      tl.to({}, { duration: 1.2 }, 8.6);
      ScrollTrigger.refresh();
    }, el);
    let alive = true;
    document.fonts?.ready.then(() => alive && ScrollTrigger.refresh());
    return () => {
      alive = false;
      ctx.revert();
    };
  }, [l]);

  return (
    <section ref={root} aria-labelledby="lens-title" className="relative h-[calc(100svh-68px)] overflow-hidden border-b border-line bg-paper">
      <Container className="flex h-full max-h-[940px] flex-col py-10 xl:py-14">
        <div className="grid grid-cols-12 items-start gap-8">
          <div className="col-span-7">
            <Kicker className="mb-4">{l.kicker}</Kicker>
            <div className="relative min-h-[150px]">
              {l.steps.map((s, i) => (
                <div key={i} className="lens-step absolute inset-x-0 top-0" aria-hidden={i !== step}>
                  {i === 0 ? (
                    <h2 id="lens-title" className="font-serif text-[40px] font-[380] leading-[1.06] tracking-[-0.02em] text-ink xl:text-[46px] rtl:font-semibold rtl:leading-[1.4] rtl:tracking-normal">{s.title}</h2>
                  ) : (
                    <p className="font-serif text-[40px] font-[380] leading-[1.06] tracking-[-0.02em] text-ink xl:text-[46px] rtl:font-semibold rtl:leading-[1.4] rtl:tracking-normal">{s.title}</p>
                  )}
                </div>
              ))}
            </div>
          </div>
          <div className="relative col-span-5 min-h-[150px] pt-9">
            {l.steps.map((s, i) => (
              <p key={i} className={clsx("absolute inset-x-0 max-w-[44ch] text-[16px] leading-relaxed text-ink-2 transition-opacity duration-500", i === step ? "opacity-100" : "opacity-0")} aria-hidden={i !== step}>
                {s.body}
              </p>
            ))}
          </div>
        </div>

        <div className="lens-stage relative mt-6 flex-1">
          <span className="lens-axis absolute inset-x-0 top-1/2 h-px origin-center bg-ink/25" aria-hidden />

          <div className="absolute inset-y-[6%] start-0 w-[36%]" aria-hidden>
            <span className="lens-messy-label absolute -top-6 start-0 font-mono text-[11px] uppercase tracking-[0.16em] text-ink-3 rtl:font-sans rtl:text-[13px] rtl:tracking-normal">{l.messyLabel}</span>
            {MESSY.map((m) => (
              <MessyCell key={m.v} v={m.v} k={m.k} className="absolute" style={{ insetInlineStart: `${m.x}%`, top: `${m.y}%`, transform: `rotate(${m.r}deg)` }} />
            ))}
          </div>

          <div className="pointer-events-none absolute inset-0 z-10 flex items-center justify-center">
            <LensRing label={l.lensLabel} fixes={l.fixesLabel} />
          </div>

          <div className="absolute inset-y-0 end-0 flex w-[38%] flex-col justify-center">
            <div className="lens-clean relative">
              <span className="absolute -top-7 start-0 font-mono text-[11px] uppercase tracking-[0.16em] text-ink-3 rtl:font-sans rtl:text-[13px] rtl:tracking-normal">{l.cleanLabel}</span>
              <CleanTable l={l} />
            </div>
          </div>

          <div className="pointer-events-none absolute inset-0 flex items-center justify-center">
            <div className="lens-chart-wrap w-full max-w-[680px]">
              <Chart l={l} />
            </div>
          </div>

          <div className="pointer-events-none absolute inset-0 flex items-center justify-center">
            <div className="lens-sentence-wrap w-full">
              <Sentence l={l} big />
            </div>
          </div>
        </div>

        <ol className="mt-6 flex items-center gap-3" aria-hidden>
          {l.steps.map((_, i) => (
            <li key={i} className="flex items-center gap-2">
              <span className={clsx("num text-[11px] transition-colors", i <= step ? "text-ink" : "text-ink-3/60")}>0{i + 1}</span>
              <span className={clsx("h-[2px] w-10 rounded-full transition-colors duration-300", i <= step ? "bg-terra" : "bg-line")} />
            </li>
          ))}
        </ol>
      </Container>
    </section>
  );
}
