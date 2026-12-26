"use client";
import { DragEvent, FormEvent, useEffect, useMemo, useRef, useState } from "react";
import { Badge, Button, Card, Input, SectionTitle } from "@/components/ui";
import {
  cancelImportJob, cancelJob, deleteVideo, getImportJob, getJob, getJobs, getVideos, ImportJob, importVideoFromUrl, JobHistoryItem, SourceVideo,
  uploadVideoFile, videoAssetUrl,
} from "@/lib/engine";
import { useAppStore } from "@/stores/app-store";
import { cn } from "@/lib/utils";
import { CheckCircle2, CircleAlert, Clock3, DownloadCloud, Film, FolderOpen, Link2, Loader2, Trash2, UploadCloud, X } from "lucide-react";

const ACCEPTED = ".mp4,.mov,.mkv,.webm,.avi,.m4v,.mts,.m2ts,.ts";
const MAX_UPLOAD_MB = 4096;
const PLATFORM_RE = /(youtube\.com|youtu\.be|vimeo\.com|tiktok\.com|dailymotion\.com|facebook\.com|instagram\.com|twitter\.com|x\.com|twitch\.tv)/i;
type Tab = "upload" | "link";

function formatBytes(bytes?: number | null) {
  if (!bytes) return "—";
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  if (bytes < 1024 ** 3) return `${(bytes / 1024 / 1024).toFixed(2)} MB`;
  return `${(bytes / 1024 ** 3).toFixed(2)} GB`;
}
function formatDuration(seconds?: number | null) {
  if (seconds == null) return "—";
  const total = Math.round(seconds);
  const h = Math.floor(total / 3600), m = Math.floor((total % 3600) / 60), s = total % 60;
  return h > 0 ? `${h}:${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}` : `${m}:${String(s).padStart(2, "0")}`;
}
function sourceLabel(type: SourceVideo["source_type"]) {
  return type === "upload" ? "Upload" : type === "platform" ? "Platform URL" : "Direct URL";
}

export default function ImportVideoPage() {
  const token = useAppStore((s) => s.engineToken);
  const projects = useAppStore((s) => s.projects);
  const engine = useAppStore((s) => s.engine);
  const refresh = useAppStore((s) => s.refresh);

  const [projectId, setProjectId] = useState("");
  const [videos, setVideos] = useState<SourceVideo[]>([]);
  const [loadingVideos, setLoadingVideos] = useState(false);
  const [tab, setTab] = useState<Tab>("upload");
  const [job, setJob] = useState<ImportJob | null>(null);
  const [uploadRatio, setUploadRatio] = useState<number | null>(null);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);
  const [dragging, setDragging] = useState(false);
  const [url, setUrl] = useState("");
  const [linkType, setLinkType] = useState<"direct_url" | "platform">("direct_url");
  const [filename, setFilename] = useState("");
  const [preview, setPreview] = useState<SourceVideo | null>(null);
  const [history, setHistory] = useState<JobHistoryItem[]>([]);
  const [historyBusy, setHistoryBusy] = useState("");
  const fileInputRef = useRef<HTMLInputElement>(null);
  const uploadRef = useRef<{ abort: () => void } | null>(null);
  const aliveRef = useRef(true);
  const resumedRef = useRef(false);

  const HISTORY_KEY = "clipforge:lastImportJob";

  async function loadHistory() {
    try { setHistory((await getJobs({ type: "video_import", limit: 20 })).items); } catch { /* riwayat opsional */ }
  }

  function rememberJob(jobId: string) {
    try { window.localStorage.setItem(HISTORY_KEY, jobId); } catch { /* ignore */ }
  }
  function forgetJob() {
    try { window.localStorage.removeItem(HISTORY_KEY); } catch { /* ignore */ }
  }

  useEffect(() => {
    aliveRef.current = true;
    return () => { aliveRef.current = false; };
  }, []);

  useEffect(() => {
    if (!projectId && projects.length > 0) setProjectId(projects[0].id);
    if (projectId && !projects.some((p) => p.id === projectId)) setProjectId(projects[0]?.id ?? "");
  }, [projects, projectId]);

  async function loadVideos(pid = projectId) {
    if (!pid || !token) { setVideos([]); return; }
    setLoadingVideos(true);
    try { setVideos((await getVideos(pid)).items); }
    catch (e) { setError(e instanceof Error ? e.message : "Gagal memuat daftar video."); }
    finally { setLoadingVideos(false); }
  }

  useEffect(() => { if (token) loadVideos(); /* eslint-disable-next-line react-hooks/exhaustive-deps */ }, [projectId, token]);

  // Muat riwayat job import + lanjutkan job yang masih berjalan setelah refresh halaman.
  useEffect(() => {
    if (!token) return;
    loadHistory();
    if (resumedRef.current) return;
    resumedRef.current = true;
    let stored = "";
    try { stored = window.localStorage.getItem(HISTORY_KEY) || ""; } catch { /* ignore */ }
    if (!stored) return;
    (async () => {
      try {
        const current = await getJob(stored);
        if (!aliveRef.current) return;
        if (current.status === "pending" || current.status === "processing") {
          const metaPid = (current as any).meta?.project_id as string | undefined;
          if (metaPid) setProjectId(metaPid);
          setBusy(true);
          setJob(current);
          const finalJob = await followJob(stored);
          if (finalJob?.status === "completed") setNotice("Video berhasil diimpor dan diproses.");
          else if (finalJob?.status === "failed") setError(finalJob.error?.message || "Import video gagal.");
          if (metaPid) await loadVideos(metaPid); else await loadVideos();
          refresh().catch(() => undefined);
          if (finalJob) { setBusy(false); forgetJob(); loadHistory(); }
        } else {
          forgetJob();
        }
      } catch { forgetJob(); }
    })();
    /* eslint-disable-next-line react-hooks/exhaustive-deps */
  }, [token]);

  const detectedType = useMemo(() => (PLATFORM_RE.test(url) ? "platform" : "direct_url"), [url]);

  async function followJob(jobId: string) {
    for (;;) {
      if (!aliveRef.current) return null;
      const current = await getImportJob(jobId);
      if (!aliveRef.current) return null;
      setJob(current);
      if (current.status === "completed" || current.status === "failed" || current.status === "cancelled") return current;
      await new Promise((resolve) => setTimeout(resolve, 800));
    }
  }

  function resetProgress() { setJob(null); setUploadRatio(null); setError(""); setNotice(""); }

  async function afterJobFinished(current: ImportJob | null) {
    if (!current) return;
    if (current.status === "completed") {
      setNotice("Video berhasil diimpor dan diproses.");
      await loadVideos();
      refresh().catch(() => undefined);
    } else if (current.status === "cancelled") {
      setNotice("Import dibatalkan.");
      await loadVideos();
    } else if (current.status === "failed") {
      setError(current.error?.message || "Import video gagal.");
      await loadVideos();
    }
  }

  async function startUpload(file: File, allowDuplicate = false) {
    if (!projectId) { setError("Pilih atau buat project terlebih dahulu."); return; }
    resetProgress();
    const ext = `.${file.name.split(".").pop()?.toLowerCase() ?? ""}`;
    if (!ACCEPTED.split(",").includes(ext)) { setError(`Tipe file ${ext} tidak didukung. Gunakan: ${ACCEPTED}`); return; }
    if (file.size > MAX_UPLOAD_MB * 1024 * 1024) { setError(`Ukuran file melebihi batas ${MAX_UPLOAD_MB} MB.`); return; }
    setBusy(true);
    setUploadRatio(0);
    try {
      const upload = uploadVideoFile(projectId, file, (ratio) => setUploadRatio(ratio), allowDuplicate);
      uploadRef.current = upload;
      const started = await upload.promise;
      rememberJob(started.job_id);
      uploadRef.current = null;
      setUploadRatio(1);
      setJob({ id: started.job_id, type: "video_import", status: "pending", progress: 0, message: "Mengunggah selesai, memproses video...", error: null, result: null });
      const finalJob = await followJob(started.job_id);
      forgetJob();
      loadHistory();
      if (finalJob?.status === "failed" && finalJob.error?.code === "DUPLICATE_VIDEO" && !allowDuplicate) {
        if (window.confirm(`${finalJob.error.message}\n\nTetap impor salinan video ini?`)) {
          setBusy(false);
          await startUpload(file, true);
          return;
        }
      }
      await afterJobFinished(finalJob);
    } catch (e) {
      const code = (e as { code?: string }).code;
      if (code === "UPLOAD_ABORTED") setNotice("Upload dibatalkan.");
      else setError(e instanceof Error ? e.message : "Upload gagal.");
    } finally { uploadRef.current = null; setBusy(false); setUploadRatio(null); }
  }

  function onDrop(event: DragEvent<HTMLDivElement>) {
    event.preventDefault();
    setDragging(false);
    const file = event.dataTransfer.files?.[0];
    if (file && !busy) startUpload(file);
  }

  async function startLinkImport(allowDuplicate = false) {
    if (!projectId) { setError("Pilih atau buat project terlebih dahulu."); return; }
    if (!url.trim()) { setError("Masukkan URL video terlebih dahulu."); return; }
    resetProgress();
    setBusy(true);
    try {
      const sourceType = linkType === "platform" ? "platform" : "direct_url";
      const started = await importVideoFromUrl(projectId, { url: url.trim(), source_type: sourceType, filename: filename.trim() || undefined, allow_duplicate: allowDuplicate } as { url: string; source_type: "direct_url" | "platform"; filename?: string });
      rememberJob(started.job_id);
      loadHistory();
      const finalJob = await followJob(started.job_id);
      forgetJob();
      loadHistory();
      if (finalJob?.status === "failed" && finalJob.error?.code === "DUPLICATE_VIDEO" && !allowDuplicate) {
        if (window.confirm(`${finalJob.error.message}\n\nTetap impor salinan video ini?`)) {
          setBusy(false);
          await startLinkImport(true);
          return;
        }
      }
      await afterJobFinished(finalJob);
      if (finalJob?.status === "completed") { setUrl(""); setFilename(""); }
    } catch (e) {
      setError(e instanceof Error ? e.message : "Import URL gagal.");
    } finally { setBusy(false); }
  }

  async function retryHistory(item: JobHistoryItem) {
    const meta = item.meta || {};
    if (meta.kind === "url" && meta.url) {
      const pid = meta.project_id || projectId;
      if (!pid) { setError("Project untuk job ini tidak ditemukan."); return; }
      resetProgress();
      setBusy(true);
      setHistoryBusy(item.id);
      try {
        const started = await importVideoFromUrl(pid, {
          url: meta.url, source_type: meta.source_type === "platform" ? "platform" : "direct_url",
          filename: meta.filename || undefined, allow_duplicate: Boolean(meta.allow_duplicate),
        } as { url: string; source_type: "direct_url" | "platform"; filename?: string });
        rememberJob(started.job_id);
        await loadHistory();
        const finalJob = await followJob(started.job_id);
        forgetJob();
        await afterJobFinished(finalJob);
        await loadHistory();
      } catch (e) { setError(e instanceof Error ? e.message : "Gagal mengulang import."); }
      finally { forgetJob(); setBusy(false); setHistoryBusy(""); }
    } else {
      setError("Job upload tidak dapat diulang otomatis — unggah ulang file yang sama melalui tab Upload File.");
    }
  }

  async function cancelHistory(item: JobHistoryItem) {
    if (item.status !== "pending" && item.status !== "processing") return;
    setHistoryBusy(item.id);
    try { await cancelJob(item.id); if (item.id === job?.id) setBusy(false); await loadHistory(); }
    catch (e) { setError(e instanceof Error ? e.message : "Gagal membatalkan job."); }
    finally { setHistoryBusy(""); }
  }

  async function onCancel() {
    if (uploadRef.current) { uploadRef.current.abort(); return; }
    if (job && (job.status === "pending" || job.status === "processing")) {
      try { await cancelImportJob(job.id); } catch (e) { setError(e instanceof Error ? e.message : "Gagal membatalkan."); }
    }
  }

  async function onDelete(video: SourceVideo) {
    if (!window.confirm(`Hapus video "${video.original_filename}" beserta file, thumbnail, dan audionya?`)) return;
    try { await deleteVideo(video.id); await loadVideos(); refresh().catch(() => undefined); }
    catch (e) { setError(e instanceof Error ? e.message : "Gagal menghapus video."); }
  }

  const active = job && (job.status === "pending" || job.status === "processing");
  const progressValue = uploadRatio != null ? Math.round(uploadRatio * 100) : job?.progress ?? 0;

  return (
    <>
      <SectionTitle eyebrow="Phase 2 · Video Processing" title="Import Video" description="Impor video dari komputer atau dari link video. Semua file disimpan lokal di folder data aplikasi." />

      {!engine && <Card className="mb-6 border-amber-500/30 bg-amber-500/5 p-4 text-sm text-amber-300">Local Engine belum terhubung. Jalankan scripts\dev.ps1 lalu muat ulang halaman.</Card>}

      <Card className="mb-6 p-5">
        <div className="flex flex-wrap items-end gap-4">
          <div className="min-w-[260px] flex-1">
            <label className="mb-2 block text-sm font-medium" htmlFor="project">Project tujuan</label>
            <select id="project" value={projectId} onChange={(e) => { setProjectId(e.target.value); resetProgress(); }} className="w-full rounded-lg border border-border bg-background px-3 py-2 text-sm outline-none focus:border-primary">
              {projects.length === 0 && <option value="">Belum ada project</option>}
              {projects.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
            </select>
          </div>
          <div className="flex gap-2">
            {(["upload", "link"] as const).map((item) => (
              <button key={item} type="button" onClick={() => { setTab(item); resetProgress(); }} className={cn("flex items-center gap-2 rounded-lg border px-3.5 py-2 text-sm transition", tab === item ? "border-primary bg-primary/10 text-primary" : "border-border text-muted-foreground hover:bg-muted")}>
                {item === "upload" ? <UploadCloud size={15} /> : <Link2 size={15} />}
                {item === "upload" ? "Upload File" : "Import dari Link"}
              </button>
            ))}
          </div>
        </div>
        {projects.length === 0 && <p className="mt-3 text-xs text-muted-foreground">Belum ada project. <a className="text-primary hover:underline" href="/projects">Buat project</a> terlebih dahulu.</p>}
      </Card>

      <div className="grid gap-6 xl:grid-cols-[1.25fr_1fr]">
        <Card className="p-6">
          {tab === "upload" ? (
            <div>
              <h2 className="font-semibold">Upload file video</h2>
              <p className="mt-1 text-sm text-muted-foreground">MP4, MOV, MKV, WebM, AVI, M4V, TS · maksimal {MAX_UPLOAD_MB} MB.</p>
              <div
                onDragOver={(e) => { e.preventDefault(); setDragging(true); }}
                onDragLeave={() => setDragging(false)}
                onDrop={onDrop}
                onClick={() => !busy && fileInputRef.current?.click()}
                className={cn("mt-4 grid min-h-[190px] cursor-pointer place-items-center rounded-xl border border-dashed p-6 text-center transition", dragging ? "border-primary bg-primary/10" : "border-border hover:border-primary/60 hover:bg-muted/50", busy && "pointer-events-none opacity-60")}
              >
                <div>
                  <UploadCloud className="mx-auto mb-3 text-primary" size={34} />
                  <p className="text-sm font-medium">Tarik & lepas video di sini, atau klik untuk memilih</p>
                  <p className="mt-1 text-xs text-muted-foreground">File diunggah langsung ke Local Engine di komputer ini.</p>
                </div>
              </div>
              <input ref={fileInputRef} type="file" accept={ACCEPTED} className="hidden" onChange={(e) => { const file = e.target.files?.[0]; e.target.value = ""; if (file) startUpload(file); }} />
            </div>
          ) : (
            <form onSubmit={(event) => startLinkImport(false)}>
              <h2 className="font-semibold">Import dari link video</h2>
              <p className="mt-1 text-sm text-muted-foreground">Tempel URL video langsung (HTTPS) atau URL video platform publik.</p>
              <div className="mt-4 space-y-4">
                <div>
                  <label className="mb-2 block text-sm font-medium" htmlFor="url">URL video</label>
                  <Input id="url" value={url} onChange={(e) => { setUrl(e.target.value); setLinkType(PLATFORM_RE.test(e.target.value) ? "platform" : "direct_url"); }} placeholder="https://example.com/video.mp4 atau https://www.youtube.com/watch?v=..." disabled={busy} />
                </div>
                <div>
                  <span className="mb-2 block text-sm font-medium">Jenis sumber</span>
                  <div className="grid gap-2 sm:grid-cols-2">
                    {(["direct_url", "platform"] as const).map((item) => (
                      <button type="button" key={item} disabled={busy} onClick={() => setLinkType(item)} className={cn("rounded-lg border p-3 text-left text-sm transition", linkType === item ? "border-primary bg-primary/10" : "border-border hover:bg-muted")}>
                        <p className="font-medium">{item === "direct_url" ? "Direct video URL" : "Platform URL (yt-dlp)"}</p>
                        <p className="mt-1 text-xs text-muted-foreground">{item === "direct_url" ? "URL yang langsung mengarah ke file video." : "YouTube, Vimeo, TikTok, dll. Hanya konten publik."}</p>
                      </button>
                    ))}
                  </div>
                  {url && detectedType !== linkType && <p className="mt-2 text-xs text-amber-300">Terdeteksi sebagai {detectedType === "platform" ? "URL platform" : "direct video URL"}. Anda dapat mengubah pilihan di atas.</p>}
                </div>
                <div>
                  <label className="mb-2 block text-sm font-medium" htmlFor="filename">Nama file (opsional)</label>
                  <Input id="filename" value={filename} onChange={(e) => setFilename(e.target.value)} placeholder="podcast-episode-01.mp4" disabled={busy} maxLength={200} />
                </div>
                <Button type="submit" disabled={busy || !url.trim() || !projectId}>{busy ? <Loader2 className="mr-2 animate-spin" size={15} /> : <DownloadCloud className="mr-2" size={15} />}{busy ? "Memproses..." : "Download & Import"}</Button>
              </div>
            </form>
          )}

          {(busy || job) && (
            <div className="mt-6 rounded-xl border border-border bg-background/60 p-4">
              <div className="mb-2 flex items-center justify-between gap-3 text-sm">
                <span className="flex items-center gap-2 font-medium">
                  {active ? <Loader2 size={15} className="animate-spin text-primary" /> : job?.status === "completed" ? <CheckCircle2 size={15} className="text-emerald-300" /> : job?.status === "failed" ? <CircleAlert size={15} className="text-red-300" /> : <Clock3 size={15} className="text-muted-foreground" />}
                  {uploadRatio != null && uploadRatio < 1 ? `Mengunggah file... ${Math.round(uploadRatio * 100)}%` : job?.message || (job?.status === "completed" ? "Selesai" : "Menunggu...")}
                </span>
                <span className="text-xs text-muted-foreground">{progressValue}%</span>
              </div>
              <div className="h-2 overflow-hidden rounded-full bg-muted">
                <div className={cn("h-full rounded-full transition-all duration-300", job?.status === "failed" ? "bg-red-400" : "bg-primary")} style={{ width: `${Math.max(4, progressValue)}%` }} />
              </div>
              {job?.status === "processing" && <p className="mt-2 text-xs text-muted-foreground">Tahap: FFprobe metadata → thumbnail → ekstraksi audio 16 kHz mono.</p>}
              {active && <Button type="button" variant="outline" onClick={onCancel} className="mt-3"><X size={14} className="mr-2" /> Batalkan</Button>}
            </div>
          )}
          {error && <div className="mt-4 flex items-start gap-2 rounded-lg border border-red-500/30 bg-red-500/10 p-3 text-sm text-red-300"><CircleAlert size={16} className="mt-0.5 shrink-0" /> {error}</div>}
          {notice && <div className="mt-4 flex items-start gap-2 rounded-lg border border-emerald-500/30 bg-emerald-500/10 p-3 text-sm text-emerald-300"><CheckCircle2 size={16} className="mt-0.5 shrink-0" /> {notice}</div>}
        </Card>

        <Card className="p-6">
          <h2 className="font-semibold">Pipeline pemrosesan</h2>
          <p className="mt-1 text-sm text-muted-foreground">Dijalankan otomatis oleh Local Engine.</p>
          <ol className="mt-4 space-y-3 text-sm">
            {["Validasi file & keamanan URL", "Simpan file sumber ke data/uploads", "FFprobe membaca metadata", "Generate thumbnail (JPG)", "Ekstraksi audio WAV 16 kHz mono", "Simpan metadata ke SQLite"].map((step, index) => (
              <li key={step} className="flex items-center gap-3 text-muted-foreground"><span className="grid size-6 shrink-0 place-items-center rounded-full bg-primary/10 text-xs font-semibold text-primary">{index + 1}</span>{step}</li>
            ))}
          </ol>
          <p className="mt-4 border-t border-border pt-4 text-xs leading-5 text-muted-foreground">URL yang mengarah ke jaringan lokal/private ditolak (proteksi SSRF). Konten privat, login, atau DRM tidak didukung.</p>
        </Card>
      </div>

      <Card className="mt-6 p-5">
        <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
          <div>
            <h2 className="font-semibold">Riwayat import</h2>
            <p className="mt-1 text-xs text-muted-foreground">Status job import tersimpan lokal dan tetap ada setelah refresh. Job yang gagal karena URL bisa diulang.</p>
          </div>
          <Button type="button" variant="outline" className="px-2.5 py-1.5 text-xs" onClick={() => loadHistory()}><Clock3 size={13} className="mr-1.5" />Muat ulang riwayat</Button>
        </div>
        {history.length === 0 ? <p className="rounded-lg border border-dashed border-border p-4 text-center text-xs text-muted-foreground">Belum ada riwayat import.</p> : (
          <ul className="space-y-2">
            {history.map((item) => {
              const meta = item.meta || {};
              const activeJob = item.status === "pending" || item.status === "processing";
              const statusLabel = item.status === "pending" ? "Antre" : item.status === "processing" ? "Diproses" : item.status === "completed" ? "Selesai" : item.status === "failed" ? "Gagal" : "Dibatalkan";
              const tone = item.status === "completed" ? "success" : item.status === "failed" ? "warning" : item.status === "processing" ? "accent" : "neutral";
              return (
                <li key={item.id} className="rounded-lg border border-border p-3 text-sm">
                  <div className="flex flex-wrap items-start justify-between gap-2">
                    <div className="min-w-0 flex-1">
                      <div className="flex flex-wrap items-center gap-2">
                        <Badge tone={tone as "success" | "warning" | "accent" | "neutral"}>{statusLabel}</Badge>
                        <Badge>{meta.kind === "url" ? (meta.source_type === "platform" ? "Platform URL" : "Direct URL") : "Upload"}</Badge>
                        <span className="truncate text-xs font-medium" title={meta.url || meta.filename}>{meta.filename || meta.url || item.id.slice(0, 8)}</span>
                      </div>
                      <p className="mt-1 text-xs text-muted-foreground">{item.message}{item.error?.message && item.status === "failed" ? ` — ${item.error.message}` : ""}</p>
                      <p className="mt-0.5 text-[11px] text-muted-foreground">Diperbarui {new Date(item.updated_at).toLocaleString("id-ID")}{activeJob ? ` · ${Math.round(item.progress)}%` : ""}</p>
                      {activeJob && <div className="mt-2 h-1.5 overflow-hidden rounded-full bg-muted"><div className="h-full rounded-full bg-primary transition-all" style={{ width: `${Math.max(4, item.progress)}%` }} /></div>}
                    </div>
                    <div className="flex shrink-0 gap-2">
                      {activeJob && <Button type="button" variant="outline" className="px-2.5 py-1.5 text-xs" disabled={historyBusy === item.id} onClick={() => cancelHistory(item)}><X size={12} className="mr-1" />Batalkan</Button>}
                      {item.status === "failed" && meta.kind === "url" && <Button type="button" variant="outline" className="px-2.5 py-1.5 text-xs" disabled={busy || historyBusy === item.id} onClick={() => retryHistory(item)}>{historyBusy === item.id ? <Loader2 size={12} className="mr-1 animate-spin" /> : <DownloadCloud size={12} className="mr-1" />}Coba Lagi</Button>}
                    </div>
                  </div>
                </li>
              );
            })}
          </ul>
        )}
      </Card>

      <div className="mt-8 flex items-center justify-between">
        <div>
          <h2 className="text-lg font-semibold">Video di project ini</h2>
          <p className="text-sm text-muted-foreground">{videos.length} video tersimpan lokal.</p>
        </div>
        <Button variant="outline" onClick={() => loadVideos()} disabled={!projectId || loadingVideos}><FolderOpen size={15} className="mr-2" />{loadingVideos ? "Memuat..." : "Muat ulang"}</Button>
      </div>

      {videos.length === 0 ? (
        <Card className="mt-4 grid min-h-[170px] place-items-center border-dashed">
          <div className="text-center text-sm text-muted-foreground"><Film className="mx-auto mb-2" /> Belum ada video yang diimpor ke project ini.</div>
        </Card>
      ) : (
        <div className="mt-4 grid gap-4 md:grid-cols-2 xl:grid-cols-3">
          {videos.map((video) => (
            <Card key={video.id} className="overflow-hidden">
              <button type="button" onClick={() => video.status === "ready" && setPreview(video)} className="relative block aspect-video w-full overflow-hidden bg-black/40" aria-label={`Preview ${video.original_filename}`}>
                {video.thumbnail_path ? (
                  // eslint-disable-next-line @next/next/no-img-element
                  <img src={videoAssetUrl(video.id, "thumbnail")} alt={`Thumbnail ${video.original_filename}`} className="h-full w-full object-contain" />
                ) : (
                  <span className="grid h-full place-items-center text-xs text-muted-foreground"><Film size={28} /></span>
                )}
                <span className="absolute left-2 top-2"><Badge tone={video.source_type === "upload" ? "accent" : "warning"}>{sourceLabel(video.source_type)}</Badge></span>
                {video.duration_seconds != null && <span className="absolute bottom-2 right-2 rounded bg-black/70 px-1.5 py-0.5 text-xs text-white">{formatDuration(video.duration_seconds)}</span>}
              </button>
              <div className="p-4">
                <div className="flex items-start justify-between gap-2">
                  <p className="line-clamp-2 text-sm font-medium" title={video.original_filename}>{video.original_filename}</p>
                  <button onClick={() => onDelete(video)} className="shrink-0 text-muted-foreground transition hover:text-red-300" aria-label="Hapus video"><Trash2 size={15} /></button>
                </div>
                <dl className="mt-3 grid grid-cols-2 gap-x-3 gap-y-1.5 text-xs">
                  <Meta label="Ukuran" value={formatBytes(video.file_size_bytes)} />
                  <Meta label="Resolusi" value={video.width && video.height ? `${video.width}×${video.height}` : "—"} />
                  <Meta label="Frame rate" value={video.fps ? `${video.fps.toFixed(2)} fps` : "—"} />
                  <Meta label="Durasi" value={formatDuration(video.duration_seconds)} />
                  <Meta label="Video codec" value={video.video_codec || "—"} />
                  <Meta label="Audio" value={video.has_audio ? `${video.audio_codec ?? "audio"} · ${video.audio_status === "ready" ? "WAV siap" : video.audio_status}` : "Tidak ada audio"} />
                </dl>
                {video.status !== "ready" && <p className="mt-3 text-xs text-amber-300">Status: {video.status}{video.error_message ? ` — ${video.error_message}` : ""}</p>}
              </div>
            </Card>
          ))}
        </div>
      )}

      {preview && (
        <div className="fixed inset-0 z-50 grid place-items-center bg-black/80 p-4 backdrop-blur-sm" onClick={() => setPreview(null)}>
          <div className="w-full max-w-4xl rounded-2xl border border-border bg-card p-4 shadow-2xl" onClick={(e) => e.stopPropagation()}>
            <div className="mb-3 flex items-center justify-between gap-3">
              <div><p className="font-medium">{preview.original_filename}</p><p className="text-xs text-muted-foreground">{preview.width}×{preview.height} · {formatDuration(preview.duration_seconds)} · {formatBytes(preview.file_size_bytes)}</p></div>
              <button onClick={() => setPreview(null)} className="rounded-lg p-2 text-muted-foreground hover:bg-muted hover:text-foreground" aria-label="Tutup preview"><X size={18} /></button>
            </div>
            {/* Token dikirim lewat query karena elemen <video> tidak bisa mengirim header */}
            <video key={preview.id} src={videoAssetUrl(preview.id, "file")} poster={preview.thumbnail_path ? videoAssetUrl(preview.id, "thumbnail") : undefined} controls className="max-h-[72vh] w-full rounded-lg bg-black" />
          </div>
        </div>
      )}
    </>
  );
}

function Meta({ label, value }: { label: string; value: string }) {
  return <div><dt className="text-muted-foreground">{label}</dt><dd className="font-medium text-foreground/90">{value}</dd></div>;
}
