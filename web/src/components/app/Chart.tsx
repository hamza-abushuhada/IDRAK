"use client";
import type { EChartsCoreOption } from "echarts/core";
import { useTx } from "@/i18n";
import { later } from "@/lib/later";

/* eslint-disable-next-line @typescript-eslint/no-explicit-any */
export type ChartProps = { option: EChartsCoreOption; height?: number | string; className?: string; onClick?: (p: any) => void };

function Waiting({ height = 260, className }: ChartProps) {
  return <div style={{ height }} className={className} dir="ltr" />;
}

function Unavailable({ height = 260, className }: ChartProps) {
  const tx = useTx();
  return (
    <div style={{ height }} className={className}>
      <p className="grid h-full place-items-center text-[13px] text-ink-3">{tx("The chart didn't load. Refresh the page.", "الرسم ما حمّل. حدّث الصفحة.")}</p>
    </div>
  );
}

const { Later: Chart, warm: warmChart } = later<ChartProps>(() => import("./ChartCanvas"), Waiting, Unavailable);

export { warmChart };
export default Chart;
