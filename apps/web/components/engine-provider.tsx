"use client";
import { useEffect } from "react";
import { useAppStore } from "@/stores/app-store";
import { connectEngineSocket } from "@/lib/ws";
import { toast } from "@/stores/toast-store";
import { notifyTerminalJob } from "@/lib/notify";
import { engineFetch } from "@/lib/engine";

const TERMINAL = new Set(["completed", "failed", "cancelled"]);
const TYPE_LABEL: Record<string, string> = { render: "Render", transcription: "Transkripsi", clip_detection: "Deteksi klip", video_import: "Import video", model_download: "Unduh model" };

export function EngineProvider({ children }: { children: React.ReactNode }) {
  const setToken = useAppStore((s) => s.setToken);
  const refresh = useAppStore((s) => s.refresh);
  const setWsStatus = useAppStore((s) => s.setWsStatus);
  const applyJobEvent = useAppStore((s) => s.applyJobEvent);
  const setPrefs = useAppStore((s) => s.setPrefs);
  const setTheme = useAppStore((s) => s.setTheme);

  useEffect(() => {
    let saved: string | null = null;
    try { saved = window.localStorage.getItem("clipforge:theme"); } catch { /* ignore */ }
    const initial = saved === "light" ? "light" : "dark";
    document.documentElement.classList.toggle("dark", initial === "dark");
    useAppStore.setState({ theme: initial });
  }, [setTheme]);

  useEffect(() => {
    let cancelled = false;
    let disconnect: (() => void) | undefined;

    async function bootstrap() {
      let token = "";
      let engineUrl = "http://127.0.0.1:8787";
      try {
        const response = await fetch("/api/engine-config", { cache: "no-store" });
        const config = (await response.json()) as { token?: string; engineUrl?: string };
        if (cancelled) return;
        token = config.token ?? "";
        engineUrl = config.engineUrl || engineUrl;
        if (token) setToken(token);
      } catch {
        // token tidak tersedia: status engine akan tampil offline
      }
      refresh().catch(() => undefined);
      if (!token || cancelled) return;
      try {
        const prefs = await engineFetch<{ items: Record<string, unknown> }>("/api/settings/preferences");
        if (!cancelled) setPrefs(prefs.items);
      } catch { /* preferensi opsional */ }

      disconnect = connectEngineSocket({
        engineUrl,
        token,
        onStatus: (status) => { if (!cancelled) setWsStatus(status); },
        onEvent: (event) => {
          if (event.type !== "job.created" && event.type !== "job.updated") return;
          const job = event.payload as { id?: string; type?: string; status?: string; message?: string; result?: any; progress?: number };
          if (!job?.id || !job.type || !job.status) return;
          applyJobEvent({ id: job.id, type: job.type, status: job.status, progress: Number(job.progress ?? 0), message: job.message ?? "", result: job.result, error: null });
          if (!TERMINAL.has(job.status)) return;
          // Transkripsi & deteksi sudah menampilkan notifikasi di halamannya sendiri; di sini fokus ke job latar.
          if (job.type === "transcription" || job.type === "clip_detection") return;
          const label = TYPE_LABEL[job.type] ?? "Job";
          const ok = job.status === "completed";
          const title = `${label} ${ok ? "selesai" : job.status === "failed" ? "gagal" : "dibatalkan"}`;
          const body = job.type === "render" && job.result?.output?.filename ? `${label} selesai: ${job.result.output.filename}` : (job.message || title);
          toast(body, ok ? "success" : job.status === "failed" ? "error" : "info");
          const state = useAppStore.getState();
          notifyTerminalJob(title, body, { notifications_enabled: Boolean(state.prefs.notifications_enabled), notification_sound: Boolean(state.prefs.notification_sound) });
        },
      });
    }
    bootstrap();
    const timer = window.setInterval(() => { refresh().catch(() => undefined); }, 15000);
    return () => { cancelled = true; disconnect?.(); window.clearInterval(timer); };
  }, [refresh, setToken, setWsStatus, applyJobEvent, setPrefs]);

  return children;
}
