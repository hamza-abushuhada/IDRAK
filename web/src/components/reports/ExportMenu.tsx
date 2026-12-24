"use client";
import { useState } from "react";
import * as DropdownMenu from "@radix-ui/react-dropdown-menu";
import { ChevronDown, Download, FileSpreadsheet, FileText, Loader2, Printer, Table2 } from "lucide-react";
import { useLocale, useTx } from "@/i18n";
import { downloadFile } from "@/lib/api";
import { toast } from "@/components/ui/toast";
import { Button } from "@/components/ui";

// Every item here downloads a file the API actually produced. Nothing is
// offered before it works — a button that opens "coming soon" is worse than no
// button, and a report is judged by whether the file it promises arrives.

type Fmt = "pdf" | "xlsx" | "csv";

export default function ExportMenu({ reportId, query, disabled, onPrint, printing }: {
  reportId: string;
  /** The same query string the view was loaded with, so the file matches the screen. */
  query: string;
  disabled?: boolean;
  onPrint: () => void;
  printing?: boolean;
}) {
  const tx = useTx();
  const locale = useLocale();
  const [busy, setBusy] = useState<Fmt | null>(null);

  const go = async (fmt: Fmt) => {
    setBusy(fmt);
    try {
      await downloadFile(`/reports/export/${reportId}.${fmt}?${query}&locale=${locale}`,
                         `idrak-${reportId}.${fmt}`);
    } catch (e) {
      toast(tx("Couldn't build the file", "ما قدرنا نجهّز الملف"),
            e instanceof Error ? e.message : String(e), "error");
    } finally {
      setBusy(null);
    }
  };

  return (
    <div className="no-print flex items-center gap-2">
      <Button variant="secondary" onClick={onPrint} disabled={disabled || printing}
        title={tx("Print this report", "اطبع هذا التقرير")}>
        {printing ? <Loader2 size={15} className="animate-spin" /> : <Printer size={15} />}{tx("Print", "طباعة")}
      </Button>
      <DropdownMenu.Root>
        <DropdownMenu.Trigger asChild>
          <Button data-basira="report-export" disabled={disabled || !!busy}>
            {busy ? <Loader2 size={15} className="animate-spin" /> : <Download size={15} />}
            {tx("Export", "تصدير")}
            <ChevronDown size={14} />
          </Button>
        </DropdownMenu.Trigger>
        <DropdownMenu.Portal>
          <DropdownMenu.Content align="end" sideOffset={6}
            className="z-50 w-[260px] rounded-xl border border-line bg-paper p-1.5 shadow-[var(--shadow-lift)]">
            <Item icon={<FileText size={15} />} onSelect={() => go("pdf")}
              title={tx("PDF", "PDF")}
              hint={tx("Printable, with the period and filters on it", "جاهز للطباعة، مع الفترة والفلاتر")} />
            <Item icon={<FileSpreadsheet size={15} />} onSelect={() => go("xlsx")}
              title={tx("Excel workbook", "ملف Excel")}
              hint={tx("A sheet per table, numbers stay numbers", "ورقة لكل جدول، والأرقام تبقى أرقاماً")} />
            <Item icon={<Table2 size={15} />} onSelect={() => go("csv")}
              title={tx("CSV", "CSV")}
              hint={tx("UTF-8, opens in any spreadsheet", "UTF-8، يفتح بأي برنامج جداول")} />
            <p className="px-2.5 pb-1 pt-2 text-[11px] leading-snug text-ink-3">
              {tx("Files cover the whole period you chose, every row — not just the page on screen.",
                "الملفات تغطي كامل الفترة المختارة بكل سطورها، لا الصفحة المعروضة فقط.")}
            </p>
          </DropdownMenu.Content>
        </DropdownMenu.Portal>
      </DropdownMenu.Root>
    </div>
  );
}

function Item({ icon, title, hint, onSelect }: { icon: React.ReactNode; title: string; hint: string; onSelect: () => void }) {
  return (
    <DropdownMenu.Item onSelect={onSelect}
      className="flex cursor-pointer items-start gap-2.5 rounded-lg px-2.5 py-2 outline-none hover:bg-sand">
      <span className="mt-0.5 text-ink-3">{icon}</span>
      <span className="min-w-0">
        <span className="block text-[13.5px] text-ink">{title}</span>
        <span className="block text-[11.5px] leading-snug text-ink-3">{hint}</span>
      </span>
    </DropdownMenu.Item>
  );
}
