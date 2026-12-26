"use client";
import { useCallback, useRef, useState } from "react";
import { useTx } from "@/i18n";
import { toast } from "@/components/ui/toast";
import { AttachError, MAX_FILES, MAX_TOTAL, attach, type Attached } from "./attach";

export function useAttachments(onAdded?: () => void) {
  const tx = useTx();
  const [files, setFiles] = useState<Attached[]>([]);
  const [reading, setReading] = useState(0);
  const kept = useRef<Attached[]>([]);
  const keep = useCallback((next: Attached[]) => { kept.current = next; setFiles(next); }, []);

  const add = useCallback(async (list: File[]) => {
    if (!list.length) return;
    setReading((n) => n + 1);
    const got: Attached[] = [];
    let problem = "";
    for (const f of list) {
      try { got.push(await attach(f)); }
      catch (e) {
        const why = e instanceof AttachError ? e.why : "image";
        problem = why === "type" ? tx(`“${f.name}”: attach a photo, voice note, PDF, Excel or CSV file.`, `«${f.name}»: ارفق صورة أو تسجيل أو PDF أو Excel أو CSV.`)
          : why === "empty" ? tx(`“${f.name}” is empty.`, `الملف «${f.name}» فاضي.`)
            : tx(`Couldn't open “${f.name}”.`, `ما قدرنا نفتح «${f.name}».`);
      }
    }
    setReading((n) => n - 1);
    const next = [...kept.current];
    for (const f of got) {
      if (next.length >= MAX_FILES) { problem = tx(`You can attach up to ${MAX_FILES} files.`, `بتقدر ترفق لحد ${MAX_FILES} ملفات.`); break; }
      if (next.reduce((s, x) => s + x.size, f.size) > MAX_TOTAL) { problem = tx("Attach up to 3 MB at a time.", "ارفق لحد 3 ميغا مع بعض."); break; }
      next.push(f);
    }
    keep(next);
    if (problem) toast(tx("Couldn't attach everything", "ما قدرنا نرفق كل إشي"), problem, "error");
    onAdded?.();
  }, [tx, keep, onAdded]);

  const drop = useCallback((id: string) => keep(kept.current.filter((f) => f.id !== id)), [keep]);
  const take = useCallback(() => { const now = kept.current; keep([]); return now; }, [keep]);
  return { files, reading: reading > 0, add, drop, take };
}
