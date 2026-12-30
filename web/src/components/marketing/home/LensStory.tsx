"use client";
import { useEffect, useState } from "react";
import { later } from "@/lib/later";
import { useCopy } from "../use-copy";
import type { Copy } from "../copy";
import { Arrow, Container, Kicker } from "../primitives";
import { Chart, CleanTable, MESSY, MessyCell, Sentence } from "./lens-parts";

function StaticStory({ l }: { l: Copy["lens"] }) {
  const visuals = [
    <div key="m" className="flex flex-wrap gap-2.5 py-2">
      {MESSY.map((m) => <MessyCell key={m.v} v={m.v} k={m.k} style={{ transform: `rotate(${m.r}deg)` }} />)}
    </div>,
    <CleanTable key="c" l={l} compact />,
    <Chart key="ch" l={l} />,
    <div key="s" className="rounded-[14px] border border-line bg-paper-2 px-5 py-10 sm:px-10"><Sentence l={l} /></div>,
  ];
  return (
    <section aria-labelledby="lens-title" className="border-b border-line py-20 sm:py-28">
      <Container>
        <Kicker className="mb-4">{l.kicker}</Kicker>
        <h2 id="lens-title" className="sr-only">{l.steps[0].title}</h2>
        <ol className="space-y-16 sm:space-y-20">
          {l.steps.map((s, i) => (
            <li key={i} className="grid grid-cols-1 gap-6 lg:grid-cols-12 lg:gap-12">
              <div className="lg:col-span-5">
                <span className="num text-[13px] text-terra">0{i + 1}</span>
                <h3 className="mt-2 font-serif text-[28px] font-[400] leading-[1.12] tracking-[-0.015em] text-ink sm:text-[34px] rtl:font-semibold rtl:leading-[1.45] rtl:tracking-normal">{s.title}</h3>
                <p className="mt-3 max-w-[46ch] text-[16.5px] leading-relaxed text-ink-2">{s.body}</p>
              </div>
              <div className="lg:col-span-7">
                {i === 1 && (
                  <div className="mb-4 flex items-center gap-3 text-[12px] text-ink-3" aria-hidden>
                    <span className="flex size-7 items-center justify-center rounded-full border-[1.5px] border-ink"><span className="size-1.5 rounded-full bg-terra" /></span>
                    <span className="h-px flex-1 bg-ink/40" /><Arrow size={16} />
                    <span>{l.cleanLabel}</span>
                  </div>
                )}
                {visuals[i]}
              </div>
            </li>
          ))}
        </ol>
      </Container>
    </section>
  );
}

// Only a wide screen shows the moving story, so only a wide screen downloads the animation library.
const WIDE = "(min-width: 1024px) and (min-height: 680px) and (prefers-reduced-motion: no-preference)";
const { Later: MovingStory, warm } = later<{ l: Copy["lens"] }>(() => import("./LensStoryMoving"), StaticStory);
if (typeof window !== "undefined" && window.matchMedia(WIDE).matches) warm();

export function LensStory() {
  const { c } = useCopy();
  const [animated, setAnimated] = useState(false);
  useEffect(() => {
    const mq = window.matchMedia(WIDE);
    const forceStatic = new URLSearchParams(window.location.search).get("lens") === "static";
    const update = () => setAnimated(mq.matches && !forceStatic);
    update();
    mq.addEventListener("change", update);
    return () => mq.removeEventListener("change", update);
  }, []);
  return animated ? <MovingStory l={c.lens} /> : <StaticStory l={c.lens} />;
}
