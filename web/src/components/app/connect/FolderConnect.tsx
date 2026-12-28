"use client";
import { useEffect, useState } from "react";
import Link from "next/link";
import { AlertTriangle, CheckCircle2, FolderOpen, FolderSearch, RefreshCw } from "lucide-react";
import clsx from "clsx";
import { useLocale, useTx } from "@/i18n";
import { api, getOrgId } from "@/lib/api";
import { timeAgo } from "@/lib/format";
import { canPickFolder, look, pickFolder, type Contents, type Folder } from "@/lib/folder/files";
import { savedFolders, saveFolder } from "@/lib/folder/saved";
import { useApiMutation, useApiQuery } from "@/lib/useApi";
import { Button, Skeleton } from "@/components/ui";
import { Modal } from "@/components/ui/Modal";
import { toast } from "@/components/ui/toast";
import { BranchField, useBranchChoice } from "./BranchField";
import { useFolders } from "./useFolders";

type Words = { en: string; ar: string };
type FolderInfo = {
  id: string; status: string; folder: string | null; read_from: string | null; read: number; problem_count: number; invoices: number;
  last_read_at: string | null; problems: { name: string; link: string | null; problems: { number: string | null; reason: Words }[] }[];
};

export default function FolderConnect({ open, onOpenChange, onLoyverse, onConnected }: {
  open: boolean; onOpenChange: (o: boolean) => void; onLoyverse?: () => void; onConnected: () => void;
}) {
  const tx = useTx();
  return (
    <Modal open={open} onOpenChange={onOpenChange} className="sm:max-w-[520px]"
      title={<span className="inline-flex items-center gap-2"><FolderOpen size={20} className="text-terra" />{tx("Cashier on this computer", "كاشير على هالجهاز")}</span>}>
      {open && (canPickFolder() ? <NewFolder onDone={() => { onConnected(); onOpenChange(false); }} /> : <OtherBrowser />)}
      {onLoyverse && (
        <button type="button" onClick={() => { onOpenChange(false); onLoyverse(); }} className="mt-4 w-full text-center text-[13px] text-ink-3 underline-offset-4 hover:text-ink hover:underline">
          {tx("Using Loyverse? Connect it here", "بتستعمل Loyverse؟ اربطه من هون")}
        </button>
      )}
    </Modal>
  );
}

function OtherBrowser() {
  const tx = useTx();
  return <p className="rounded-xl bg-saffron-soft/60 p-4 text-[14px] leading-relaxed text-ink">{tx("Open Idrak in Chrome or Edge on the cashier's computer, then choose the folder there.", "افتح إدراك على Chrome أو Edge على جهاز الكاشير، واختار المجلد من هناك.")}</p>;
}

function useFolderPick() {
  const tx = useTx();
  const [folder, setFolder] = useState<Folder | null>(null);
  const [inside, setInside] = useState<Contents | null>(null);
  async function pick(): Promise<Folder | null> {
    try {
      const chosen = await pickFolder();
      if (!chosen) return null;
      setFolder(chosen);
      setInside(null);
      setInside(await look(chosen));
      return chosen;
    } catch {
      setFolder(null);
      toast(tx("Couldn't open this folder", "ما قدرنا نفتح المجلد"), tx("Windows protects some folders. Choose the one your cashier saves invoices in.", "ويندوز بحمي بعض المجلدات. اختار المجلد اللي الكاشير بحفظ فيه الفواتير."), "error");
      return null;
    }
  }
  return { folder, inside, pick };
}

function NewFolder({ onDone }: { onDone: () => void }) {
  const tx = useTx();
  const choice = useBranchChoice();
  const { folder, inside, pick } = useFolderPick();
  const [older, setOlder] = useState(false);
  const [busy, setBusy] = useState(false);
  const again = useFolders((s) => s.again);
  const count = inside?.invoices.length ?? 0;

  async function connect() {
    const org = getOrgId();
    if (!folder || !org) return;
    setBusy(true);
    try {
      const { connection_id } = await api<{ connection_id: string }>("/integrations/folder", {
        method: "POST", json: { folder: folder.name, branch_id: choice.branch, read_from: older ? null : new Date().toISOString() },
      });
      await saveFolder({ org, id: connection_id, name: folder.name, handle: folder, read: {} });
      again();
      toast(tx("The folder is connected", "المجلد مربوط"), tx("New invoices appear in Sales.", "الفواتير الجديدة بتظهر بالمبيعات."));
      onDone();
    } catch (e) {
      toast(tx("Couldn't connect the folder", "ما قدرنا نربط المجلد"), e instanceof Error && e.message !== "network" ? e.message : tx("Check your internet connection.", "تأكد من الإنترنت."), "error");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="space-y-4">
      <p className="text-[14px] leading-relaxed text-ink-2">{tx("Choose the folder where your cashier program saves its invoices. Idrak reads each new one by itself.", "اختار المجلد اللي برنامج الكاشير بحفظ فيه الفواتير. إدراك بيقرأ كل فاتورة جديدة لحاله.")}</p>
      <button type="button" onClick={() => void pick()} data-basira="folder-pick"
        className={clsx("flex w-full items-center gap-4 rounded-2xl border p-4 text-start transition", folder ? "border-olive/50 bg-olive-soft/50" : "border-dashed border-terra/50 bg-terra-soft/40 hover:bg-terra-soft/70")}>
        <span className={clsx("grid size-12 shrink-0 place-items-center rounded-2xl", folder ? "bg-olive text-paper" : "bg-terra text-paper")}>{folder ? <FolderOpen size={22} /> : <FolderSearch size={22} />}</span>
        <span className="min-w-0 flex-1">
          <span className="block truncate font-medium text-ink">{folder ? <bdi>{folder.name}</bdi> : tx("Choose the folder", "اختار المجلد")}</span>
          <span className="block text-[13px] text-ink-3">{!folder ? tx("Excel, CSV, PDF, text or photos", "Excel أو CSV أو PDF أو نص أو صور")
            : !inside ? tx("Looking inside…", "عم نشوف شو فيه…")
              : count === 1 ? tx("1 file Idrak can read", "ملف واحد إدراك بيقدر يقرأه")
                : tx(`${count.toLocaleString("en")} files Idrak can read`, `إدراك بيقدر يقرأ ${count.toLocaleString("en")} ${count < 11 ? "ملفات" : "ملف"}`)}</span>
        </span>
        {folder && <span className="text-[13px] text-ink-2">{tx("Change", "غيّر")}</span>}
      </button>
      {inside && !count && (
        <p className="flex items-start gap-2 rounded-xl bg-saffron-soft/60 p-3 text-[13.5px] leading-relaxed text-ink"><AlertTriangle size={17} className="mt-0.5 shrink-0 text-saffron" />
          {inside.databases.length
            ? tx("This folder holds the cashier's own database, which Idrak can't read. In your cashier program, turn on saving or exporting invoices as Excel or PDF, then choose that folder.", "هالمجلد فيه قاعدة بيانات الكاشير، وإدراك ما بيقدر يقرأها. من برنامج الكاشير فعّل حفظ أو تصدير الفواتير Excel أو PDF، واختار مجلدها.")
            : tx("No invoices here yet. You can connect it anyway: Idrak reads them when they arrive.", "ما في فواتير هون لسا. فيك تربطه عادي: إدراك بيقرأهم أول ما يوصلوا.")}
        </p>
      )}
      {count > 0 && (
        <div role="radiogroup" aria-label={tx("Which invoices", "أي فواتير")} className="grid grid-cols-2 gap-2">
          {[{ v: false, label: tx("Only new ones", "الجديدة بس") }, { v: true, label: tx("Also the ones there now", "وكمان الموجودة هلأ") }].map((o) => (
            <button key={String(o.v)} type="button" role="radio" aria-checked={older === o.v} onClick={() => setOlder(o.v)}
              className={clsx("rounded-xl border px-3 py-2.5 text-center text-[13.5px] transition", older === o.v ? "border-terra bg-terra-soft/50 font-medium text-ink" : "border-line text-ink-2 hover:bg-sand/50")}>{o.label}</button>
          ))}
        </div>
      )}
      {folder && <BranchField choice={choice} label={tx("Sales go to branch", "المبيعات بتروح لفرع")} />}
      <Button className="w-full" disabled={!folder || !inside || !choice.branch} loading={busy} onClick={() => void connect()}>{tx("Connect the folder", "اربط المجلد")}</Button>
      <p className="text-center text-[12.5px] text-ink-3">{tx("Keep Idrak open on this computer. It reads the folder and changes nothing in it.", "خلّي إدراك مفتوح على هالجهاز. بيقرأ المجلد وما بيغيّر فيه إشي.")}</p>
    </div>
  );
}

export function FolderPanel({ id, canManage }: { id: string; canManage: boolean }) {
  const tx = useTx();
  const locale = useLocale();
  const { data } = useApiQuery<FolderInfo>(`/integrations/folder/${id}`, { refetchInterval: 10000 });
  const now = useFolders((s) => s.states[id]);
  const again = useFolders((s) => s.again);
  const { folder, pick } = useFolderPick();
  const [here, setHere] = useState<boolean | null>(null);
  const retry = useApiMutation<undefined>("POST", `/integrations/folder/${id}/retry`, {
    invalidate: ["/integrations/folder"], errorTitle: tx("Couldn't read them again", "ما قدرنا نقرأهم من جديد"),
    onSuccess: () => { again(); toast(tx("Reading them again", "عم نقرأهم من جديد")); },
  });
  const [everything, setEverything] = useState(false);
  useEffect(() => {
    let on = true;
    void savedFolders(getOrgId() ?? "").then((all) => on && setHere(all.some((f) => f.id === id))).catch(() => on && setHere(false));
    return () => { on = false; };
  }, [id, folder]);

  async function readHere() {
    const org = getOrgId();
    const chosen = await pick();
    if (!org || !chosen) return;
    await saveFolder({ org, id, name: chosen.name, handle: chosen, read: {} });
    setHere(true);
    again();
  }

  async function readEverything() {
    setEverything(true);
    try {
      await api(`/integrations/folder/${id}/all`, { method: "POST" });
      const mine = (await savedFolders(getOrgId() ?? "")).find((f) => f.id === id);
      if (mine) await saveFolder({ ...mine, read: {} });
      again();
      toast(tx("Reading every file in the folder", "عم نقرأ كل ملفات المجلد"), tx("Invoices you already have are not added twice.", "الفواتير الموجودة عندك ما بتنضاف مرتين."));
    } catch (e) {
      toast(tx("Couldn't read them", "ما قدرنا نقرأهم"), e instanceof Error && e.message !== "network" ? e.message : tx("Check your internet connection.", "تأكد من الإنترنت."), "error");
    } finally {
      setEverything(false);
    }
  }

  if (!data) return <Skeleton className="h-40" />;
  const progress = now && now.state !== "allow" ? now : null;
  const importing = progress?.state === "reading" ? progress.importing : undefined;
  const file = importing ? `\u2068${importing.name}\u2069` : "";
  const doing = !here ? tx("Not read from this computer", "مش مقروء من هالجهاز")
    : importing ? (importing.percent === null ? tx(`Importing ${file}`, `عم نستورد ${file}`) : tx(`Sending ${file}, ${importing.percent}%`, `عم نرفع ${file}، ${importing.percent}%`))
    : now?.state === "allow" ? tx("Waiting for you to allow the folder", "بنستناك تسمح بالمجلد")
      : now?.state === "reading" ? tx(`Reading, ${now.left} left`, `عم نقرأ، ضايل ${now.left}`)
        : now?.state === "missing" ? tx("The folder was moved or renamed. Choose it again.", "المجلد انتقل أو تغيّر اسمه. اختاره من جديد.")
          : now?.state === "offline" ? tx("No connection. Idrak tries again by itself.", "ما في اتصال. إدراك بيجرّب لحاله.")
            : tx("Watching for new invoices", "بنراقب الفواتير الجديدة");
  const good = here && (now?.state === "waiting" || now?.state === "reading" || now?.state === "looking");
  const stuck = [
    ...(progress?.refused ?? []),
    ...(progress?.needManager ?? []).map((name) => ({ name, why: tx("Long files are read when a manager or the owner opens Idrak on this computer.", "الملفات الطويلة بتنقرأ لما المدير أو المالك يفتح إدراك على هالجهاز.") })),
    ...(progress?.tooLarge ?? []).map((name) => ({ name, why: tx("Too large for Idrak to read.", "أكبر من اللي بيقدر إدراك يقرأه.") })),
  ];
  const older = progress?.older ?? 0;
  return (
    <div className="space-y-4">
      <div className="rounded-2xl border border-line bg-[#FFFCF7] p-4">
        <div className="flex items-center gap-3">
          <span className="grid size-11 shrink-0 place-items-center rounded-xl bg-terra-soft text-terra-2"><FolderOpen size={20} /></span>
          <div className="min-w-0 flex-1">
            <p className="truncate font-medium text-ink"><bdi>{data.folder}</bdi></p>
            <p className={clsx("flex items-center gap-1.5 text-[13px]", good ? "text-olive" : "text-ink-3")}>{good && <CheckCircle2 size={14} />}{doing}</p>
          </div>
        </div>
        <dl className="mt-4 grid grid-cols-3 gap-2 text-center">
          {[[tx("Invoices", "فواتير"), data.invoices.toLocaleString("en")], [tx("Files read", "ملفات مقروءة"), data.read.toLocaleString("en")],
            [tx("Last one", "آخر وحدة"), data.last_read_at ? timeAgo(data.last_read_at, tx.locale) : "-"]].map(([label, value]) => (
            <div key={label} className="rounded-xl bg-sand/50 px-2 py-2.5"><dt className="text-[12px] text-ink-3">{label}</dt><dd className="num mt-0.5 truncate text-[14px] font-medium text-ink">{value}</dd></div>
          ))}
        </dl>
        {canManage && data.status === "connected" && canPickFolder() && here !== null && (
          <Button size="sm" variant={here && now?.state !== "missing" ? "ghost" : "primary"} className="mt-3 w-full" onClick={() => void readHere()}>
            <FolderSearch size={14} />{here ? tx("Choose another folder", "اختار مجلد ثاني") : tx("Read from this computer", "اقرأ من هالجهاز")}
          </Button>
        )}
        {here && canManage && data.status === "connected" && !older && data.read > 0 && progress?.state === "waiting" && (
          <Button size="sm" variant="ghost" className="mt-1 w-full" loading={everything} onClick={() => void readEverything()}><RefreshCw size={14} />{tx("Read every file again", "اقرأ كل الملفات من جديد")}</Button>
        )}
      </div>
      {older > 0 && (
        <div className="rounded-2xl border border-saffron/40 bg-saffron-soft/40 p-4" data-basira="folder-older">
          <p className="text-[14px] font-medium text-ink">{tx(`${older.toLocaleString("en")} files not read`, `${older.toLocaleString("en")} ${older > 1 && older < 11 ? "ملفات" : "ملف"} ما انقرأوا`)}</p>
          <p className="mt-1 text-[13px] text-ink-2">{tx("Their date is older than the day you connected the folder, and you chose new invoices only.", "تاريخهم أقدم من يوم ربط المجلد، وإنت اخترت الفواتير الجديدة بس.")}</p>
          {canManage && <Button size="sm" className="mt-3" loading={everything} onClick={() => void readEverything()}>{tx("Read them too", "اقرأهم كمان")}</Button>}
        </div>
      )}
      {(data.problem_count > 0 || stuck.length > 0) && (
        <div className="rounded-2xl border border-saffron/40 bg-saffron-soft/40 p-4">
          <div className="flex items-center justify-between gap-3">
            <p className="text-[14px] font-medium text-ink">{tx("Files that need a look", "ملفات بدها نظرة")}</p>
            {data.problem_count > 0 && <Button size="sm" variant="secondary" loading={retry.isPending} onClick={() => retry.mutate(undefined)}><RefreshCw size={14} />{tx("Read again", "اقرأ من جديد")}</Button>}
          </div>
          <ul className="mt-3 space-y-3">
            {data.problems.map((f) => (
              <li key={f.name} className="text-[13px]">
                <p className="truncate font-medium text-ink"><bdi>{f.name}</bdi></p>
                {f.problems.slice(0, 3).map((p, i) => <p key={i} className="text-ink-2">{p.number && <><bdi className="num">{p.number}</bdi>: </>}{tx(p.reason.en, p.reason.ar)}</p>)}
                {f.link && canManage && <Link href={`/${locale}/app${f.link}`} className="mt-1 inline-block font-medium text-terra underline underline-offset-4">{tx("Open the file", "افتح الملف")}</Link>}
              </li>
            ))}
            {stuck.slice(0, 20).map(({ name, why }) => (
              <li key={name} className="text-[13px]"><p className="truncate font-medium text-ink"><bdi>{name}</bdi></p><p className="text-ink-2">{why}</p></li>
            ))}
          </ul>
        </div>
      )}
    </div>
  );
}
