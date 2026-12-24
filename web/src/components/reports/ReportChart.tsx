"use client";
import { useEffect, useMemo, useRef } from "react";
import * as echarts from "echarts/core";
import { SVGRenderer } from "echarts/renderers";
import type { EChartsCoreOption } from "echarts/core";
import { useLocale } from "@/i18n";
import { date, num } from "@/lib/format";
import Chart, { PALETTE, axisStyle, baseOption } from "@/components/app/Chart";
import { formatValue, pick } from "./format";
import type { Chart as ChartSpec } from "./types";

echarts.use([SVGRenderer]);
const PRINT_WIDTH = 760;

/** The screen's canvas keeps the screen's width on paper and is cut off, so paper gets its own drawing. */
function usePrintDrawing(option: EChartsCoreOption, height: number) {
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const draw = () => {
      if (!box.current) return;
      const chart = echarts.init(null, undefined, { renderer: "svg", ssr: true, width: PRINT_WIDTH, height });
      chart.setOption({ ...baseOption(document.documentElement.dir === "rtl"), ...option, animation: false });
      box.current.innerHTML = chart.renderToSVGString();
      chart.dispose();
    };
    const clear = () => { if (box.current) box.current.innerHTML = ""; };
    window.addEventListener("beforeprint", draw);
    window.addEventListener("afterprint", clear);
    return () => { window.removeEventListener("beforeprint", draw); window.removeEventListener("afterprint", clear); };
  }, [option, height]);
  return box;
}

// The chart draws the document's own numbers and nothing else: no smoothing,
// no derived totals, no series the tables do not also carry. A reader who adds
// up the table under it must get the picture above it.

export default function ReportChart({ spec, height = 260 }: { spec: ChartSpec; height?: number }) {
  const locale = useLocale();

  const option = useMemo<EChartsCoreOption>(() => {
    const labels = spec.x.map((x) => (typeof x === "string" ? x : pick(x, locale)));
    const axisLabels = spec.x_format === "date"
      ? labels.map((d) => date(d, locale, { day: "numeric", month: "short" }))
      : labels;
    const fmt = (i: number) => (v: number) => formatValue(v, spec.series[i]?.format || "money", locale);

    if (spec.kind === "donut") {
      const values = spec.series[0]?.data || [];
      return {
        tooltip: { trigger: "item", valueFormatter: fmt(0) },
        legend: { top: 0, type: "scroll" },
        series: [{
          type: "pie", radius: ["52%", "76%"], center: ["50%", "58%"], avoidLabelOverlap: true,
          itemStyle: { borderColor: "#FFFCF7", borderWidth: 2 },
          label: { formatter: "{d}%", fontSize: 11, color: "#5A4C41" },
          data: labels.map((name, i) => ({ name, value: values[i] ?? 0 })),
        }],
      };
    }

    if (spec.kind === "hbar") {
      const values = spec.series[0]?.data || [];
      // Largest at the top: a category axis counts upward from the bottom.
      const order = labels.map((_, i) => i).sort((a, b) => (values[a] ?? 0) - (values[b] ?? 0));
      return {
        legend: { show: false }, // one series, named by the section title; it sat on the first bar
        grid: { left: 8, right: 56, top: 8, bottom: 8, containLabel: true },
        tooltip: { trigger: "axis", axis: "y", valueFormatter: fmt(0) },
        xAxis: { type: "value", ...axisStyle, axisLabel: { ...axisStyle.axisLabel, formatter: (v: number) => (Math.abs(v) >= 1000 ? `${num(v / 1000, 1)}k` : num(v)) } },
        yAxis: { type: "category", data: order.map((i) => labels[i]), ...axisStyle, splitLine: { show: false } },
        series: [{
          type: "bar", name: pick(spec.series[0]?.name, locale), barMaxWidth: 18,
          data: order.map((i) => values[i] ?? 0),
          itemStyle: { color: PALETTE[0], borderRadius: [0, 3, 3, 0], opacity: 0.9 },
          label: { show: true, position: "right", fontSize: 10.5, color: "#8A786A", formatter: (p: { value: number }) => fmt(0)(p.value) },
        }],
      };
    }

    const asLine = spec.kind === "line" || labels.length > 45;
    return {
      legend: { top: 0, data: spec.series.map((s) => pick(s.name, locale)) },
      tooltip: { trigger: "axis", valueFormatter: fmt(0) },
      xAxis: { type: "category", data: axisLabels, ...axisStyle, splitLine: { show: false } },
      yAxis: { type: "value", ...axisStyle, axisLabel: { ...axisStyle.axisLabel, formatter: (v: number) => (Math.abs(v) >= 1000 ? `${num(v / 1000, 1)}k` : num(v)) } },
      series: spec.series.map((s, i) => ({
        name: pick(s.name, locale),
        type: i === 0 && !asLine ? "bar" : "line",
        data: s.data,
        barMaxWidth: 18,
        smooth: i > 0,
        showSymbol: false,
        itemStyle: { color: PALETTE[i % PALETTE.length], borderRadius: [3, 3, 0, 0], opacity: i === 0 ? 0.88 : 1 },
        lineStyle: { width: i === 0 ? 1.6 : 2.2, color: PALETTE[i % PALETTE.length] },
        ...(i === 0 && asLine ? { areaStyle: { color: "rgba(194,89,58,.12)" } } : {}),
      })),
    };
  }, [spec, locale]);

  const paper = usePrintDrawing(option, height);

  if (!spec.x.length) return null;
  return (
    <div className="report-chart">
      <div className="report-screen-only"><Chart option={option} height={height} /></div>
      <div ref={paper} className="report-print-only" dir="ltr" />
    </div>
  );
}
