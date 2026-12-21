"use client";
import { useEffect, useRef, useState } from "react";
import { Loader2, XCircle, CheckCircle2 } from "lucide-react";
import { useTx } from "@/i18n";
import { api, ApiError, getOrgId } from "@/lib/api";
import { useRouter } from "@/lib/router";
import { useSession } from "@/components/app/session";
import { Button, Card } from "@/components/ui";
import { friendlyError } from "@/components/app/connect/model";
import { setFlash, takePending, type Pending } from "@/components/app/connect/pending";

type View = { kind: "working" } | { kind: "denied" } | { kind: "error"; message: string };

// The store sends the owner back here with ?success=0|1&user_id=<our signed intent>.
// The key itself never comes through the browser: WooCommerce posts it server to
// server to the API callback. This page only confirms the approval and asks the
// server to finish, which re-verifies the intent against this user and business.
export default function WooCommerceCallbackPage() {
  const tx = useTx();
  const router = useRouter();
  const { session, loading } = useSession();
  const [view, setView] = useState<View>({ kind: "working" });
  const captured = useRef<{ token: string; denied: boolean; pending: Pending | null } | null>(null);
  const started = useRef(false);
  const home = `/${tx.locale}/app/integrations`;

  useEffect(() => {
    if (captured.current) return;
    const q = new URLSearchParams(window.location.search);
    const token = q.get("user_id") || "";
    const denied = q.get("success") === "0";
    window.history.replaceState(null, "", window.location.pathname);
    captured.current = { token, denied, pending: takePending("woocommerce") };
  }, []);

  useEffect(() => {
    if (loading || !session || started.current || !captured.current) return;
    started.current = true;
    const { token, denied, pending } = captured.current;
    const restart = tx("Start again from “Connect a new system”.", "ابدأ من جديد من «ربط نظام جديد».");
    if (!pending || !token || pending.intent !== token) {
      setView({ kind: "error", message: tx("This return doesn't match a request started in this window, or it expired. ", "هذه العودة لا تطابق طلبًا بدأ من هذه النافذة، أو انتهت صلاحيته. ") + restart });
      return;
    }
    if (pending.org !== getOrgId() || pending.user !== session.user.id) {
      setView({ kind: "error", message: tx("You switched business or account while connecting. ", "تم تغيير المؤسسة أو الحساب أثناء الربط. ") + restart });
      return;
    }
    if (denied) { setView({ kind: "denied" }); return; }
    void (async () => {
      try {
        const r = await api<{ name: string; automatic_updates: boolean }>("/integrations/woocommerce/connect",
          { method: "POST", json: { intent: pending.intent } });
        setFlash({ name: r.name, ok: r.automatic_updates });
        router.replace(home);
      } catch (e) {
        const status = e instanceof ApiError ? e.status : undefined;
        setView({ kind: "error", message: status === 409
          ? tx("This store can't be linked here (already linked to another business, a different currency, or the approval expired). ", "لا يمكن ربط هذا المتجر هنا (مرتبط بمؤسسة أخرى، أو بعملة مختلفة، أو انتهت صلاحية الموافقة). ") + restart
          : friendlyError(status, tx.isAr) });
      }
    })();
  }, [loading, session, tx, router, home]);

  return (
    <div className="mx-auto max-w-lg py-10">
      <Card className="p-6 text-center">
        {view.kind === "working" && (
          <div role="status">
            <Loader2 size={30} className="mx-auto animate-spin text-terra" />
            <h1 className="mt-4 font-serif text-[20px] text-ink">{tx("Connecting your store…", "جارٍ ربط متجرك…")}</h1>
          </div>
        )}
        {view.kind === "denied" && (
          <div role="alert">
            <CheckCircle2 size={30} className="mx-auto text-ink-3" />
            <h1 className="mt-4 font-serif text-[20px] text-ink">{tx("Connection cancelled", "تم إلغاء الربط")}</h1>
            <p className="mt-2 text-[13.5px] text-ink-3">{tx("Nothing was connected and no data was shared.", "لم يتم أي ربط ولم تُشارك أي بيانات.")}</p>
            <Button className="mt-5" onClick={() => router.replace(home)}>{tx("Back to IDRAK Connect", "العودة إلى IDRAK Connect")}</Button>
          </div>
        )}
        {view.kind === "error" && (
          <div role="alert">
            <XCircle size={30} className="mx-auto text-danger" />
            <h1 className="mt-4 font-serif text-[20px] text-ink">{tx("We couldn't connect your store", "تعذّر ربط متجرك")}</h1>
            <p className="mt-2 text-[13.5px] text-ink-3">{view.message}</p>
            <Button className="mt-5" onClick={() => router.replace(home)}>{tx("Back to IDRAK Connect", "العودة إلى IDRAK Connect")}</Button>
          </div>
        )}
      </Card>
    </div>
  );
}
