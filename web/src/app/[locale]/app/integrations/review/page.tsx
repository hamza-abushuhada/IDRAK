"use client";
import { useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { AlertTriangle, CheckCircle2, Link2, PackageSearch, Store, XCircle } from "lucide-react";
import { useLocale, useTx } from "@/i18n";
import { api, ApiError, getOrgId } from "@/lib/api";
import { useApiQuery } from "@/lib/useApi";
import { dateTime, jd, timeAgo } from "@/lib/format";
import { toast } from "@/components/ui/toast";
import { PageHeader, Section, ErrorBox } from "@/components/app/kit";
import { Badge, Button, Card, Empty, Select, Skeleton } from "@/components/ui";
import { type OrgFull } from "@/components/workspace/org";
import { useSession } from "@/components/app/session";

/** What Connect could not decide for itself, and who owns each branch's stock.
 *
 * Every one of these was already recorded faithfully and seen by nobody: a
 * product with no safe match, a store with no branch, a sale that looks like
 * another system's. Nothing on this screen merges or edits anything — deciding
 * closes the question, and two honest sales the owner can see is the safe
 * outcome; merging them is their call, in the app, where it is audited.
 *
 * One reason is different, and used to be a dead end. A store with no branch
 * holds its sales back — they are not imported at all — and "Handled" changed
 * nothing about that, so the next sync raised the same conflict and the sync
 * kept failing. This screen described the problem accurately and offered no way
 * to fix it. Now an unmapped store asks the only question that resolves it:
 * which branch do this store's sales belong to. */

type Conflict = {
  id: string; connection_id: string; display_name: string | null; provider_code: string;
  event_type: string; external_id: string; kind: string; reference_id: string | null;
  reason: string; details: Record<string, unknown> | null; status: string;
  created_at: string; resolved_at: string | null;
  // What the record is worth and when the source dated it. A refund used to
  // arrive here as a code and the hour IDRAK read it, which is not enough to
  // act on: an owner was asked to resolve a refund without being told how much
  // it was or when it happened.
  amount: string | null; occurred_at: string | null; source_reference: string | null;
};

type Authority = {
  branch_id: string; branch: string; connection_id: string; display_name: string | null;
  provider_code: string; set_at: string; observed_rows: number;
};

const OPEN_PATH = "/integrations/conflicts?status=open";
const LINKED_PATH = "/integrations/conflicts?status=resolved&limit=20";

const KIND_UI: Record<string, { en: string; ar: string; icon: React.ComponentType<{ size?: number }> }> = {
  product: { en: "Product match", ar: "مطابقة صنف", icon: PackageSearch },
  branch: { en: "Store and branch", ar: "متجر وفرع", icon: Store },
  sale: { en: "Possible duplicate", ar: "تكرار محتمل", icon: Link2 },
  customer: { en: "Customer match", ar: "مطابقة زبون", icon: PackageSearch },
};

function useReasonText() {
  const tx = useTx();
  return (reason: string): string => {
    switch (reason) {
      case "unmatched_product":
        return tx("No barcode or SKU matched this item, so it was not linked to one of your products.",
          "ما في باركود أو SKU طابق هذا الصنف، فما انربط بأي صنف عندك.");
      case "unmapped_store":
        return tx("This source sold from a store that is not linked to one of your branches.",
          "هذا المصدر باع من متجر غير مربوط بأي فرع عندك.");
      case "possible_cross_source_duplicate":
        return tx("Another system recorded a sale for the same amount at nearly the same time. Both are kept until you decide.",
          "نظام ثاني سجّل بيعة بنفس المبلغ وبنفس الوقت تقريباً. الاثنتين محفوظتين لحد ما تقرّر.");
      case "cross_source_duplicate_linked":
        return tx("Matched to a sale another system had already recorded, so it was linked instead of counted twice.",
          "انطابقت مع بيعة سجّلها نظام ثاني من قبل، فانربطت بدل ما تنعدّ مرّتين.");
      case "refund_without_lines":
        // Kept for the rows written before such a refund could be booked. It is
        // now recorded as an order-level refund, so no new conflict says this.
        return tx("This refund was recorded as an amount, without saying which items it covers. Newer refunds like it are recorded against the order; this one was filed before that, so it is off your products only.",
          "هذا الاسترجاع متسجّل كمبلغ بس، بدون تحديد أي أصناف. الاسترجاعات الجديدة المشابهة بتنسجّل على الطلب نفسه؛ هذا الواحد متسجّل قبلها، فهو خارج أصنافك بس.");
      case "excel_owned_sale":
        return tx("This sale came from your own file import, so Connect did not change it.",
          "هذه البيعة جاية من ملفك المستورد، فما غيّرها Connect.");
      default:
        // Never echo an internal reason code at a merchant: if a new one appears
        // before its wording does, say plainly that it needs a look.
        return tx("Something in this record needs a look before IDRAK can file it.",
          "في شي بهذا السجلّ بحاجة لنظرة قبل ما يقدر إدراك يرتّبه.");
    }
  };
}

export default function ReviewPage() {
  const tx = useTx();
  const locale = useLocale();
  const qc = useQueryClient();
  const { can } = useSession();
  const reasonText = useReasonText();
  const canManage = can("manager");
  const [busy, setBusy] = useState<string | null>(null);
  const openQ = useApiQuery<Conflict[]>(OPEN_PATH, { refetchInterval: 30000 });
  const linkedQ = useApiQuery<Conflict[]>(LINKED_PATH);
  const authQ = useApiQuery<Authority[]>("/integrations/inventory-authority");
  const orgQ = useApiQuery<OrgFull>("/org");
  const branches = orgQ.data?.branches ?? [];

  async function decide(id: string, action: "resolve" | "dismiss") {
    setBusy(id);
    try {
      await api(`/integrations/conflicts/${id}`, { method: "POST", json: { action } });
      const org = getOrgId();
      await qc.invalidateQueries({ queryKey: [org, OPEN_PATH] });
      await qc.invalidateQueries({ queryKey: [org, LINKED_PATH] });
      toast(action === "resolve" ? tx("Marked as handled", "تمّ تعليمها كمعالَجة") : tx("Dismissed", "تمّ التجاهل"));
    } catch (e) {
      toast(tx("Could not save", "ما قدرنا نحفظ"), e instanceof ApiError ? e.message : undefined, "error");
    } finally {
      setBusy(null);
    }
  }

  async function linkStore(c: Conflict, branchId: string) {
    setBusy(c.id);
    try {
      await api(`/integrations/connections/${c.connection_id}/stores`,
        { method: "POST", json: { store_id: c.reference_id, branch_id: branchId } });
      const org = getOrgId();
      await qc.invalidateQueries({ queryKey: [org, OPEN_PATH] });
      await qc.invalidateQueries({ queryKey: [org, "/integrations/connections"] });
      // The held sales are not here yet: a sync was queued and will bring them.
      toast(tx("Store linked — its sales are on their way",
        "انربط المتجر — مبيعاته جاية"));
    } catch (e) {
      toast(tx("Could not link the store", "ما قدرنا نربط المتجر"),
        e instanceof ApiError ? e.message : undefined, "error");
    } finally {
      setBusy(null);
    }
  }

  const open = openQ.data ?? [];
  const linked = (linkedQ.data ?? []).filter((c) => c.reason === "cross_source_duplicate_linked");
  const authority = authQ.data ?? [];

  return (
    <div className="space-y-6">
      <PageHeader
        title={tx("Connect review", "مراجعة Connect")}
        subtitle={tx("Things your sales systems reported that IDRAK would not decide on its own.",
          "أمور سجّلتها أنظمة المبيعات وما قرّر إدراك فيها لحاله.")}
      />

      <Section title={tx("Needs your decision", "بحاجة لقرارك")}>
        {openQ.isLoading ? <Skeleton className="h-24" />
          : openQ.error ? <ErrorBox error={openQ.error} />
            : open.length === 0 ? (
              <Empty
                icon={<CheckCircle2 size={22} />}
                title={tx("Nothing waiting", "ما في شي منتظر")}
                body={tx("Every sale, product and store your systems reported was matched safely.",
                  "كل بيعة وصنف ومتجر سجّلته أنظمتك انطابق بأمان.")}
              />
            ) : (
              <div className="space-y-3">
                {open.map((c) => {
                  const ui = KIND_UI[c.kind] ?? KIND_UI.product;
                  const Icon = ui.icon;
                  return (
                    <Card key={c.id} className="flex flex-wrap items-start justify-between gap-3 p-4">
                      <div className="flex min-w-0 flex-1 gap-3">
                        <span className="mt-0.5 text-saffron"><Icon size={18} /></span>
                        <div className="min-w-0 space-y-1">
                          <div className="flex flex-wrap items-center gap-2">
                            <Badge tone="saffron">{tx(ui.en, ui.ar)}</Badge>
                            <span className="truncate text-sm font-medium">{c.display_name || c.provider_code}</span>
                            <span className="text-xs text-ink-3">{timeAgo(c.created_at)}</span>
                          </div>
                          <p className="text-sm text-ink-2">{reasonText(c.reason)}</p>
                          {(c.amount || c.occurred_at) && (
                            <p className="text-sm text-ink-2">
                              {c.amount && (
                                <span className="font-medium">{jd(Number(c.amount), locale, { decimals: 3 })}</span>
                              )}
                              {c.amount && c.occurred_at ? " · " : ""}
                              {c.occurred_at && (
                                <span>
                                  {tx("dated ", "بتاريخ ")}
                                  {dateTime(c.occurred_at, locale)}
                                </span>
                              )}
                            </p>
                          )}
                          <p className="font-mono text-xs text-ink-3">
                            {c.event_type} · {c.source_reference || c.external_id}
                            {c.reference_id ? ` · ${c.reference_id}` : ""}
                          </p>
                        </div>
                      </div>
                      {canManage && (
                        <div className="flex flex-wrap items-center gap-2">
                          {c.reason === "unmapped_store" && c.reference_id ? (
                            // "Handled" is not offered here: it would close the
                            // question without answering it, and the sales would
                            // stay out. Choosing a branch is the answer.
                            <Select
                              aria-label={tx("Link this store to a branch", "اربط هذا المتجر بفرع")}
                              className="min-w-[12rem]"
                              disabled={busy === c.id || branches.length === 0}
                              defaultValue=""
                              onChange={(e) => { if (e.target.value) void linkStore(c, e.target.value); }}>
                              <option value="" disabled>
                                {branches.length === 0
                                  ? tx("Add a branch first", "ضيف فرع أول")
                                  : tx("Link to a branch…", "اربطه بفرع…")}
                              </option>
                              {branches.map((b) => (
                                <option key={b.id} value={b.id}>{b.name}</option>
                              ))}
                            </Select>
                          ) : (
                          <Button size="sm" variant="secondary" disabled={busy === c.id}
                            onClick={() => void decide(c.id, "resolve")}>
                            <CheckCircle2 size={14} /> {tx("Handled", "عالجتها")}
                          </Button>
                          )}
                          <Button size="sm" variant="ghost" disabled={busy === c.id}
                            onClick={() => void decide(c.id, "dismiss")}>
                            <XCircle size={14} /> {tx("Ignore", "تجاهل")}
                          </Button>
                        </div>
                      )}
                    </Card>
                  );
                })}
              </div>
            )}
      </Section>

      {linked.length > 0 && (
        <Section
          title={tx("Linked as duplicates", "انربطت كتكرار")}
          subtitle={tx("Two systems reported the same sale. The first one counts; the second was linked, not added.",
            "نظامين سجّلوا نفس البيعة. الأولى بتنعدّ، والثانية انربطت وما انضافت.")}
        >
          <div className="space-y-2">
            {linked.map((c) => (
              <Card key={c.id} className="flex items-center justify-between gap-3 p-3 text-sm">
                <span className="flex items-center gap-2 text-ink-2">
                  <Link2 size={14} />
                  {c.display_name || c.provider_code} · <span className="font-mono text-xs">{c.external_id}</span>
                </span>
                <span className="text-xs text-ink-3">{timeAgo(c.created_at)}</span>
              </Card>
            ))}
          </div>
        </Section>
      )}

      <Section
        title={tx("Stock authority", "مرجع المخزون")}
        subtitle={tx("One system per branch owns the stock figures. Others are kept for comparison only.",
          "نظام واحد لكل فرع بيملك أرقام المخزون. الباقي محفوظ للمقارنة بس.")}
      >
        {authQ.isLoading ? <Skeleton className="h-16" />
          : authQ.error ? <ErrorBox error={authQ.error} />
            : authority.length === 0 ? (
              <Empty
                icon={<AlertTriangle size={22} />}
                title={tx("No branch has a chosen owner", "ما في فرع إله مرجع مختار")}
                body={tx("Every connected system writes stock, which is what one system needs. Choose an owner only if two systems report stock for the same branch.",
                  "كل نظام متصل بيكتب المخزون، وهذا المناسب لنظام واحد. اختار مرجع بس إذا نظامين بيسجّلوا مخزون لنفس الفرع.")}
              />
            ) : (
              <div className="space-y-2">
                {authority.map((a) => (
                  <Card key={a.branch_id} className="flex flex-wrap items-center justify-between gap-2 p-3 text-sm">
                    <span className="font-medium">{a.branch}</span>
                    <span className="flex items-center gap-2 text-ink-2">
                      <Badge tone="olive">{tx("Owner", "المرجع")}</Badge>
                      {a.display_name || a.provider_code}
                      {a.observed_rows > 0 && (
                        <span className="text-xs text-ink-3">
                          {tx(`${a.observed_rows} compared`, `${a.observed_rows} للمقارنة`)}
                        </span>
                      )}
                    </span>
                  </Card>
                ))}
              </div>
            )}
      </Section>
    </div>
  );
}
