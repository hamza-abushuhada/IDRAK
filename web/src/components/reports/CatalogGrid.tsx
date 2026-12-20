"use client";
import {
  LayoutDashboard, PackageSearch, PiggyBank, Share2, Siren, Store, TrendingUp, Truck,
  UserCheck, Users, type LucideIcon,
} from "lucide-react";
import { useLocale, useTx } from "@/i18n";
import { Button, Card, Skeleton } from "@/components/ui";
import type { ReportCard } from "./types";

// The centre's front page. It carries no figures at all — a card is a name, a
// sentence and a way in — so arriving at the centre runs no analytics, and the
// only report anyone waits for is the one they chose to open.

const ICONS: Record<string, LucideIcon> = {
  LayoutDashboard, TrendingUp, PiggyBank, PackageSearch, Users, Store, UserCheck, Truck, Siren, Share2,
};

export default function CatalogGrid({ reports, onOpen }: {
  reports: ReportCard[];
  onOpen: (id: string) => void;
}) {
  const tx = useTx();
  const locale = useLocale();
  return (
    <div data-basira="report-catalog" className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
      {reports.map((r) => {
        const Icon = ICONS[r.icon] || LayoutDashboard;
        return (
          <Card key={r.id} data-basira={`report-card-${r.id}`}
            className="group flex flex-col p-5 transition hover:border-sand-2">
            <span className="grid size-10 place-items-center rounded-xl bg-terra-soft text-terra-2">
              <Icon size={19} />
            </span>
            <h3 className="mt-3.5 font-serif text-[17px] text-ink">
              {locale === "ar" ? r.title.ar : r.title.en}
            </h3>
            <p className="mt-1.5 flex-1 text-[13px] leading-relaxed text-ink-2">
              {locale === "ar" ? r.blurb.ar : r.blurb.en}
            </p>
            {!r.period_scoped && (
              <p className="mt-2 text-[11.5px] text-ink-3">
                {tx("A snapshot of right now", "لقطة للوضع الحالي")}
              </p>
            )}
            <div className="mt-4">
              <Button size="sm" variant="secondary" onClick={() => onOpen(r.id)}
                className="w-full justify-center group-hover:border-terra/40 group-hover:text-terra">
                {tx("Open report", "افتح التقرير")}
              </Button>
            </div>
          </Card>
        );
      })}
    </div>
  );
}

export function CatalogSkeleton() {
  return (
    <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
      {Array.from({ length: 6 }).map((_, i) => (
        <Card key={i} className="p-5">
          <Skeleton className="size-10 rounded-xl" />
          <Skeleton className="mt-4 h-5 w-40" />
          <Skeleton className="mt-3 h-4 w-full" />
          <Skeleton className="mt-1.5 h-4 w-3/4" />
          <Skeleton className="mt-5 h-8 w-full" />
        </Card>
      ))}
    </div>
  );
}
