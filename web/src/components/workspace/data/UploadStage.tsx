"use client";
import { useRef, useState } from "react";
import clsx from "clsx";
import { FolderOpen } from "lucide-react";
import { useTx } from "@/i18n";
import { MAX_FILE_MB } from "@/lib/upload";
import { Button } from "@/components/ui";
import TidyStage from "@/components/data/TidyStage";

export type Sending = { name: string; at: number; of: number; pct: number };

const SHEETS = [["CSV", "bg-olive", "idrak-sheet-a"], ["XLSX", "bg-terra", "idrak-sheet-b"], ["TXT", "bg-saffron", "idrak-sheet-c"]] as const;

export default function UploadStage({ sending, onFiles }: { sending: Sending | null; onFiles: (files: File[]) => void }) {
  const tx = useTx();
  const input = useRef<HTMLInputElement>(null);
  const depth = useRef(0);
  const [over, setOver] = useState(false);
  const reading = !!sending && sending.pct >= 100;

  return (
    <div data-basira="upload-dropzone"
      onDragEnter={(e) => { e.preventDefault(); depth.current += 1; if (!sending) setOver(true); }}
      onDragOver={(e) => e.preventDefault()}
      onDragLeave={() => { depth.current = Math.max(0, depth.current - 1); if (!depth.current) setOver(false); }}
      onDrop={(e) => { e.preventDefault(); depth.current = 0; setOver(false); if (!sending) onFiles(Array.from(e.dataTransfer.files)); }}
      className={clsx("grain relative flex min-h-[360px] flex-col items-center justify-center overflow-hidden rounded-3xl border-2 px-5 py-10 text-center transition-colors duration-300",
        sending ? "border-transparent bg-saffron-soft/50" : over ? "border-dashed border-terra bg-terra-soft/70" : "border-dashed border-sand-2 bg-[#FFFCF7]")}>
      <input ref={input} type="file" multiple accept=".xlsx,.xlsm,.xls,.csv,.tsv,.txt" className="hidden" data-testid="files"
        onChange={(e) => { const files = Array.from(e.target.files || []); e.target.value = ""; onFiles(files); }} />
      {sending ? (
        <div key="sending" role="status" className="idrak-rise relative flex w-full flex-col items-center">
          <TidyStage />
          <p className="mt-7 font-serif text-[22px] text-ink">{reading ? tx("Reading your columns", "عم نقرأ أعمدتك") : tx("Sending your file", "عم نرفع ملفك")}</p>
          <p className="mt-1.5 max-w-full truncate text-[13.5px] text-ink-2">
            <bdi>{sending.name}</bdi>{sending.of > 1 && <span className="num text-ink-3"> · {sending.at}/{sending.of}</span>}
          </p>
          <span className="mt-4 block h-1.5 w-56 overflow-hidden rounded-full bg-paper">
            <span className={clsx("block h-full rounded-full bg-terra transition-[width] duration-300", reading && "idrak-wait")} style={{ width: `${reading ? 100 : Math.max(4, sending.pct)}%` }} />
          </span>
        </div>
      ) : (
        <div key="idle" className="idrak-rise relative flex flex-col items-center">
          <div aria-hidden className={clsx("idrak-sheets relative mb-7 h-[124px] w-[220px]", over && "is-over")}>
            {SHEETS.map(([label, tone, cls]) => (
              <span key={label} className={clsx("absolute start-1/2 top-2 flex h-[108px] w-[82px] flex-col gap-1.5 rounded-xl border border-line bg-white p-2.5 shadow-[var(--shadow-paper)]", cls)}>
                <span className={clsx("mb-1 self-start rounded px-1.5 py-0.5 font-mono text-[9.5px] text-paper", tone)}>{label}</span>
                {[86, 62, 74, 50].map((w) => <span key={w} className="h-1.5 rounded-full bg-sand" style={{ width: `${w}%` }} />)}
              </span>
            ))}
          </div>
          <p className="font-serif text-[26px] leading-tight text-ink">{over ? tx("Let go to start", "اترك الملف لنبلّش") : tx("Drop your files here", "اسحب ملفاتك لهون")}</p>
          <p className="mt-2 text-[13.5px] text-ink-3">{tx(`Excel or CSV · up to 8 files · ${MAX_FILE_MB} MB each`, `إكسل أو CSV · لحد 8 ملفات · ${MAX_FILE_MB} ميغا للملف`)}</p>
          <Button size="lg" className="mt-6" onClick={() => input.current?.click()} data-basira="choose-files"><FolderOpen size={18} />{tx("Choose files", "اختار ملفات")}</Button>
        </div>
      )}
    </div>
  );
}
