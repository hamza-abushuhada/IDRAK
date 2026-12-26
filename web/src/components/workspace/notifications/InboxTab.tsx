"use client";
import { useEffect, useState } from "react";
import Link from "next/link";
import clsx from "clsx";
import { Bell, CheckCircle2, ChevronLeft, ChevronRight, Send, ShoppingBag, Siren } from "lucide-react";
import { useLocale, useTx } from "@/i18n";
import { useApiMutation } from "@/lib/useApi";
import { usePagedQuery } from "@/lib/usePaged";
import { timeAgo } from "@/lib/format";
import { ErrorBox, Pager } from "@/components/app/kit";
import { api } from "@/lib/api";
import { SendDialog } from "@/components/app/SendDialog";
import { useSession } from "@/components/app/session";
import { useNoteTitle, type Note } from "@/components/app/notifications";
import { Card, Empty, Skeleton } from "@/components/ui";

export default function InboxTab() {
  const tx = useTx();
  const locale = useLocale();
  const titleOf = useNoteTitle();
  const { data, error, refetch, paging } = usePagedQuery<{ total: number; items: Note[]; unread: number }>("/notifications", {}, { refetchInterval: 60000 });
  const { can, org } = useSession();
  const [sending, setSending] = useState<Note | null>(null);
  const [fresh, setFresh] = useState<string[]>([]);
  const { mutate: readAll } = useApiMutation<undefined>("POST", "/notifications/read", { invalidate: ["/notifications"] });
  const unread = data?.unread ?? 0;
  const items = data?.items;
  const Arrow = tx.isAr ? ChevronLeft : ChevronRight;

  useEffect(() => {
    if (!unread) return;
    const t = setTimeout(() => {
      setFresh((f) => [...f, ...(items || []).filter((n) => !n.read_at).map((n) => n.id)]);
      readAll(undefined);
    }, 1500);
    return () => clearTimeout(t);
  }, [unread, items, readAll]);

  if (error) return <ErrorBox error={error} retry={refetch} />;
  if (!items) return <Card className="space-y-3 p-5">{[0, 1, 2, 3].map((i) => <Skeleton key={i} className="h-12 w-full" />)}</Card>;
  if (!items.length) return <Card><Empty icon={<Bell size={24} />} title={tx("All caught up", "ما في إشي جديد")} /></Card>;
  return (
    <Card data-basira="notifications-list" className="overflow-hidden">
      <ul>
        {items.map((n) => {
          const isNew = !n.read_at || fresh.includes(n.id);
          const Icon = n.kind === "cleaning" ? CheckCircle2 : n.kind === "order" ? ShoppingBag : n.kind === "alert" ? Siren : Bell;
          const row = (
            <>
              <span className={clsx("grid size-10 shrink-0 place-items-center rounded-full", n.kind === "alert" ? "bg-terra-soft text-terra" : n.kind === "cleaning" || n.kind === "order" ? "bg-olive-soft text-olive" : "bg-sand text-ink-2")}><Icon size={18} /></span>
              <span className="min-w-0 flex-1">
                <span dir="auto" className={clsx("block text-start text-[14px] text-ink [overflow-wrap:anywhere]", isNew && "font-medium")}>{titleOf(n)}</span>
                <span className="block text-[12px] text-ink-3">{timeAgo(n.created_at, locale)}</span>
              </span>
              {isNew && <span className="size-2.5 shrink-0 rounded-full bg-terra" title={tx("New", "جديد")} />}
              {n.link && <Arrow size={16} className="shrink-0 text-ink-3" />}
            </>
          );
          const cls = "flex min-w-0 flex-1 items-center gap-3 px-4 py-3.5 sm:px-5";
          return (
            <li key={n.id} className="flex items-center border-b border-line/70 last:border-0">
              {n.link ? <Link href={`/${locale}${n.link}`} className={clsx(cls, "transition hover:bg-paper-2")}>{row}</Link> : <div className={cls}>{row}</div>}
              {can("accountant") && (
                <button type="button" onClick={() => setSending(n)} aria-label={`${tx("Send", "ابعث")}: ${titleOf(n)}`} title={tx("Send", "ابعث")}
                  className="me-2 grid size-10 shrink-0 place-items-center rounded-full text-ink-3 outline-none transition hover:bg-sand hover:text-ink focus-visible:ring-2 focus-visible:ring-terra/25"><Send size={16} /></button>
              )}
            </li>
          );
        })}
      </ul>
      <Pager {...paging} />
      <SendDialog open={!!sending} onOpenChange={(o) => { if (!o) setSending(null); }} title={tx("Send this notification", "ابعث الإشعار")} what={sending && <span dir="auto">{titleOf(sending)}</span>}
        onEmail={async (to, note) => (await api<{ to: string[] }>(`/notifications/${sending!.id}/send`, { method: "POST", json: { to, note, title: titleOf(sending!), locale } })).to}
        message={async (note) => [`*${titleOf(sending!)}*`, org ? (locale === "ar" && org.name_ar) || org.name : "", note].filter(Boolean).join("\n")} />
    </Card>
  );
}
