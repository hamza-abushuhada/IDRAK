"use client";
import { useEffect, useState } from "react";
import { Download } from "lucide-react";
import { useTx } from "@/i18n";
import { downloadFile, fileUrl } from "@/lib/api";
import { FILE_ICON } from "@/components/attachments/FileTray";
import { Skeleton } from "@/components/ui";
import { toast } from "@/components/ui/toast";
import type { OrderMessage } from "./orders";

export function OrderFile({ orderId, m }: { orderId: string; m: OrderMessage }) {
  const tx = useTx();
  const kind = m.file_kind!;
  const path = `/whatsapp/orders/${orderId}/files/${m.id}`;
  const shown = kind === "image" || kind === "audio";
  const [url, setUrl] = useState<string | null>(null);
  const [gone, setGone] = useState(false);
  useEffect(() => {
    if (!shown) return;
    let made: string | null = null, over = false;
    fileUrl(path).then((u) => { made = u; if (over) URL.revokeObjectURL(u); else setUrl(u); }).catch(() => { if (!over) setGone(true); });
    return () => { over = true; if (made) URL.revokeObjectURL(made); };
  }, [path, shown]);
  const name = m.file_name || tx("File", "ملف");
  const Icon = FILE_ICON[kind];
  if (kind === "image" && !gone) {
    return url ? (
      <a href={url} target="_blank" rel="noreferrer" className="block">
        <img src={url} alt={name} className="max-h-56 max-w-full rounded-xl object-contain" />
      </a>
    ) : <Skeleton className="h-36 w-48" />;
  }
  if (kind === "audio" && url) return <audio controls src={url} className="h-10 w-[250px] max-w-full" aria-label={name} />;
  return (
    <button type="button" onClick={() => void downloadFile(path, name).catch(() => toast(tx("Couldn't open the file", "ما انفتح الملف"), undefined, "error"))}
      className="flex max-w-full items-center gap-2.5 rounded-xl border border-line bg-paper px-3 py-2.5 text-[13.5px] text-ink outline-none transition hover:border-sand-2 focus-visible:ring-2 focus-visible:ring-terra/25">
      <Icon size={17} className="shrink-0 text-terra" /><bdi className="truncate">{name}</bdi><Download size={14} className="shrink-0 text-ink-3" />
    </button>
  );
}
