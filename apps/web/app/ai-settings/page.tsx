"use client";
import { FormEvent, useEffect, useState } from "react";
import { CheckCircle2, Loader2, PlugZap, RefreshCw, Save, XCircle } from "lucide-react";
import { Badge, Button, Card, Input, SectionTitle } from "@/components/ui";
import { getAISettings, getAIProviders, getProviderModels, saveAISettings, testAISettings } from "@/lib/engine";
import type { AISettings } from "@/lib/types";
import { useAppStore } from "@/stores/app-store";

const DEFAULTS = {
  ollama: { base_url: "http://127.0.0.1:11434", model: "qwen2.5:7b" },
  "9router": { base_url: "http://127.0.0.1:20128/v1", model: "" },
} as const;

export default function AISettingsPage() {
  const token = useAppStore((s) => s.engineToken);
  const [settings, setSettings] = useState<AISettings | null>(null);
  const [provider, setProvider] = useState<"ollama" | "9router">("ollama");
  const [model, setModel] = useState("");
  const [providerModels, setProviderModels] = useState<Array<{ id: string; label: string }>>([]);
  const [modelsBusy, setModelsBusy] = useState(false);
  const [modelsMessage, setModelsMessage] = useState("");
  const [fallbackInfo, setFallbackInfo] = useState<{ enabled: boolean; provider: string; model: string } | null>(null);
  const [baseUrl, setBaseUrl] = useState("");
  const [apiKey, setApiKey] = useState("");
  const [temperature, setTemperature] = useState(0.4);
  const [maxTokens, setMaxTokens] = useState<string>("1024");
  const [status, setStatus] = useState<{ ok: boolean; text: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    if (!token) return;
    getAISettings()
      .then((data) => {
        setSettings(data);
        applyToForm(data);
      })
      .catch((e) => setError(e instanceof Error ? e.message : "Gagal memuat pengaturan AI."));
  }, [token]);

  useEffect(() => {
    if (!token) return;
    getAIProviders().then((data) => setFallbackInfo(data.fallback)).catch(() => undefined);
  }, [token]);

  async function loadModels() {
    setModelsBusy(true); setModelsMessage("");
    try {
      const data = await getProviderModels(provider, { base_url: baseUrl || undefined, api_key: apiKey.trim() || undefined });
      setProviderModels(data.models);
      setModelsMessage(`${data.count} model ditemukan dari ${provider === "ollama" ? "Ollama" : "9Router"}.${data.count === 0 ? " Pastikan provider berjalan / API key valid." : ""}`);
    } catch (e) {
      setProviderModels([]);
      setModelsMessage(e instanceof Error ? e.message : "Gagal mengambil daftar model.");
    } finally { setModelsBusy(false); }
  }

  function applyToForm(data: AISettings) {
    setProvider(data.provider);
    setModel(data.model);
    setBaseUrl(data.base_url);
    setTemperature(data.temperature);
    setMaxTokens(data.max_tokens != null ? String(data.max_tokens) : "");
    setApiKey("");
  }

  function changeProvider(next: "ollama" | "9router") {
    setProvider(next);
    setBaseUrl(DEFAULTS[next].base_url);
    setModel(DEFAULTS[next].model);
    setStatus(null);
  }

  function payload() {
    return {
      provider,
      model,
      base_url: baseUrl,
      api_key: apiKey.trim() ? apiKey.trim() : undefined,
      temperature: Number(temperature),
      max_tokens: maxTokens.trim() ? Number(maxTokens) : null,
    };
  }

  const trimmedKey = apiKey.trim();
  const dirtyForm = !!settings && (
    provider !== settings.provider || model !== settings.model || baseUrl !== settings.base_url
    || Number(temperature) !== Number(settings.temperature)
    || (maxTokens.trim() ? Number(maxTokens) : null) !== settings.max_tokens
    || trimmedKey.length > 0
  );

  async function onTest() {
    setBusy(true);
    setStatus(null);
    setError("");
    try {
      const result = await testAISettings(payload() as Record<string, unknown>);
      if (result.available) {
        // Test sukses: simpan pengaturan (termasuk API key yang baru diketik) agar status "Tersimpan" konsisten.
        const saved = await saveAISettings(payload() as Record<string, unknown>);
        setSettings(saved);
        applyToForm(saved);
        setStatus({ ok: true, text: `${result.message}${result.latency_ms ? ` (${result.latency_ms} ms)` : ""} · Pengaturan & API key tersimpan lokal.` });
      } else {
        setStatus({ ok: false, text: `${result.message} — pengaturan belum disimpan.` });
      }
    } catch (e) {
      setStatus({ ok: false, text: e instanceof Error ? e.message : "Test koneksi gagal." });
    } finally {
      setBusy(false);
    }
  }

  async function onSave(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError("");
    try {
      const saved = await saveAISettings(payload() as Record<string, unknown>);
      setSettings(saved);
      applyToForm(saved);
      setStatus({ ok: true, text: "Pengaturan AI tersimpan secara lokal. API key dienkripsi dan tidak ditampilkan kembali." });
    } catch (e) {
      setError(e instanceof Error ? e.message : "Gagal menyimpan pengaturan AI.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <SectionTitle eyebrow="Configuration" title="AI Settings" description="Pilih provider AI untuk analisis transkrip. Transkripsi selalu berjalan lokal dengan Faster-Whisper (Phase 3)." />
      {error && <Card className="mb-4 border-red-500/30 bg-red-500/5 p-4 text-sm text-red-300">{error}</Card>}
      {!settings && !error && <Card className="p-5 text-sm text-muted-foreground">{token ? "Memuat pengaturan..." : "Menunggu koneksi Local Engine..."}</Card>}
      {settings && (
        <form onSubmit={onSave} className="grid gap-6 xl:grid-cols-[1.4fr_1fr]">
          <Card className="space-y-5 p-6">
            <div>
              <label className="mb-2 block text-sm font-medium">Provider</label>
              <div className="grid gap-3 sm:grid-cols-2">
                {(["ollama", "9router"] as const).map((item) => (
                  <button type="button" key={item} onClick={() => changeProvider(item)} className={`rounded-xl border p-4 text-left transition ${provider === item ? "border-primary bg-primary/10" : "border-border hover:bg-muted"}`}>
                    <p className="font-medium">{item === "ollama" ? "Local LLM (Ollama)" : "9Router (OpenAI-compatible)"}</p>
                    <p className="mt-1 text-xs text-muted-foreground">{item === "ollama" ? "Berjalan penuh di komputer ini." : "Opsional. Mendukung banyak model via 9Router lokal."}</p>
                  </button>
                ))}
              </div>
            </div>
            <div>
              <label className="mb-2 block text-sm font-medium" htmlFor="model">Model ID</label>
              <Input id="model" value={model} onChange={(e) => setModel(e.target.value)} placeholder={provider === "ollama" ? "qwen2.5:7b" : "contoh: gpt-4o-mini"} />
              <div className="mt-2 flex flex-wrap items-center gap-2">
                <Button type="button" variant="outline" className="px-2.5 py-1.5 text-xs" onClick={loadModels} disabled={modelsBusy}>{modelsBusy ? <Loader2 size={13} className="mr-1.5 animate-spin" /> : <RefreshCw size={13} className="mr-1.5" />}Muat Daftar Model</Button>
                {providerModels.length > 0 && (
                  <select aria-label="Pilih model dari provider" value={providerModels.some((m) => m.id === model) ? model : ""} onChange={(e) => { if (e.target.value) setModel(e.target.value); }} className="select max-w-[320px] py-1.5 text-xs">
                    <option value="">— pilih dari {providerModels.length} model —</option>
                    {providerModels.map((m) => <option key={m.id} value={m.id}>{m.label}</option>)}
                  </select>
                )}
                {modelsMessage && <span className="text-xs text-muted-foreground">{modelsMessage}</span>}
              </div>
              <p className="mt-1 text-xs text-muted-foreground">Dapat diubah bebas sesuai model yang tersedia di provider, atau klik Muat Daftar Model untuk mengambil daftar langsung dari provider.</p>
            </div>
            <div>
              <label className="mb-2 block text-sm font-medium" htmlFor="baseUrl">Base URL</label>
              <Input id="baseUrl" value={baseUrl} onChange={(e) => setBaseUrl(e.target.value)} placeholder={DEFAULTS[provider].base_url} />
              {provider === "9router" && <p className="mt-1 text-xs text-muted-foreground">Default: http://127.0.0.1:20128/v1</p>}
            </div>
            {provider === "9router" && (
              <div>
                <label className="mb-2 block text-sm font-medium" htmlFor="apiKey">API Key</label>
                <Input id="apiKey" type="password" autoComplete="off" value={apiKey} onChange={(e) => setApiKey(e.target.value)} placeholder={settings.api_key_configured ? `Tersimpan: ${settings.api_key_hint ?? "••••"}` : "Masukkan API key 9Router"} />
                <p className="mt-1 text-xs text-muted-foreground">Dienkripsi dengan Fernet dan disimpan lokal. Kosongkan untuk mempertahankan key yang sudah ada. {settings.api_key_from_env && "Saat ini memakai nilai dari environment."}</p>
              </div>
            )}
            <div className="grid gap-4 sm:grid-cols-2">
              <div>
                <label className="mb-2 block text-sm font-medium" htmlFor="temperature">Temperature ({Number(temperature).toFixed(1)})</label>
                <input id="temperature" type="range" min={0} max={1.5} step={0.1} value={temperature} onChange={(e) => setTemperature(Number(e.target.value))} className="w-full accent-[hsl(var(--primary))]" />
              </div>
              <div>
                <label className="mb-2 block text-sm font-medium" htmlFor="maxTokens">Batas token (opsional)</label>
                <Input id="maxTokens" type="number" min={1} value={maxTokens} onChange={(e) => setMaxTokens(e.target.value)} placeholder="1024" />
              </div>
            </div>
            {dirtyForm && !busy && (
              <p className="flex items-center gap-2 rounded-lg border border-amber-500/30 bg-amber-500/10 p-2.5 text-xs text-amber-300">
                <XCircle size={14} className="shrink-0" /> Ada perubahan belum disimpan. Klik <strong>Simpan Pengaturan</strong> atau <strong>Test Connection</strong> (jika koneksi berhasil, pengaturan otomatis disimpan).
              </p>
            )}
            <div className="flex flex-wrap gap-3 border-t border-border pt-5">
              <Button type="submit" disabled={busy}><Save size={15} className="mr-2" /> Simpan Pengaturan</Button>
              <Button type="button" variant="outline" onClick={onTest} disabled={busy}><PlugZap size={15} className="mr-2" /> Test Connection</Button>
            </div>
            {status && (
              <div className={`flex items-center gap-2 rounded-lg border p-3 text-sm ${status.ok ? "border-emerald-500/30 bg-emerald-500/10 text-emerald-300" : "border-amber-500/30 bg-amber-500/10 text-amber-300"}`}>
                {status.ok ? <CheckCircle2 size={16} /> : <XCircle size={16} />}
                {status.text}
              </div>
            )}
          </Card>
          <div className="space-y-6">
            <Card className="p-6">
              <h2 className="font-semibold">Status koneksi</h2>
              <p className="mb-4 mt-1 text-sm text-muted-foreground">Ditampilkan pada dashboard.</p>
              <div className="space-y-3 text-sm">
                <Row label="Provider aktif" value={provider === "ollama" ? "Ollama" : "9Router"} />
                <Row
                  label="API key"
                  value={provider === "ollama"
                    ? "Tidak diperlukan"
                    : trimmedKey.length > 0
                      ? "Belum disimpan — klik Simpan/Test"
                      : settings.api_key_configured
                        ? `Tersimpan (${settings.api_key_hint ?? "••••"})`
                        : "Belum diatur"}
                />
                <Row label="Status" value={status ? (status.ok ? "Terhubung" : "Tidak tersedia") : "Belum dites"} />
                <Row label="Tersimpan" value={dirtyForm ? "Ada perubahan belum disimpan" : "Ya, sesuai form"} />
              </div>
            </Card>
            <Card className="p-6 text-sm leading-6 text-muted-foreground">
              <Badge tone="accent">Catatan keamanan</Badge>
              <p className="mt-3">API key tidak pernah dikembalikan dalam bentuk penuh oleh Local Engine. Permintaan ke provider dilakukan dari backend lokal, bukan dari browser.</p>
              {fallbackInfo && <p className="mt-3 border-t border-border pt-3 text-xs">Fallback provider: <strong>{fallbackInfo.enabled ? `aktif → ${fallbackInfo.provider} (${fallbackInfo.model})` : "nonaktif"}</strong>. Atur lewat <code>AI_FALLBACK_ENABLED=true</code> dan <code>AI_FALLBACK_PROVIDER=ollama</code> di <code>.env</code>; fallback hanya dipakai sebelum job deteksi dimulai.</p>}
            </Card>
          </div>
        </form>
      )}
    </>
  );
}

function Row({ label, value }: { label: string; value: string }) {
  return (
    <div className="flex items-center justify-between border-b border-border pb-2 last:border-0">
      <span className="text-muted-foreground">{label}</span>
      <span className="font-medium">{value}</span>
    </div>
  );
}
