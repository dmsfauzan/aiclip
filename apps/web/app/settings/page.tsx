"use client";
import { FormEvent, useCallback, useEffect, useState } from "react";
import {
  Bell, CheckCircle2, CircleAlert, Database, Download, HardDrive, KeyRound, Loader2, RefreshCw, RotateCcw, Save, ShieldCheck, Terminal, Trash2,
} from "lucide-react";
import { Badge, Button, Card, SectionTitle } from "@/components/ui";
import { cn } from "@/lib/utils";
import { useAppStore } from "@/stores/app-store";
import {
  cleanupStorage, createBackup, deleteBackup, deleteWhisperModel, downloadWhisperModel, engineFetch, getBackups, getJob, getLogTail,
  getStorageSummary, getWhisperModels, restoreBackup, rotateEngineToken, savePreference, BackupInfo, WhisperModelInfo,
} from "@/lib/engine";

function formatBytes(bytes?: number | null) {
  if (bytes == null) return "—";
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  if (bytes < 1024 ** 3) return `${(bytes / 1024 / 1024).toFixed(1)} MB`;
  return `${(bytes / 1024 ** 3).toFixed(2)} GB`;
}
function msg(error: unknown, fallback: string) { return error instanceof Error ? error.message : fallback; }

export default function ApplicationSettingsPage() {
  const engine = useAppStore((s) => s.engine);
  const token = useAppStore((s) => s.engineToken);
  const prefs = useAppStore((s) => s.prefs);
  const setPrefs = useAppStore((s) => s.setPrefs);
  const setToken = useAppStore((s) => s.setToken);

  // ---- preferensi default
  const [defaultAspect, setDefaultAspect] = useState("9:16");
  const [whisperModel, setWhisperModel] = useState("small");
  const [targetDuration, setTargetDuration] = useState("30-60");
  const [namingPattern, setNamingPattern] = useState("{title}-{preset}");
  const [prefMessage, setPrefMessage] = useState("");
  const [prefBusy, setPrefBusy] = useState(false);

  // ---- notifikasi
  const [notifEnabled, setNotifEnabled] = useState(false);
  const [notifSound, setNotifSound] = useState(true);
  const [permission, setPermission] = useState<string>("default");

  // ---- storage & model
  const [summary, setSummary] = useState<any>(null);
  const [models, setModels] = useState<WhisperModelInfo[]>([]);
  const [storageBusy, setStorageBusy] = useState("");
  const [modelBusy, setModelBusy] = useState<string>("");

  // ---- backup
  const [backups, setBackups] = useState<BackupInfo[]>([]);
  const [backupBusy, setBackupBusy] = useState("");

  // ---- log
  const [logLines, setLogLines] = useState<string[]>([]);
  const [logBusy, setLogBusy] = useState(false);

  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");

  const loadStorage = useCallback(async () => {
    if (!token) return;
    try {
      const [sum, modelData, backupData] = await Promise.all([getStorageSummary(), getWhisperModels(), getBackups()]);
      setSummary(sum); setModels(modelData.items); setBackups(backupData.items);
    } catch (e) { setError(msg(e, "Gagal memuat ringkasan storage.")); }
  }, [token]);

  useEffect(() => {
    if (!token) return;
    engineFetch<{ items: Record<string, unknown> }>("/api/settings/preferences").then(({ items }) => {
      if (typeof items.default_aspect === "string") setDefaultAspect(items.default_aspect);
      if (typeof items.whisper_model === "string") setWhisperModel(items.whisper_model);
      if (typeof items.target_duration === "string") setTargetDuration(items.target_duration);
      if (typeof items.render_naming_pattern === "string") setNamingPattern(items.render_naming_pattern);
    }).catch(() => undefined);
    loadStorage();
    if (typeof Notification !== "undefined") setPermission(Notification.permission);
  }, [token, loadStorage]);

  useEffect(() => {
    setNotifEnabled(Boolean(prefs.notifications_enabled));
    setNotifSound(prefs.notification_sound === undefined ? true : Boolean(prefs.notification_sound));
  }, [prefs.notifications_enabled, prefs.notification_sound]);

  async function savePref(key: string, value: unknown) {
    const result = await savePreference(key, value);
    setPrefs(result.items);
  }

  async function onSubmitPreferences(event: FormEvent) {
    event.preventDefault();
    setPrefBusy(true); setPrefMessage(""); setError("");
    try {
      await savePref("default_aspect", defaultAspect);
      await savePref("whisper_model", whisperModel);
      await savePref("target_duration", targetDuration);
      await savePref("render_naming_pattern", namingPattern.trim() || "{title}-{preset}");
      setPrefMessage("Preferensi aplikasi tersimpan di database lokal.");
    } catch (e) { setError(msg(e, "Gagal menyimpan preferensi.")); }
    finally { setPrefBusy(false); }
  }

  async function toggleNotification(key: "notifications_enabled" | "notification_sound", value: boolean) {
    setError("");
    try {
      if (key === "notifications_enabled") {
        if (value && typeof Notification !== "undefined" && Notification.permission === "default") {
          const result = await Notification.requestPermission();
          setPermission(result);
          if (result !== "granted") { setError("Izin notifikasi browser ditolak. Toast dalam aplikasi tetap berjalan."); }
        }
        setNotifEnabled(value);
      } else setNotifSound(value);
      await savePref(key, value);
    } catch (e) { setError(msg(e, "Gagal menyimpan preferensi notifikasi.")); }
  }

  async function runStorage(key: string, action: () => Promise<void>, fallback: string) {
    setStorageBusy(key); setError(""); setNotice("");
    try { await action(); }
    catch (e) { setError(msg(e, fallback)); }
    finally { setStorageBusy(""); }
  }

  async function onCleanup(dryRun: boolean) {
    await runStorage(dryRun ? "dry" : "cleanup", async () => {
      const result = await cleanupStorage(dryRun);
      if (dryRun) setNotice(`Simulasi cleanup: ${result.removed} item sementara (${formatBytes(result.freed_bytes)}) dapat dihapus.`);
      else { setNotice(`Cleanup selesai: ${result.removed} item dihapus, ${formatBytes(result.freed_bytes)} dibebaskan.`); await loadStorage(); }
    }, "Cleanup gagal.");
  }

  async function onDownloadModel(model: string) {
    setModelBusy(model); setError(""); setNotice("");
    try {
      const started = await downloadWhisperModel(model);
      setNotice(`Mengunduh model Whisper '${model}'...`);
      for (;;) {
        const job = await getJob(started.job_id);
        if (job.status === "completed") { setNotice(`Model '${model}' siap digunakan.`); break; }
        if (job.status === "failed" || job.status === "cancelled") { setError(job.error?.message || `Unduhan model '${model}' gagal.`); break; }
        await new Promise((resolve) => setTimeout(resolve, 1000));
      }
      await loadStorage();
    } catch (e) { setError(msg(e, "Gagal memulai unduhan model.")); }
    finally { setModelBusy(""); }
  }

  async function onDeleteModel(model: string) {
    if (!window.confirm(`Hapus model Whisper '${model}' dari disk? Model akan diunduh ulang saat dipakai lagi.`)) return;
    setModelBusy(model); setError(""); setNotice("");
    try { await deleteWhisperModel(model); setNotice(`Model '${model}' dihapus dari disk.`); await loadStorage(); }
    catch (e) { setError(msg(e, "Gagal menghapus model.")); }
    finally { setModelBusy(""); }
  }

  async function runBackup(key: string, action: () => Promise<void>, fallback: string) {
    setBackupBusy(key); setError(""); setNotice("");
    try { await action(); }
    catch (e) { setError(msg(e, fallback)); }
    finally { setBackupBusy(""); }
  }

  async function onBackup() {
    await runBackup("create", async () => {
      const backup = await createBackup();
      setNotice(`Backup dibuat: ${backup.name} (${formatBytes(backup.bytes)}).`);
      await loadStorage();
    }, "Gagal membuat backup.");
  }

  async function onRestore(name: string) {
    if (!window.confirm(`Pulihkan database dari backup "${name}"?\n\nSemua project, transkrip, kandidat, clip, dan riwayat render saat ini akan diganti dengan isi backup. File video & output tidak berubah. Backup pengaman (pre-restore) dibuat otomatis.`)) return;
    if (!window.confirm("Konfirmasi kedua: lanjutkan pemulihan?")) return;
    await runBackup("restore", async () => {
      const result = await restoreBackup(name);
      setNotice(`Database dipulihkan dari ${result.restored}. Memuat ulang halaman...`);
      window.setTimeout(() => window.location.reload(), 1200);
    }, "Gagal memulihkan backup.");
  }

  async function onDeleteBackup(name: string) {
    if (!window.confirm(`Hapus file backup "${name}"?`)) return;
    await runBackup("delete", async () => { await deleteBackup(name); setNotice("Backup dihapus."); await loadStorage(); }, "Gagal menghapus backup.");
  }

  async function onRotateToken() {
    if (!window.confirm("Rotasi session token? Token lama langsung tidak berlaku dan halaman akan dimuat ulang.")) return;
    setError(""); setNotice("");
    try {
      const result = await rotateEngineToken();
      setToken(result.token);
      setNotice("Session token dirotasi. Memuat ulang halaman...");
      window.setTimeout(() => window.location.reload(), 800);
    } catch (e) { setError(msg(e, "Gagal merotasi token.")); }
  }

  async function onLoadLogs() {
    setLogBusy(true); setError("");
    try { const result = await getLogTail(200); setLogLines(result.lines); }
    catch (e) { setError(msg(e, "Gagal memuat log engine.")); }
    finally { setLogBusy(false); }
  }

  const disk = summary?.disk;
  const usedPct = disk ? Math.round((disk.used_bytes / disk.total_bytes) * 100) : 0;

  return (
    <>
      <SectionTitle eyebrow="Configuration" title="Application Settings" description="Preferensi default, penyimpanan, model Whisper, backup database, notifikasi, dan keamanan local engine." />
      {error && <div className="mb-4 flex items-start gap-2 rounded-lg border border-red-500/30 bg-red-500/10 p-3 text-sm text-red-300"><CircleAlert size={16} className="mt-0.5 shrink-0" /><span className="flex-1">{error}</span></div>}
      {notice && <div className="mb-4 flex items-start gap-2 rounded-lg border border-emerald-500/30 bg-emerald-500/10 p-3 text-sm text-emerald-300"><CheckCircle2 size={16} className="mt-0.5 shrink-0" /><span className="flex-1">{notice}</span></div>}

      <div className="grid gap-6 xl:grid-cols-[1.15fr_1fr]">
        <div className="space-y-6">
          {/* Preferensi default */}
          <Card className="p-6">
            <h2 className="mb-1 font-semibold">Preferensi default</h2>
            <p className="mb-4 text-sm text-muted-foreground">Dipakai sebagai nilai awal di Clip Editor, Transcription, dan AI Clip Detection.</p>
            <form onSubmit={onSubmitPreferences} className="space-y-4">
              <div>
                <label className="mb-2 block text-sm font-medium" htmlFor="aspect">Rasio default Smart Crop</label>
                <select id="aspect" value={defaultAspect} onChange={(e) => setDefaultAspect(e.target.value)} className="select">
                  <option value="9:16">9:16 · TikTok / Reels / Shorts</option>
                  <option value="1:1">1:1 · Square</option>
                  <option value="16:9">16:9 · Landscape</option>
                </select>
              </div>
              <div>
                <label className="mb-2 block text-sm font-medium" htmlFor="whisper">Model Faster-Whisper default</label>
                <select id="whisper" value={whisperModel} onChange={(e) => setWhisperModel(e.target.value)} className="select">
                  {["tiny", "base", "small", "medium", "large-v3"].map((model) => <option key={model} value={model}>{model}</option>)}
                </select>
              </div>
              <div>
                <label className="mb-2 block text-sm font-medium" htmlFor="duration">Target durasi klip default</label>
                <select id="duration" value={targetDuration} onChange={(e) => setTargetDuration(e.target.value)} className="select">
                  <option value="15-30">15–30 detik</option>
                  <option value="30-60">30–60 detik</option>
                  <option value="60-90">60–90 detik</option>
                </select>
              </div>
              <div className="sm:col-span-2">
                <label className="mb-2 block text-sm font-medium" htmlFor="namingPattern">Pola nama file render default</label>
                <div className="flex flex-wrap gap-2">
                  <input id="namingPattern" value={namingPattern} onChange={(e) => setNamingPattern(e.target.value)} maxLength={120} className="input min-w-[220px] flex-1" placeholder="{title}-{preset}" />
                  <Button type="button" variant="outline" onClick={() => setNamingPattern("{title}-{preset}")}>Reset default</Button>
                </div>
                <p className="mt-1.5 text-xs text-muted-foreground">Token: <code>{"{title}"}</code>, <code>{"{preset}"}</code>, <code>{"{project}"}</code>, <code>{"{date}"}</code> (YYYYMMDD). Contoh: <code>{namingPattern.replace("{title}", "hook-sukses").replace("{preset}", "tiktok").replace("{project}", "project-saya").replace("{date}", "20261221")}.mp4</code>. Nama manual di modal render tetap menang.</p>
              </div>
              <div className="border-t border-border pt-4 sm:col-span-2">
                <Button type="submit" disabled={prefBusy || !engine}><Save size={15} className="mr-2" />{prefBusy ? "Menyimpan..." : "Simpan Preferensi"}</Button>
                {prefMessage && <p className="mt-3 text-xs text-muted-foreground">{prefMessage}</p>}
              </div>
            </form>
          </Card>

          {/* Storage & Model Manager */}
          <Card className="p-6">
            <div className="mb-4 flex items-start justify-between gap-3">
              <div><h2 className="flex items-center gap-2 font-semibold"><HardDrive size={17} className="text-primary" /> Storage & Model Manager</h2><p className="mt-1 text-sm text-muted-foreground">Pantau pemakaian disk, bersihkan file sementara, kelola model Whisper.</p></div>
              <Button variant="outline" onClick={() => loadStorage()} disabled={!token}><RefreshCw size={14} className="mr-2" />Muat ulang</Button>
            </div>
            {summary ? (
              <>
                <div className="mb-4">
                  <div className="mb-1.5 flex justify-between text-xs text-muted-foreground"><span>Disk C: terpakai {usedPct}%</span><span>{formatBytes(disk.free_bytes)} bebas dari {formatBytes(disk.total_bytes)}</span></div>
                  <div className="h-2 overflow-hidden rounded-full bg-muted"><div className={cn("h-full rounded-full", usedPct > 92 ? "bg-red-400" : usedPct > 82 ? "bg-amber-400" : "bg-primary")} style={{ width: `${Math.min(100, usedPct)}%` }} /></div>
                </div>
                <dl className="mb-4 grid grid-cols-2 gap-2 text-sm sm:grid-cols-4">
                  {Object.entries(summary.folders as Record<string, { bytes: number }>).map(([name, info]) => (
                    <div key={name} className="rounded-lg border border-border bg-background/50 p-2.5"><dt className="text-[11px] uppercase tracking-wide text-muted-foreground">{name}</dt><dd className="mt-0.5 font-medium">{formatBytes(info.bytes)}</dd></div>
                  ))}
                  <div className="rounded-lg border border-border bg-background/50 p-2.5"><dt className="text-[11px] uppercase tracking-wide text-muted-foreground">database</dt><dd className="mt-0.5 font-medium">{formatBytes(summary.database.bytes)}</dd></div>
                </dl>
                <div className="mb-5 flex flex-wrap items-center gap-2">
                  <Button variant="outline" onClick={() => onCleanup(true)} disabled={storageBusy !== ""}>{storageBusy === "dry" ? <Loader2 size={14} className="mr-2 animate-spin" /> : <Database size={14} className="mr-2" />}Simulasi Cleanup</Button>
                  <Button variant="outline" onClick={() => onCleanup(false)} disabled={storageBusy !== ""}>{storageBusy === "cleanup" ? <Loader2 size={14} className="mr-2 animate-spin" /> : <Trash2 size={14} className="mr-2" />}Cleanup File Sementara</Button>
                  <span className="text-xs text-muted-foreground">Hanya menghapus work/render/crops yatim & upload/thumbnail tanpa video. <code>output\</code> tidak disentuh.</span>
                </div>
              </>
            ) : <p className="text-sm text-muted-foreground">Memuat ringkasan storage...</p>}

            <div className="border-t border-border pt-4">
              <h3 className="mb-2 text-sm font-semibold">Model Whisper (Faster-Whisper)</h3>
              <ul className="space-y-1.5">
                {models.map((model) => (
                  <li key={model.model} className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-border px-3 py-2 text-sm">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="font-medium">{model.model}</span>
                      {model.active && <Badge tone="accent">default</Badge>}
                      {model.loaded && <Badge tone="success">dimuat</Badge>}
                      {model.downloaded ? <span className="text-xs text-muted-foreground">{formatBytes(model.bytes)} di disk</span> : <span className="text-xs text-muted-foreground">belum diunduh (±{model.estimated_mb} MB)</span>}
                    </div>
                    <div className="flex gap-2">
                      {!model.downloaded && <Button variant="outline" className="px-2.5 py-1.5 text-xs" onClick={() => onDownloadModel(model.model)} disabled={modelBusy !== "" || !engine}>{modelBusy === model.model ? <Loader2 size={13} className="mr-1.5 animate-spin" /> : <Download size={13} className="mr-1.5" />}Unduh</Button>}
                      {model.downloaded && <Button variant="outline" className="px-2.5 py-1.5 text-xs" onClick={() => onDeleteModel(model.model)} disabled={modelBusy !== "" || model.loaded}><Trash2 size={13} className="mr-1.5" />Hapus</Button>}
                    </div>
                  </li>
                ))}
              </ul>
              <p className="mt-2 text-xs text-muted-foreground">Model disimpan di <code>data\models</code>. Model yang sedang dimuat di memori tidak dapat dihapus sampai engine di-restart.</p>
            </div>
          </Card>

          {/* Engine Log */}
          <Card className="p-6">
            <div className="mb-3 flex items-center justify-between gap-3">
              <div><h2 className="flex items-center gap-2 font-semibold"><Terminal size={17} className="text-primary" /> Engine Log</h2><p className="mt-1 text-sm text-muted-foreground">200 baris terakhir <code>logs\engine.log</code> (token & API key diredaksi).</p></div>
              <Button variant="outline" onClick={onLoadLogs} disabled={logBusy}>{logBusy ? <Loader2 size={14} className="mr-2 animate-spin" /> : <RefreshCw size={14} className="mr-2" />}Muat Log</Button>
            </div>
            <pre className="max-h-72 overflow-auto rounded-lg border border-border bg-black/40 p-3 font-mono text-[11px] leading-5 text-muted-foreground">{logLines.length ? logLines.join("\n") : "Klik \"Muat Log\" untuk melihat log terbaru."}</pre>
          </Card>
        </div>

        <div className="space-y-6">
          {/* Notifikasi */}
          <Card className="p-6">
            <h2 className="flex items-center gap-2 font-semibold"><Bell size={17} className="text-primary" /> Notifikasi</h2>
            <p className="mb-4 mt-1 text-sm text-muted-foreground">Toast selalu muncul di aplikasi. Notifikasi browser & bunyi dipakai saat job latar selesai.</p>
            <label className="flex cursor-pointer items-start gap-3 text-sm">
              <input type="checkbox" checked={notifEnabled} onChange={(e) => toggleNotification("notifications_enabled", e.target.checked)} className="mt-0.5 size-4 accent-[hsl(var(--primary))]" />
              <span><span className="block font-medium">Notifikasi browser & bunyi saat job selesai</span><span className="mt-0.5 block text-xs text-muted-foreground">Izin browser: {permission === "granted" ? "diberikan" : permission === "denied" ? "ditolak (atur di pengaturan situs)" : "belum diminta"}.</span></span>
            </label>
            <label className="mt-3 flex cursor-pointer items-center gap-3 text-sm">
              <input type="checkbox" checked={notifSound} onChange={(e) => toggleNotification("notification_sound", e.target.checked)} className="size-4 accent-[hsl(var(--primary))]" />
              Bunyi beep singkat
            </label>
          </Card>

          {/* Backup & Restore */}
          <Card className="p-6">
            <div className="mb-3 flex items-start justify-between gap-3">
              <div><h2 className="flex items-center gap-2 font-semibold"><Database size={17} className="text-primary" /> Backup & Restore Database</h2><p className="mt-1 text-sm text-muted-foreground">Zip berisi snapshot SQLite + manifest. Media (uploads/output) tidak termasuk.</p></div>
              <Button onClick={onBackup} disabled={backupBusy !== "" || !engine}>{backupBusy === "create" ? <Loader2 size={14} className="mr-2 animate-spin" /> : <Save size={14} className="mr-2" />}Buat Backup</Button>
            </div>
            {backups.length === 0 ? <p className="rounded-lg border border-dashed border-border p-4 text-center text-xs text-muted-foreground">Belum ada backup di <code>data\backups</code>.</p> : (
              <ul className="space-y-2">
                {backups.map((backup) => (
                  <li key={backup.name} className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-border px-3 py-2 text-sm">
                    <div className="min-w-0">
                      <p className="break-all font-medium">{backup.name}</p>
                      <p className="text-xs text-muted-foreground">{formatBytes(backup.bytes)} · {new Date(backup.modified_at).toLocaleString("id-ID")}{backup.manifest?.counts ? ` · ${backup.manifest.counts.projects} project, ${backup.manifest.counts.clips} clip` : ""}</p>
                    </div>
                    <div className="flex gap-2">
                      <Button variant="outline" className="px-2.5 py-1.5 text-xs" onClick={() => onRestore(backup.name)} disabled={backupBusy !== ""}>{backupBusy === "restore" ? <Loader2 size={13} className="mr-1.5 animate-spin" /> : <RotateCcw size={13} className="mr-1.5" />}Pulihkan</Button>
                      <Button variant="ghost" className="px-2 py-1.5 text-xs" onClick={() => onDeleteBackup(backup.name)} disabled={backupBusy !== ""}><Trash2 size={13} /></Button>
                    </div>
                  </li>
                ))}
              </ul>
            )}
            <p className="mt-3 text-xs leading-5 text-muted-foreground">Pemulihan ditolak bila ada job berjalan atau model Whisper sedang dimuat. Sebelum memulihkan, engine otomatis membuat backup <code>pre-restore-*.zip</code>.</p>
          </Card>

          {/* Keamanan */}
          <Card className="p-6">
            <h2 className="flex items-center gap-2 font-semibold"><ShieldCheck size={17} className="text-primary" /> Keamanan</h2>
            <p className="mb-4 mt-1 text-sm text-muted-foreground">Session token lokal dipakai frontend untuk setiap request ke Local Engine.</p>
            <Button variant="outline" onClick={onRotateToken}><KeyRound size={14} className="mr-2" />Rotasi Session Token</Button>
            <p className="mt-3 text-xs leading-5 text-muted-foreground">Token lama langsung tidak berlaku, token baru ditulis ke <code>data\engine-token.json</code> dengan ACL user-only, dan halaman dimuat ulang otomatis.</p>
          </Card>

          {/* Engine info */}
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
      </div>
    </>
  );
}

function Info({ label, value }: { label: string; value: string }) {
  return (
    <div className="flex items-start justify-between gap-4 border-b border-border pb-2 last:border-0">
      <dt className="shrink-0 text-muted-foreground">{label}</dt>
      <dd className="break-words text-right font-medium">{value}</dd>
    </div>
  );
}
