"use client";
import { useEffect, useMemo, useState } from "react";
import { createPortal } from "react-dom";
import clsx from "clsx";
import { Check, RotateCcw, Search, SlidersHorizontal, X } from "lucide-react";
import { useLocale, useTx } from "@/i18n";
import { date } from "@/lib/format";
import { Button, Input } from "@/components/ui";
import { Modal } from "@/components/ui/Modal";

type Values = Record<string, string>;
type FilterOption = { value: string; label: string; count?: number; group?: string };
export type FilterField = { label: string; when?: (draft: Values) => boolean } & (
  | { kind?: "choice"; key: string; options: FilterOption[]; base?: string }
  | { kind: "dates"; min?: string | null; max?: string | null }
);

const PILLS = 8;
const baseOf = (f: FilterField) => (f.kind === "dates" ? "" : f.base ?? "");
const clamp = (v: string, lo?: string | null, hi?: string | null) => (!v ? "" : lo && v < lo ? lo : hi && v > hi ? hi : v);

export function ScreenFilters({ fields, values, onApply, note, inline, loading }: {
  fields: FilterField[]; values: Values; onApply: (v: Values) => void; note?: React.ReactNode; inline?: boolean; loading?: boolean;
}) {
  const tx = useTx();
  const locale = useLocale();
  const [open, setOpen] = useState(false);
  const [draft, setDraft] = useState<Values>(values);
  const [slot, setSlot] = useState<HTMLElement | null>(null);
  useEffect(() => setSlot(document.getElementById("page-tools")), []);

  const shown = (v: Values) => fields.filter((f) => !f.when || f.when(v));
  const settled = (v: Values) => {
    const out: Values = {};
    for (const f of fields) {
      const on = !f.when || f.when(v);
      if (f.kind === "dates") {
        const start = on ? clamp(v.start || (v.end || f.when ? f.min || "" : ""), f.min, f.max) : "";
        const end = on ? clamp(v.end || (v.start || f.when ? f.max || "" : ""), f.min, f.max) : "";
        out.start = start && end && start > end ? end : start;
        out.end = start && end && start > end ? start : end;
      } else out[f.key] = on ? v[f.key] ?? baseOf(f) : baseOf(f);
    }
    return out;
  };
  const blank = useMemo(() => Object.fromEntries(fields.flatMap((f) => (f.kind === "dates" ? [["start", ""], ["end", ""]] : [[f.key, baseOf(f)]]))), [fields]);

  const day = (v: string) => date(v, locale);
  const active = shown(values).flatMap((f) => {
    if (f.kind === "dates") {
      if (!values.start && !values.end) return [];
      const text = values.start && values.end ? `${day(values.start)} – ${day(values.end)}` : values.start ? `${tx("From", "من")} ${day(values.start)}` : `${tx("To", "لـ")} ${day(values.end)}`;
      return [{ key: "dates", text, clear: f.when ? blank : { ...values, start: "", end: "" } }];
    }
    const now = values[f.key] ?? "";
    if (now === baseOf(f) || (now === "custom" && fields.some((x) => x.kind === "dates" && x.when))) return [];
    const o = f.options.find((x) => x.value === now);
    return o ? [{ key: f.key, text: o.label, clear: { ...values, [f.key]: baseOf(f) } }] : [];
  });

  const button = (
    <button type="button" data-basira="screen-filters" disabled={loading} onClick={() => { setDraft(values); setOpen(true); }} aria-haspopup="dialog" aria-expanded={open}
      className={clsx("inline-flex h-10 items-center gap-2 rounded-full border px-4 text-sm font-medium outline-none transition focus-visible:ring-2 focus-visible:ring-terra/25 disabled:opacity-50",
        active.length ? "border-terra/40 bg-terra-soft text-terra-2" : "border-line bg-paper text-ink hover:border-sand-2 hover:bg-sand")}>
      <SlidersHorizontal size={16} />{tx("Filters", "فلترة")}
      {!!active.length && <span className="num idrak-pop grid size-5 place-items-center rounded-full bg-terra text-[11.5px] text-paper">{active.length}</span>}
    </button>
  );
  const apply = (v: Values) => { onApply(settled(v)); setOpen(false); };

  return (
    <>
      {inline ? button : slot && createPortal(button, slot)}
      {!inline && !!active.length && (
        <div className="no-print mb-4 flex flex-wrap items-center gap-2">
          {active.map((a) => (
            <button key={a.key} type="button" onClick={() => onApply(settled(a.clear))} aria-label={`${tx("Remove", "شيل")} ${a.text}`}
              className="idrak-pop inline-flex h-8 max-w-full items-center gap-1.5 rounded-full bg-sand pe-2 ps-3 text-[13px] text-ink transition hover:bg-sand-2">
              <span className="truncate">{a.text}</span><X size={14} className="shrink-0 text-ink-3" />
            </button>
          ))}
          {active.length > 1 && <button type="button" onClick={() => onApply(settled(blank))} className="px-1.5 text-[13px] text-terra underline-offset-4 hover:underline">{tx("Clear all", "امسح الكل")}</button>}
        </div>
      )}
      <Modal open={open} onOpenChange={setOpen} title={tx("Filters", "فلترة")} className="sm:max-w-[520px]"
        footer={<div className="flex items-center justify-between gap-3">
          <Button variant="ghost" onClick={() => setDraft(blank)}><RotateCcw size={15} />{tx("Clear all", "امسح الكل")}</Button>
          <Button onClick={() => apply(draft)} className="min-w-[120px]">{tx("Show", "اعرض")}</Button>
        </div>}>
        <div className="space-y-6 pt-1">
          {shown(draft).map((f) => (
            <fieldset key={f.kind === "dates" ? "dates" : f.key}>
              <legend className="mb-2.5 text-[13.5px] font-medium text-ink">{f.label}</legend>
              {f.kind === "dates" ? <Dates field={f} draft={draft} set={setDraft} />
                : f.options.length > PILLS || f.options.some((o) => o.group) ? <PickList field={f} value={draft[f.key] ?? baseOf(f)} set={(v) => setDraft((d) => ({ ...d, [f.key]: v }))} />
                  : <Pills field={f} value={draft[f.key] ?? baseOf(f)} set={(v) => setDraft((d) => ({ ...d, [f.key]: v }))} />}
            </fieldset>
          ))}
          {note && <p className="text-[12.5px] text-ink-3">{note}</p>}
        </div>
      </Modal>
    </>
  );
}

type Choice = Extract<FilterField, { key: string }>;

function Pills({ field, value, set }: { field: Choice; value: string; set: (v: string) => void }) {
  return (
    <div role="radiogroup" aria-label={field.label} className="flex flex-wrap gap-2">
      {field.options.map((o) => {
        const on = o.value === value;
        return (
          <button key={o.value} type="button" role="radio" aria-checked={on} onClick={() => set(o.value)}
            className={clsx("inline-flex min-h-10 items-center gap-1.5 rounded-full border px-4 text-[14px] outline-none transition focus-visible:ring-2 focus-visible:ring-terra/25",
              on ? "border-terra bg-terra text-paper" : "border-line bg-[#FFFCF7] text-ink-2 hover:border-sand-2 hover:text-ink")}>
            {o.label}{o.count !== undefined && <span className={clsx("num text-[12px]", on ? "text-paper/80" : "text-ink-3")}>{o.count}</span>}
          </button>
        );
      })}
    </div>
  );
}

function PickList({ field, value, set }: { field: Choice; value: string; set: (v: string) => void }) {
  const tx = useTx();
  const [q, setQ] = useState("");
  const found = field.options.filter((o) => !q.trim() || o.label.toLowerCase().includes(q.trim().toLowerCase()));
  return (
    <div className="overflow-hidden rounded-2xl border border-line bg-[#FFFCF7]">
      <label className="flex items-center gap-2 border-b border-line px-3.5">
        <Search size={15} className="shrink-0 text-ink-3" />
        <input value={q} onChange={(e) => setQ(e.target.value)} placeholder={tx("Search", "دوّر")} aria-label={`${tx("Search", "دوّر")}: ${field.label}`} className="h-11 w-full bg-transparent text-sm text-ink outline-none placeholder:text-ink-3" />
      </label>
      <div role="radiogroup" aria-label={field.label} className="max-h-56 overflow-y-auto overscroll-contain p-1.5">
        {found.map((o, i) => (
          <div key={o.value}>
            {o.group && o.group !== found[i - 1]?.group && <p className="px-3 pb-1 pt-2.5 text-[12px] text-ink-3">{o.group}</p>}
            <button type="button" role="radio" aria-checked={o.value === value} onClick={() => set(o.value)}
              className={clsx("flex min-h-10 w-full items-center justify-between gap-3 rounded-xl px-3 py-2 text-start text-[14px] outline-none transition hover:bg-sand focus-visible:bg-sand", o.value === value ? "font-medium text-ink" : "text-ink-2")}>
              <span className="min-w-0">{o.label}</span>{o.value === value && <Check size={16} strokeWidth={2.5} className="shrink-0 text-terra" />}
            </button>
          </div>
        ))}
        {!found.length && <p className="px-3 py-6 text-center text-[13px] text-ink-3">{tx("Nothing found", "ما في نتائج")}</p>}
      </div>
    </div>
  );
}

function Dates({ field, draft, set }: { field: Extract<FilterField, { kind: "dates" }>; draft: Values; set: React.Dispatch<React.SetStateAction<Values>> }) {
  const tx = useTx();
  const { min, max } = field;
  const box = (k: "start" | "end", label: string) => (
    <label className="block min-w-0 flex-1 text-[12.5px] text-ink-3">{label}
      <Input type="date" className="mt-1" value={draft[k] || ""} min={(k === "end" && draft.start) || min || undefined} max={(k === "start" && draft.end) || max || undefined}
        onChange={(e) => { const v = e.target.value; set((d) => ({ ...d, [k]: v })); }} />
    </label>
  );
  return (
    <div>
      <div className="flex gap-3">{box("start", tx("From", "من"))}{box("end", tx("To", "لـ"))}</div>
      {min && max && <button type="button" onClick={() => set((d) => ({ ...d, start: min, end: max }))} className="mt-2.5 text-[13px] text-terra underline-offset-4 hover:underline">{tx("All my sales", "كل مبيعاتي")}</button>}
    </div>
  );
}
