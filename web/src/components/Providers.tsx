"use client";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { useState } from "react";
import { ApiError } from "@/lib/http";
import { I18nProvider } from "@/i18n";
import type { Locale } from "@/i18n/config";
import { Toaster } from "@/components/ui/toast";
import NavProgress from "@/components/NavProgress";

/** Asking again after the server gave up only doubles the wait before the person sees what happened. */
const retry = (failures: number, e: Error) => failures < 1 && !(e instanceof ApiError && e.status === 504);

export default function Providers({ locale, children }: { locale: Locale; children: React.ReactNode }) {
  const [qc] = useState(() => new QueryClient({ defaultOptions: { queries: { staleTime: 60_000, retry, refetchOnWindowFocus: false } } }));
  return (
    <I18nProvider locale={locale}>
      <QueryClientProvider client={qc}>
        <NavProgress />
        {children}
        <Toaster />
      </QueryClientProvider>
    </I18nProvider>
  );
}
