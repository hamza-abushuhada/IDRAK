"use client";
import { useTx } from "@/i18n";
import { useApiQuery } from "@/lib/useApi";

export type Note = { id: string; kind: string; title: string; link: string | null; read_at: string | null; created_at: string };

export function useNotifications() {
  return useApiQuery<{ unread: number }>("/notifications?limit=1", { refetchInterval: 60000 });
}

export function useNoteTitle() {
  const tx = useTx();
  return (n: Pick<Note, "kind" | "title">) => {
    const m = n.kind === "cleaning" && /^(.*) cleaned & imported: (\d+) → (\d+)$/.exec(n.title);
    const order = n.kind === "order" && /^New WhatsApp (order|message) from (.*?)(?:: (\d+) items)?$/.exec(n.title);
    if (order) return order[1] === "order" ? tx(n.title, `طلب واتساب جديد من \u2068${order[2]}\u2069: ${order[3]} أصناف`) : tx(n.title, `رسالة واتساب جديدة من \u2068${order[2]}\u2069`);
    const answer = n.kind === "order" && /^Answer (.*) on WhatsApp before the 24 hours end$/.exec(n.title);
    if (answer) return tx(n.title, `رد على \u2068${answer[1]}\u2069 بواتساب قبل ما تخلص الـ24 ساعة`);
    return m ? tx(n.title, `تنظّف وانضاف \u2068${m[1]}\u2069: من ${m[2]} إلى ${m[3]}`) : n.title;
  };
}
