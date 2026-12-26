"use client";
import { useState } from "react";
import { Send } from "lucide-react";
import { useLocale, useTx } from "@/i18n";
import { api } from "@/lib/api";
import { SendDialog } from "@/components/app/SendDialog";
import { Button } from "@/components/ui";
import type { ReportCard, ReportQuery } from "./types";

export default function SendReport({ spec, query, disabled }: { spec: ReportCard; query: ReportQuery; disabled?: boolean }) {
  const tx = useTx();
  const locale = useLocale();
  const [open, setOpen] = useState(false);
  const share = (more: object) => api<{ to?: string[]; text?: string }>(`/reports/share/${spec.id}`, { method: "POST", json: {
    locale, period: query.period, start: query.start || null, end: query.end || null, compare: query.compare, branch_id: query.branch_id || null,
    granularity: query.granularity, stock_view: query.stock_view, ...more,
  } });
  return (
    <>
      <Button data-basira="report-send" variant="secondary" disabled={disabled} onClick={() => setOpen(true)}><Send size={15} />{tx("Send", "ابعث")}</Button>
      <SendDialog open={open} onOpenChange={setOpen} title={tx(`Send: ${spec.title.en}`, `ابعث: ${spec.title.ar}`)}
        onEmail={async (to, note) => (await share({ channel: "email", to, note })).to || to}
        message={async (note) => (await share({ channel: "whatsapp", note })).text || ""} />
    </>
  );
}
