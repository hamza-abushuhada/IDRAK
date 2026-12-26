"use client";
import { useLocale, useTx } from "@/i18n";
import { ScreenFilters, type FilterField } from "@/components/app/ScreenFilters";
import type { Branch, PeriodPreset, ReportCard, ReportQuery } from "./types";

const PRESETS: { value: PeriodPreset; en: string; ar: string }[] = [
  { value: "today", en: "Today", ar: "اليوم" },
  { value: "yesterday", en: "Yesterday", ar: "أمس" },
  { value: "last_7", en: "Last 7 days", ar: "آخر 7 أيام" },
  { value: "last_30", en: "Last 30 days", ar: "آخر 30 يوماً" },
  { value: "this_month", en: "This month", ar: "الشهر الحالي" },
  { value: "last_month", en: "Last month", ar: "الشهر السابق" },
  { value: "this_year", en: "This year", ar: "السنة الحالية" },
  { value: "custom", en: "Custom", ar: "فترة مخصصة" },
];

export type FilterPatch = Partial<ReportQuery>;

export default function ReportFilters({
  spec, value, onChange, branches, dataRange, disabled,
}: {
  spec: ReportCard;
  value: ReportQuery;
  onChange: (patch: FilterPatch) => void;
  branches: Branch[];
  dataRange: { first_day: string | null; last_day: string | null } | null;
  disabled?: boolean;
}) {
  const tx = useTx();
  const locale = useLocale();
  const lo = dataRange?.first_day || undefined;
  const hi = dataRange?.last_day || undefined;
  const extras = new Set(spec.extras);
  const fields: FilterField[] = [
    { key: "period", base: "last_30", label: tx("Period", "الفترة"), options: PRESETS.map((p) => ({ value: p.value, label: tx(p.en, p.ar) })) },
    { kind: "dates", label: tx("Dates", "التواريخ"), min: lo, max: hi, when: (v) => v.period === "custom" },
    ...(spec.supports_branch && branches.length > 1 ? [{ key: "branch_id", label: tx("Branch", "الفرع"), options: [{ value: "", label: tx("All branches", "كل الفروع") }, ...branches.map((b) => ({ value: b.id, label: locale === "ar" ? b.name_ar || b.name : b.name }))] }] : []),
    ...(spec.supports_compare ? [{ key: "compare", base: "previous", label: tx("Compare with", "المقارنة"), options: [
      { value: "previous", label: tx("Previous period", "الفترة السابقة") }, { value: "year", label: tx("Last year", "السنة الماضية") }, { value: "none", label: tx("No comparison", "بدون مقارنة") }] }] : []),
    ...(extras.has("granularity") ? [{ key: "granularity", base: "day", label: tx("Points", "النقاط"), options: [{ value: "day", label: tx("Daily", "يومي") }, { value: "month", label: tx("Monthly", "شهري") }] }] : []),
    ...(extras.has("stock_view") ? [{ key: "stock_view", base: "all", label: tx("Show", "اعرض"), options: [
      { value: "all", label: tx("All stock", "كل المخزون") }, { value: "low", label: tx("Low stock", "مخزون منخفض") }, { value: "out", label: tx("Out of stock", "نافد") }, { value: "value", label: tx("By value", "حسب القيمة") }] }] : []),
  ];
  return <ScreenFilters inline loading={disabled} fields={fields} values={{ ...value, page: "" } as unknown as Record<string, string>}
    onApply={(v) => onChange({ ...v, page: 1 } as FilterPatch)}
    note={!spec.period_scoped && tx("These figures are a snapshot of right now, so the period does not change them.", "هذه الأرقام لقطة للوضع الحالي، فالفترة لا تغيّرها.")} />;
}
