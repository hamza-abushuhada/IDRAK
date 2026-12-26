"use client";
import clsx from "clsx";
import { FileSpreadsheet, FileText, Image as ImageIcon, Loader2, Mic, X } from "lucide-react";
import { useTx } from "@/i18n";
import type { Attached } from "./attach";

export const FILE_ICON = { image: ImageIcon, pdf: FileText, table: FileSpreadsheet, audio: Mic };

export function FileTray({ files, reading, onDrop, className }: { files: Attached[]; reading: boolean; onDrop?: (id: string) => void; className?: string }) {
  const tx = useTx();
  if (!files.length && !reading) return null;
  return (
    <ul className={clsx("flex flex-wrap gap-2", className)}>
      {files.map((f) => {
        const Icon = FILE_ICON[f.kind];
        return (
          <li key={f.id} className="idrak-rise relative">
            {f.preview ? (
              <img src={f.preview} alt={f.name} title={f.name} className="size-14 rounded-xl border border-line object-cover" />
            ) : (
              <span className="flex h-14 max-w-[210px] items-center gap-2.5 rounded-xl border border-line bg-paper pe-4 ps-3 text-[13px] text-ink-2">
                <Icon size={18} className="shrink-0 text-terra" /><bdi className="truncate">{f.name}</bdi>
              </span>
            )}
            {onDrop && (
              <button type="button" onClick={() => onDrop(f.id)} aria-label={tx(`Remove ${f.name}`, `احذف ${f.name}`)}
                className="absolute -end-1.5 -top-1.5 grid size-6 place-items-center rounded-full border-2 border-[#FFFCF7] bg-ink text-paper transition hover:bg-danger"><X size={12} strokeWidth={3} /></button>
            )}
          </li>
        );
      })}
      {reading && <li className="grid size-14 place-items-center rounded-xl border border-line bg-paper text-terra"><Loader2 size={18} className="animate-spin" /></li>}
    </ul>
  );
}
