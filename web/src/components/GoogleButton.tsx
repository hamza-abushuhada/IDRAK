"use client";
import { useState } from "react";
import { Loader2 } from "lucide-react";
import { useLocale, useTx } from "@/i18n";
import { supabase } from "@/lib/supabase";
import { localPath } from "@/lib/invite";
import { toast } from "@/components/ui/toast";

export default function GoogleButton({ next }: { next?: string }) {
  const tx = useTx();
  const locale = useLocale();
  const [loading, setLoading] = useState(false);
  async function go() {
    setLoading(true);
    const target = localPath(next) || `/${locale}/app`;
    const { error } = await supabase().auth.signInWithOAuth({
      provider: "google",
      options: { redirectTo: `${window.location.origin}${target}`, queryParams: { prompt: "select_account" } },
    });
    if (error) {
      setLoading(false);
      toast(tx("Google sign-in isn't available yet", "الدخول بجوجل مش مفعّل لسا"), error.message, "error");
    }
  }
  return (
    <button type="button" onClick={go} disabled={loading}
      className="flex h-12 w-full items-center justify-center gap-3 rounded-full border border-line bg-[#FFFCF7] text-[15px] font-medium text-ink transition hover:border-sand-2 hover:bg-sand disabled:opacity-70">
      {loading ? <Loader2 size={18} className="animate-spin text-ink-3" /> : (
        <svg width="18" height="18" viewBox="0 0 48 48" aria-hidden>
          <path fill="#FFC107" d="M43.6 20.5H42V20H24v8h11.3C33.7 32.7 29.2 36 24 36c-6.6 0-12-5.4-12-12s5.4-12 12-12c3.1 0 5.9 1.2 8 3.1l5.7-5.7C34.1 6.1 29.3 4 24 4 12.9 4 4 12.9 4 24s8.9 20 20 20 20-8.9 20-20c0-1.3-.1-2.4-.4-3.5z" />
          <path fill="#FF3D00" d="M6.3 14.7l6.6 4.8C14.7 15.1 19 12 24 12c3.1 0 5.9 1.2 8 3.1l5.7-5.7C34.1 6.1 29.3 4 24 4 16.3 4 9.7 8.3 6.3 14.7z" />
          <path fill="#4CAF50" d="M24 44c5.2 0 9.9-2 13.4-5.2l-6.2-5.2C29.2 35.1 26.7 36 24 36c-5.2 0-9.6-3.3-11.3-8l-6.5 5C9.5 39.6 16.2 44 24 44z" />
          <path fill="#1976D2" d="M43.6 20.5H42V20H24v8h11.3c-.8 2.2-2.2 4.2-4.1 5.6l6.2 5.2C37 39.2 44 34 44 24c0-1.3-.1-2.4-.4-3.5z" />
        </svg>
      )}
      {tx("Continue with Google", "المتابعة بحساب جوجل")}
    </button>
  );
}

export function OrDivider() {
  const tx = useTx();
  return (
    <div className="my-6 flex items-center gap-3 text-[12px] uppercase tracking-[.14em] text-ink-3">
      <span className="h-px flex-1 bg-line" />{tx("or", "أو")}<span className="h-px flex-1 bg-line" />
    </div>
  );
}
