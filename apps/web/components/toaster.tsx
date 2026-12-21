"use client";
import { CheckCircle2, CircleAlert, Info, X } from "lucide-react";
import { useToastStore } from "@/stores/toast-store";
import { cn } from "@/lib/utils";

export function Toaster() {
  const toasts = useToastStore((s) => s.toasts);
  const dismiss = useToastStore((s) => s.dismiss);
  return (
    <div className="pointer-events-none fixed bottom-5 right-5 z-[100] flex w-[min(380px,calc(100vw-2.5rem))] flex-col gap-2">
      {toasts.map((item) => (
        <div key={item.id} className={cn("pointer-events-auto flex items-start gap-2.5 rounded-xl border p-3 text-sm shadow-2xl backdrop-blur", item.tone === "success" && "border-emerald-500/40 bg-emerald-950/90 text-emerald-200", item.tone === "error" && "border-red-500/40 bg-red-950/90 text-red-200", item.tone === "info" && "border-border bg-card/95 text-foreground")}>
          {item.tone === "success" ? <CheckCircle2 size={16} className="mt-0.5 shrink-0" /> : item.tone === "error" ? <CircleAlert size={16} className="mt-0.5 shrink-0" /> : <Info size={16} className="mt-0.5 shrink-0" />}
          <span className="flex-1 break-words leading-5">{item.message}</span>
          <button type="button" onClick={() => dismiss(item.id)} className="shrink-0 opacity-70 transition hover:opacity-100" aria-label="Tutup notifikasi"><X size={14} /></button>
        </div>
      ))}
    </div>
  );
}
