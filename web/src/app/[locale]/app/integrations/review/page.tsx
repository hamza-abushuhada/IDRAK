"use client";
import { useMemo, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { AlertTriangle, CheckCircle2, FileWarning, Link2, PackageSearch, Plus, Store, Users, XCircle } from "lucide-react";
import { useLocale, useTx } from "@/i18n";
import { api, ApiError, getOrgId } from "@/lib/api";
import { useApiQuery } from "@/lib/useApi";
import { dateTime, jd, num, timeAgo } from "@/lib/format";
import { toast } from "@/components/ui/toast";
import { PageHeader, Section, ErrorBox, useName } from "@/components/app/kit";
import { Badge, Button, Card, Empty, Input, Select, Skeleton } from "@/components/ui";
import { BackLink, useDebounced, useHref } from "@/components/workspace/common";
import { type OrgFull } from "@/components/workspace/org";
import { useSession } from "@/components/app/session";
import { RoleGate } from "@/components/insights/common";

/** What Connect could not decide for itself, asked in the shop's own terms.
 *
 * One item the source sold a hundred times is one question, not a hundred: the
 * answer is remembered for the item, and every record it held back comes in on
 * its own. Nothing here merges two sales or edits a figure. */

type Suggestion = { id: string; name: string; name_ar: string | null; sku: string | null; price: number; why: "barcode" | "sku" | "name" };
type Question = {
  id: string; connection_id: string; display_name: string | null; provider_code: string;
  event_type: string; external_id: string; kind: string; reference_id: string | null;
  reason: string; status: string; created_at: string; resolved_at: string | null;
  amount: string | null; occurred_at: string | null; source_reference: string | null;
  store_name?: string | null;
  item?: { name: string | null; sku: string | null; barcode: string | null; price: string | number | null; stock: string | number | null } | null;
  suggestions?: Suggestion[];
};
type Group = { key: string; first: Question; all: Question[] };

type Authority = {
  branch_id: string; branch: string; connection_id: string; display_name: string | null;
  provider_code: string; set_at: string; observed_rows: number;
};
type ProductHit = { id: string; name: string; name_ar: string | null; sku: string | null; price: number };

const OPEN_PATH = "/integrations/conflicts?status=open&limit=500";
const LINKED_PATH = "/integrations/conflicts?status=resolved&limit=20";
const STORE_REASONS = new Set(["unmapped_store", "invalid_branch"]);

const KIND_UI: Record<string, { en: string; ar: string; icon: React.ComponentType<{ size?: number }> }> = {
  product: { en: "Which product is this?", ar: "أي صنف هذا؟", icon: PackageSearch },
  branch: { en: "Which branch is this?", ar: "أي فرع هذا؟", icon: Store },
  sale: { en: "Possible duplicate sale", ar: "بيعة ممكن تكون مكرّرة", icon: Link2 },
  customer: { en: "Which customer is this?", ar: "أي زبون هذا؟", icon: Users },
  record: { en: "Could not be read", ar: "ما انقرأ", icon: FileWarning },
};

/** Answers settle an item or a store, so its questions travel together. */
function group(rows: Question[]): Group[] {
  const map = new Map<string, Group>();
  for (const q of rows) {
    const key = (q.kind === "product" || q.kind === "branch") && q.reference_id
      ? `${q.connection_id}|${q.kind}|${q.reference_id}` : q.id;
    const g = map.get(key);
    if (g) { g.all.push(q); if (!g.first.item && q.item) g.first = q; }
    else map.set(key, { key, first: q, all: [q] });
  }
  return [...map.values()];
}

function useReasonText() {
  const tx = useTx();
  return (q: Question): string => {
    switch (q.reason) {
      case "unmatched_product":
        return tx("Your sales system has this item, but none of your products has its barcode or code. Tell IDRAK which one it is.",
          "نظام المبيعات عنده هالصنف، بس ولا صنف عندك إله نفس الباركود أو الرمز. احكي لإدراك أي صنف هو.");
      case "ambiguous_barcode":
        return tx("More than one of your products has this barcode. Choose the right one.",
          "في أكثر من صنف عندك بنفس الباركود. اختار الصح.");
      case "ambiguous_sku":
        return tx("More than one of your products has this code. Choose the right one.",
          "في أكثر من صنف عندك بنفس الرمز. اختار الصح.");
      case "barcode_mismatch":
        return tx("One of your products has the same code but a different barcode, so they may be two different items.",
          "في صنف عندك بنفس الرمز بس باركود مختلف، فممكن يكونوا صنفين مختلفين.");
      case "invalid_target":
      case "mapping_changed":
        return q.kind === "branch"
          ? tx("The branch these sales went to is no longer in IDRAK.", "الفرع اللي كانت تروح عليه هالمبيعات ما عاد موجود بإدراك.")
          : tx("The product this item was linked to is no longer in IDRAK. Choose which one it is now.",
            "الصنف اللي كان مربوط فيه ما عاد موجود بإدراك. اختار شو هو هلأ.");
      case "unmapped_store":
        return tx("Sales and stock from this store wait until you say which of your branches it is.",
          "مبيعات ومخزون هالمتجر بستنوا لحد ما تحكي أي فرع من فروعك هو.");
      case "invalid_branch":
        return tx("This store was linked to a branch that no longer exists. Choose its branch again.",
          "هالمتجر كان مربوط بفرع ما عاد موجود. اختار فرعه من جديد.");
      case "ambiguous_branch":
        return tx("Two of your branches have the same name, so IDRAK can't tell which one this sale belongs to. Rename one of them in Settings.",
          "في فرعين عندك بنفس الاسم، فما قدر إدراك يعرف البيعة لأي واحد. غيّر اسم واحد منهم من الإعدادات.");
      case "ambiguous_customer":
        return tx("Two of your customers share this phone number or email, so IDRAK can't tell whose sale it is. Correct one of them under Customers.",
          "في زبونين عندك بنفس رقم التلفون أو الإيميل، فما قدر إدراك يعرف البيعة لمين. صحّح واحد منهم من صفحة الزبائن.");
      case "possible_cross_source_duplicate":
        return tx("Another system recorded a sale for the same amount at nearly the same time. Both are counted. If they are the same sale, delete one of them in its own system.",
          "نظام ثاني سجّل بيعة بنفس المبلغ وبنفس الوقت تقريباً. الاثنتين محسوبتين. إذا كانوا نفس البيعة، احذف وحدة منهم من نظامها.");
      case "refund_without_lines":
        return tx("This refund was given as an amount, without saying which items came back.",
          "هالاسترجاع انعطى كمبلغ، بدون تحديد أي أصناف رجعت.");
      case "excel_owned_sale":
        return tx("You already have this sale from a file you uploaded. IDRAK kept your file's version and did not change it.",
          "هالبيعة موجودة عندك من ملف رفعته. إدراك خلّى نسخة ملفك وما غيّرها.");
      case "unreadable_record":
        return tx("Your sales system sent this record with amounts that don't add up, or with something missing. It is not in your figures. IDRAK reads it again by itself if it is corrected there.",
          "نظام المبيعات بعث هالسجل بمبالغ ما بتتطابق أو فيه نقص. مش داخل بأرقامك. إذا انصلح هناك، إدراك بيرجع يقرأه لحاله.");
      default:
        return tx("IDRAK could not file this record safely, so it is not in your figures.",
          "ما قدر إدراك يرتّب هالسجل بأمان، فهو مش داخل بأرقامك.");
    }
  };
}

export default function ReviewPage() {
  return <RoleGate min="manager"><ReviewScreen /></RoleGate>;
}

function ReviewScreen() {
  const tx = useTx();
  const locale = useLocale();
  const name = useName();
  const href = useHref();
  const qc = useQueryClient();
  const { can } = useSession();
  const canManage = can("manager");
  const reasonText = useReasonText();
  const [busy, setBusy] = useState<string | null>(null);
  const openQ = useApiQuery<Question[]>(OPEN_PATH, { refetchInterval: 60000 });
  const linkedQ = useApiQuery<Question[]>(LINKED_PATH);
  const authQ = useApiQuery<Authority[]>("/integrations/inventory-authority");
  const orgQ = useApiQuery<OrgFull>("/org");
  const branches = orgQ.data?.branches ?? [];
  const groups = useMemo(() => group(openQ.data ?? []), [openQ.data]);
  const linked = (linkedQ.data ?? []).filter((c) => c.reason === "cross_source_duplicate_linked");
  const authority = authQ.data ?? [];

  async function act(key: string, work: () => Promise<unknown>, done: string, detail?: string) {
    setBusy(key);
    try {
      await work();
      const org = getOrgId();
      await qc.invalidateQueries({ predicate: (q) => q.queryKey[0] === org && /^\/(integrations\/(conflicts|connections)|ws\/products)/.test(String(q.queryKey[1] || "")) });
      toast(done, detail);
    } catch (e) {
      toast(tx("That didn't save", "ما انحفظ"), e instanceof ApiError && e.status ? e.message : tx("Check your connection and try again.", "تأكد من الاتصال وجرّب مرة ثانية."), "error");
    } finally {
      setBusy(null);
    }
  }
  const soon = tx("Anything that was waiting on it comes in by itself in a moment.", "كل إشي كان مستني عليه بيوصل لحاله بعد شوي.");
  const match = (g: Group, body: { product_id?: string; create?: boolean }) =>
    act(g.key, () => api(`/integrations/conflicts/${g.first.id}/product`, { method: "POST", json: body }),
      body.create ? tx("Product added", "انضاف الصنف") : tx("Product linked", "انربط الصنف"), soon);
  const linkStore = (g: Group, branchId: string) =>
    act(g.key, () => api(`/integrations/connections/${g.first.connection_id}/stores`, { method: "POST", json: { store_id: g.first.reference_id, branch_id: branchId } }),
      tx("Store linked to the branch", "انربط المتجر بالفرع"), soon);
  const close = (g: Group, action: "resolve" | "dismiss") =>
    act(g.key, async () => { for (const q of g.all) await api(`/integrations/conflicts/${q.id}`, { method: "POST", json: { action } }); },
      action === "resolve" ? tx("Noted: both sales are kept", "تمام: البيعتين باقيات") : tx("Left out", "انترك برّا"),
      action === "resolve" ? undefined : tx("IDRAK won't ask about it again.", "إدراك ما رح يسأل عنه مرة ثانية."));

  return (
    <div className="space-y-6">
      <div>
        <BackLink href={href("/app/integrations")}>{tx("Back to Connect", "رجوع لـ Connect")}</BackLink>
        <PageHeader
          title={tx("Connect review", "مراجعة Connect")}
          subtitle={tx("A few things only you can answer. Everything else from your systems is already in.",
            "كم سؤال بس إنت بتعرف جوابهم. كل الباقي من أنظمتك وصل.")}
        />
      </div>

      <Section title={tx("Needs your answer", "بحاجة لجوابك")}
        subtitle={groups.length ? tx(`${groups.length} question(s)`, `${groups.length} سؤال`) : undefined}>
        {openQ.isLoading ? <Skeleton className="h-24" />
          : openQ.error ? <ErrorBox error={openQ.error} retry={() => openQ.refetch()} />
            : !groups.length ? (
              <Empty icon={<CheckCircle2 size={22} />} title={tx("Nothing waiting", "ما في إشي منتظر")}
                body={tx("Every sale, product and store your systems reported was matched.", "كل بيعة وصنف ومتجر من أنظمتك انطابق.")} />
            ) : (
              <ul className="space-y-3">
                {groups.map((g) => {
                  const q = g.first;
                  const ui = KIND_UI[q.kind] ?? KIND_UI.record;
                  const Icon = ui.icon;
                  const disabled = busy === g.key;
                  const title = q.item?.name || q.item?.sku || q.item?.barcode
                    || (q.kind === "branch" ? q.store_name || tx("A store in your sales system", "متجر بنظام المبيعات") : null)
                    || (q.source_reference ? tx(`Invoice ${q.source_reference}`, `فاتورة ${q.source_reference}`) : tx(ui.en, ui.ar));
                  const facts = [
                    q.item?.barcode && tx(`Barcode ${q.item.barcode}`, `باركود ${q.item.barcode}`),
                    q.item?.sku && tx(`Code ${q.item.sku}`, `رمز ${q.item.sku}`),
                    q.item?.price != null && Number(q.item.price) > 0 && jd(Number(q.item.price), locale, { decimals: 3 }),
                    q.item?.stock != null && tx(`${num(Number(q.item.stock), 3)} in stock there`, `${num(Number(q.item.stock), 3)} بالمخزون هناك`),
                    !q.item && q.amount && jd(Number(q.amount), locale, { decimals: 3 }),
                    !q.item && q.occurred_at && dateTime(q.occurred_at, locale),
                  ].filter(Boolean) as string[];
                  return (
                    <li key={g.key}>
                      <Card className="p-4" data-basira="review-question">
                        <div className="flex gap-3">
                          <span className="mt-0.5 shrink-0 text-saffron"><Icon size={18} /></span>
                          <div className="min-w-0 flex-1">
                            <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
                              <span className="font-medium text-ink">{title}</span>
                              <Badge tone="saffron">{tx(ui.en, ui.ar)}</Badge>
                            </div>
                            {facts.length > 0 && <p className="num mt-0.5 text-[12.5px] text-ink-3">{facts.join(" · ")}</p>}
                            <p className="mt-1.5 text-[13.5px] text-ink-2">{reasonText(q)}</p>
                            <p className="mt-1 text-[12px] text-ink-3">
                              {tx("From", "من")} {q.display_name || tx("your sales system", "نظام المبيعات")} · {timeAgo(q.created_at, locale)}
                              {g.all.length > 1 && <> · {tx(`${g.all.length} records are waiting on this answer`, `${g.all.length} سجلّ مستني هالجواب`)}</>}
                            </p>
                            {canManage && (
                              <div className="mt-3">
                                {q.kind === "product" ? (
                                  <ProductAnswer q={q} disabled={disabled} onMatch={(id) => match(g, { product_id: id })}
                                    onCreate={() => match(g, { create: true })} onSkip={() => close(g, "dismiss")} label={(p) => name(p.name, p.name_ar)} />
                                ) : STORE_REASONS.has(q.reason) && q.reference_id ? (
                                  // No "leave it out" here: that would close the question
                                  // and keep every sale of the store out for good.
                                  <Select aria-label={tx("Link this store to a branch", "اربط هذا المتجر بفرع")} className="min-w-[12rem]"
                                    disabled={disabled || !branches.length} defaultValue=""
                                    onChange={(e) => { if (e.target.value) void linkStore(g, e.target.value); }}>
                                    <option value="" disabled>{branches.length ? tx("Choose the branch…", "اختار الفرع…") : tx("Add a branch in Settings first", "ضيف فرع من الإعدادات أول")}</option>
                                    {branches.map((b) => <option key={b.id} value={b.id}>{name(b.name, b.name_ar)}</option>)}
                                  </Select>
                                ) : q.reason === "possible_cross_source_duplicate" ? (
                                  <Button size="sm" variant="secondary" disabled={disabled} onClick={() => close(g, "resolve")}>
                                    <CheckCircle2 size={14} />{tx("They're two different sales", "هنّ بيعتين مختلفات")}
                                  </Button>
                                ) : (
                                  <div className="flex flex-wrap gap-2">
                                    {q.reason === "ambiguous_customer" && <Button size="sm" href={href("/app/customers")}>{tx("Open customers", "افتح الزبائن")}</Button>}
                                    {q.reason === "ambiguous_branch" && <Button size="sm" href={href("/app/settings")}>{tx("Open settings", "افتح الإعدادات")}</Button>}
                                    <Button size="sm" variant="ghost" disabled={disabled} onClick={() => close(g, "dismiss")}>
                                      <XCircle size={14} />{q.reason === "excel_owned_sale" ? tx("Keep my file's version", "خلّي نسخة ملفي") : tx("Leave it out", "اتركه برّا")}
                                    </Button>
                                  </div>
                                )}
                              </div>
                            )}
                          </div>
                        </div>
                      </Card>
                    </li>
                  );
                })}
              </ul>
            )}
      </Section>

      {linked.length > 0 && (
        <Section title={tx("Counted once", "انحسبت مرة وحدة")}
          subtitle={tx("Two systems reported the same sale. The first one counts; the second was linked, not added.",
            "نظامين سجّلوا نفس البيعة. الأولى بتنعدّ، والثانية انربطت وما انضافت.")}>
          <div className="space-y-2">
            {linked.map((c) => (
              <Card key={c.id} className="flex items-center justify-between gap-3 p-3 text-sm">
                <span className="flex items-center gap-2 text-ink-2"><Link2 size={14} />
                  {c.display_name || tx("Sales system", "نظام مبيعات")}{c.source_reference && <> · <span className="num">{c.source_reference}</span></>}
                </span>
                <span className="text-xs text-ink-3">{timeAgo(c.created_at, locale)}</span>
              </Card>
            ))}
          </div>
        </Section>
      )}

      {/* Only a business where two systems report one branch's stock has this to look at. */}
      {(authQ.error || authority.length > 0) && (
        <Section title={tx("Whose stock count is used", "مخزون أي نظام بنعتمد")}
          subtitle={tx("When two systems report stock for the same branch, one of them is used and the other is kept for comparison.",
            "لما نظامين يسجّلوا مخزون لنفس الفرع، بنعتمد واحد والثاني للمقارنة.")}>
          {authQ.error ? <ErrorBox error={authQ.error} retry={() => authQ.refetch()} /> : (
            <div className="space-y-2">
              {authority.map((a) => (
                <Card key={a.branch_id} className="flex flex-wrap items-center justify-between gap-2 p-3 text-sm">
                  <span className="flex items-center gap-2 font-medium"><AlertTriangle size={14} className="text-ink-3" />{a.branch}</span>
                  <span className="flex items-center gap-2 text-ink-2">
                    <Badge tone="olive">{tx("Used", "المعتمد")}</Badge>{a.display_name || tx("Sales system", "نظام مبيعات")}
                    {a.observed_rows > 0 && <span className="text-xs text-ink-3">{tx(`${a.observed_rows} compared`, `${a.observed_rows} للمقارنة`)}</span>}
                  </span>
                </Card>
              ))}
            </div>
          )}
        </Section>
      )}
    </div>
  );
}

/** "It is this one", "it's a new product", or "leave it out". */
function ProductAnswer({ q, disabled, onMatch, onCreate, onSkip, label }: {
  q: Question; disabled: boolean; onMatch: (id: string) => void; onCreate: () => void; onSkip: () => void; label: (p: { name: string; name_ar: string | null }) => string;
}) {
  const tx = useTx();
  const locale = useLocale();
  const [picking, setPicking] = useState(false);
  const [text, setText] = useState("");
  const term = useDebounced(text.trim(), 300);
  const hits = useApiQuery<{ items: ProductHit[] }>(picking && term.length > 1 ? `/ws/products?q=${encodeURIComponent(term)}` : null);
  const why = { barcode: tx("same barcode", "نفس الباركود"), sku: tx("same code", "نفس الرمز"), name: tx("similar name", "اسم مشابه") };
  if (!q.reference_id) {
    return (
      <div className="flex flex-wrap items-center gap-2">
        <span className="text-[12.5px] text-ink-3">{tx("Give the item a barcode or code in your sales system and it will come in by itself.", "أعطِ الصنف باركود أو رمز بنظام المبيعات وبيوصل لحاله.")}</span>
        <Button size="sm" variant="ghost" disabled={disabled} onClick={onSkip}><XCircle size={14} />{tx("Leave it out", "اتركه برّا")}</Button>
      </div>
    );
  }
  const row = (p: ProductHit | Suggestion, note?: string) => (
    <li key={p.id} className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-line bg-paper px-3 py-2">
      <span className="min-w-0 text-[13.5px]">
        <span className="text-ink">{label(p)}</span>
        <span className="num block text-[12px] text-ink-3">{[p.sku, jd(p.price, locale), note].filter(Boolean).join(" · ")}</span>
      </span>
      <Button size="sm" variant="secondary" disabled={disabled} onClick={() => onMatch(p.id)}><CheckCircle2 size={14} />{tx("It's this one", "هو هذا")}</Button>
    </li>
  );
  return (
    <div className="space-y-2">
      {!!q.suggestions?.length && !picking && <ul className="space-y-1.5">{q.suggestions.map((s) => row(s, why[s.why]))}</ul>}
      {picking && (
        <div className="space-y-1.5">
          <Input autoFocus value={text} onChange={(e) => setText(e.target.value)} placeholder={tx("Search your products by name, code or barcode…", "دوّر بأصنافك بالاسم أو الرمز أو الباركود…")}
            aria-label={tx("Search your products", "دوّر بأصنافك")} />
          {hits.error ? <ErrorBox error={hits.error} retry={() => hits.refetch()} />
            : hits.isFetching && !hits.data ? <Skeleton className="h-12 w-full" />
              : hits.data && (hits.data.items.length ? <ul className="space-y-1.5">{hits.data.items.slice(0, 6).map((p) => row(p))}</ul>
                : <p className="text-[12.5px] text-ink-3">{tx("No product matches that.", "ما في صنف بهالاسم.")}</p>)}
        </div>
      )}
      <div className="flex flex-wrap gap-2">
        <Button size="sm" variant={q.suggestions?.length || picking ? "ghost" : "secondary"} disabled={disabled} onClick={() => setPicking((v) => !v)}>
          <PackageSearch size={14} />{picking ? tx("Close search", "سكّر البحث") : q.suggestions?.length ? tx("Another product…", "صنف ثاني…") : tx("Find it in my products…", "دوّر عليه بأصنافي…")}
        </Button>
        {q.item?.name && <Button size="sm" variant={q.suggestions?.length ? "ghost" : "secondary"} disabled={disabled} onClick={onCreate}><Plus size={14} />{tx("Add as a new product", "ضيفه كصنف جديد")}</Button>}
        <Button size="sm" variant="ghost" disabled={disabled} onClick={onSkip}><XCircle size={14} />{tx("Leave it out", "اتركه برّا")}</Button>
      </div>
    </div>
  );
}
