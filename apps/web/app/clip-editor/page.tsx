"use client";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  AlertTriangle, CheckCircle2, CircleAlert, Clapperboard, Clock3, Crop, Download, FileText, Film, Loader2, Merge, Pause, Play, Plus, Redo2, RefreshCw, Repeat, Save, Scissors, SplitSquareHorizontal, Sparkles, Trash2, Type, Undo2, Upload, X,
} from "lucide-react";
import { Badge, Button, Card, Input, SectionTitle } from "@/components/ui";
import { cn } from "@/lib/utils";
import { useAppStore } from "@/stores/app-store";
import {
  analyzeClipCrop, ClipCandidate, createClipFromCandidate, deleteClip as apiDeleteClip, downloadCaptionFile, getCaptionTemplates, getClip, getClipCandidates, getClips,
  getRenderPresets, getTimelineFrames, getTranscriptWords, getVideos, getWaveform, importCaptions, mergeCaptions, previewRenderClip, putClipCaptions, renderBatch, renderClip, RenderPreset, resyncClipCaptions, savePreference, SourceVideo, splitCaption, updateClip, videoAssetUrl,
} from "@/lib/engine";
import { cropAt, formatTimecode, targetDimensions, type CropPlan, type CropRect } from "@/lib/crop";

type CaptionWord = { start_time: number; end_time: number; word: string };
type Caption = { id?: string; start_time: number; end_time: number; text: string; edited?: boolean; words?: CaptionWord[] };
type ClipStyle = {
  font_family: string; font_size: number; bold: boolean; uppercase: boolean; text_color: string; highlight_color: string; outline_color: string;
  outline_width: number; background_color: string; background_opacity: number; position: "top" | "middle" | "bottom"; margin_v: number;
};
type ClipTemplate = { id: string; name: string; mode: string; style: Record<string, any>; is_builtin: boolean };
type EditorSnapshot = { title: string; startInput: string; endInput: string; style: ClipStyle; captions: Caption[]; captionMode: string; captionTemplateId: string };
type Tab = "trim" | "captions" | "style" | "crop";
const CAPTION_MODE_LABELS: Record<string, string> = { normal: "Normal", word_highlight: "Word Highlight", karaoke: "Karaoke", sentence: "Sentence", speaker: "Speaker (dasar)" };

const FONTS = ["Arial", "Impact", "Segoe UI", "Verdana", "Tahoma", "Georgia", "Trebuchet MS"];
const ASPECTS = [
  { key: "9:16", label: "9:16", desc: "TikTok / Reels / Shorts" },
  { key: "1:1", label: "1:1", desc: "Square" },
  { key: "16:9", label: "16:9", desc: "Landscape" },
] as const;
const DEFAULT_STYLE: ClipStyle = {
  font_family: "Arial", font_size: 56, bold: true, uppercase: false, text_color: "#FFFFFF", highlight_color: "#FFE600", outline_color: "#000000",
  outline_width: 3, background_color: "#000000", background_opacity: 0.0, position: "bottom", margin_v: 10,
};

function msg(error: unknown, fallback: string) { return error instanceof Error ? error.message : fallback; }
function hexToRgba(hex: string, alpha: number) {
  const match = /^#?([0-9a-f]{6})$/i.exec(hex || "");
  if (!match) return `rgba(0,0,0,${alpha})`;
  const value = parseInt(match[1], 16);
  return `rgba(${(value >> 16) & 255},${(value >> 8) & 255},${value & 255},${alpha})`;
}
function round3(value: number) { return Math.round(value * 1000) / 1000; }
function slugify(text: string, fallback = "clip") {
  const value = (text || "").toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 60).replace(/-+$/g, "");
  return value || fallback;
}
const PRESET_FOR_ASPECT: Record<string, string> = { "9:16": "tiktok", "1:1": "square", "16:9": "landscape" };

export default function ClipEditorPage() {
  const token = useAppStore((s) => s.engineToken);
  const projects = useAppStore((s) => s.projects);
  const engine = useAppStore((s) => s.engine);

  const [projectId, setProjectId] = useState("");
  const [videos, setVideos] = useState<SourceVideo[]>([]);
  const [videoId, setVideoId] = useState("");
  const [clips, setClips] = useState<any[]>([]);
  const [candidates, setCandidates] = useState<ClipCandidate[]>([]);
  const [clipId, setClipId] = useState("");
  const [clip, setClip] = useState<any>(null);
  const [tab, setTab] = useState<Tab>("trim");
  const [loading, setLoading] = useState(false);

  const [title, setTitle] = useState("");
  const [startInput, setStartInput] = useState("0");
  const [endInput, setEndInput] = useState("0");
  const [style, setStyle] = useState<ClipStyle>(DEFAULT_STYLE);
  const [captions, setCaptions] = useState<Caption[]>([]);
  const [cropPlan, setCropPlan] = useState<CropPlan | null>(null);
  const [dirtyStyle, setDirtyStyle] = useState(false);
  const [dirtyCaptions, setDirtyCaptions] = useState(false);

  const [previewTime, setPreviewTime] = useState(0);
  const [playing, setPlaying] = useState(false);
  const [loop, setLoop] = useState(true);
  const [canvasW, setCanvasW] = useState(360);
  const [busy, setBusy] = useState<string>("");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [noticeLink, setNoticeLink] = useState<string | null>(null);
  const [renderPresets, setRenderPresets] = useState<RenderPreset[]>([]);
  const [renderModal, setRenderModal] = useState<{ clipId: string; title: string; preset: string; filename: string } | null>(null);
  const [selectedClipIds, setSelectedClipIds] = useState<string[]>([]);
  const [rendering, setRendering] = useState(false);
  const [batchRendering, setBatchRendering] = useState(false);
  const prefs = useAppStore((s) => s.prefs);
  const setPrefs = useAppStore((s) => s.setPrefs);
  const [showSafeArea, setShowSafeArea] = useState(false);
  const blurredBackdropRef = useRef<HTMLVideoElement>(null);
  const [captionMode, setCaptionMode] = useState("normal");
  const [templateId, setTemplateId] = useState("");
  const [templates, setTemplates] = useState<ClipTemplate[]>([]);
  const [snapEnabled, setSnapEnabled] = useState(true);
  const [waveform, setWaveform] = useState<number[]>([]);
  const [timelineFrames, setTimelineFrames] = useState<string[]>([]);
  const [transcriptWords, setTranscriptWords] = useState<Array<{ start_time: number; end_time: number; word: string }>>([]);
  const [history, setHistory] = useState<{ past: EditorSnapshot[]; future: EditorSnapshot[] }>({ past: [], future: [] });
  const [timelineBusy, setTimelineBusy] = useState(false);
  const importInputRef = useRef<HTMLInputElement>(null);
  const trackRef = useRef<HTMLDivElement>(null);
  const snapshotRef = useRef<EditorSnapshot>({ title: "", startInput: "0", endInput: "0", style: DEFAULT_STYLE, captions: [], captionMode: "normal", captionTemplateId: "" });
  const historyRef = useRef(history);
  const dragRef = useRef<{ side: "start" | "end"; x: number; baseStart: number; baseEnd: number; width: number; moved: boolean } | null>(null);
  const previewTimeRef = useRef(0);
  const togglePlayRef = useRef<(() => void) | null>(null);
  const seekRef = useRef<((next: number) => void) | null>(null);
  useEffect(() => { previewTimeRef.current = previewTime; }, [previewTime]);

  const videoRef = useRef<HTMLVideoElement>(null);
  const canvasRef = useRef<HTMLDivElement>(null);
  const clipRef = useRef<any>(null);
  const loopRef = useRef(loop);
  const handledDeepLinkRef = useRef(false);

  useEffect(() => { clipRef.current = clip; }, [clip]);
  useEffect(() => { loopRef.current = loop; }, [loop]);
  useEffect(() => {
    const element = canvasRef.current;
    if (!element) return;
    const observer = new ResizeObserver((entries) => { for (const entry of entries) setCanvasW(entry.contentRect.width || 360); });
    observer.observe(element);
    return () => observer.disconnect();
  }, [clip?.id]);

  const applyClip = useCallback((data: any) => {
    setClip(data);
    setTitle(data.title);
    setStartInput(String(data.start_time));
    setEndInput(String(data.end_time));
    setStyle({ ...DEFAULT_STYLE, ...(data.caption_style || {}) });
    setCaptions((data.captions || []).map((c: any) => ({ id: c.id, start_time: c.start_time, end_time: c.end_time, text: c.text, edited: c.edited, words: c.words || [] })));
    setCaptionMode(data.caption_mode || "normal");
    setTemplateId(data.caption_template_id || "");
    setCropPlan(data.crop_data || null);
    setDirtyStyle(false);
    setDirtyCaptions(false);
    setPreviewTime(0);
    setPlaying(false);
    setHistory({ past: [], future: [] });
    const video = videoRef.current;
    if (video) {
      try { video.pause(); video.currentTime = data.start_time; } catch { /* metadata belum siap */ }
    }
  }, []);

  const loadClip = useCallback(async (id: string) => {
    if (!id) { setClip(null); return; }
    setLoading(true);
    try { const data = await getClip(id); applyClip(data); setClipId(data.id); }
    catch (e) { setError(msg(e, "Gagal memuat clip.")); }
    finally { setLoading(false); }
  }, [applyClip]);

  const refreshLists = useCallback(async (pid: string, vid?: string) => {
    if (!token || !pid) { setClips([]); setVideos([]); return; }
    try {
      const [videoList, clipList] = await Promise.all([getVideos(pid), getClips(pid)]);
      setVideos(videoList.items);
      setClips(clipList.items);
      const targetVideo = vid && videoList.items.some((v) => v.id === vid) ? vid : (videoList.items.find((v) => v.status === "ready")?.id ?? "");
      setVideoId(targetVideo);
    } catch (e) { setError(msg(e, "Gagal memuat daftar video/clip.")); }
  }, [token]);

  useEffect(() => {
    if (!projectId && projects.length) setProjectId(projects[0].id);
    if (projectId && projects.length && !projects.some((p) => p.id === projectId)) setProjectId(projects[0].id);
  }, [projects, projectId]);

  useEffect(() => {
    if (!token || !projectId) return;
    refreshLists(projectId).catch(() => undefined);
  }, [projectId, token, refreshLists]);

  useEffect(() => {
    if (!token || !videoId) { setCandidates([]); return; }
    getClipCandidates(videoId).then(({ items }) => setCandidates(items)).catch(() => undefined);
  }, [videoId, token]);

  // Deep link: /clip-editor?candidate=<id> atau ?clip=<id>
  useEffect(() => {
    if (handledDeepLinkRef.current || !token) return;
    const params = new URLSearchParams(window.location.search);
    const candidateParam = params.get("candidate");
    const clipParam = params.get("clip");
    if (!candidateParam && !clipParam) return;
    handledDeepLinkRef.current = true;
    (async () => {
      try {
        let targetClipId = clipParam;
        if (candidateParam) targetClipId = (await createClipFromCandidate(candidateParam)).id;
        if (targetClipId) {
          const data = await getClip(targetClipId);
          setProjectId(data.project_id);
          setVideoId(data.source_video_id);
          applyClip(data);
          setClipId(data.id);
          window.history.replaceState({}, "", "/clip-editor");
        }
      } catch (e) { setError(msg(e, "Gagal membuka clip dari tautan.")); }
    })();
  }, [token, applyClip]);

  // Loop preview mengikuti rentang klip
  useEffect(() => {
    if (!playing) return;
    let raf = 0;
    const tick = () => {
      const video = videoRef.current;
      const current = clipRef.current;
      if (video && current) {
        const start = current.start_time as number, end = current.end_time as number;
        if (video.currentTime >= end - 0.03) {
          if (loopRef.current) {
            video.currentTime = start;
          } else {
            video.pause();
            setPlaying(false);
            setPreviewTime(Math.max(0, end - start));
            return;
          }
        } else if (video.currentTime < start - 0.05 && !video.paused) {
          video.currentTime = start;
        }
        setPreviewTime(Math.min(Math.max(0, video.currentTime - start), Math.max(0, end - start)));
      }
      raf = requestAnimationFrame(tick);
    };
    raf = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(raf);
  }, [playing]);

  const duration = clip ? Math.max(0, Number(endInput) - Number(startInput)) : 0;
  const trimDirty = !!clip && (title !== clip.title || Number(startInput) !== clip.start_time || Number(endInput) !== clip.end_time);
  const aspect: string = clip?.aspect_ratio ?? "9:16";
  const dims = targetDimensions(aspect);
  const activePlan = clip && cropPlan && cropPlan.aspect_ratio === aspect ? cropPlan : null;
  const srcW = activePlan?.source_width ?? clip?.video?.width ?? 1920;
  const srcH = activePlan?.source_height ?? clip?.video?.height ?? 1080;
  const rect: CropRect | null = clip ? cropAt(activePlan, previewTime, aspect, srcW, srcH) : null;
  const activeCaption = useMemo(
    () => captions.find((c) => previewTime >= c.start_time - 0.001 && previewTime < c.end_time - 0.001) ?? null,
    [captions, previewTime],
  );
  const clipPeaks = useMemo(() => {
    if (!clip || waveform.length === 0) return [] as number[];
    const sourceDuration = Number(clip.video?.duration_seconds) || 0;
    if (sourceDuration <= 0) return [] as number[];
    const perSecond = waveform.length / sourceDuration;
    const from = Math.max(0, Math.floor(clip.start_time * perSecond));
    const to = Math.min(waveform.length, Math.max(from + 1, Math.ceil(clip.end_time * perSecond)));
    const slice = waveform.slice(from, to);
    const maxBars = 140;
    const step = Math.max(1, Math.ceil(slice.length / maxBars));
    const bars: number[] = [];
    for (let i = 0; i < slice.length; i += step) bars.push(Math.max(...slice.slice(i, i + step)));
    return bars;
  }, [clip, waveform]);

  useEffect(() => {
    if (!token) return;
    getRenderPresets().then((data) => setRenderPresets(data.presets)).catch(() => undefined);
  }, [token]);

  useEffect(() => { if (typeof prefs.show_safe_area === "boolean") setShowSafeArea(prefs.show_safe_area); }, [prefs.show_safe_area]);

  useEffect(() => {
    if (!token) return;
    getCaptionTemplates().then(({ items }) => setTemplates(items)).catch(() => undefined);
  }, [token]);

  // Snapshot untuk undo/redo selalu mengikuti state terbaru
  useEffect(() => {
    snapshotRef.current = { title, startInput, endInput, style, captions, captionMode, captionTemplateId: templateId };
  }, [title, startInput, endInput, style, captions, captionMode, templateId]);
  useEffect(() => { historyRef.current = history; }, [history]);

  function pushHistory() {
    setHistory((h) => ({ past: [...h.past.slice(-49), snapshotRef.current], future: [] }));
  }
  function restoreSnapshot(snap: EditorSnapshot) {
    setTitle(snap.title); setStartInput(snap.startInput); setEndInput(snap.endInput);
    setStyle(snap.style); setCaptions(snap.captions); setCaptionMode(snap.captionMode); setTemplateId(snap.captionTemplateId);
    setDirtyStyle(true); setDirtyCaptions(true);
  }
  function undo() {
    const h = historyRef.current;
    if (h.past.length === 0) return;
    const previous = h.past[h.past.length - 1];
    setHistory({ past: h.past.slice(0, -1), future: [snapshotRef.current, ...h.future].slice(0, 50) });
    restoreSnapshot(previous);
  }
  function redo() {
    const h = historyRef.current;
    if (h.future.length === 0) return;
    const next = h.future[0];
    setHistory({ past: [...h.past, snapshotRef.current].slice(-50), future: h.future.slice(1) });
    restoreSnapshot(next);
  }

  // Muat waveform + filmstrip + kata transkrip saat klip (rentang tersimpan) berubah
  useEffect(() => {
    if (!token || !clip) { setWaveform([]); setTimelineFrames([]); return; }
    let cancelled = false;
    setTimelineBusy(true);
    const sourceVideoId = clip.source_video_id as string;
    Promise.allSettled([
      getWaveform(sourceVideoId),
      getTimelineFrames(sourceVideoId, clip.start_time, clip.end_time, 10),
      getTranscriptWords(sourceVideoId),
    ]).then(([wave, frames, words]) => {
      if (cancelled) return;
      if (wave.status === "fulfilled") setWaveform(wave.value.peaks || []);
      if (frames.status === "fulfilled") setTimelineFrames((frames.value.frames || []).map((f: any) => f.image));
      if (words.status === "fulfilled") setTranscriptWords(words.value.words || []);
    }).finally(() => { if (!cancelled) setTimelineBusy(false); });
    return () => { cancelled = true; };
  }, [token, clip?.id, clip?.start_time, clip?.end_time, clip?.updated_at]);

  // Keyboard shortcuts editor
  useEffect(() => {
    if (!clip) return;
    const handler = (event: KeyboardEvent) => {
      const target = event.target as HTMLElement | null;
      const typing = !!target && (["INPUT", "TEXTAREA", "SELECT"].includes(target.tagName) || target.isContentEditable);
      const key = event.key.toLowerCase();
      if ((event.ctrlKey || event.metaKey) && key === "z") {
        if (typing) return;
        event.preventDefault();
        if (event.shiftKey) redo(); else undo();
        return;
      }
      if ((event.ctrlKey || event.metaKey) && key === "y") { if (typing) return; event.preventDefault(); redo(); return; }
      if (typing) return;
      const current = clipRef.current;
      if (!current) return;
      if (event.code === "Space") { event.preventDefault(); togglePlayRef.current?.(); return; }
      if (key === "i") { setStartInput(String(round3(current.start_time + previewTimeRef.current))); return; }
      if (key === "o") { setEndInput(String(round3(current.start_time + previewTimeRef.current))); return; }
      if (event.key === "ArrowLeft" || event.key === "ArrowRight") {
        event.preventDefault();
        const step = (event.shiftKey ? 1 : 0.1) * (event.key === "ArrowLeft" ? -1 : 1);
        seekRef.current?.(Math.min(Math.max(0, previewTimeRef.current + step), current.duration));
      }
    };
    window.addEventListener("keydown", handler);
    return () => window.removeEventListener("keydown", handler);
  }, [clip]);

  async function toggleSafeArea() {
    const next = !showSafeArea;
    setShowSafeArea(next);
    setPrefs({ ...prefs, show_safe_area: next });
    try { await savePreference("show_safe_area", next); } catch { /* preferensi lokal saja */ }
  }

  async function changeFillMode(mode: "crop" | "blur") {
    if (!clip || (clip.fill_mode ?? "crop") === mode) return;
    const result = await run("fill", () => updateClip(clip.id, { fill_mode: mode }), "Gagal mengubah mode tampilan.");
    if (result) {
      applyClip(result);
      setNotice(mode === "blur" ? "Mode Blur Background aktif: video utuh di tengah dengan latar blur (smart crop tidak dipakai)." : "Mode Crop aktif: smart crop / center crop memenuhi kanvas.");
    }
  }

  function resetMessages() { setError(""); setNotice(""); setNoticeLink(null); }

  function openRenderModal(target: any) {
    const preset = PRESET_FOR_ASPECT[target.aspect_ratio] ?? "tiktok";
    setRenderModal({ clipId: target.id, title: target.title, preset, filename: `${slugify(target.title)}-${preset}.mp4` });
  }

  async function submitRender() {
    if (!renderModal) return;
    setRendering(true); resetMessages();
    try {
      const job = await renderClip(renderModal.clipId, { preset: renderModal.preset, filename: renderModal.filename.trim() || undefined });
      setNotice(`Render diantrekan: ${job.output_filename} (${job.preset}). Pantau progress di Render Queue.`);
      setNoticeLink("/render-queue");
      setRenderModal(null);
      setTab("trim");
    } catch (e) { setError(msg(e, "Gagal memulai render.")); setRenderModal(null); }
    finally { setRendering(false); }
  }

  function toggleSelected(id: string) {
    setSelectedClipIds((current) => (current.includes(id) ? current.filter((item) => item !== id) : [...current, id]));
  }

  async function submitBatchRender() {
    const ids = selectedClipIds.filter((id) => clips.some((c) => c.id === id));
    if (ids.length === 0) { setError("Pilih minimal satu clip untuk dirender."); return; }
    if (!window.confirm(`Render ${ids.length} clip terpilih? Clip yang masih aktif dirender akan ditolak.`)) return;
    setBatchRendering(true); resetMessages();
    try {
      const result = await renderBatch(ids.map((id) => ({ clip_id: id })));
      setNotice(`${result.jobs.length} job render batch ditambahkan ke antrean.`);
      setNoticeLink("/render-queue");
      setSelectedClipIds([]);
    } catch (e) { setError(msg(e, "Gagal membuat batch render.")); }
    finally { setBatchRendering(false); }
  }

  function togglePlay() {
    const video = videoRef.current;
    if (!video || !clip) return;
    resetMessages();
    if (playing) { video.pause(); setPlaying(false); return; }
    if (video.currentTime < clip.start_time || video.currentTime >= clip.end_time - 0.03) video.currentTime = clip.start_time;
    video.play().then(() => setPlaying(true)).catch(() => setError("Video tidak dapat diputar di browser ini."));
  }

  function onLoadedMetadata() {
    const video = videoRef.current;
    const current = clipRef.current;
    if (video && current) {
      try { video.currentTime = current.start_time; video.pause(); } catch { /* ignore */ }
      setPreviewTime(0);
    }
  }

  function seekPreview(next: number) {
    const video = videoRef.current;
    if (!video || !clip) return;
    const clamped = Math.min(Math.max(0, next), clip.duration);
    try { video.currentTime = clip.start_time + clamped; } catch { /* ignore */ }
    setPreviewTime(clamped);
  }
  togglePlayRef.current = togglePlay;
  seekRef.current = seekPreview;

  // ---- PHASE 8: template, timeline drag, split/merge, import/export, draft preview
  function applyTemplate(id: string) {
    setTemplateId(id);
    const template = templates.find((t) => t.id === id);
    if (template) {
      pushHistory();
      setStyle({ ...DEFAULT_STYLE, ...(template.style as Partial<ClipStyle>) });
      setCaptionMode(template.mode);
      setDirtyStyle(true);
      setNotice(`Template "${template.name}" diterapkan ke form — klik Simpan Style untuk menyimpan.`);
    }
  }

  function onTimelinePointerDown(event: React.PointerEvent<HTMLDivElement>) {
    if (!clip || !trackRef.current) return;
    const rect = trackRef.current.getBoundingClientRect();
    const ratio = Math.min(1, Math.max(0, (event.clientX - rect.left) / rect.width));
    seekPreview(ratio * clip.duration);
  }

  function snapTime(value: number, excludeStart: boolean) {
    if (!snapEnabled || !clip) return round3(value);
    const candidates: number[] = [];
    for (const c of captions) { candidates.push(c.start_time, c.end_time); }
    for (const w of transcriptWords) {
      const s = w.start_time - clip.start_time;
      if (s >= 0 && s <= clip.duration) candidates.push(s);
    }
    let best = value, bestDist = 0.35;
    for (const candidate of candidates) {
      const dist = Math.abs(candidate - value);
      if (dist < bestDist) { best = candidate; bestDist = dist; }
    }
    return round3(Math.min(clip.duration, Math.max(0, best)));
  }

  function startTrimDrag(side: "start" | "end", event: React.PointerEvent) {
    event.preventDefault(); event.stopPropagation();
    if (!clip || !trackRef.current) return;
    pushHistory();
    const rect = trackRef.current.getBoundingClientRect();
    dragRef.current = { side, x: event.clientX, baseStart: clip.start_time, baseEnd: clip.end_time, width: Math.max(1, rect.width), moved: false };
    const onMove = (moveEvent: PointerEvent) => {
      const drag = dragRef.current;
      if (!drag) return;
      const secondsPerPixel = (drag.baseEnd - drag.baseStart) / drag.width;
      const delta = (moveEvent.clientX - drag.x) * secondsPerPixel;
      const videoDuration = Number(clip.video?.duration_seconds || clip.end_time);
      if (drag.side === "start") {
        let nextStart = snapTime(Math.min(drag.baseStart + delta, drag.baseEnd - 1), false);
        nextStart = Math.max(0, nextStart);
        setStartInput(String(nextStart));
      } else {
        let nextEnd = snapTime(Math.max(drag.baseEnd + delta, drag.baseStart + 1), true);
        nextEnd = Math.min(videoDuration, nextEnd);
        setEndInput(String(nextEnd));
      }
      drag.moved = true;
    };
    const onUp = () => {
      window.removeEventListener("pointermove", onMove);
      window.removeEventListener("pointerup", onUp);
      dragRef.current = null;
      if (clipRef.current) setNotice("Rentang diubah lewat timeline — klik Simpan Perubahan untuk menerapkan.");
    };
    window.addEventListener("pointermove", onMove);
    window.addEventListener("pointerup", onUp);
  }

  async function splitAtPlayhead() {
    if (!clip) return;
    if (dirtyCaptions) { setError("Simpan perubahan caption terlebih dahulu sebelum memecah caption."); return; }
    const index = captions.findIndex((c) => c.id && previewTime > c.start_time + 0.06 && previewTime < c.end_time - 0.06);
    if (index < 0) { setError("Posisikan playhead di dalam sebuah caption (bukan di tepi) untuk memecahnya."); return; }
    const caption = captions[index];
    const result = await run("caption-op", () => splitCaption(clip.id, caption.id as string, round3(previewTime)), "Gagal memecah caption.");
    if (result) { applyClip(result); setNotice(`Caption dipecah di ${previewTime.toFixed(2)} dtk.`); }
  }

  async function mergeWithNext(index: number) {
    if (!clip) return;
    if (dirtyCaptions) { setError("Simpan perubahan caption terlebih dahulu sebelum menggabung caption."); return; }
    const first = captions[index];
    const second = captions[index + 1];
    if (!first?.id || !second?.id) { setError("Tidak ada caption berikutnya untuk digabung."); return; }
    const result = await run("caption-op", () => mergeCaptions(clip.id, [first.id as string, second.id as string]), "Gagal menggabung caption.");
    if (result) { applyClip(result); setNotice("Dua caption digabung."); }
  }

  async function exportSubtitle(format: "srt" | "vtt") {
    if (!clip) return;
    await run("caption-io", () => downloadCaptionFile(clip.id, format), "Gagal export subtitle.");
  }

  async function onImportSubtitle(event: React.ChangeEvent<HTMLInputElement>) {
    const file = event.target.files?.[0];
    event.target.value = "";
    if (!file || !clip) return;
    await run("caption-io", async () => {
      const preview = await importCaptions(clip.id, file, "replace", false);
      const previewText = (preview.items || []).slice(0, 4).map((c: any) => `${c.start_time.toFixed(1)}–${c.end_time.toFixed(1)}  ${c.text}`).join("\n");
      if (!window.confirm(`Import ${preview.count} cue dari "${file.name}" akan MENGGANTI ${captions.length} caption saat ini.\n\n${previewText}${preview.count > 4 ? "\n…" : ""}\n\nLanjutkan?`)) return;
      const applied = await importCaptions(clip.id, file, "replace", true);
      applyClip(applied.clip);
      setNotice(`${applied.imported} cue subtitle diimpor dari ${file.name}.`);
    }, "Gagal import subtitle.");
  }

  async function previewDraft() {
    if (!clip || !renderModal) return;
    setRendering(true); resetMessages();
    try {
      const job = await previewRenderClip(renderModal.clipId, renderModal.preset);
      setNotice(`Draft preview diantrekan (${job.output_filename}, 480p, maks 5 dtk). Hasil muncul di Render Queue.`);
      setNoticeLink("/render-queue");
      setRenderModal(null);
    } catch (e) { setError(msg(e, "Gagal memulai draft preview.")); setRenderModal(null); }
    finally { setRendering(false); }
  }

  async function run<T>(key: string, action: () => Promise<T>, fallback: string): Promise<T | null> {
    setBusy(key); resetMessages();
    try { return await action(); }
    catch (e) { setError(msg(e, fallback)); return null; }
    finally { setBusy(""); }
  }

  async function saveTrim() {
    if (!clip) return;
    const s = Number(startInput), e = Number(endInput);
    if (!Number.isFinite(s) || !Number.isFinite(e)) { setError("Start dan end harus berupa angka."); return; }
    const result = await run("trim", () => updateClip(clip.id, { title: title.trim(), start_time: s, end_time: e }), "Gagal menyimpan perubahan trim.");
    if (result) { applyClip(result); setClips((list) => list.map((c) => (c.id === result.id ? { ...c, ...result } : c))); setNotice("Perubahan trim & judul tersimpan. Caption disesuaikan otomatis."); }
  }

  async function changeAspect(nextAspect: string) {
    if (!clip || nextAspect === clip.aspect_ratio) return;
    const patch: Record<string, unknown> = { aspect_ratio: nextAspect };
    if (trimDirty) {
      const s = Number(startInput), e = Number(endInput);
      if (Number.isFinite(s) && Number.isFinite(e)) { patch.title = title.trim(); patch.start_time = s; patch.end_time = e; }
    }
    const result = await run("aspect", () => updateClip(clip.id, patch), "Gagal mengubah rasio.");
    if (result) {
      applyClip(result);
      setClips((list) => list.map((c) => (c.id === result.id ? { ...c, ...result } : c)));
      setNotice(`Rasio diubah ke ${nextAspect}. Rencana crop lama tidak berlaku — jalankan analisis Smart Crop ulang.`);
    }
  }

  async function saveStyle(nextStyle: ClipStyle = style) {
    if (!clip) return;
    const result = await run("style", () => updateClip(clip.id, {
      caption_style: nextStyle, caption_mode: captionMode, caption_template_id: templateId || null,
    }), "Gagal menyimpan style subtitle.");
    if (result) { applyClip(result); setNotice("Style & mode subtitle tersimpan."); }
  }

  function updateStyle<K extends keyof ClipStyle>(key: K, value: ClipStyle[K]) { pushHistory(); setStyle((s) => ({ ...s, [key]: value })); setDirtyStyle(true); }

  function validateCaptionsLocally(): string | null {
    if (!clip) return "Clip belum dipilih.";
    let previousEnd = -1;
    for (let i = 0; i < captions.length; i++) {
      const c = captions[i]; const text = c.text.trim();
      if (!text) return `Caption #${i + 1}: teks tidak boleh kosong.`;
      if (text.length > 300) return `Caption #${i + 1}: teks maksimal 300 karakter.`;
      if (!Number.isFinite(c.start_time) || !Number.isFinite(c.end_time) || c.start_time < 0 || c.start_time >= c.end_time) return `Caption #${i + 1}: waktu mulai harus lebih kecil dari waktu selesai.`;
      if (c.end_time > clip.duration + 0.001) return `Caption #${i + 1}: waktu selesai melebihi durasi klip (${clip.duration.toFixed(2)} dtk).`;
      if (c.start_time < previousEnd - 0.002) return `Caption #${i + 1}: overlap dengan caption sebelumnya.`;
      previousEnd = Math.max(previousEnd, c.end_time);
    }
    return null;
  }

  async function saveCaptions() {
    if (!clip) return;
    const problem = validateCaptionsLocally();
    if (problem) { setError(problem); return; }
    const sorted = [...captions].sort((a, b) => a.start_time - b.start_time || a.end_time - b.end_time);
    const result = await run("captions", () => putClipCaptions(clip.id, sorted.map((c) => ({ start_time: round3(c.start_time), end_time: round3(c.end_time), text: c.text.trim() }))), "Gagal menyimpan caption.");
    if (result) { applyClip(result); setNotice("Caption tersimpan."); }
  }

  async function resyncCaptions() {
    if (!clip) return;
    if (captions.length > 0 && !window.confirm("Sinkronkan ulang caption dari transkrip? Semua editan caption manual akan ditimpa.")) return;
    const result = await run("captions", () => resyncClipCaptions(clip.id), "Gagal sinkronisasi ulang caption.");
    if (result) { applyClip(result); setNotice("Caption disinkronkan ulang dari transkrip."); }
  }

  function addCaption() {
    if (!clip) return;
    const start = Math.min(round3(previewTime), Math.max(0, clip.duration - 0.2));
    const next = captions.filter((c) => c.start_time > start).sort((a, b) => a.start_time - b.start_time)[0];
    const end = Math.min(round3(Math.min(start + 2, clip.duration)), next ? next.start_time : Infinity);
    if (end - start < 0.05) { setError("Tidak ada ruang waktu untuk caption baru di posisi playhead."); return; }
    pushHistory();
    const updated = [...captions, { start_time: round3(start), end_time: round3(end), text: "Caption baru", words: [] }].sort((a, b) => a.start_time - b.start_time);
    setCaptions(updated); setDirtyCaptions(true);
  }
  function updateCaption(index: number, patch: Partial<Caption>) { pushHistory(); setCaptions((list) => list.map((c, i) => (i === index ? { ...c, ...patch, words: (patch.text !== undefined || patch.start_time !== undefined || patch.end_time !== undefined) ? [] : c.words } : c))); setDirtyCaptions(true); }
  function removeCaption(index: number) { pushHistory(); setCaptions((list) => list.filter((_, i) => i !== index)); setDirtyCaptions(true); }
  function stampCaption(index: number, field: "start_time" | "end_time") { updateCaption(index, { [field]: round3(previewTime) } as Partial<Caption>); }
  function sortCaptions() { pushHistory(); setCaptions((list) => [...list].sort((a, b) => a.start_time - b.start_time)); setDirtyCaptions(true); }

  async function analyzeCrop() {
    if (!clip) return;
    if (cropPlan && !window.confirm("Jalankan ulang analisis Smart Crop? Rencana crop saat ini akan diganti.")) return;
    const result = await run("crop", () => analyzeClipCrop(clip.id), "Analisis Smart Crop gagal.");
    if (result) {
      applyClip(result);
      const plan: CropPlan | null = result.crop_data;
      setNotice(plan?.mode === "face"
        ? `Smart Crop selesai: ${plan.faces_found} dari ${plan.frames_analyzed} frame mengandung wajah (${plan.keyframes.length} titik fokus).`
        : `Tidak ada wajah terdeteksi (${plan?.fallback_reason ?? "fallback"}). Crop tengah dipakai sebagai fallback.`);
      setTab("crop");
    }
  }

  async function changeCropMode(mode: "center" | "face") {
    if (!clip || clip.crop_mode === mode) return;
    const result = await run("crop", () => updateClip(clip.id, { crop_mode: mode }), "Gagal mengubah mode crop.");
    if (result) { applyClip(result); setNotice(mode === "face" ? "Mode Smart Face aktif." : "Mode Center aktif."); }
  }

  async function createFromCandidate(candidateId: string) {
    const result = await run("create", () => createClipFromCandidate(candidateId), "Gagal membuat clip dari kandidat.");
    if (!result) return;
    setClipId(result.id); applyClip(result);
    setClips((list) => (list.some((c) => c.id === result.id) ? list : [{ ...result }, ...list]));
    setNotice("Clip dibuat dari kandidat. Caption otomatis dibuat dari transkrip.");
  }

  async function removeClip(id: string, name: string) {
    if (!window.confirm(`Hapus clip "${name}"? Caption clip ini akan ikut terhapus.`)) return;
    const result = await run("delete", async () => { await apiDeleteClip(id); return true; }, "Gagal menghapus clip.");
    if (!result) return;
    setClips((list) => list.filter((c) => c.id !== id));
    if (clipId === id) { setClipId(""); setClip(null); setPlaying(false); }
    setNotice("Clip dihapus.");
  }

  const candidatesWithoutClip = candidates.filter((c) => !clips.some((clipItem) => clipItem.candidate_id === c.id));

  return (
    <>
      <SectionTitle eyebrow="Phase 5 · Clip Editor" title="Clip Editor" description="Edit durasi, subtitle, style, dan smart crop sebelum rendering. Semua perubahan tersimpan di SQLite lokal." action={clip ? <Badge tone="accent">Draft · {aspect}</Badge> : undefined} />
      {!engine && <Card className="mb-5 border-amber-500/30 bg-amber-500/5 p-4 text-sm text-amber-300">Local Engine belum terhubung. Jalankan scripts\dev.ps1.</Card>}
      {error && <div className="mb-4 flex items-start gap-2 rounded-lg border border-red-500/30 bg-red-500/10 p-3 text-sm text-red-300"><CircleAlert size={16} className="mt-0.5 shrink-0" /> <span className="flex-1">{error}</span><button onClick={() => setError("")}><X size={14} /></button></div>}
      {notice && <div className="mb-4 flex items-start gap-2 rounded-lg border border-emerald-500/30 bg-emerald-500/10 p-3 text-sm text-emerald-300"><CheckCircle2 size={16} className="mt-0.5 shrink-0" /> <span className="flex-1">{notice}{noticeLink && <a href={noticeLink} className="ml-2 font-medium underline">Buka Render Queue</a>}</span><button onClick={() => { setNotice(""); setNoticeLink(null); }}><X size={14} /></button></div>}

      {/* Pemilih project / video / clip */}
      <Card className="mb-6 p-5">
        <div className="grid gap-4 md:grid-cols-3">
          <Field label="Project" htmlFor="project"><select id="project" value={projectId} onChange={(e) => { setProjectId(e.target.value); setClipId(""); setClip(null); setPlaying(false); }} className="select"><option value="">Pilih project</option>{projects.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}</select></Field>
          <Field label="Video sumber" htmlFor="video"><select id="video" value={videoId} onChange={(e) => setVideoId(e.target.value)} className="select"><option value="">Pilih video</option>{videos.filter((v) => v.status === "ready").map((v) => <option key={v.id} value={v.id}>{v.original_filename}</option>)}</select></Field>
          <Field label="Clip" htmlFor="clip"><select id="clip" value={clipId} onChange={(e) => { setClipId(e.target.value); if (e.target.value) loadClip(e.target.value); else { setClip(null); setPlaying(false); } }} className="select"><option value="">— pilih clip —</option>{clips.map((c) => <option key={c.id} value={c.id}>{c.title} · {c.aspect_ratio} · {formatTimecode(c.duration ?? 0)}</option>)}</select></Field>
        </div>
      </Card>

      <div className="grid gap-6 xl:grid-cols-[minmax(0,400px)_1fr]">
        {/* Kolom kiri: daftar clip, kandidat, preview */}
        <div className="space-y-5">
          <Card className="p-4">
            <div className="mb-3 flex items-center justify-between gap-2">
              <h2 className="flex items-center gap-2 text-sm font-semibold"><Scissors size={15} className="text-primary" /> Clip di project ({clips.length})</h2>
              <Button type="button" variant="outline" className="px-2.5 py-1.5 text-xs" disabled={batchRendering || selectedClipIds.length === 0} onClick={submitBatchRender}>{batchRendering ? <Loader2 size={13} className="mr-1.5 animate-spin" /> : <Clapperboard size={13} className="mr-1.5" />}Render Terpilih ({selectedClipIds.length})</Button>
            </div>
            {clips.length === 0 ? <p className="text-xs text-muted-foreground">Belum ada clip. Buat dari kandidat AI di bawah atau dari kandidat di halaman AI Clip Detection.</p> : (
              <ul className="max-h-48 space-y-1.5 overflow-y-auto pr-1">
                {clips.map((item) => (
                  <li key={item.id} className={cn("flex items-center justify-between gap-2 rounded-lg border px-3 py-2 text-sm transition", item.id === clipId ? "border-primary/60 bg-primary/10" : "border-border hover:bg-muted/60")}>
                    <input type="checkbox" checked={selectedClipIds.includes(item.id)} onChange={() => toggleSelected(item.id)} aria-label={`Pilih ${item.title} untuk batch render`} className="size-4 shrink-0 accent-[hsl(var(--primary))]" />
                    <button type="button" className="min-w-0 flex-1 text-left" onClick={() => { setClipId(item.id); loadClip(item.id); }}>
                      <span className="block truncate font-medium">{item.title}</span>
                      <span className="mt-0.5 block text-[11px] text-muted-foreground">{item.aspect_ratio} · {formatTimecode(item.duration ?? 0)} · {item.caption_count ?? 0} caption{item.has_crop_plan ? " · crop ✓" : ""}</span>
                    </button>
                    <button type="button" onClick={() => removeClip(item.id, item.title)} className="text-muted-foreground transition hover:text-red-300" aria-label="Hapus clip"><Trash2 size={14} /></button>
                  </li>
                ))}
              </ul>
            )}
          </Card>

          {candidatesWithoutClip.length > 0 && (
            <Card className="p-4">
              <h2 className="mb-3 flex items-center gap-2 text-sm font-semibold"><Sparkles size={15} className="text-primary" /> Buat clip dari kandidat AI</h2>
              <ul className="max-h-44 space-y-1.5 overflow-y-auto pr-1">
                {candidatesWithoutClip.map((candidate) => (
                  <li key={candidate.id} className="flex items-center justify-between gap-2 rounded-lg border border-border px-3 py-2 text-sm">
                    <div className="min-w-0"><p className="truncate font-medium">{candidate.title}</p><p className="text-[11px] text-muted-foreground">Skor {candidate.score.toFixed(0)} · {formatTimecode(candidate.start_time)}–{formatTimecode(candidate.end_time)} · {candidate.duration.toFixed(1)} dtk</p></div>
                    <Button type="button" variant="outline" className="shrink-0 px-2.5 py-1.5 text-xs" disabled={busy === "create"} onClick={() => createFromCandidate(candidate.id)}>{busy === "create" ? <Loader2 size={13} className="animate-spin" /> : <Plus size={13} />}</Button>
                  </li>
                ))}
              </ul>
            </Card>
          )}

          <Card className="p-4">
            <div className="mb-3 flex items-center justify-between gap-2">
              <h2 className="flex items-center gap-2 text-sm font-semibold"><Film size={15} className="text-primary" /> Preview</h2>
              <div className="flex items-center gap-1.5">
                <button type="button" onClick={undo} disabled={history.past.length === 0} title="Undo (Ctrl+Z)" className="rounded-md border border-border p-1.5 text-muted-foreground transition hover:bg-muted hover:text-foreground disabled:opacity-40"><Undo2 size={13} /></button>
                <button type="button" onClick={redo} disabled={history.future.length === 0} title="Redo (Ctrl+Shift+Z)" className="rounded-md border border-border p-1.5 text-muted-foreground transition hover:bg-muted hover:text-foreground disabled:opacity-40"><Redo2 size={13} /></button>
                <button type="button" onClick={toggleSafeArea} className={cn("rounded-md border px-2 py-1 text-[11px] transition", showSafeArea ? "border-primary/50 bg-primary/10 text-primary" : "border-border text-muted-foreground")}>Safe area</button>
                <button type="button" onClick={() => setLoop((v) => !v)} className={cn("flex items-center gap-1.5 rounded-md border px-2 py-1 text-[11px] transition", loop ? "border-primary/50 bg-primary/10 text-primary" : "border-border text-muted-foreground")}><Repeat size={12} /> Loop klip</button>
              </div>
            </div>
            {clip ? (
              <>
                <div ref={canvasRef} className="relative mx-auto overflow-hidden rounded-xl border border-border bg-black" style={{ aspectRatio: `${dims[0]} / ${dims[1]}`, width: aspect === "9:16" ? "min(100%, 320px)" : aspect === "1:1" ? "min(100%, 420px)" : "100%" }}>
                  {clip.fill_mode === "blur" ? (
                    <>
                      {/* Latar blur: video yang sama diperbesar + diblur; waktu disinkronkan dari video utama */}
                      {/* eslint-disable-next-line jsx-a11y/media-has-caption */}
                      <video ref={blurredBackdropRef} src={videoAssetUrl(clip.source_video_id, "file")} muted aria-hidden tabIndex={-1} playsInline className="pointer-events-none absolute inset-0 h-full w-full scale-110 object-cover" style={{ filter: "blur(18px) brightness(0.72)" }} />
                      {/* eslint-disable-next-line jsx-a11y/media-has-caption */}
                      <video key={clip.source_video_id} ref={videoRef} src={videoAssetUrl(clip.source_video_id, "file")} poster={videoAssetUrl(clip.source_video_id, "thumbnail")} onLoadedMetadata={onLoadedMetadata} onTimeUpdate={(e) => { const bg = blurredBackdropRef.current; if (bg) bg.currentTime = (e.target as HTMLVideoElement).currentTime; }} onPause={() => setPlaying(false)} onEnded={() => setPlaying(false)} playsInline className="absolute inset-0 h-full w-full object-contain" />
                    </>
                  ) : (
                    // eslint-disable-next-line jsx-a11y/media-has-caption
                    <video key={clip.source_video_id} ref={videoRef} src={videoAssetUrl(clip.source_video_id, "file")} poster={videoAssetUrl(clip.source_video_id, "thumbnail")} onLoadedMetadata={onLoadedMetadata} onPause={() => setPlaying(false)} onEnded={() => setPlaying(false)} playsInline className="absolute max-w-none" style={rect ? { width: rect.srcW * (canvasW / rect.cropW), height: rect.srcH * (canvasW / rect.cropW), left: -rect.x * (canvasW / rect.cropW), top: -rect.y * (canvasW / rect.cropW) } : { inset: 0, width: "100%", height: "100%", objectFit: "cover" }} />
                  )}
                  {activeCaption && <SubtitleOverlay caption={activeCaption} style={style} aspect={aspect} canvasW={canvasW} mode={captionMode} time={previewTime} />}
                  {showSafeArea && aspect === "9:16" && (
                    <div className="pointer-events-none absolute inset-0 z-20" aria-hidden>
                      <div className="absolute inset-x-0 top-0 border-b border-dashed border-white/50 bg-black/25" style={{ height: "10%" }} />
                      <div className="absolute inset-x-0 bottom-0 border-t border-dashed border-white/50 bg-black/25" style={{ height: "20%" }} />
                      <div className="absolute bottom-0 right-0 top-0 border-l border-dashed border-white/50 bg-black/20" style={{ width: "14%" }} />
                    </div>
                  )}
                </div>
                <div className="mt-3 flex items-center gap-2">
                  <Button type="button" onClick={togglePlay} disabled={loading} className="shrink-0 px-3">{playing ? <Pause size={15} /> : <Play size={15} />}<span className="ml-2">{playing ? "Pause" : "Putar"}</span></Button>
                  <div className="min-w-0 flex-1">
                    <input type="range" min={0} max={Math.max(0.1, clip.duration)} step={0.05} value={Math.min(previewTime, clip.duration)} onChange={(e) => seekPreview(Number(e.target.value))} className="w-full accent-[hsl(var(--primary))]" aria-label="Posisi preview klip" />
                    <div className="flex justify-between font-mono text-[11px] text-muted-foreground"><span>{previewTime.toFixed(2)} dtk</span><span>{clip.duration.toFixed(2)} dtk</span></div>
                  </div>
                </div>
                <p className="mt-2 text-center text-[11px] text-muted-foreground">Video sumber {formatTimecode(clip.start_time)}–{formatTimecode(clip.end_time)} · preview hanya memutar rentang klip.</p>

                {/* Timeline: filmstrip, waveform, blok caption, playhead, drag trim */}
                <div className="mt-3 rounded-xl border border-border bg-background/50 p-2.5">
                  <div className="mb-2 flex items-center justify-between gap-2">
                    <span className="text-[11px] font-semibold uppercase tracking-[.14em] text-muted-foreground">Timeline {timelineBusy && <Loader2 size={11} className="ml-1 inline animate-spin" />}</span>
                    <div className="flex items-center gap-1.5">
                      <button type="button" onClick={() => setSnapEnabled((v) => !v)} className={cn("rounded-md border px-2 py-0.5 text-[10px] transition", snapEnabled ? "border-primary/50 bg-primary/10 text-primary" : "border-border text-muted-foreground")}>Snap {snapEnabled ? "ON" : "OFF"}</button>
                      <span className="text-[10px] text-muted-foreground">Space · I · O · ←/→ · Ctrl+Z</span>
                    </div>
                  </div>
                  <div ref={trackRef} onPointerDown={onTimelinePointerDown} className="relative cursor-pointer select-none overflow-hidden rounded-lg border border-border bg-black/50">
                    <div className="flex h-10 w-full">
                      {timelineFrames.length > 0 ? timelineFrames.map((src, i) => (
                        // eslint-disable-next-line @next/next/no-img-element
                        <img key={i} src={src} alt="" draggable={false} className="h-full min-w-0 flex-1 object-cover opacity-90" />
                      )) : <div className="grid flex-1 place-items-center text-[10px] text-muted-foreground">Filmstrip belum tersedia</div>}
                    </div>
                    <div className="flex h-12 w-full items-center gap-[1px] border-t border-border/60 bg-background/60 px-0.5">
                      {clipPeaks.length > 0 ? clipPeaks.map((peak, i) => (
                        <span key={i} className="min-w-0 flex-1 rounded-sm bg-primary/60" style={{ height: `${Math.max(4, Math.round(peak * 100))}%` }} />
                      )) : <span className="w-full text-center text-[10px] text-muted-foreground">Waveform belum tersedia</span>}
                    </div>
                    <div className="relative h-6 border-t border-border/60 bg-background/40">
                      {captions.map((caption, i) => {
                        const d = Math.max(0.01, clip.duration);
                        const left = Math.min(100, Math.max(0, (caption.start_time / d) * 100));
                        const width = Math.min(100 - left, Math.max(0.8, ((caption.end_time - caption.start_time) / d) * 100));
                        return <span key={caption.id || i} title={caption.text} className={cn("absolute top-1 h-4 overflow-hidden rounded-sm px-1 text-[9px] leading-4", (caption.words?.length || 0) > 0 ? "bg-accent/60 text-white" : "bg-primary/50 text-primary-foreground")} style={{ left: `${left}%`, width: `${width}%` }}>{caption.text}</span>;
                      })}
                    </div>
                    {/* Playhead */}
                    <div className="pointer-events-none absolute bottom-0 top-0 z-10 w-px bg-red-400" style={{ left: `${clip.duration > 0 ? Math.min(100, (previewTime / clip.duration) * 100) : 0}%` }}><span className="absolute -top-0.5 -left-1 size-2 rounded-full bg-red-400" /></div>
                    {/* Drag handle trim kiri/kanan (mengubah input start/end lokal) */}
                    <div role="slider" aria-label="Geser start klip" tabIndex={-1} onPointerDown={(e) => startTrimDrag("start", e)} className="absolute bottom-0 left-0 top-0 z-20 flex w-5 cursor-ew-resize items-center justify-center bg-primary/25 hover:bg-primary/40"><span className="h-8 w-1 rounded-full bg-primary" /></div>
                    <div role="slider" aria-label="Geser end klip" tabIndex={-1} onPointerDown={(e) => startTrimDrag("end", e)} className="absolute bottom-0 right-0 top-0 z-20 flex w-5 cursor-ew-resize items-center justify-center bg-primary/25 hover:bg-primary/40"><span className="h-8 w-1 rounded-full bg-primary" /></div>
                  </div>
                  <div className="mt-1 flex justify-between text-[10px] text-muted-foreground"><span>{formatTimecode(clip.start_time)}</span><span>Drag handle kiri/kanan untuk trim (snap ke caption/kata) · klik timeline untuk seek</span><span>{formatTimecode(clip.end_time)}</span></div>
                </div>
              </>
            ) : (
              <div className="grid min-h-[320px] place-items-center rounded-xl border border-dashed border-border p-6 text-center"><div><Film className="mx-auto mb-3 text-muted-foreground" size={28} /><p className="text-sm text-muted-foreground">{loading ? "Memuat clip..." : "Pilih clip atau buat dari kandidat AI untuk mulai mengedit."}</p></div></div>
            )}
          </Card>
        </div>

        {/* Kolom kanan: panel editor */}
        <Card className="flex min-h-[520px] flex-col p-5">
          {!clip ? (
            <div className="grid flex-1 place-items-center text-center text-sm text-muted-foreground">Belum ada clip yang dipilih.</div>
          ) : (
            <>
              <div className="mb-4 flex flex-wrap items-center gap-2 border-b border-border pb-4">
                {([["trim", "Trim & Rasio", Scissors], ["captions", "Subtitle", FileText], ["style", "Style Subtitle", Type], ["crop", "Smart Crop", Crop]] as const).map(([key, label, Icon]) => (
                  <button key={key} type="button" onClick={() => setTab(key)} className={cn("flex items-center gap-2 rounded-lg px-3 py-2 text-sm transition", tab === key ? "bg-primary/10 text-primary" : "text-muted-foreground hover:bg-muted hover:text-foreground")}><Icon size={15} />{label}{key === "captions" && dirtyCaptions && <span className="size-1.5 rounded-full bg-amber-400" />}{key === "style" && dirtyStyle && <span className="size-1.5 rounded-full bg-amber-400" />}</button>
                ))}
                <Button type="button" className="ml-auto" onClick={() => openRenderModal(clip)}><Clapperboard size={15} className="mr-2" />Render Clip</Button>
              </div>

              {tab === "trim" && (
                <div className="space-y-5">
                  <div>
                    <label className="mb-2 block text-sm font-medium" htmlFor="clipTitle">Judul clip</label>
                    <Input id="clipTitle" value={title} onChange={(e) => { pushHistory(); setTitle(e.target.value); }} maxLength={200} />
                  </div>
                  <div className="grid gap-4 sm:grid-cols-3">
                    <div>
                      <label className="mb-2 block text-sm font-medium" htmlFor="startTime">Start (detik)</label>
                      <Input id="startTime" type="number" step={0.1} min={0} max={clip.video.duration_seconds} value={startInput} onChange={(e) => { pushHistory(); setStartInput(e.target.value); }} />
                      <button type="button" className="mt-1.5 text-[11px] text-primary hover:underline" onClick={() => { pushHistory(); setStartInput(String(round3(clip.start_time + previewTime))); }}>Ambil dari playhead ({formatTimecode(clip.start_time + previewTime)})</button>
                    </div>
                    <div>
                      <label className="mb-2 block text-sm font-medium" htmlFor="endTime">End (detik)</label>
                      <Input id="endTime" type="number" step={0.1} min={0} max={clip.video.duration_seconds} value={endInput} onChange={(e) => { pushHistory(); setEndInput(e.target.value); }} />
                      <button type="button" className="mt-1.5 text-[11px] text-primary hover:underline" onClick={() => { pushHistory(); setEndInput(String(round3(clip.start_time + previewTime))); }}>Ambil dari playhead ({formatTimecode(clip.start_time + previewTime)})</button>
                    </div>
                    <div>
                      <span className="mb-2 block text-sm font-medium">Durasi klip</span>
                      <div className="flex h-[38px] items-center rounded-lg border border-border bg-background px-3 font-mono text-sm"><Clock3 size={14} className="mr-2 text-primary" />{Number.isFinite(duration) ? duration.toFixed(2) : "0.00"} dtk</div>
                    </div>
                  </div>
                  <p className="rounded-lg border border-border bg-background/50 p-3 text-xs leading-5 text-muted-foreground">Rentang harus berada di dalam durasi video (0–{Number(clip.video.duration_seconds).toFixed(2)} dtk), minimal 1 detik, dan start &lt; end. Saat rentang berubah, caption yang ada digeser dan dipotong otomatis (editan manual dipertahankan).</p>
                  <div className="flex flex-wrap items-center gap-3">
                    <Button type="button" onClick={saveTrim} disabled={busy === "trim" || !trimDirty}>{busy === "trim" ? <Loader2 size={15} className="mr-2 animate-spin" /> : <Save size={15} className="mr-2" />}Simpan Perubahan</Button>
                    {trimDirty && <span className="text-xs text-amber-300">Ada perubahan belum disimpan.</span>}
                  </div>

                  <div className="border-t border-border pt-5">
                    <p className="mb-3 text-sm font-medium">Rasio output</p>
                    <div className="grid gap-3 sm:grid-cols-3">
                      {ASPECTS.map((item) => (
                        <button key={item.key} type="button" disabled={busy === "aspect"} onClick={() => changeAspect(item.key)} className={cn("rounded-xl border p-4 text-left transition", aspect === item.key ? "border-primary bg-primary/10" : "border-border hover:bg-muted")}>
                          <span className="block text-lg font-semibold">{item.label}</span>
                          <span className="mt-1 block text-xs text-muted-foreground">{item.desc}</span>
                          <span className="mt-2 block text-[11px] text-muted-foreground">{targetDimensions(item.key)[0]}×{targetDimensions(item.key)[1]}</span>
                        </button>
                      ))}
                    </div>
                    <p className="mt-3 text-xs text-muted-foreground">Mengganti rasio mengosongkan rencana Smart Crop lama (mode kembali ke Center) — analisis ulang di tab Smart Crop.</p>
                    <div className="mt-5 border-t border-border pt-5">
                      <p className="mb-3 text-sm font-medium">Tampilan frame</p>
                      <div className="grid gap-3 sm:grid-cols-2">
                        <button type="button" disabled={busy === "fill"} onClick={() => changeFillMode("crop")} className={cn("rounded-xl border p-4 text-left transition", (clip.fill_mode ?? "crop") === "crop" ? "border-primary bg-primary/10" : "border-border hover:bg-muted")}>
                          <span className="block font-medium">Crop Penuh</span>
                          <span className="mt-1 block text-xs text-muted-foreground">Video memenuhi kanvas memakai Smart Crop atau center crop.</span>
                        </button>
                        <button type="button" disabled={busy === "fill"} onClick={() => changeFillMode("blur")} className={cn("rounded-xl border p-4 text-left transition", clip.fill_mode === "blur" ? "border-primary bg-primary/10" : "border-border hover:bg-muted")}>
                          <span className="block font-medium">Blur Background</span>
                          <span className="mt-1 block text-xs text-muted-foreground">Seluruh video ditampilkan utuh di tengah dengan latar versi blur. Smart crop tidak dipakai.</span>
                        </button>
                      </div>
                      {clip.fill_mode === "blur" && <p className="mt-2 text-xs text-amber-300">Mode Blur aktif: rencana Smart Crop disimpan tetapi diabaikan saat render.</p>}
                    </div>
                  </div>
                </div>
              )}

              {tab === "captions" && (
                <div className="flex flex-1 flex-col">
                  <div className="mb-3 flex flex-wrap items-center gap-2">
                    <Button type="button" variant="outline" onClick={addCaption} disabled={busy === "captions"}><Plus size={14} className="mr-2" /> Tambah di playhead</Button>
                    <Button type="button" variant="outline" onClick={() => { sortCaptions(); setNotice("Caption diurutkan berdasarkan waktu mulai."); }}><RefreshCw size={14} className="mr-2" /> Urutkan</Button>
                    <Button type="button" variant="outline" onClick={resyncCaptions} disabled={busy === "captions"}><Sparkles size={14} className="mr-2" /> Sinkronkan ulang dari transkrip</Button>
                    <Button type="button" onClick={saveCaptions} disabled={busy === "captions" || !dirtyCaptions}>{busy === "captions" ? <Loader2 size={15} className="mr-2 animate-spin" /> : <Save size={15} className="mr-2" />}Simpan Caption</Button>
                  </div>
                  <div className="mb-3 flex flex-wrap items-center gap-2 rounded-lg border border-border bg-background/40 p-2">
                    <Button type="button" variant="outline" className="px-2.5 py-1.5 text-xs" onClick={splitAtPlayhead} disabled={busy === "caption-op"}><SplitSquareHorizontal size={13} className="mr-1.5" /> Pecah di playhead</Button>
                    <Button type="button" variant="outline" className="px-2.5 py-1.5 text-xs" onClick={() => { const idx = captions.findIndex((c) => previewTime >= c.start_time && previewTime < c.end_time); if (idx >= 0) mergeWithNext(idx); else setError("Posisikan playhead di caption yang akan digabung dengan caption berikutnya."); }} disabled={busy === "caption-op"}><Merge size={13} className="mr-1.5" /> Gabung dgn berikutnya</Button>
                    <span className="mx-1 h-4 w-px bg-border" />
                    <Button type="button" variant="outline" className="px-2.5 py-1.5 text-xs" onClick={() => exportSubtitle("srt")} disabled={busy === "caption-io" || captions.length === 0}><Download size={13} className="mr-1.5" /> Export SRT</Button>
                    <Button type="button" variant="outline" className="px-2.5 py-1.5 text-xs" onClick={() => exportSubtitle("vtt")} disabled={busy === "caption-io" || captions.length === 0}><Download size={13} className="mr-1.5" /> Export VTT</Button>
                    <Button type="button" variant="outline" className="px-2.5 py-1.5 text-xs" onClick={() => importInputRef.current?.click()} disabled={busy === "caption-io" || dirtyCaptions}><Upload size={13} className="mr-1.5" /> Import SRT/VTT</Button>
                    <input ref={importInputRef} type="file" accept=".srt,.vtt" className="hidden" onChange={onImportSubtitle} />
                    <span className="text-[11px] text-muted-foreground">{transcriptWords.length > 0 ? `${transcriptWords.length} kata bertimestamp tersedia (highlight/karaoke siap)` : "Transkrip belum punya word timestamps"}</span>
                  </div>
                  <p className="mb-3 text-xs text-muted-foreground">Waktu relatif terhadap awal klip (0–{clip.duration.toFixed(2)} dtk). Klik “Ambil” untuk memakai posisi playhead. Preview di kiri diperbarui langsung tanpa menunggu simpan. Pecah/gabung & import membutuhkan caption tersimpan (simpan dulu perubahan).</p>
                  {captions.length === 0 ? (
                    <div className="grid flex-1 place-items-center rounded-lg border border-dashed border-border p-8 text-center text-sm text-muted-foreground">Belum ada caption. Tambah manual di playhead atau sinkronkan dari transkrip.</div>
                  ) : (
                    <ul className="max-h-[520px] flex-1 space-y-2 overflow-y-auto pr-1">
                      {captions.map((caption, index) => (
                        <li key={index} className={cn("rounded-lg border p-3 transition", activeCaption === caption || (previewTime >= caption.start_time && previewTime < caption.end_time) ? "border-primary/50 bg-primary/5" : "border-border")}>
                          <div className="flex flex-wrap items-center gap-2">
                            <span className="w-6 text-xs text-muted-foreground">#{index + 1}</span>
                            <label className="flex items-center gap-1 text-[11px] text-muted-foreground">Mulai <Input type="number" step={0.1} min={0} value={caption.start_time} onChange={(e) => updateCaption(index, { start_time: Number(e.target.value) })} className="w-20 px-2 py-1 text-xs" /></label>
                            <label className="flex items-center gap-1 text-[11px] text-muted-foreground">Selesai <Input type="number" step={0.1} min={0} value={caption.end_time} onChange={(e) => updateCaption(index, { end_time: Number(e.target.value) })} className="w-20 px-2 py-1 text-xs" /></label>
                            <button type="button" className="rounded border border-border px-1.5 py-0.5 text-[10px] text-primary hover:bg-primary/10" onClick={() => stampCaption(index, "start_time")}>Ambil start</button>
                            <button type="button" className="rounded border border-border px-1.5 py-0.5 text-[10px] text-primary hover:bg-primary/10" onClick={() => stampCaption(index, "end_time")}>Ambil end</button>
                            {caption.edited && <Badge tone="warning">diedit</Badge>}
                            <button type="button" onClick={() => removeCaption(index)} className="ml-auto text-muted-foreground transition hover:text-red-300" aria-label="Hapus caption"><Trash2 size={14} /></button>
                          </div>
                          <textarea value={caption.text} onChange={(e) => updateCaption(index, { text: e.target.value })} rows={2} maxLength={300} className="mt-2 w-full resize-y rounded-lg border border-border bg-background px-3 py-2 text-sm outline-none focus:border-primary" placeholder="Teks caption..." />
                        </li>
                      ))}
                    </ul>
                  )}
                  {dirtyCaptions && <p className="mt-3 text-xs text-amber-300">Ada perubahan caption belum disimpan.</p>}
                </div>
              )}

              {tab === "style" && (
                <div className="space-y-5">
                  <div className="grid gap-4 sm:grid-cols-2">
                    <div><label className="mb-2 block text-sm font-medium" htmlFor="fontFamily">Font</label><select id="fontFamily" value={style.font_family} onChange={(e) => updateStyle("font_family", e.target.value)} className="select">{FONTS.map((font) => <option key={font} value={font} style={{ fontFamily: font }}>{font}</option>)}</select></div>
                    <div><label className="mb-2 block text-sm font-medium" htmlFor="captionMode">Mode caption</label><select id="captionMode" value={captionMode} onChange={(e) => { pushHistory(); setCaptionMode(e.target.value); setDirtyStyle(true); }} className="select">{Object.entries(CAPTION_MODE_LABELS).map(([key, label]) => <option key={key} value={key}>{label}</option>)}</select></div>
                    <div><label className="mb-2 block text-sm font-medium" htmlFor="captionTemplate">Template</label><select id="captionTemplate" value={templateId} onChange={(e) => applyTemplate(e.target.value)} className="select"><option value="">Custom / default</option>{templates.map((template) => <option key={template.id} value={template.id}>{template.name}{template.is_builtin ? " · built-in" : ""}</option>)}</select></div>
                    <div><label className="mb-2 block text-sm font-medium" htmlFor="fontSize">Ukuran font: {style.font_size}px <span className="text-xs font-normal text-muted-foreground">(kanvas {dims[0]}px)</span></label><input id="fontSize" type="range" min={24} max={120} step={1} value={style.font_size} onChange={(e) => updateStyle("font_size", Number(e.target.value))} className="w-full accent-[hsl(var(--primary))]" /></div>
                  </div>
                  <div className="flex flex-wrap gap-5">
                    <Toggle label="Bold" checked={style.bold} onChange={(v) => updateStyle("bold", v)} />
                    <Toggle label="HURUF BESAR" checked={style.uppercase} onChange={(v) => updateStyle("uppercase", v)} />
                  </div>
                  <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
                    <ColorField id="textColor" label="Warna teks" value={style.text_color} onChange={(v) => updateStyle("text_color", v)} />
                    <ColorField id="highlightColor" label="Warna highlight (kata aktif)" value={style.highlight_color} onChange={(v) => updateStyle("highlight_color", v)} />
                    <ColorField id="outlineColor" label="Warna outline" value={style.outline_color} onChange={(v) => updateStyle("outline_color", v)} />
                    <ColorField id="bgColor" label="Warna background" value={style.background_color} onChange={(v) => updateStyle("background_color", v)} />
                  </div>
                  <div className="grid gap-4 sm:grid-cols-2">
                    <div><label className="mb-2 block text-sm font-medium" htmlFor="outlineWidth">Tebal outline: {style.outline_width}px</label><input id="outlineWidth" type="range" min={0} max={10} step={1} value={style.outline_width} onChange={(e) => updateStyle("outline_width", Number(e.target.value))} className="w-full accent-[hsl(var(--primary))]" /></div>
                    <div><label className="mb-2 block text-sm font-medium" htmlFor="bgOpacity">Opacity background: {Math.round(style.background_opacity * 100)}% {style.background_opacity === 0 && <span className="text-xs font-normal text-muted-foreground">(tanpa background)</span>}</label><input id="bgOpacity" type="range" min={0} max={0.85} step={0.05} value={style.background_opacity} onChange={(e) => updateStyle("background_opacity", Number(e.target.value))} className="w-full accent-[hsl(var(--primary))]" /></div>
                  </div>
                  <div className="grid gap-4 sm:grid-cols-2">
                    <div><span className="mb-2 block text-sm font-medium">Posisi subtitle</span><div className="grid grid-cols-3 gap-2">{(["top", "middle", "bottom"] as const).map((position) => <button key={position} type="button" onClick={() => updateStyle("position", position)} className={cn("rounded-lg border px-3 py-2 text-sm transition", style.position === position ? "border-primary bg-primary/10 text-primary" : "border-border text-muted-foreground hover:bg-muted")}>{{ top: "Atas", middle: "Tengah", bottom: "Bawah" }[position]}</button>)}</div></div>
                    <div><label className="mb-2 block text-sm font-medium" htmlFor="marginV">Margin vertikal: {style.margin_v}%</label><input id="marginV" type="range" min={3} max={30} step={1} value={style.margin_v} onChange={(e) => updateStyle("margin_v", Number(e.target.value))} className="w-full accent-[hsl(var(--primary))]" /></div>
                  </div>
                  <div className="rounded-lg border border-border bg-background/50 p-3 text-xs leading-5 text-muted-foreground">Preview di panel kiri memakai video asli dengan skala font relatif terhadap lebar kanvas {dims[0]}px. Style ini disimpan di <code>clips.caption_style</code> dan dipakai saat rendering (Phase 6).</div>
                  <div className="flex flex-wrap gap-3 border-t border-border pt-5">
                    <Button type="button" onClick={() => saveStyle()} disabled={busy === "style" || !dirtyStyle}>{busy === "style" ? <Loader2 size={15} className="mr-2 animate-spin" /> : <Save size={15} className="mr-2" />}Simpan Style</Button>
                    <Button type="button" variant="outline" onClick={() => { setStyle({ ...DEFAULT_STYLE }); setDirtyStyle(true); }}>Reset ke Default</Button>
                    {dirtyStyle && <span className="self-center text-xs text-amber-300">Style belum disimpan — preview memakai nilai sementara.</span>}
                  </div>
                </div>
              )}

              {tab === "crop" && (
                <div className="space-y-5">
                  <div className="grid gap-3 sm:grid-cols-2">
                    <button type="button" onClick={() => changeCropMode("center")} disabled={busy === "crop"} className={cn("rounded-xl border p-4 text-left transition", clip.crop_mode === "center" ? "border-primary bg-primary/10" : "border-border hover:bg-muted")}><p className="font-medium">Center Crop</p><p className="mt-1 text-xs text-muted-foreground">Potong simetris dari tengah frame. Selalu tersedia.</p></button>
                    <button type="button" onClick={() => changeCropMode("face")} disabled={busy === "crop" || !cropPlan || cropPlan.mode !== "face"} className={cn("rounded-xl border p-4 text-left transition", clip.crop_mode === "face" ? "border-primary bg-primary/10" : "border-border hover:bg-muted", (!cropPlan || cropPlan.mode !== "face") && "opacity-60")}><p className="flex items-center gap-2 font-medium">Smart Face Crop <Sparkles size={14} className="text-primary" /></p><p className="mt-1 text-xs text-muted-foreground">Fokus crop mengikuti wajah terbesar (OpenCV, dihaluskan). Aktif setelah analisis menemukan wajah.</p></button>
                  </div>
                  <div className="rounded-xl border border-border bg-background/50 p-4">
                    <div className="flex flex-wrap items-center justify-between gap-3">
                      <div><p className="text-sm font-medium">Analisis Smart Crop</p><p className="mt-1 text-xs text-muted-foreground">Rasio {aspect} · {srcW}×{srcH} → area crop {rect?.cropW}×{rect?.cropH}. Sampling maks. 120 frame via FFmpeg, deteksi wajah YuNet (jika model tersedia) atau Haar cascade, fallback center crop.</p></div>
                      <Button type="button" onClick={analyzeCrop} disabled={busy === "crop"}>{busy === "crop" ? <Loader2 size={15} className="mr-2 animate-spin" /> : <Crop size={15} className="mr-2" />}{busy === "crop" ? "Menganalisis..." : cropPlan ? "Analisis Ulang" : "Analisis Smart Crop"}</Button>
                    </div>
                    {cropPlan ? (
                      <dl className="mt-4 grid gap-3 border-t border-border pt-4 text-sm sm:grid-cols-2 lg:grid-cols-4">
                        <Info label="Mode hasil" value={cropPlan.mode === "face" ? "Face tracking" : "Center (fallback)"} />
                        <Info label="Frame dianalisis" value={String(cropPlan.frames_analyzed ?? 0)} />
                        <Info label="Wajah terdeteksi" value={`${cropPlan.faces_found ?? 0} frame`} />
                        <Info label="Titik fokus (keyframe)" value={String(cropPlan.keyframes?.length ?? 0)} />
                        <Info label="Detektor" value={cropPlan.detector ? String(cropPlan.detector).toUpperCase() : "—"} />
                        <Info label="Alasan fallback" value={cropPlan.fallback_reason ?? "—"} />
                        <Info label="Rasio rencana" value={cropPlan.aspect_ratio ?? "—"} />
                        <Info label="Dianalisis" value={clip.crop_analyzed_at ? new Date(clip.crop_analyzed_at).toLocaleString("id-ID") : "—"} />
                      </dl>
                    ) : (
                      <p className="mt-4 flex items-start gap-2 border-t border-border pt-4 text-xs text-muted-foreground"><AlertTriangle size={14} className="mt-0.5 shrink-0 text-amber-300" /> Belum ada rencana crop untuk rasio {aspect}. Tanpa rencana, preview memakai center crop.</p>
                    )}
                  </div>
                  <p className="text-xs leading-5 text-muted-foreground">Rencana crop (geometri + keyframe fokus) disimpan di <code>clips.crop_data</code> dan akan dipakai renderer FFmpeg pada Phase 6 untuk menggerakkan crop mengikuti wajah.</p>
                </div>
              )}
            </>
          )}
        </Card>
      </div>
      {renderModal && (
        <div className="fixed inset-0 z-50 grid place-items-center bg-black/80 p-4 backdrop-blur-sm" onClick={() => !rendering && setRenderModal(null)}>
          <div className="w-full max-w-md rounded-2xl border border-border bg-card p-5 shadow-2xl" onClick={(e) => e.stopPropagation()}>
            <div className="mb-3 flex items-start justify-between gap-3">
              <div><h3 className="flex items-center gap-2 font-semibold"><Clapperboard size={16} className="text-primary" /> Render Clip</h3><p className="mt-1 text-xs text-muted-foreground">{renderModal.title}</p></div>
              <button onClick={() => setRenderModal(null)} disabled={rendering} aria-label="Tutup"><X size={16} /></button>
            </div>
            {(() => {
              const preset = renderPresets.find((p) => p.key === renderModal.preset);
              return (
                <div className="space-y-4">
                  <div className="rounded-lg border border-border bg-background/50 p-3 text-sm">
                    <p className="font-medium">Preset: {preset?.label ?? renderModal.preset}</p>
                    <p className="mt-1 text-xs text-muted-foreground">{preset ? `${preset.width}×${preset.height} · rasio ${preset.aspect_ratio}` : ""} · MP4 H.264/AAC · subtitle terbakar · {clip?.caption_style ? "" : ""}smart crop sesuai editor</p>
                  </div>
                  <div>
                    <label className="mb-2 block text-sm font-medium" htmlFor="renderFilename">Nama file output</label>
                    <Input id="renderFilename" value={renderModal.filename} onChange={(e) => setRenderModal({ ...renderModal, filename: e.target.value })} maxLength={140} disabled={rendering} placeholder="nama-file.mp4" />
                    <p className="mt-1 text-xs text-muted-foreground">Disimpan di folder <code>output\</code>. Ekstensi otomatis <code>.mp4</code>; bila nama sudah ada, file baru diberi sufiks <code>-2</code>, <code>-3</code>, dst.</p>
                  </div>
                  {dirtyCaptions || dirtyStyle || trimDirty ? <p className="flex items-start gap-2 rounded-lg border border-amber-500/30 bg-amber-500/10 p-2.5 text-xs text-amber-300"><AlertTriangle size={14} className="mt-0.5 shrink-0" /> Ada perubahan editor yang belum disimpan. Render memakai data yang tersimpan di database.</p> : null}
                  <div className="flex flex-wrap justify-end gap-2 border-t border-border pt-4">
                    <Button type="button" variant="outline" onClick={() => setRenderModal(null)} disabled={rendering}>Batal</Button>
                    <Button type="button" variant="outline" onClick={previewDraft} disabled={rendering} title="Draft cepat 480p, durasi maks RENDER_PREVIEW_SECONDS, output sementara di data/work/previews"><Film size={15} className="mr-2" />Draft Preview (480p)</Button>
                    <Button type="button" onClick={submitRender} disabled={rendering}>{rendering ? <Loader2 size={15} className="mr-2 animate-spin" /> : <Clapperboard size={15} className="mr-2" />}{rendering ? "Mengantrekan..." : "Mulai Render"}</Button>
                  </div>
                </div>
              );
            })()}
          </div>
        </div>
      )}
    </>
  );
}

function SubtitleOverlay({ caption, style, aspect, canvasW, mode, time }: { caption: Caption; style: ClipStyle; aspect: string; canvasW: number; mode: string; time: number }) {
  const [targetW] = targetDimensions(aspect);
  const scale = canvasW / targetW;
  const fontSize = Math.max(9, style.font_size * scale);
  const outline = Math.max(0, style.outline_width * scale);
  const positionStyle: React.CSSProperties = style.position === "top" ? { top: `${style.margin_v}%` } : style.position === "bottom" ? { bottom: `${style.margin_v}%` } : { top: "50%", transform: "translateY(-50%)" };
  const background = style.background_opacity > 0 ? hexToRgba(style.background_color, style.background_opacity) : "transparent";
  const words = caption.words || [];
  const useWords = words.length > 0 && (mode === "word_highlight" || mode === "karaoke");
  let content: React.ReactNode = style.uppercase ? caption.text.toUpperCase() : caption.text;
  if (useWords) {
    const fmt = (w: string) => (style.uppercase ? w.toUpperCase() : w);
    if (mode === "karaoke") {
      const spoken = words.filter((w) => w.start_time <= time + 0.01);
      content = (spoken.length ? spoken : [words[0]]).map((w) => fmt(w.word)).join(" ");
    } else {
      content = words.map((w, i) => {
        const active = time >= w.start_time - 0.01 && time < w.end_time + 0.01;
        return <span key={i} style={{ color: active ? style.highlight_color : style.text_color }}>{fmt(w.word)}{i < words.length - 1 ? " " : ""}</span>;
      });
    }
  }
  return (
    <div className="pointer-events-none absolute inset-x-0 z-10 flex justify-center px-[5%] text-center" style={positionStyle}>
      <span style={{ fontFamily: `'${style.font_family}', sans-serif`, fontSize, fontWeight: style.bold ? 800 : 400, lineHeight: 1.2, textTransform: useWords || style.uppercase ? "uppercase" : "none", color: style.text_color, WebkitTextStrokeWidth: `${outline}px`, WebkitTextStrokeColor: style.outline_color, paintOrder: "stroke fill", backgroundColor: background, padding: background === "transparent" ? 0 : `${fontSize * 0.12}px ${fontSize * 0.3}px`, borderRadius: Math.max(3, fontSize * 0.16), textShadow: outline > 0 ? `0 ${outline * 0.6}px ${outline}px rgba(0,0,0,.45)` : undefined, overflowWrap: "anywhere" }}>{content}</span>
    </div>
  );
}
function Field({ label, htmlFor, children }: { label: string; htmlFor: string; children: React.ReactNode }) { return <div><label className="mb-2 block text-xs font-medium text-muted-foreground" htmlFor={htmlFor}>{label}</label>{children}</div>; }
function Toggle({ label, checked, onChange }: { label: string; checked: boolean; onChange: (value: boolean) => void }) { return <label className="flex cursor-pointer items-center gap-2 text-sm"><input type="checkbox" checked={checked} onChange={(e) => onChange(e.target.checked)} className="size-4 accent-[hsl(var(--primary))]" />{label}</label>; }
function ColorField({ id, label, value, onChange }: { id: string; label: string; value: string; onChange: (value: string) => void }) { return <div><label className="mb-2 block text-sm font-medium" htmlFor={id}>{label}</label><div className="flex items-center gap-2"><input id={id} type="color" value={/^#[0-9a-fA-F]{6}$/.test(value) ? value : "#000000"} onChange={(e) => onChange(e.target.value.toUpperCase())} className="h-[38px] w-12 cursor-pointer rounded-lg border border-border bg-background" /><Input value={value} onChange={(e) => onChange(e.target.value.toUpperCase())} maxLength={7} className="font-mono" /></div></div>; }
function Info({ label, value }: { label: string; value: string }) { return <div><dt className="text-xs text-muted-foreground">{label}</dt><dd className="mt-0.5 font-medium">{value}</dd></div>; }
