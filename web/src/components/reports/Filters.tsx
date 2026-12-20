"use client";
import { useMemo } from "react";
import clsx from "clsx";
import { CalendarRange, GitCompareArrows, Store } from "lucide-react";
import { useLocale, useTx } from "@/i18n";
import { Input, Select } from "@/components/ui";
import type { Branch, PeriodPreset, ReportCard, ReportQuery } from "./types";

// One vocabulary for every report. The chosen period, branch and comparison
// basis go into the URL, into the API call and into the exported file as the
// same three values, so what the header says is what the figures cover.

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
  const branchName = (b: Branch) => (locale === "ar" ? b.name_ar || b.name : b.name);

  // A report whose figures are a snapshot of right now must not look as
  // though a date range moved them. It says so instead of pretending.
  const periodApplies = spec.period_scoped;

  const extras = useMemo(() => new Set(spec.extras), [spec.extras]);

  return (
    <div data-basira="report-filters" className="no-print mb-5 flex flex-wrap items-end gap-x-4 gap-y-3 rounded-[var(--radius-card)] border border-line bg-[#FFFCF7] px-4 py-3">
      <Field icon={<CalendarRange size={13} />} label={tx("Period", "الفترة")}>
        <Select
          aria-label={tx("Period", "الفترة")}
          className="h-9 min-w-[150px] text-[13px]"
          value={value.period}
          disabled={disabled}
          onChange={(e) => {
            const p = e.target.value as PeriodPreset;
            onChange(p === "custom" ? { period: p, page: 1 } : { period: p, start: "", end: "", page: 1 });
          }}
        >
          {PRESETS.map((p) => <option key={p.value} value={p.value}>{tx(p.en, p.ar)}</option>)}
        </Select>
      </Field>

      {value.period === "custom" && (
        <Field label={tx("From — to", "من — إلى")}>
          <div className="flex items-center gap-1.5">
            <Input type="date" aria-label={tx("From", "من")} className="h-9 w-[146px] text-[13px]"
              value={value.start} min={lo} max={value.end || hi} disabled={disabled}
              onChange={(e) => onChange({ start: e.target.value, page: 1 })} />
            <span className="text-ink-3">–</span>
            <Input type="date" aria-label={tx("To", "إلى")} className="h-9 w-[146px] text-[13px]"
              value={value.end} min={value.start || lo} max={hi} disabled={disabled}
              onChange={(e) => onChange({ end: e.target.value, page: 1 })} />
          </div>
        </Field>
      )}

      {spec.supports_branch && (
        <Field icon={<Store size={13} />} label={tx("Branch", "الفرع")}>
          <Select aria-label={tx("Branch", "الفرع")} className="h-9 min-w-[150px] text-[13px]"
            value={value.branch_id} disabled={disabled}
            onChange={(e) => onChange({ branch_id: e.target.value, page: 1 })}>
            <option value="">{tx("All branches", "كل الفروع")}</option>
            {branches.map((b) => <option key={b.id} value={b.id}>{branchName(b)}</option>)}
          </Select>
        </Field>
      )}

      {spec.supports_compare && (
        <Field icon={<GitCompareArrows size={13} />} label={tx("Compare with", "المقارنة")}>
          <Select aria-label={tx("Compare with", "المقارنة")} className="h-9 min-w-[190px] text-[13px]"
            value={value.compare} disabled={disabled}
            onChange={(e) => onChange({ compare: e.target.value as ReportQuery["compare"], page: 1 })}>
            <option value="previous">{tx("Previous period", "الفترة السابقة المماثلة")}</option>
            <option value="year">{tx("Same period last year", "نفس الفترة من السنة الماضية")}</option>
            <option value="none">{tx("No comparison", "بدون مقارنة")}</option>
          </Select>
        </Field>
      )}

      {extras.has("granularity") && (
        <Field label={tx("Points", "النقاط")}>
          <Select aria-label={tx("Points", "النقاط")} className="h-9 text-[13px]" value={value.granularity}
            disabled={disabled} onChange={(e) => onChange({ granularity: e.target.value })}>
            <option value="day">{tx("Daily", "يومي")}</option>
            <option value="month">{tx("Monthly", "شهري")}</option>
          </Select>
        </Field>
      )}

      {extras.has("stock_view") && (
        <Field label={tx("Show", "اعرض")}>
          <Select aria-label={tx("Show", "اعرض")} className="h-9 text-[13px]" value={value.stock_view}
            disabled={disabled} onChange={(e) => onChange({ stock_view: e.target.value, page: 1 })}>
            <option value="all">{tx("All stock", "كل المخزون")}</option>
            <option value="low">{tx("Low stock", "مخزون منخفض")}</option>
            <option value="out">{tx("Out of stock", "نافد")}</option>
            <option value="value">{tx("By value", "حسب القيمة")}</option>
          </Select>
        </Field>
      )}

      {!periodApplies && (
        <p className="basis-full text-[12px] text-ink-3">
          {tx("These figures are a snapshot of right now, so the period above does not change them.",
            "هذه الأرقام لقطة للوضع الحالي، فالفترة أعلاه لا تغيّرها.")}
        </p>
      )}
    </div>
  );
}

function Field({ label, icon, children }: { label: string; icon?: React.ReactNode; children: React.ReactNode }) {
  return (
    <label className="flex flex-col gap-1">
      <span className={clsx("flex items-center gap-1 text-[11.5px] text-ink-3")}>{icon}{label}</span>
      {children}
    </label>
  );
}
