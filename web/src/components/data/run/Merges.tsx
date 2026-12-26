"use client";
import { useState } from "react";
import clsx from "clsx";
import { useTx } from "@/i18n";
import { usePagedRows } from "@/lib/usePaged";
import { Pager } from "@/components/app/kit";
import { Card } from "@/components/ui";
import { type Cluster, type Conflict, type Identity } from "@/components/data/run/types";

const ID_LABELS: Record<string, [string, string]> = {
  barcode: ["Barcode", "الباركود"], sku: ["Item code", "رمز الصنف"], size: ["Size", "المقاس"],
  color: ["Colour", "اللون"], strength: ["Strength", "التركيز"],
};

function IdentityChips({ identity }: { identity?: Identity }) {
  const tx = useTx();
  const entries = Object.entries(identity || {}).filter(([, v]) => v.length);
  if (!entries.length) return null;
  return (
    <span className="flex flex-wrap items-center gap-1">
      {entries.map(([k, vals]) => (
        <span key={k} className="rounded border border-line px-1.5 py-px text-[11px] text-ink-3">
          <span className="text-ink-3">{tx(ID_LABELS[k]?.[0] || k, ID_LABELS[k]?.[1] || k)}: </span>
          <span className="num font-mono text-ink-2">{vals.join(" · ")}</span>
        </span>
      ))}
    </span>
  );
}

function Conflicts({ conflicts }: { conflicts: Conflict[] }) {
  const tx = useTx();
  const { page, paging } = usePagedRows(conflicts, { size: 10 });
  if (!conflicts.length) return null;
  return (
    <Card className="mb-3 border-terra/40 p-4">
      <p className="font-medium text-ink">{tx("Same name, different item", "نفس الاسم وصنف مختلف")}</p>
      <p className="mt-0.5 text-[12.5px] text-ink-2">
        {tx("Idrak kept these apart: the file gives them different identities. They are imported as separate items.",
            "إدراك خلاهم منفصلين: الملف بيعطيهم هويات مختلفة. بينستوردوا كأصناف منفصلة.")}
      </p>
      <ul className="mt-3 space-y-2">
        {page?.map((c) => (
          <li key={`${c.column}::${c.value}`} className="flex flex-wrap items-center gap-2 text-[12.5px]">
            <span className="truncate font-medium text-ink">{c.value}</span>
            <IdentityChips identity={c.identity} />
            <span className="num text-ink-3">{c.rows} {tx("rows", "صف")}</span>
          </li>
        ))}
      </ul>
      <Pager {...paging} className="mt-3" />
    </Card>
  );
}

export function Merges({ clusters, conflicts, onDecide, disabled }: { clusters: Cluster[]; conflicts: Conflict[]; onDecide: (b: Record<string, unknown>) => void; disabled: boolean }) {
  const tx = useTx();
  const [decided, setDecided] = useState<Record<string, "approved" | "rejected">>({});
  const { page, paging } = usePagedRows(clusters, { size: 24 });
  return (
    <>
      <Conflicts conflicts={conflicts} />
    <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-3">
      {page?.map((c) => {
        const key = `${c.column}::${c.canonical}`;
        const state = decided[key];
        const off = state === "rejected";
        return (
          <Card key={key} className={clsx("p-4", off && "opacity-50", state === "approved" && "border-olive")}>
            <div className="flex items-start justify-between gap-2">
              <div className="min-w-0">
                <p className="text-[11.5px] uppercase tracking-wider text-ink-3">{c.column}</p>
                <p className="mt-0.5 truncate font-medium text-ink">{c.canonical}</p>
              </div>
              <span className="num shrink-0 text-[12px] text-ink-3">{c.rows} {tx("rows", "صف")}</span>
            </div>
            <ul className="mt-3 space-y-1">
              {c.variants.slice(0, 7).map((v) => (
                <li key={v.value} className="text-[12.5px]">
                  <span className="flex items-center justify-between gap-2">
                    <span className={clsx("truncate font-mono", v.value === c.canonical ? "text-olive" : "text-ink-2")}>{v.value}</span>
                    <span className="num text-ink-3">{v.count}</span>
                  </span>
                  <IdentityChips identity={v.identity} />
                </li>
              ))}
              {c.variants.length > 7 && <li className="text-[12px] text-ink-3">+{c.variants.length - 7} {tx("more", "كمان")}</li>}
            </ul>
            {!disabled && (
              <div className="mt-3 flex items-center gap-3 text-[12.5px]">
                <button onClick={() => { setDecided({ ...decided, [key]: "approved" }); onDecide({ group: key, status: "approved" }); }}
                  className={clsx("underline-offset-4 hover:underline", state === "approved" ? "text-olive" : "text-ink-3 hover:text-olive")}>
                  {tx("Merge these", "ادمج هدول")}</button>
                <button onClick={() => { setDecided({ ...decided, [key]: "rejected" }); onDecide({ group: key, status: "rejected" }); }}
                  className={clsx("underline-offset-4 hover:underline", off ? "text-terra" : "text-ink-3 hover:text-terra")}>
                  {tx("Keep apart", "خليهم منفصلين")}</button>
                {!state && <span className="text-ink-3">{tx("not merged until you choose", "ما بينتدمجوا لحد ما تقرر")}</span>}
              </div>
            )}
          </Card>
        );
      })}
    </div>
      <Pager {...paging} className="mt-4" />
    </>
  );
}
