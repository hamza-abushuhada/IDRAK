"use client";
import { createContext, useContext, useMemo } from "react";
import type { Locale } from "./config";

const LocaleCtx = createContext<Locale>("ar");

export function I18nProvider({ locale, children }: { locale: Locale; children: React.ReactNode }) {
  return <LocaleCtx.Provider value={locale}>{children}</LocaleCtx.Provider>;
}

export const useLocale = () => useContext(LocaleCtx);

export function useTx() {
  const locale = useLocale();
  return useMemo(() => {
    return Object.assign((en: string, ar: string) => (locale === "ar" ? ar : en), { locale, isAr: locale === "ar" });
  }, [locale]);
}
