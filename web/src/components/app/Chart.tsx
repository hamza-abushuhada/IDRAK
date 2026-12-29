"use client";
import { useEffect, useState, type ComponentType } from "react";
import type { EChartsCoreOption } from "echarts/core";
import { useTx } from "@/i18n";

/* eslint-disable-next-line @typescript-eslint/no-explicit-any */
export type ChartProps = { option: EChartsCoreOption; height?: number | string; className?: string; onClick?: (p: any) => void };

function Unavailable({ height = 260, className }: ChartProps) {
  const tx = useTx();
  return (
    <div style={{ height }} className={className}>
      <p className="grid h-full place-items-center text-[13px] text-ink-3">{tx("The chart didn't load. Refresh the page.", "الرسم ما حمّل. حدّث الصفحة.")}</p>
    </div>
  );
}

let ready: ComponentType<ChartProps> | null = null;
const fetchCanvas = () => import("./ChartCanvas");
const load = () => fetchCanvas().catch(fetchCanvas).then((m) => (ready = m.default), () => Unavailable);

/** The chart library is large. A page that always shows a chart calls this, so it downloads beside the page's data. */
export function warmChart() {
  if (typeof window !== "undefined" && !ready) void load();
}

/** Not React.lazy: React holds back a Suspense reveal for up to 300 ms, and a chart that is already here should draw at once. */
export default function Chart(props: ChartProps) {
  const [Canvas, setCanvas] = useState<ComponentType<ChartProps> | null>(() => ready);
  useEffect(() => {
    if (Canvas) return;
    let here = true;
    void load().then((c) => { if (here) setCanvas(() => c); });
    return () => { here = false; };
  }, [Canvas]);
  if (Canvas) return <Canvas {...props} />;
  return <div style={{ height: props.height ?? 260 }} className={props.className} dir="ltr" />;
}
