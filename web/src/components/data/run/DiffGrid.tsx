"use client";
import { useMemo, useState } from "react";
import clsx from "clsx";
import { AlertTriangle, Check } from "lucide-react";
import { useTx } from "@/i18n";
import { api } from "@/lib/api";
import { usePagedQuery } from "@/lib/usePaged";
import { Pager, Section } from "@/components/app/kit";
import { Input, Skeleton } from "@/components/ui";
import { toast } from "@/components/ui/toast";
import { type Grid } from "@/components/data/run/types";

export function DiffGrid({ runId, editable, onChanged }: { runId: string; editable: boolean; onChanged: () => void }) {
  const tx = useTx();
  const [onlyChanged, setOnlyChanged] = useState(true);
  const [edit, setEdit] = useState<{ row: number; col: string; value: string } | null>(null);
  const grid = usePagedQuery<Grid>(`/data/runs/${runId}/grid`, { only_changed: String(onlyChanged) });
  const g = grid.data;
  const save = async () => {
    if (!edit) return;
    const res = await api<{ learned: boolean; also?: number }>(`/data/runs/${runId}/edit`, { method: "POST", json: { row: edit.row, column: edit.col, value: edit.value, remember: true } });
    const also = res.also ? tx(`Also corrected in ${res.also} other rows. `, `وتصلّح كمان بـ ${res.also} صف ثاني. `) : "";
    toast(tx("Saved", "انحفظ"), res.learned ? also + tx("Idrak will remember this correction", "إدراك رح يتذكر هالتصحيح") : undefined);
    setEdit(null);
    grid.refetch();
    onChanged();
  };
  const legend = useMemo(() => (
    <div className="flex flex-wrap items-center gap-3 text-[12px] text-ink-3">
      <span className="flex items-center gap-1.5"><span className="size-3 rounded bg-olive-soft" />{tx("changed", "متغيّر")}</span>
      <span className="flex items-center gap-1.5"><span className="size-3 rounded bg-saffron-soft" />{tx("needs review", "بدها مراجعة")}</span>
      <span className="flex items-center gap-1.5"><span className="size-3 rounded bg-[#f6d9d3]" />{tx("row removed", "صف محذوف")}</span>
    </div>
  ), [tx]);
  return (
    <Section id="diff-grid" title={tx("Before / after", "قبل / بعد")} subtitle={editable ? tx("Click any cell to correct it — Idrak learns from your edits.", "اضغط على أي خلية لتصحيحها — إدراك بيتعلم من تعديلاتك.") : undefined}
      action={<label className="flex items-center gap-2 text-[13px] text-ink-2"><input type="checkbox" checked={onlyChanged} onChange={(e) => setOnlyChanged(e.target.checked)} />{tx("Only rows changed or to review", "بس الصفوف المتغيرة أو اللي بدها مراجعة")}</label>} bodyClass="p-0">
      <div className="px-5 py-3">{legend}</div>
      <div className="max-h-[560px] overflow-auto border-t border-line">
        {!g ? <div className="p-5"><Skeleton className="h-64" /></div> : (
          <table className="idrak-cells w-full text-[12.5px]">
            <thead className="sticky top-0 z-10 bg-paper-2"><tr>
              <th className="px-3 py-2 font-medium text-ink-3">#</th>
              {g.columns.map((c) => <th key={c} className="whitespace-nowrap px-3 py-2 font-medium text-ink-3">{c}</th>)}
            </tr></thead>
            <tbody>
              {g.rows.map((row) => {
                const removed = row.row_change && row.row_change.status !== "rejected";
                return (
                  <tr key={row.i} className={clsx("border-b border-line/50 align-top", removed && "bg-[#f6d9d3]/40")}>
                    <td className="num px-3 py-1.5 text-ink-3">{row.i + 2}{removed && <span className="block text-[10.5px] text-danger">{row.row_change!.rule === "duplicate_row" ? tx("duplicate", "مكرر") : tx("empty", "فاضي")}</span>}</td>
                    {row.cells.map((c, ci) => {
                      const ch = c.change && c.change.status !== "rejected" ? c.change : null;
                      const col = g.columns[ci];
                      const isEdit = edit && edit.row === row.i && edit.col === col;
                      return (
                        <td key={ci} onClick={() => editable && !isEdit && setEdit({ row: row.i, col, value: ch ? ch.new_value : c.v })}
                          className={clsx("max-w-[220px] px-3 py-1.5 font-mono", ch && "bg-olive-soft/70", c.flag && !ch && "bg-saffron-soft/70", editable && "cursor-text hover:outline hover:outline-1 hover:outline-terra/40")}>
                          {isEdit ? (
                            <div className="flex items-center gap-1">
                              <Input autoFocus value={edit.value} onChange={(e) => setEdit({ ...edit, value: e.target.value })} onKeyDown={(e) => { if (e.key === "Enter") save(); if (e.key === "Escape") setEdit(null); }} className="h-7 text-[12px]" />
                              <button onClick={(e) => { e.stopPropagation(); save(); }} className="text-olive"><Check size={14} /></button>
                            </div>
                          ) : ch ? (
                            <>
                              <span className="block truncate text-[11px] text-ink-3 line-through">{c.v || "∅"}</span>
                              <span className="block truncate text-olive" title={ch.rule}>{ch.new_value || "∅"}{c.flag && ch.rule === "memory" && <AlertTriangle size={11} className="ms-1 inline text-saffron" />}</span>
                            </>
                          ) : (
                            <span className="block truncate text-ink-2" title={c.flag || undefined}>{c.v}{c.flag && <AlertTriangle size={11} className="ms-1 inline text-saffron" />}</span>
                          )}
                        </td>
                      );
                    })}
                  </tr>
                );
              })}
            </tbody>
          </table>
        )}
      </div>
      {g && (
        <Pager {...grid.paging} />
      )}
    </Section>
  );
}
