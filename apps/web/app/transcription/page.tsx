"use client";
import { useEffect, useMemo, useRef, useState } from "react";
import { AudioLines, CheckCircle2, CircleAlert, Clock3, Copy, Languages, Loader2, Play, Sparkles, Trash2, X } from "lucide-react";
import { Badge, Button, Card, SectionTitle } from "@/components/ui";
import {
  alignTranscriptWords, cancelJob, deleteTranscript, getJob, getTranscriptionOptions, getVideoTranscription, getVideos,
  ImportJob, SourceVideo, startTranscription, TranscriptionOptions, Transcript, videoAssetUrl,
} from "@/lib/engine";
import { useAppStore } from "@/stores/app-store";
import { cn, formatDate } from "@/lib/utils";

function formatTs(seconds: number) {
  const total = Math.max(0, Math.floor(seconds));
  const m = Math.floor(total / 60), s = total % 60;
  return `${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`;
}

export default function TranscriptionPage() {
  const token = useAppStore((s) => s.engineToken);
  const projects = useAppStore((s) => s.projects);
  const engine = useAppStore((s) => s.engine);

  const [projectId, setProjectId] = useState("");
  const [videos, setVideos] = useState<SourceVideo[]>([]);
  const [videoId, setVideoId] = useState("");
  const [options, setOptions] = useState<TranscriptionOptions | null>(null);
  const [model, setModel] = useState("");
  const [language, setLanguage] = useState("auto");
  const [transcript, setTranscript] = useState<Transcript | null>(null);
  const [loadingTranscript, setLoadingTranscript] = useState(false);
  const [job, setJob] = useState<ImportJob | null>(null);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [activeSegment, setActiveSegment] = useState<number | null>(null);
  const videoRef = useRef<HTMLVideoElement>(null);
  const aliveRef = useRef(true);
  const selectedVideoRef = useRef("");

  useEffect(() => {
    aliveRef.current = true;
    return () => { aliveRef.current = false; };
  }, []);
  useEffect(() => { selectedVideoRef.current = videoId; }, [videoId]);

  useEffect(() => {
    if (!projectId && projects.length > 0) setProjectId(projects[0].id);
    if (projectId && !projects.some((p) => p.id === projectId)) { setProjectId(projects[0]?.id ?? ""); setVideoId(""); }
  }, [projects, projectId]);

  useEffect(() => {
    if (!token) return;
    getTranscriptionOptions().then((data) => { setOptions(data); setModel((current) => current || data.default_model); }).catch((e) => setError(e instanceof Error ? e.message : "Gagal memuat opsi transkripsi."));
  }, [token]);

  useEffect(() => {
    if (!token || !projectId) { setVideos([]); return; }
    getVideos(projectId).then(({ items }) => {
      setVideos(items);
      setVideoId((current) => (items.some((v) => v.id === current) ? current : items.find((v) => v.status === "ready" && v.has_audio)?.id ?? ""));
    }).catch((e) => setError(e instanceof Error ? e.message : "Gagal memuat video."));
  }, [projectId, token]);

  useEffect(() => {
    if (!token || !videoId) { setTranscript(null); return; }
    setLoadingTranscript(true);
    setActiveSegment(null);
    getVideoTranscription(videoId)
      .then(({ transcript: current }) => { if (aliveRef.current) setTranscript(current); })
      .catch((e) => setError(e instanceof Error ? e.message : "Gagal memuat transkrip."))
      .finally(() => setLoadingTranscript(false));
  }, [videoId, token]);

  const selectedVideo = useMemo(() => videos.find((v) => v.id === videoId) ?? null, [videos, videoId]);
  const languageName = (code: string | null) => options?.languages.find((l) => l.code === code)?.name ?? code ?? "—";
  const active = job && (job.status === "pending" || job.status === "processing");
  const busy = !!active;

  async function followJob(jobId: string) {
    for (;;) {
      if (!aliveRef.current) return null;
      const current = await getJob(jobId);
      if (!aliveRef.current) return null;
      setJob(current);
      if (current.status === "completed" || current.status === "failed" || current.status === "cancelled") return current;
      await new Promise((resolve) => setTimeout(resolve, 1000));
    }
  }

  async function loadTranscript(targetVideoId: string) {
    try { setTranscript((await getVideoTranscription(targetVideoId)).transcript); }
    catch (e) { setError(e instanceof Error ? e.message : "Gagal memuat transkrip."); }
  }

  async function onStart() {
    if (!videoId || !model) return;
    setError(""); setNotice("");
    try {
      const started = await startTranscription(videoId, { model, language });
      const ownerVideoId = videoId;
      setJob({ id: started.job_id, type: "transcription", status: "pending", progress: 0, message: "Menunggu antrean transkripsi", error: null, result: null });
      const finished = await followJob(started.job_id);
      if (!finished) return;
      if (finished.status === "completed") {
        setNotice(`Transkripsi selesai: ${finished.result?.segments ?? 0} segmen.`);
        if (selectedVideoRef.current === ownerVideoId) await loadTranscript(ownerVideoId);
      } else if (finished.status === "cancelled") {
        setNotice("Transkripsi dibatalkan.");
      } else {
        setError(finished.error?.message || "Transkripsi gagal.");
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : "Transkripsi gagal dimulai.");
    }
  }

  async function onCancelJob() {
    if (!job || !active) return;
    try { await cancelJob(job.id); } catch (e) { setError(e instanceof Error ? e.message : "Gagal membatalkan."); }
  }

  async function onGenerateWords() {
    if (!videoId || !transcript) return;
    setError(""); setNotice("");
    try {
      const started = await alignTranscriptWords(videoId, { model: transcript.model_name, language: transcript.language || "auto" });
      setJob({ id: started.job_id, type: "transcription", status: "pending", progress: 0, message: "Membuat word timestamps...", error: null, result: null });
      const finished = await followJob(started.job_id);
      if (!finished) return;
      if (finished.status === "completed") {
        setNotice(`Word timestamps selesai: ${finished.result?.words ?? 0} kata pada ${finished.result?.segments ?? 0} segmen.`);
        if (selectedVideoRef.current === videoId) await loadTranscript(videoId);
      } else if (finished.status === "cancelled") setNotice("Pembuatan word timestamps dibatalkan.");
      else setError(finished.error?.message || "Gagal membuat word timestamps.");
    } catch (e) { setError(e instanceof Error ? e.message : "Gagal membuat word timestamps."); }
  }

  async function onDeleteTranscript() {
    if (!transcript || !window.confirm("Hapus transkrip video ini?")) return;
    try { await deleteTranscript(transcript.id); setTranscript(null); setNotice("Transkrip dihapus."); }
    catch (e) { setError(e instanceof Error ? e.message : "Gagal menghapus transkrip."); }
  }

  async function onCopy() {
    if (!transcript) return;
    try { await navigator.clipboard.writeText(transcript.segments.map((s) => s.text).join(" ")); setNotice("Teks transkrip disalin ke clipboard."); }
    catch { setError("Clipboard tidak tersedia di browser ini."); }
  }

  function seekTo(segmentIndex: number, start: number) {
    const video = videoRef.current;
    setActiveSegment(segmentIndex);
    if (!video) return;
    video.currentTime = Math.max(0, start);
    video.play().catch(() => undefined);
  }

  function onTimeUpdate() {
    if (!transcript || !videoRef.current) return;
    const time = videoRef.current.currentTime;
    const current = transcript.segments.find((s) => time >= s.start_time && time < s.end_time);
    setActiveSegment(current ? current.index : null);
  }

  return (
    <>
      <SectionTitle eyebrow="Phase 3 · Local Speech-to-Text" title="Transcription" description="Transkripsi audio menjadi teks bertimestamp dengan Faster-Whisper — sepenuhnya lokal di komputer ini." />

      {!engine && <Card className="mb-6 border-amber-500/30 bg-amber-500/5 p-4 text-sm text-amber-300">Local Engine belum terhubung. Jalankan scripts\dev.ps1 lalu muat ulang halaman.</Card>}
      {options && !options.available && <Card className="mb-6 border-amber-500/30 bg-amber-500/5 p-4 text-sm text-amber-300">Faster-Whisper belum terpasang. Jalankan scripts\setup.ps1 lalu restart Local Engine.</Card>}
      {error && <div className="mb-4 flex items-start gap-2 rounded-lg border border-red-500/30 bg-red-500/10 p-3 text-sm text-red-300"><CircleAlert size={16} className="mt-0.5 shrink-0" /> {error}</div>}
      {notice && <div className="mb-4 flex items-start gap-2 rounded-lg border border-emerald-500/30 bg-emerald-500/10 p-3 text-sm text-emerald-300"><CheckCircle2 size={16} className="mt-0.5 shrink-0" /> {notice}</div>}

      <Card className="mb-6 p-5">
        <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-[1fr_1.3fr_.8fr_.9fr_auto] xl:items-end">
          <Field label="Project" htmlFor="project">
            <select id="project" value={projectId} onChange={(e) => { setProjectId(e.target.value); setVideoId(""); setJob(null); }} className="w-full rounded-lg border border-border bg-background px-3 py-2 text-sm outline-none focus:border-primary">
              {projects.length === 0 && <option value="">Belum ada project</option>}
              {projects.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
            </select>
          </Field>
          <Field label="Video sumber" htmlFor="video">
            <select id="video" value={videoId} onChange={(e) => { setVideoId(e.target.value); setJob(null); }} className="w-full rounded-lg border border-border bg-background px-3 py-2 text-sm outline-none focus:border-primary">
              {videos.length === 0 && <option value="">Belum ada video</option>}
              {videos.filter((v) => v.status === "ready").map((v) => (
                <option key={v.id} value={v.id} disabled={!v.has_audio}>{v.original_filename}{v.has_audio ? "" : " (tanpa audio)"}</option>
              ))}
            </select>
          </Field>
          <Field label="Model Whisper" htmlFor="model">
            <select id="model" value={model} onChange={(e) => setModel(e.target.value)} disabled={busy} className="w-full rounded-lg border border-border bg-background px-3 py-2 text-sm outline-none focus:border-primary">
              {(options?.models ?? ["tiny", "base", "small", "medium", "large-v3"]).map((m) => <option key={m} value={m}>{m}{m === options?.default_model ? " (default)" : ""}{options?.loaded_models.includes(m) ? " · termuat" : ""}</option>)}
            </select>
          </Field>
          <Field label="Bahasa" htmlFor="language">
            <select id="language" value={language} onChange={(e) => setLanguage(e.target.value)} disabled={busy} className="w-full rounded-lg border border-border bg-background px-3 py-2 text-sm outline-none focus:border-primary">
              {(options?.languages ?? [{ code: "auto", name: "Deteksi otomatis" }]).map((l) => <option key={l.code} value={l.code}>{l.name}</option>)}
            </select>
          </Field>
          <Button type="button" onClick={onStart} disabled={busy || !videoId || !model || !options?.available} className="h-[38px]">
            {busy ? <Loader2 size={15} className="mr-2 animate-spin" /> : <AudioLines size={15} className="mr-2" />}
            {busy ? "Memproses..." : transcript ? "Transkripsi Ulang" : "Mulai Transkripsi"}
          </Button>
        </div>
        {selectedVideo && (
          <p className="mt-3 text-xs text-muted-foreground">
            {selectedVideo.width}×{selectedVideo.height} · {formatTs(selectedVideo.duration_seconds ?? 0)} · audio {selectedVideo.audio_status === "ready" ? "siap (WAV 16 kHz mono)" : "tidak tersedia"} · mesin {options?.device ?? "cpu"}/{options?.compute_type ?? "int8"}
          </p>
        )}
        {projects.length === 0 && <p className="mt-3 text-xs text-muted-foreground">Belum ada project. <a className="text-primary hover:underline" href="/projects">Buat project</a> lalu <a className="text-primary hover:underline" href="/import-video">impor video</a> terlebih dahulu.</p>}
      </Card>

      {job && (
        <Card className="mb-6 p-5">
          <div className="mb-2 flex items-center justify-between gap-3 text-sm">
            <span className="flex items-center gap-2 font-medium">
              {active ? <Loader2 size={15} className="animate-spin text-primary" /> : job.status === "completed" ? <CheckCircle2 size={15} className="text-emerald-300" /> : job.status === "failed" ? <CircleAlert size={15} className="text-red-300" /> : <Clock3 size={15} className="text-muted-foreground" />}
              {job.message}
            </span>
            <span className="text-xs text-muted-foreground">{Math.round(job.progress)}%</span>
          </div>
          <div className="h-2 overflow-hidden rounded-full bg-muted">
            <div className={cn("h-full rounded-full transition-all duration-500", job.status === "failed" ? "bg-red-400" : job.status === "cancelled" ? "bg-amber-400" : "bg-primary")} style={{ width: `${Math.max(3, job.progress)}%` }} />
          </div>
          <div className="mt-2 flex items-center justify-between gap-3">
            <p className="text-xs text-muted-foreground">Model diunduh sekali ke data\models saat pertama kali dipakai. Transkripsi berjalan di CPU secara lokal.</p>
            {active && <Button type="button" variant="outline" onClick={onCancelJob}><X size={14} className="mr-2" /> Batalkan</Button>}
          </div>
        </Card>
      )}

      <div className="grid gap-6 xl:grid-cols-[1.05fr_1.25fr]">
        <Card className="p-5">
          <h2 className="mb-3 font-semibold">Preview video</h2>
          {selectedVideo ? (
            // eslint-disable-next-line jsx-a11y/media-has-caption
            <video key={selectedVideo.id} ref={videoRef} src={videoAssetUrl(selectedVideo.id, "file")} poster={selectedVideo.thumbnail_path ? videoAssetUrl(selectedVideo.id, "thumbnail") : undefined} controls onTimeUpdate={onTimeUpdate} className="max-h-[420px] w-full rounded-lg bg-black" />
          ) : (
            <div className="grid aspect-video w-full place-items-center rounded-lg border border-dashed border-border text-sm text-muted-foreground">Pilih video untuk melihat preview.</div>
          )}
          <p className="mt-3 text-xs text-muted-foreground">Klik segmen transkrip untuk melompat ke timestamp-nya di video.</p>
          <div className="mt-4 rounded-lg border border-border bg-background/50 p-3 text-xs leading-5 text-muted-foreground">
            <p className="mb-1 font-medium text-foreground/90">Tips model</p>
            tiny/base paling cepat untuk uji coba · small seimbang untuk sebagian besar video · medium/large-v3 lebih akurat tetapi lambat di CPU tanpa GPU.
          </div>
        </Card>

        <Card className="flex min-h-[420px] flex-col p-5">
          <div className="mb-3 flex flex-wrap items-start justify-between gap-3">
            <div>
              <h2 className="font-semibold">Transcript</h2>
              <p className="mt-1 text-xs text-muted-foreground">
                {transcript ? `${transcript.model_name} · ${languageName(transcript.language)}${transcript.language_probability ? ` (${Math.round(transcript.language_probability * 100)}%)` : ""} · ${transcript.segment_count} segmen · ${transcript.word_count} kata · ${formatDate(transcript.completed_at ?? transcript.created_at ?? undefined)}` : "Belum ada transkrip untuk video ini."}
              </p>
            </div>
            {transcript && (
              <div className="flex gap-2">
                <Button type="button" variant="outline" onClick={onCopy}><Copy size={14} className="mr-2" /> Salin teks</Button>
                <Button type="button" variant="outline" onClick={onDeleteTranscript}><Trash2 size={14} className="mr-2" /> Hapus</Button>
              </div>
            )}
          </div>
          {loadingTranscript ? (
            <div className="grid flex-1 place-items-center text-sm text-muted-foreground"><Loader2 className="animate-spin" /></div>
          ) : transcript ? (
            <>
              <div className="mb-3 flex flex-wrap items-center gap-2">
                {(transcript.word_timestamp_count ?? 0) > 0
                  ? <Badge tone="success">Word timestamps tersedia · {transcript.word_timestamp_count} kata</Badge>
                  : <><Badge tone="warning">Segment timestamps only</Badge><Button type="button" variant="outline" className="px-2.5 py-1 text-xs" onClick={onGenerateWords} disabled={busy}><Sparkles size={12} className="mr-1.5" />Generate Word Timestamps</Button></>}
                <Badge tone="accent"><Languages size={12} className="mr-1" /> {languageName(transcript.language)}</Badge>
                <Badge tone="success">completed</Badge>
                <Badge>{formatTs(transcript.duration)}</Badge>
              </div>
              <ol className="max-h-[560px] flex-1 space-y-1.5 overflow-y-auto pr-1">
                {transcript.segments.map((segment) => (
                  <li key={segment.id}>
                    <button type="button" onClick={() => seekTo(segment.index, segment.start_time)} className={cn("group flex w-full items-start gap-3 rounded-lg border px-3 py-2 text-left transition", activeSegment === segment.index ? "border-primary/60 bg-primary/10" : "border-transparent hover:border-border hover:bg-muted/60")}>
                      <span className="mt-0.5 flex shrink-0 items-center gap-1 font-mono text-[11px] text-primary"><Play size={10} className="opacity-0 transition group-hover:opacity-100" />{formatTs(segment.start_time)}</span>
                      <span className="text-sm leading-6">{segment.text}</span>
                    </button>
                  </li>
                ))}
              </ol>
            </>
          ) : (
            <div className="grid flex-1 place-items-center rounded-lg border border-dashed border-border p-8 text-center">
              <div>
                <AudioLines className="mx-auto mb-3 text-muted-foreground" size={28} />
                <p className="text-sm text-muted-foreground">Pilih video yang memiliki audio, lalu klik <strong className="text-foreground">Mulai Transkripsi</strong>.</p>
                <p className="mt-1 text-xs text-muted-foreground">Hasil transkrip disimpan di SQLite beserta timestamp tiap segmen.</p>
              </div>
            </div>
          )}
        </Card>
      </div>
    </>
  );
}

function Field({ label, htmlFor, children }: { label: string; htmlFor: string; children: React.ReactNode }) {
  return <div><label className="mb-2 block text-sm font-medium" htmlFor={htmlFor}>{label}</label>{children}</div>;
}
