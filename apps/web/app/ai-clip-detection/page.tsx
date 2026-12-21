"use client";
import { useEffect, useMemo, useRef, useState } from "react";
import { AlertTriangle, CheckCircle2, CircleAlert, Copy, ExternalLink, Loader2, Play, RefreshCw, Sparkles, Trash2, X } from "lucide-react";
import { Badge, Button, Card, Input, SectionTitle } from "@/components/ui";
import { cn } from "@/lib/utils";
import { useAppStore } from "@/stores/app-store";
import {
  cancelJob, createClipFromCandidate, deleteCandidate, detectClipCandidates, getClipCandidates, getJob, getVideos,
  SourceVideo, ClipCandidate, DetectionOptions, detectOptions, startAutoPipeline, videoAssetUrl,
} from "@/lib/engine";

function timecode(seconds: number) {
  const total = Math.max(0, Math.round(seconds));
  const m = Math.floor(total / 60), s = total % 60;
  return `${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`;
}
function scoreTone(score: number): "success" | "accent" | "warning" { return score >= 75 ? "success" : score >= 50 ? "accent" : "warning"; }
function scoreLabel(score: number) { return score >= 75 ? "Kuat" : score >= 50 ? "Layak" : "Lemah"; }
function formatBytes(bytes?: number | null) { if (!bytes) return "—"; if (bytes < 1024 ** 2) return `${(bytes / 1024).toFixed(1)} KB`; return `${(bytes / 1024 / 1024).toFixed(1)} MB`; }

export default function AICLIPDetectionPage() {
  const token = useAppStore((s) => s.engineToken);
  const projects = useAppStore((s) => s.projects);
  const engine = useAppStore((s) => s.engine);
  const [projectId, setProjectId] = useState("");
  const [videos, setVideos] = useState<SourceVideo[]>([]);
  const [videoId, setVideoId] = useState("");
  const [options, setOptions] = useState<DetectionOptions | null>(null);
  const [preset, setPreset] = useState("30-60");
  const [customMin, setCustomMin] = useState("30");
  const [customMax, setCustomMax] = useState("60");
  const [maxCandidates, setMaxCandidates] = useState(8);
  const [candidates, setCandidates] = useState<ClipCandidate[]>([]);
  const [job, setJob] = useState<any>(null);
  const [preview, setPreview] = useState<ClipCandidate | null>(null);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);
  const videoRef = useRef<HTMLVideoElement>(null);
  const aliveRef = useRef(true);

  useEffect(() => { aliveRef.current = true; return () => { aliveRef.current = false; }; }, []);
  useEffect(() => {
    if (!projectId && projects.length) setProjectId(projects[0].id);
    if (projectId && !projects.some((p) => p.id === projectId)) setProjectId(projects[0]?.id ?? "");
  }, [projects, projectId]);
  useEffect(() => {
    if (!token) return;
    detectOptions().then((data) => { setOptions(data); setPreset(data.default_preset); setMaxCandidates(data.max_candidates.default); }).catch((e) => setError(e.message));
  }, [token]);
  useEffect(() => {
    if (!token || !projectId) { setVideos([]); return; }
    getVideos(projectId).then(({ items }) => { setVideos(items); setVideoId((current) => items.some((v) => v.id === current) ? current : items.find((v) => v.status === "ready")?.id ?? ""); }).catch((e) => setError(e.message));
  }, [projectId, token]);
  useEffect(() => {
    if (!token || !videoId) { setCandidates([]); return; }
    getClipCandidates(videoId).then(({ items }) => setCandidates(items)).catch((e) => setError(e.message));
  }, [videoId, token]);

  const selectedVideo = useMemo(() => videos.find((v) => v.id === videoId) ?? null, [videos, videoId]);
  const hasTranscript = selectedVideo?.has_transcript ?? false;
  const active = job && (job.status === "pending" || job.status === "processing");

  async function followJob(id: string) {
    for (;;) {
      if (!aliveRef.current) return null;
      const current = await getJob(id);
      setJob(current);
      if (["completed", "failed", "cancelled"].includes(current.status)) return current;
      await new Promise((resolve) => setTimeout(resolve, 900));
    }
  }
  async function startDetection() {
    if (!videoId || !hasTranscript) return;
    setBusy(true); setError(""); setNotice("");
    try {
      const started = await detectClipCandidates(videoId, { target_duration_preset: preset, custom_min_seconds: preset === "custom" ? Number(customMin) : undefined, custom_max_seconds: preset === "custom" ? Number(customMax) : undefined, max_candidates: maxCandidates });
      const finished = await followJob(started.job_id);
      if (finished?.status === "completed") {
        setNotice(finished.message);
        setCandidates((await getClipCandidates(videoId)).items);
      } else if (finished?.status === "cancelled") setNotice("Deteksi dibatalkan.");
      else setError(finished?.error?.message || "Deteksi AI gagal.");
    } catch (e) { setError(e instanceof Error ? e.message : "Deteksi AI gagal dimulai."); }
    finally { setBusy(false); }
  }
  async function cancelDetection() { if (job && active) { try { await cancelJob(job.id); } catch (e) { setError(e instanceof Error ? e.message : "Gagal membatalkan."); } } }
  async function runAutoPipeline() {
    if (!videoId || !selectedVideo) return;
    if (!window.confirm("Jalankan Auto Pipeline?\n\n1) Transkripsi (jika belum ada) → 2) Deteksi klip AI → 3) Buat 3 clip draft dari kandidat teratas.\n\nProses bisa memakan waktu beberapa menit.")) return;
    setBusy(true); setError(""); setNotice("");
    try {
      const started = await startAutoPipeline(videoId, {
        target_duration_preset: preset, custom_min_seconds: preset === "custom" ? Number(customMin) : undefined,
        custom_max_seconds: preset === "custom" ? Number(customMax) : undefined, max_candidates: maxCandidates, create_top_clips: 3,
      });
      setNotice(started.needs_transcription ? "Auto pipeline dimulai: transkripsi → deteksi → buat clip..." : "Auto pipeline dimulai: transkrip sudah ada, langsung deteksi → buat clip...");
      const finished = await followJob(started.job_id);
      if (!finished) return;
      if (finished.status === "completed") {
        const result = finished.result || {};
        setNotice(`Auto pipeline selesai: ${result.candidates ?? 0} kandidat, ${result.clip_ids?.length ?? 0} clip draft dibuat${result.transcribed ? " (transkripsi otomatis)" : ""}. Buka Clip Editor untuk mengedit clip.`);
        setCandidates((await getClipCandidates(videoId)).items);
      } else if (finished.status === "cancelled") setNotice("Auto pipeline dibatalkan.");
      else setError(finished.error?.message || "Auto pipeline gagal.");
    } catch (e) { setError(e instanceof Error ? e.message : "Auto pipeline gagal dimulai."); }
    finally { setBusy(false); }
  }
  function playCandidate(candidate: ClipCandidate) {
    setPreview(candidate);
    window.setTimeout(() => { if (videoRef.current) { videoRef.current.currentTime = candidate.start_time; videoRef.current.play().catch(() => undefined); } }, 150);
  }
  function onTimeUpdate() { if (preview && videoRef.current && videoRef.current.currentTime >= preview.end_time) { videoRef.current.pause(); } }
  async function removeCandidate(candidate: ClipCandidate) {
    if (!window.confirm(`Hapus kandidat "${candidate.title}"?`)) return;
    try { await deleteCandidate(candidate.id); setCandidates((current) => current.filter((item) => item.id !== candidate.id)); } catch (e) { setError(e instanceof Error ? e.message : "Gagal menghapus kandidat."); }
  }
  async function copyCandidate(candidate: ClipCandidate) { await navigator.clipboard.writeText(`${candidate.title}\n\nHook: ${candidate.hook}\n\n${candidate.transcript}`); setNotice("Kandidat disalin ke clipboard."); }

  return <>
    <SectionTitle eyebrow="Phase 4 · Contextual AI" title="AI Clip Detection" description="Temukan momen terbaik dari transkrip menggunakan analisis sliding window. Score adalah estimasi kualitas, bukan jaminan viral." action={<Button variant="outline" onClick={() => videoId && getClipCandidates(videoId).then(({ items }) => setCandidates(items))}><RefreshCw size={15} className="mr-2" /> Muat ulang</Button>} />
    {!engine && <Card className="mb-5 border-amber-500/30 bg-amber-500/5 p-4 text-sm text-amber-300">Local Engine belum terhubung. Jalankan scripts\dev.ps1.</Card>}
    {error && <div className="mb-4 flex gap-2 rounded-lg border border-red-500/30 bg-red-500/10 p-3 text-sm text-red-300"><CircleAlert size={16} /> {error}</div>}
    {notice && <div className="mb-4 flex flex-wrap items-center gap-2 rounded-lg border border-emerald-500/30 bg-emerald-500/10 p-3 text-sm text-emerald-300"><CheckCircle2 size={16} /> <span className="flex-1">{notice}</span>{notice.includes("Auto pipeline selesai") && <a href="/clip-editor" className="font-medium underline">Buka Clip Editor</a>}</div>}

    <Card className="mb-6 p-5">
      <div className="grid gap-4 lg:grid-cols-[1fr_1.4fr]">
        <Field label="Project" htmlFor="project"><select id="project" value={projectId} onChange={(e) => setProjectId(e.target.value)} className="select"><option value="">Pilih project</option>{projects.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}</select></Field>
        <Field label="Video sumber" htmlFor="video"><select id="video" value={videoId} onChange={(e) => setVideoId(e.target.value)} className="select"><option value="">Pilih video</option>{videos.filter((v) => v.status === "ready").map((v) => <option key={v.id} value={v.id}>{v.original_filename}{!v.has_transcript ? " · belum ditranskrip" : ""}</option>)}</select></Field>
      </div>
      {selectedVideo && !hasTranscript && <div className="mt-4 flex items-start gap-2 rounded-lg border border-amber-500/30 bg-amber-500/10 p-3 text-sm text-amber-300"><AlertTriangle size={16} className="mt-0.5 shrink-0" /><span>Video belum memiliki transkrip. Deteksi diblokir. <a href="/transcription" className="font-medium underline">Buka Transcription</a> untuk menjalankan Faster-Whisper terlebih dahulu.</span></div>}
      <div className="mt-5 border-t border-border pt-5">
        <p className="mb-3 text-xs font-semibold uppercase tracking-[.16em] text-muted-foreground">Target durasi klip</p>
        <div className="grid gap-2 sm:grid-cols-4">{(options?.presets ?? [{ key: "15-30", label: "15–30 detik" }, { key: "30-60", label: "30–60 detik" }, { key: "60-90", label: "60–90 detik" }, { key: "custom", label: "Custom" }]).map((item: any) => <button key={item.key} type="button" disabled={busy} onClick={() => setPreset(item.key)} className={cn("rounded-lg border p-3 text-left text-sm transition", preset === item.key ? "border-primary bg-primary/10 text-primary" : "border-border text-muted-foreground hover:bg-muted")}><span className="font-medium">{item.label}</span>{item.target_min && <span className="mt-1 block text-xs opacity-70">{item.target_min}–{item.target_max} detik</span>}</button>)}</div>
        {preset === "custom" && <div className="mt-3 grid max-w-sm grid-cols-2 gap-3"><Field label="Minimum (detik)" htmlFor="min"><Input id="min" type="number" min={5} max={600} value={customMin} onChange={(e) => setCustomMin(e.target.value)} /></Field><Field label="Maksimum (detik)" htmlFor="max"><Input id="max" type="number" min={5} max={600} value={customMax} onChange={(e) => setCustomMax(e.target.value)} /></Field></div>}
        <div className="mt-4 flex flex-wrap items-end gap-4"><Field label="Maks. kandidat" htmlFor="count"><Input id="count" type="number" min={3} max={15} value={maxCandidates} onChange={(e) => setMaxCandidates(Number(e.target.value))} className="w-28" /></Field><div className="flex items-center gap-3"><Button onClick={startDetection} disabled={busy || !videoId || !hasTranscript || !options?.provider?.available}>{active ? <Loader2 size={15} className="mr-2 animate-spin" /> : <Sparkles size={15} className="mr-2" />}{active ? "Menganalisis..." : "Deteksi Klip dengan AI"}</Button><Button type="button" variant="outline" onClick={runAutoPipeline} disabled={busy || !videoId || selectedVideo?.status !== "ready" || selectedVideo?.audio_status !== "ready"} title="Transkripsi (jika perlu) → deteksi AI → buat 3 clip draft">{busy ? <Loader2 size={15} className="mr-2 animate-spin" /> : <Sparkles size={15} className="mr-2" />}Auto Pipeline → 3 Clip</Button>{active && <Button variant="outline" onClick={cancelDetection}><X size={14} className="mr-2" /> Batalkan</Button>}</div></div>
      </div>
      <div className="mt-4 flex flex-wrap items-center gap-3 text-xs text-muted-foreground"><Badge tone={options?.provider?.available ? "success" : "warning"}>{options?.provider?.provider ?? "AI"} · {options?.provider?.model || "model belum diatur"}</Badge><span>{options?.provider?.message || "Memuat status provider..."}</span><a href="/ai-settings" className="text-primary hover:underline">AI Settings <ExternalLink className="inline" size={11} /></a></div>
    </Card>

    {job && <Card className="mb-6 p-5"><div className="mb-2 flex justify-between text-sm"><span className="flex items-center gap-2">{active && <Loader2 size={15} className="animate-spin text-primary" />}{job.message}</span><span className="text-muted-foreground">{Math.round(job.progress)}%</span></div><div className="h-2 overflow-hidden rounded-full bg-muted"><div className="h-full rounded-full bg-primary transition-all" style={{ width: `${Math.max(3, job.progress)}%` }} /></div>{job.result?.failed_windows > 0 && <p className="mt-2 text-xs text-amber-300">{job.result.failed_windows} window gagal dianalisis; kandidat dari window lain tetap disimpan.</p>}</Card>}

    <div className="mb-4 flex items-end justify-between"><div><h2 className="text-lg font-semibold">Kandidat klip {candidates.length > 0 && <span className="text-primary">({candidates.length})</span>}</h2><p className="text-sm text-muted-foreground">Hasil diurutkan berdasarkan estimasi score.</p></div><Badge tone="warning">Score bukan jaminan viral</Badge></div>
    {candidates.length === 0 ? <Card className="grid min-h-[260px] place-items-center border-dashed"><div className="max-w-md px-5 text-center"><Sparkles className="mx-auto mb-3 text-muted-foreground" size={28} /><p className="text-sm text-muted-foreground">{selectedVideo && hasTranscript ? "Belum ada kandidat. Pilih target durasi lalu jalankan deteksi AI." : "Pilih video yang sudah memiliki transkrip untuk mulai."}</p></div></Card> : <div className="grid gap-4 xl:grid-cols-2">{candidates.map((candidate, index) => <CandidateCard key={candidate.id} candidate={candidate} rank={index + 1} onPlay={playCandidate} onCopy={copyCandidate} onDelete={removeCandidate} />)}</div>}

    {preview && <div className="fixed inset-0 z-50 grid place-items-center bg-black/80 p-4 backdrop-blur-sm" onClick={() => setPreview(null)}><div className="w-full max-w-4xl rounded-2xl border border-border bg-card p-4" onClick={(e) => e.stopPropagation()}><div className="mb-3 flex items-center justify-between"><div><h3 className="font-medium">{preview.title}</h3><p className="text-xs text-muted-foreground">{timecode(preview.start_time)}–{timecode(preview.end_time)} · {preview.duration.toFixed(1)} detik</p></div><button onClick={() => setPreview(null)}><X /></button></div><video ref={videoRef} src={videoAssetUrl(preview.source_video_id, "file")} poster={videoAssetUrl(preview.source_video_id, "thumbnail")} controls onTimeUpdate={onTimeUpdate} className="max-h-[70vh] w-full rounded-lg bg-black" /></div></div>}
  </>;
}

function CandidateCard({ candidate, rank, onPlay, onCopy, onDelete }: { candidate: ClipCandidate; rank: number; onPlay: (c: ClipCandidate) => void; onCopy: (c: ClipCandidate) => void; onDelete: (c: ClipCandidate) => void }) {
  const [creating, setCreating] = useState(false);
  const [createdId, setCreatedId] = useState<string | null>(null);
  async function openEditor() {
    setCreating(true);
    try {
      const clip = await createClipFromCandidate(candidate.id);
      setCreatedId(clip.id);
      window.location.href = `/clip-editor?clip=${clip.id}`;
    } catch {
      setCreating(false);
    }
  }
  return <Card className="overflow-hidden"><div className="flex items-start gap-4 p-5"><div className="grid size-9 shrink-0 place-items-center rounded-lg bg-primary/10 text-sm font-semibold text-primary">#{rank}</div><div className="min-w-0 flex-1"><div className="flex flex-wrap items-start justify-between gap-2"><h3 className="font-semibold">{candidate.title}</h3><div className="flex items-center gap-2"><Badge tone={scoreTone(candidate.score)}>{candidate.score.toFixed(0)} · {scoreLabel(candidate.score)}</Badge><Badge>{timecode(candidate.start_time)}–{timecode(candidate.end_time)}</Badge></div></div><p className="mt-1 text-xs text-muted-foreground">{candidate.duration.toFixed(1)} detik · {candidate.provider} / {candidate.model}</p></div></div><div className="space-y-3 px-5 pb-5"><div className="rounded-lg border border-primary/20 bg-primary/5 p-3"><p className="mb-1 text-[10px] font-semibold uppercase tracking-[.15em] text-primary">Hook</p><p className="text-sm leading-5">{candidate.hook || "—"}</p></div><div><p className="mb-1 text-[10px] font-semibold uppercase tracking-[.15em] text-muted-foreground">Mengapa dipilih</p><p className="text-sm leading-5 text-muted-foreground">{candidate.reason || "—"}</p></div><details className="group"><summary className="cursor-pointer text-xs font-medium text-primary">Lihat transkrip kandidat</summary><p className="mt-2 rounded-lg bg-background/60 p-3 text-sm leading-6 text-muted-foreground">{candidate.transcript}</p></details><div className="flex flex-wrap gap-2 border-t border-border pt-3"><Button onClick={() => onPlay(candidate)}><Play size={14} className="mr-2" /> Putar kandidat</Button><Button variant="outline" onClick={() => onCopy(candidate)}><Copy size={14} className="mr-2" /> Salin</Button><Button variant="outline" onClick={() => onDelete(candidate)}><Trash2 size={14} className="mr-2" /> Hapus</Button><Button variant="ghost" onClick={openEditor} disabled={creating}>{creating ? <Loader2 size={14} className="mr-2 animate-spin" /> : <ExternalLink size={14} className="mr-2" />}{creating ? "Membuka..." : "Buka Clip Editor"}</Button></div></div></Card>;
}
function Field({ label, htmlFor, children }: { label: string; htmlFor: string; children: React.ReactNode }) { return <div><label className="mb-2 block text-xs font-medium text-muted-foreground" htmlFor={htmlFor}>{label}</label>{children}</div>; }
