"use client";
import clsx from "clsx";
import * as Dialog from "@radix-ui/react-dialog";
import { X } from "lucide-react";
import { useTx } from "@/i18n";

export function Modal({ open, onOpenChange, title, action, children, footer, className, bodyClass }: {
  open: boolean; onOpenChange: (o: boolean) => void; title: React.ReactNode; action?: React.ReactNode;
  children: React.ReactNode; footer?: React.ReactNode; className?: string; bodyClass?: string;
}) {
  const tx = useTx();
  return (
    <Dialog.Root open={open} onOpenChange={onOpenChange}>
      <Dialog.Portal>
        <Dialog.Overlay className="idrak-fade fixed inset-0 z-50 bg-ink/30" />
        <Dialog.Content aria-describedby={undefined}
          className="pointer-events-none fixed inset-0 z-50 flex items-end justify-center outline-none sm:items-center sm:p-6">
          <div className={clsx("idrak-pop pointer-events-auto flex max-h-[88dvh] w-full max-w-[460px] flex-col overflow-hidden rounded-t-3xl border border-line bg-paper shadow-[var(--shadow-lift)] sm:rounded-3xl", className)}>
            <div className="flex shrink-0 items-center gap-2 px-5 pb-3 pt-4">
              <Dialog.Title className="min-w-0 flex-1 truncate font-serif text-[19px] text-ink">{title}</Dialog.Title>
              {action}
              <Dialog.Close className="grid size-8 shrink-0 place-items-center rounded-full text-ink-3 hover:bg-sand hover:text-ink" aria-label={tx("Close", "إغلاق")}>
                <X size={18} />
              </Dialog.Close>
            </div>
            <div className={clsx("min-h-0 flex-1 overflow-y-auto px-5 pb-5", bodyClass)}>{children}</div>
            {footer && <div className="shrink-0 border-t border-line px-5 py-3">{footer}</div>}
          </div>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
