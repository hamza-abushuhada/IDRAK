"use client";
import { useCallback, useEffect, useState } from "react";
import { useTx } from "@/i18n";
import { toast } from "@/components/ui/toast";
import type { ReportDoc } from "./types";

const isPaged = (doc: ReportDoc) => doc.sections.some((s) => s.table && s.table.rows.length < s.table.total);

/** Prints the whole report: a table the screen shows a page at a time is loaded in full first. */
export function usePrintReport(doc: ReportDoc | null | undefined, loadFull: () => Promise<ReportDoc>) {
  const tx = useTx();
  const [full, setFull] = useState<ReportDoc | null>(null);
  const [busy, setBusy] = useState(false);

  const print = useCallback(async () => {
    if (!doc) return;
    if (!isPaged(doc)) { window.print(); return; }
    setBusy(true);
    try {
      setFull(await loadFull());
    } catch (e) {
      toast(tx("Couldn't prepare the print", "ما قدرنا نجهّز الطباعة"), e instanceof Error ? e.message : String(e), "error");
    } finally {
      setBusy(false);
    }
  }, [doc, loadFull, tx]);

  useEffect(() => {
    if (!full) return;
    const done = () => setFull(null);
    window.addEventListener("afterprint", done);
    const timer = setTimeout(() => window.print(), 200); // after the full table is on the page
    return () => { clearTimeout(timer); window.removeEventListener("afterprint", done); };
  }, [full]);

  return { shown: full ?? doc, print, printing: busy };
}
