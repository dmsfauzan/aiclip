"use client";
import { FormEvent, useEffect, useState } from "react";
import { Save } from "lucide-react";
import { Button, Card, SectionTitle } from "@/components/ui";
import { useAppStore } from "@/stores/app-store";
import { engineFetch } from "@/lib/engine";

export default function ApplicationSettingsPage() {
  const engine = useAppStore((s) => s.engine);
  const token = useAppStore((s) => s.engineToken);
  const [defaultAspect, setDefaultAspect] = useState("9:16");
  const [whisperModel, setWhisperModel] = useState("small");
  const [targetDuration, setTargetDuration] = useState("30-60");
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (!token) return;
    engineFetch<{ items: Record<string, unknown> }>("/api/settings/preferences")
      .then(({ items }) => {
        if (typeof items.default_aspect === "string") setDefaultAspect(items.default_aspect);
        if (typeof items.whisper_model === "string") setWhisperModel(items.whisper_model);
        if (typeof items.target_duration === "string") setTargetDuration(items.target_duration);
      })
      .catch(() => undefined);
  }, [token]);

  async function save(key: string, value: unknown) {
    await engineFetch("/api/settings/preferences", { method: "PUT", body: JSON.stringify({ key, value }) });
  }

  async function onSubmit(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setMessage("");
    try {
      await save("default_aspect", defaultAspect);
      await save("whisper_model", whisperModel);
      await save("target_duration", targetDuration);
      setMessage("Preferensi aplikasi tersimpan di database lokal.");
    } catch (e) {
      setMessage(e instanceof Error ? e.message : "Gagal menyimpan preferensi.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <SectionTitle eyebrow="Configuration" title="Application Settings" description="Preferensi default untuk alur kerja lokal Anda." />
      <div className="grid gap-6 xl:grid-cols-[1.3fr_1fr]">
        <Card className="p-6">
          <form onSubmit={onSubmit} className="space-y-5">
            <div>
              <label className="mb-2 block text-sm font-medium" htmlFor="aspect">Rasio default Smart Crop</label>
              <select id="aspect" value={defaultAspect} onChange={(e) => setDefaultAspect(e.target.value)} className="w-full rounded-lg border border-border bg-background px-3 py-2 text-sm outline-none focus:border-primary">
                <option value="9:16">9:16 · TikTok / Reels / Shorts</option>
                <option value="1:1">1:1 · Square</option>
                <option value="16:9">16:9 · Landscape</option>
              </select>
            </div>
            <div>
              <label className="mb-2 block text-sm font-medium" htmlFor="whisper">Model Faster-Whisper default</label>
              <select id="whisper" value={whisperModel} onChange={(e) => setWhisperModel(e.target.value)} className="w-full rounded-lg border border-border bg-background px-3 py-2 text-sm outline-none focus:border-primary">
                {["tiny", "base", "small", "medium", "large-v3"].map((m) => <option key={m} value={m}>{m}</option>)}
              </select>
              <p className="mt-1 text-xs text-muted-foreground">Model diunduh otomatis saat transkripsi pertama (Phase 3).</p>
            </div>
            <div>
              <label className="mb-2 block text-sm font-medium" htmlFor="duration">Target durasi klip default</label>
              <select id="duration" value={targetDuration} onChange={(e) => setTargetDuration(e.target.value)} className="w-full rounded-lg border border-border bg-background px-3 py-2 text-sm outline-none focus:border-primary">
                <option value="15-30">15–30 detik</option>
                <option value="30-60">30–60 detik</option>
                <option value="60-90">60–90 detik</option>
              </select>
            </div>
            <div className="border-t border-border pt-5">
              <Button type="submit" disabled={busy || !engine}><Save size={15} className="mr-2" />{busy ? "Menyimpan..." : "Simpan Preferensi"}</Button>
              {message && <p className="mt-3 text-xs text-muted-foreground">{message}</p>}
            </div>
          </form>
        </Card>
        <Card className="p-6">
          <h2 className="font-semibold">Local Engine</h2>
          <p className="mb-4 mt-1 text-sm text-muted-foreground">Informasi runtime.</p>
          <dl className="space-y-3 text-sm">
            <Info label="Status" value={engine ? "Terhubung" : "Offline"} />
            <Info label="Versi" value={engine?.engine.version ?? "—"} />
            <Info label="Alamat" value={engine ? `${engine.engine.host}:${engine.engine.port}` : "—"} />
            <Info label="Database" value={engine ? `${engine.engine.db.status} · ${engine.engine.db.tables} tabel` : "—"} />
            <Info label="FFmpeg" value={engine?.tools.ffmpeg.available ? engine.tools.ffmpeg.version ?? "Tersedia" : "Belum terpasang"} />
          </dl>
        </Card>
      </div>
    </>
  );
}

function Info({ label, value }: { label: string; value: string }) {
  return (
    <div className="flex items-start justify-between gap-4 border-b border-border pb-2 last:border-0">
      <dt className="shrink-0 text-muted-foreground">{label}</dt>
      <dd className="text-right font-medium break-words">{value}</dd>
    </div>
  );
}
