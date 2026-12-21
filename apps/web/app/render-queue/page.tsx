"use client";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  CheckCircle2, CircleAlert, Clock3, Copy, Download, Film, FolderOutput, HardDriveDownload, ListVideo, Loader2, Play, RefreshCw, RotateCcw, Trash2, X,
} from "lucide-react";
import { Badge, Button, Card, SectionTitle } from "@/components/ui";
import { cn } from "@/lib/utils";
import { useAppStore } from "@/stores/app-store";
import {
  cancelRenderJob, deleteRenderJob, deleteRenderOutput, getClips, getRenderJobs, getRenderPresets, renderBatch, renderClip,
  RenderJobInfo, RenderPreset, renderOutputUrl,
} from "@/lib/engine";

const STATUS_LABEL: Record<string, string> = { pending: "Antre", processing: "Diproses", completed: "Selesai", failed: "Gagal", cancelled: "Dibatalkan" };
const STATUS_TONE: Record<string, "neutral" | "accent" | "success" | "warning"> = { pending: "neutral", processing: "accent", completed: "success", failed: "warning", cancelled: "neutral" };
const ACTIVE = new Set(["pending", "processing"]);

function msg(error: unknown, fallback: string) { return error instanceof Error ? error.message : fallback; }
function formatBytes(bytes?: number | null) {
  if (bytes == null) return "—";
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / 1024 / 1024).toFixed(2)} MB`;
}
function formatTimecode(seconds?: number | null) {
  if (seconds == null) return "—";
  const total = Math.max(0, Math.round(seconds));
  const m = Math.floor(total / 60), s = total % 60;
  return `${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`;
}
function formatDate(value?: string | null) {
  if (!value) return "—";
  return new Intl.DateTimeFormat("id-ID", { dateStyle: "medium", timeStyle: "short" }).format(new Date(value));
}

export default function RenderQueuePage() {
  const token = useAppStore((s) => s.engineToken);
  const projects = useAppStore((s) => s.projects);
  const engine = useAppStore((s) => s.engine);

  const [presets, setPresets] = useState<RenderPreset[]>([]);
  const [encodingInfo, setEncodingInfo] = useState<string>("");
  const [maxBatch, setMaxBatch] = useState(20);
  const [jobs, setJobs] = useState<RenderJobInfo[]>([]);
  const [queueLength, setQueueLength] = useState(0);
  const [projectId, setProjectId] = useState("");
  const [projectClips, setProjectClips] = useState<any[]>([]);
  const [preview, setPreview] = useState<RenderJobInfo | null>(null);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState("");
  const [batchBusy, setBatchBusy] = useState(false);
  const [loading, setLoading] = useState(false);
  const timerRef = useRef<number | null>(null);
  const aliveRef = useRef(true);
  const renderTick = useAppStore((s) => s.renderTick);
  const wsStatus = useAppStore((s) => s.wsStatus);
  const lastTickRef = useRef(renderTick);

  const load = useCallback(async (silent = false) => {
    if (!token) return;
    if (!silent) setLoading(true);
    try {
      const response = await getRenderJobs();
      if (!aliveRef.current) return;
      setJobs(response.items);
      setQueueLength(response.queue_length);
    } catch (e) { if (!silent) setError(msg(e, "Gagal memuat antrean render.")); }
    finally { if (!silent) setLoading(false); }
  }, [token]);

  useEffect(() => { aliveRef.current = true; return () => { aliveRef.current = false; if (timerRef.current) window.clearTimeout(timerRef.current); }; }, []);

  useEffect(() => {
    if (!token) return;
    getRenderPresets().then((data) => {
      setPresets(data.presets);
      setMaxBatch(data.max_batch);
      setEncodingInfo(`${data.encoding.video_codec.toUpperCase()} CRF ${data.encoding.crf} · ${data.encoding.x264_preset} · ${data.encoding.audio_codec.toUpperCase()} ${data.encoding.audio_bitrate} · ${data.encoding.container.toUpperCase()}`);
    }).catch((e) => setError(msg(e, "Gagal memuat preset render.")));
  }, [token]);

  const hasActive = useMemo(() => jobs.some((job) => ACTIVE.has(job.status)), [jobs]);

  // Event WebSocket (job render) → muat ulang segera; polling tetap jadi fallback.
  useEffect(() => {
    if (renderTick === lastTickRef.current) return;
    lastTickRef.current = renderTick;
    if (token) load(true).catch(() => undefined);
  }, [renderTick, token, load]);

  useEffect(() => {
    if (!token) return;
    if (!hasActive) return;
    const delay = wsStatus === "connected" ? 5000 : 1200;
    timerRef.current = window.setTimeout(() => { load(true).catch(() => undefined); }, delay);
    return () => { if (timerRef.current) window.clearTimeout(timerRef.current); };
  }, [jobs, hasActive, token, load, wsStatus]);

  useEffect(() => {
    if (!token) return;
    load().catch(() => undefined);
  }, [token, load]);

  useEffect(() => {
    if (!projectId && projects.length) setProjectId(projects[0].id);
    if (projectId && projects.length && !projects.some((p) => p.id === projectId)) setProjectId(projects[0].id);
  }, [projects, projectId]);

  useEffect(() => {
    if (!token || !projectId) { setProjectClips([]); return; }
    getClips(projectId).then(({ items }) => setProjectClips(items)).catch(() => setProjectClips([]));
  }, [projectId, token, jobs.length]);

  const counts = useMemo(() => ({
    pending: jobs.filter((j) => j.status === "pending").length,
    processing: jobs.filter((j) => j.status === "processing").length,
    completed: jobs.filter((j) => j.status === "completed").length,
    failed: jobs.filter((j) => j.status === "failed").length,
  }), [jobs]);

  const presetLabel = (key: string) => presets.find((p) => p.key === key)?.label ?? key;
  const presetDims = (key: string) => { const p = presets.find((x) => x.key === key); return p ? `${p.width}×${p.height}` : ""; };

  async function run(key: string, action: () => Promise<void>, fallback: string) {
    setBusy(key); setError(""); setNotice("");
    try { await action(); }
    catch (e) { setError(msg(e, fallback)); }
    finally { setBusy(""); }
  }

  async function onRenderProject() {
    if (!projectId || projectClips.length === 0) return;
    if (projectClips.length > maxBatch) { setError(`Project memiliki ${projectClips.length} clip, melebihi batas batch ${maxBatch}.`); return; }
    if (!window.confirm(`Render ${projectClips.length} clip dari project ini? Clip yang masih aktif dirender akan ditolak.`)) return;
    setBatchBusy(true); setError(""); setNotice("");
    try {
      const result = await renderBatch(projectClips.map((clip) => ({ clip_id: clip.id })));
      setNotice(`${result.jobs.length} job render ditambahkan ke antrean.`);
      await load();
    } catch (e) { setError(msg(e, "Gagal membuat batch render.")); }
    finally { setBatchBusy(false); }
  }

  async function onCancel(job: RenderJobInfo) {
    await run(`cancel-${job.id}`, async () => { await cancelRenderJob(job.id); setNotice("Job dibatalkan."); await load(true); }, "Gagal membatalkan job.");
  }
  async function onRetry(job: RenderJobInfo) {
    await run(`retry-${job.id}`, async () => { const created = await renderClip(job.clip_id, { preset: job.preset, filename: job.output_filename, quality: job.quality || "full" }); setNotice(`Render ulang diantrekan: ${created.output_filename}`); await load(true); }, "Gagal membuat render ulang.");
  }
  async function onDeleteJob(job: RenderJobInfo) {
    if (!window.confirm("Hapus riwayat job ini? File output (jika ada) tetap disimpan di folder output.")) return;
    await run(`delete-${job.id}`, async () => { await deleteRenderJob(job.id); await load(true); }, "Gagal menghapus riwayat job.");
  }
  async function onDeleteOutput(job: RenderJobInfo) {
    if (!job.output || !window.confirm(`Hapus file output "${job.output_filename}" dari folder output? Tindakan ini tidak dapat dibatalkan.`)) return;
    await run(`delout-${job.id}`, async () => { await deleteRenderOutput(job.output!.id); setNotice("Output render dihapus."); await load(true); }, "Gagal menghapus output render.");
  }
  async function onCopyPath(job: RenderJobInfo) {
    if (!job.output) return;
    try { await navigator.clipboard.writeText(job.output.file_path); setNotice("Path output disalin ke clipboard."); }
    catch { setError("Clipboard tidak tersedia di browser ini."); }
  }

  return (
    <>
      <SectionTitle eyebrow="Phase 6 · FFmpeg Rendering" title="Render Queue" description="Render clip menjadi video akhir (H.264/AAC MP4) dengan subtitle terbakar dan smart crop. Satu render diproses pada satu waktu." action={<Button variant="outline" onClick={() => load()} disabled={loading}><RefreshCw size={15} className={cn("mr-2", loading && "animate-spin")} /> Muat ulang</Button>} />
      {!engine && <Card className="mb-5 border-amber-500/30 bg-amber-500/5 p-4 text-sm text-amber-300">Local Engine belum terhubung. Jalankan scripts\dev.ps1.</Card>}
      {error && <div className="mb-4 flex items-start gap-2 rounded-lg border border-red-500/30 bg-red-500/10 p-3 text-sm text-red-300"><CircleAlert size={16} className="mt-0.5 shrink-0" /><span className="flex-1">{error}</span><button onClick={() => setError("")}><X size={14} /></button></div>}
      {notice && <div className="mb-4 flex items-start gap-2 rounded-lg border border-emerald-500/30 bg-emerald-500/10 p-3 text-sm text-emerald-300"><CheckCircle2 size={16} className="mt-0.5 shrink-0" /><span className="flex-1">{notice}</span><button onClick={() => setNotice("")}><X size={14} /></button></div>}

      <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
        {([["Antre", counts.pending, "text-muted-foreground", Clock3], ["Diproses", counts.processing, "text-primary", Loader2], ["Selesai", counts.completed, "text-emerald-300", CheckCircle2], ["Gagal", counts.failed, "text-amber-300", CircleAlert]] as const).map(([label, value, color, Icon]) => (
          <Card key={label} className="p-5"><div className="flex items-center justify-between"><span className="text-sm text-muted-foreground">{label}</span><Icon size={17} className={color} /></div><p className="mt-3 text-3xl font-semibold">{value}</p></Card>
        ))}
      </div>

      <Card className="mt-6 p-5">
        <div className="flex flex-wrap items-end gap-4">
          <div className="min-w-[240px] flex-1">
            <label className="mb-2 block text-xs font-medium text-muted-foreground" htmlFor="project">Project untuk batch render</label>
            <select id="project" value={projectId} onChange={(e) => setProjectId(e.target.value)} className="select">
              {projects.length === 0 && <option value="">Belum ada project</option>}
              {projects.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
            </select>
          </div>
          <Button onClick={onRenderProject} disabled={batchBusy || !projectId || projectClips.length === 0 || !engine}>
            {batchBusy ? <Loader2 size={15} className="mr-2 animate-spin" /> : <ListVideo size={15} className="mr-2" />}
            Render Semua Clip Project ({projectClips.length})
          </Button>
        </div>
        <div className="mt-3 flex flex-wrap gap-x-5 gap-y-1 text-xs text-muted-foreground">
          <span>Preset: {presets.map((p) => `${p.key} ${p.width}×${p.height}`).join(" · ") || "memuat…"}</span>
          {encodingInfo && <span>Encoding: {encodingInfo}</span>}
          <span>Batch maks. {maxBatch} clip</span>
          <span>Output: folder <code>output\</code> (nama otomatis diberi sufiks bila sudah ada)</span>
        </div>
        {projectClips.length === 0 && projects.length > 0 && <p className="mt-2 text-xs text-muted-foreground">Project ini belum memiliki clip. Buat clip di <a className="text-primary hover:underline" href="/clip-editor">Clip Editor</a>.</p>}
      </Card>

      <div className="mb-4 mt-8 flex items-end justify-between">
        <div><h2 className="text-lg font-semibold">Riwayat render {jobs.length > 0 && <span className="text-primary">({jobs.length})</span>}</h2><p className="text-sm text-muted-foreground">Tersimpan lokal di SQLite. Antrean menunggu: {queueLength}.</p></div>
      </div>

      {jobs.length === 0 ? (
        <Card className="grid min-h-[220px] place-items-center border-dashed"><div className="text-center text-sm text-muted-foreground"><FolderOutput className="mx-auto mb-2" size={26} /><p>{loading ? "Memuat riwayat render..." : "Belum ada job render. Render clip dari Clip Editor atau gunakan batch di atas."}</p></div></Card>
      ) : (
        <div className="space-y-3">
          {jobs.map((job) => {
            const active = ACTIVE.has(job.status);
            return (
              <Card key={job.id} className="p-5">
                <div className="flex flex-wrap items-start justify-between gap-3">
                  <div className="min-w-0 flex-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <Badge tone={STATUS_TONE[job.status] ?? "neutral"}>{STATUS_LABEL[job.status] ?? job.status}</Badge>
                      {job.preview_only && <Badge tone="accent">Draft Preview · 480p</Badge>}
                      {!job.preview_only && job.quality === "720p" && <Badge>720p</Badge>}
                      {job.preset !== "tiktok" && job.preset !== "square" && job.preset !== "landscape" && <Badge tone="warning">Varian {job.preset}</Badge>}
                      {!job.preview_only && job.batch_id && <Badge tone="accent">{presetLabel(job.preset)}</Badge>}
                      <h3 className="font-semibold">{job.clip_title || "Clip"}</h3>
                      {job.project_name && <span className="text-xs text-muted-foreground">· {job.project_name}</span>}
                      {job.batch_id && <Badge>batch</Badge>}
                    </div>
                    <p className="mt-1 break-all text-sm text-muted-foreground"><Film size={13} className="mr-1 inline" />{job.output_filename} · {presetLabel(job.preset)} {presetDims(job.preset)}</p>
                    <p className="mt-1 text-xs text-muted-foreground">Dibuat {formatDate(job.created_at)}{job.finished_at ? ` · selesai ${formatDate(job.finished_at)}` : ""}{job.status === "pending" && job.queue_position ? ` · posisi antrean #${job.queue_position}` : ""}{(job.status === "pending" || job.status === "processing") && job.estimated_seconds ? ` · estimasi ±${Math.round(job.estimated_seconds)} dtk` : ""}{job.status === "completed" && job.render_speed ? ` · kecepatan ${job.render_speed.toFixed(2)}× realtime` : ""}</p>
                  </div>
                  <div className="flex flex-wrap gap-2">
                    {active && <Button variant="outline" onClick={() => onCancel(job)} disabled={busy === `cancel-${job.id}`}>{busy === `cancel-${job.id}` ? <Loader2 size={14} className="mr-2 animate-spin" /> : <X size={14} className="mr-2" />}Batalkan</Button>}
                    {job.status === "completed" && job.output && (
                      <>
                        <Button onClick={() => setPreview(job)}><Play size={14} className="mr-2" />Putar</Button>
                        <a href={renderOutputUrl(job.output.id, "download")} className="inline-flex items-center rounded-lg border border-border bg-card px-3.5 py-2 text-sm font-medium text-foreground transition-colors hover:bg-muted"><Download size={14} className="mr-2" />Unduh</a>
                        {job.output.cover_path && <a href={`${renderOutputUrl(job.output.id, "cover")}&download=1`} download={`${job.output_filename.replace(/\.mp4$/i, "")}-cover.jpg`} className="inline-flex items-center rounded-lg border border-border bg-card px-3.5 py-2 text-sm font-medium text-foreground transition-colors hover:bg-muted"><Download size={14} className="mr-2" />Unduh Cover</a>}
                      </>
                    )}
                    {!active && <Button variant="outline" onClick={() => onRetry(job)} disabled={busy === `retry-${job.id}`}>{busy === `retry-${job.id}` ? <Loader2 size={14} className="mr-2 animate-spin" /> : <RotateCcw size={14} className="mr-2" />}Render Ulang</Button>}
                    {job.status === "completed" && job.output && <Button variant="outline" onClick={() => onCopyPath(job)}><Copy size={14} className="mr-2" />Salin Path</Button>}
                    {job.status === "completed" && job.output && <Button variant="outline" onClick={() => onDeleteOutput(job)} disabled={busy === `delout-${job.id}`}><HardDriveDownload size={14} className="mr-2" />Hapus Output</Button>}
                    {!active && <Button variant="ghost" onClick={() => onDeleteJob(job)} disabled={busy === `delete-${job.id}`}><Trash2 size={14} className="mr-2" />Hapus Riwayat</Button>}
                  </div>
                </div>

                {(active || job.status === "failed") && (
                  <div className="mt-4">
                    <div className="mb-1.5 flex items-center justify-between gap-3 text-xs">
                      <span className={cn("flex items-center gap-1.5", job.status === "failed" ? "text-red-300" : "text-muted-foreground")}>{active && <Loader2 size={12} className="animate-spin text-primary" />}{job.message || (job.status === "pending" ? "Menunggu antrean render" : "")}</span>
                      <span className="font-mono text-muted-foreground">{Math.round(job.progress)}%</span>
                    </div>
                    <div className="h-2 overflow-hidden rounded-full bg-muted"><div className={cn("h-full rounded-full transition-all duration-500", job.status === "failed" ? "bg-red-400" : "bg-primary")} style={{ width: `${Math.max(3, job.progress)}%` }} /></div>
                    {job.status === "failed" && (job.error_message || job.error_code) && <p className="mt-2 text-xs text-red-300">{job.error_code ? `[${job.error_code}] ` : ""}{job.error_message}</p>}
                  </div>
                )}

                {job.status === "completed" && job.output && (
                  <div className="mt-4 flex flex-wrap gap-x-6 gap-y-1 rounded-lg border border-border bg-background/50 px-3 py-2 text-xs text-muted-foreground">
                    <span>{job.output.width}×{job.output.height}</span>
                    <span>Durasi {formatTimecode(job.output.duration_seconds)}</span>
                    <span>Ukuran {formatBytes(job.output.file_size_bytes)}</span>
                    <span className="break-all">Path: <code>{job.output.file_path}</code></span>
                  </div>
                )}
              </Card>
            );
          })}
        </div>
      )}

      {preview && preview.output && (
        <div className="fixed inset-0 z-50 grid place-items-center bg-black/80 p-4 backdrop-blur-sm" onClick={() => setPreview(null)}>
          <div className="w-full max-w-4xl rounded-2xl border border-border bg-card p-4 shadow-2xl" onClick={(e) => e.stopPropagation()}>
            <div className="mb-3 flex items-center justify-between gap-3">
              <div><p className="font-medium">{preview.clip_title}</p><p className="text-xs text-muted-foreground">{preview.output_filename} · {preview.output.width}×{preview.output.height} · {formatTimecode(preview.output.duration_seconds)} · {formatBytes(preview.output.file_size_bytes)}</p></div>
              <button onClick={() => setPreview(null)} className="rounded-lg p-2 text-muted-foreground hover:bg-muted hover:text-foreground" aria-label="Tutup preview"><X size={18} /></button>
            </div>
            {/* Token dikirim lewat query karena elemen <video> tidak bisa mengirim header */}
            <video key={preview.output.id} src={renderOutputUrl(preview.output.id, "file")} controls autoPlay className="max-h-[72vh] w-full rounded-lg bg-black" />
          </div>
        </div>
      )}
    </>
  );
}
