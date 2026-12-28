"use client";
import { useEffect, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { FolderOpen } from "lucide-react";
import { useTx } from "@/i18n";
import { api, ApiError } from "@/lib/api";
import { READ } from "@/lib/folder/files";
import { forgetFolder, savedFolders, type SavedFolder } from "@/lib/folder/saved";
import { watchFolder } from "@/lib/folder/watch";
import { Button } from "@/components/ui";
import { useFolders } from "./connect/useFolders";
import { useSession } from "./session";

const FRESH = /^\/(ws|insights|integrations|org|data)\b/;

async function stillLinked(folder: SavedFolder): Promise<boolean> {
  try {
    return (await api<{ status: string }>(`/integrations/folder/${folder.id}`)).status === "connected";
  } catch (e) {
    if (e instanceof ApiError && e.status === 404 && e.message === "Connection not found") await forgetFolder(folder.org, folder.id);
    return !(e instanceof ApiError) || e.status === 0 || e.status >= 500;
  }
}

export default function FolderWatch({ orgId }: { orgId: string }) {
  const tx = useTx();
  const manager = useSession().can("manager");
  const qc = useQueryClient();
  const { round, tell, again } = useFolders();
  const [asking, setAsking] = useState<SavedFolder[]>([]);

  useEffect(() => {
    const stop = new AbortController();
    const { signal } = stop;
    let fresh: ReturnType<typeof setTimeout> | undefined;
    const arrived = () => {
      clearTimeout(fresh);
      fresh = setTimeout(() => void qc.invalidateQueries({ predicate: (q) => FRESH.test(String(q.queryKey[1] || "")) }), 1500);
    };
    const start = async () => {
      const waiting: SavedFolder[] = [];
      for (const folder of await savedFolders(orgId)) {
        if (!(await stillLinked(folder)) || signal.aborted) continue;
        if ((await folder.handle.queryPermission(READ)) !== "granted") {
          waiting.push(folder);
          tell(folder.id, { state: "allow" });
          continue;
        }
        tell(folder.id, { state: "looking", left: 0, tooLarge: [], older: 0, needManager: [], refused: [] });
        void navigator.locks.request(`idrak-folder-${folder.id}`, { signal }, () => watchFolder(folder, manager, signal, (p) => tell(folder.id, p), arrived)).catch(() => {});
      }
      if (!signal.aborted) setAsking(waiting);
    };
    void start().catch(() => {});
    return () => { stop.abort(); clearTimeout(fresh); };
  }, [orgId, round, manager, qc, tell]);

  async function allow() {
    for (const folder of asking) await folder.handle.requestPermission(READ).catch(() => {});
    again();
  }

  if (!asking.length) return null;
  return (
    <div role="status" data-basira="folder-allow"
      className="idrak-rise no-print fixed inset-x-3 bottom-4 z-40 mx-auto flex max-w-[460px] items-center gap-3 rounded-2xl border border-line bg-paper p-3 ps-4 shadow-[var(--shadow-lift)]">
      <FolderOpen size={20} className="shrink-0 text-terra" />
      <p className="min-w-0 flex-1 text-[13.5px] leading-snug text-ink">
        {tx("Let Idrak read the invoice folder", "اسمح لإدراك يقرأ مجلد الفواتير")}
        <span className="block truncate text-[12.5px] text-ink-3"><bdi>{asking.map((f) => f.name).join("، ")}</bdi></span>
      </p>
      <Button size="sm" onClick={allow}>{tx("Allow", "اسمح")}</Button>
    </div>
  );
}
