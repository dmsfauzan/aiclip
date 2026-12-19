"use client";
import { useEffect } from "react";
import { useAppStore } from "@/stores/app-store";

export function EngineProvider({ children }: { children: React.ReactNode }) {
  const setToken = useAppStore((s) => s.setToken);
  const refresh = useAppStore((s) => s.refresh);

  useEffect(() => {
    let cancelled = false;
    async function bootstrap() {
      try {
        const response = await fetch("/api/engine-config", { cache: "no-store" });
        const config = (await response.json()) as { token?: string };
        if (cancelled) return;
        if (config.token) setToken(config.token);
      } catch {
        // token tidak tersedia: refresh akan menampilkan status engine offline
      }
      if (!cancelled) refresh().catch(() => undefined);
    }
    bootstrap();
    const timer = window.setInterval(() => refresh().catch(() => undefined), 15000);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, [refresh, setToken]);

  return children;
}
