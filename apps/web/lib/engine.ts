import type { AISettings, ClipCandidate, DetectionOptions, EngineStatus, Project } from "./types";
export type { ClipCandidate, DetectionOptions } from "./types";

const ENGINE_URL = process.env.NEXT_PUBLIC_ENGINE_URL || "http://127.0.0.1:8787";
let engineToken = "";

export class EngineError extends Error { constructor(message: string, public code = "ENGINE_ERROR") { super(message); } }

export function setEngineToken(token: string) { engineToken = token; }
export function getEngineToken() { return engineToken; }
export function getEngineUrl() { return ENGINE_URL; }

export async function engineFetch<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers);
  headers.set("Content-Type", "application/json");
  if (engineToken) headers.set("X-Engine-Token", engineToken);
  try {
    const response = await fetch(`${ENGINE_URL}${path}`, { ...init, headers, cache: "no-store" });
    const body = await response.json().catch(() => null);
    if (!response.ok) throw new EngineError(body?.error?.message || `Local Engine error (${response.status})`, body?.error?.code);
    return body as T;
  } catch (error) {
    if (error instanceof EngineError) throw error;
    throw new EngineError("Local Engine tidak dapat dihubungi. Jalankan scripts\\dev.ps1.", "ENGINE_OFFLINE");
  }
}

export const getHealth = () => engineFetch<{ status: string; version: string }>("/api/health");
export const getStatus = () => engineFetch<EngineStatus>("/api/status");
export const getDashboard = () => engineFetch<{ total_projects: number; total_source_videos: number; total_clips: number; total_clip_candidates: number; total_render_jobs: number; recent_projects: Project[] }>("/api/dashboard");
export const getProjects = () => engineFetch<{ items: Project[] }>("/api/projects");
export const createProject = (data: { name: string; description?: string }) => engineFetch<Project>("/api/projects", { method: "POST", body: JSON.stringify(data) });
export const getAISettings = () => engineFetch<AISettings>("/api/settings/ai");
export const saveAISettings = (data: Record<string, unknown>) => engineFetch<AISettings>("/api/settings/ai", { method: "PUT", body: JSON.stringify(data) });
export const testAISettings = (data: Record<string, unknown>) => engineFetch<{ available: boolean; provider: string; model: string; message: string; latency_ms?: number }>("/api/settings/ai/test", { method: "POST", body: JSON.stringify(data) });

// ---------------------------------------------------------------- clip detection (PHASE 4)
export const detectOptions = () => engineFetch<DetectionOptions>("/api/clip-detection/options");
export const getClipCandidates = (videoId: string) => engineFetch<{ items: ClipCandidate[] }>(`/api/videos/${videoId}/clip-candidates`);
export const detectClipCandidates = (videoId: string, data: { target_duration_preset: string; custom_min_seconds?: number; custom_max_seconds?: number; max_candidates?: number }) =>
  engineFetch<{ job_id: string; video_id: string; status: string }>(`/api/videos/${videoId}/detect-clips`, { method: "POST", body: JSON.stringify(data) });
export const deleteCandidate = async (candidateId: string) => {
  const response = await fetch(`${ENGINE_URL}/api/clip-candidates/${candidateId}`, { method: "DELETE", headers: { "X-Engine-Token": engineToken } });
  if (!response.ok) throw new EngineError("Gagal menghapus kandidat.");
};
export const getClips = (projectId?: string, videoId?: string) => engineFetch<{ items: any[] }>(`/api/clips${projectId || videoId ? `?${new URLSearchParams({ ...(projectId ? { project_id: projectId } : {}), ...(videoId ? { video_id: videoId } : {}) })}` : ""}`);
export const getClip = (clipId: string) => engineFetch<any>(`/api/clips/${clipId}`);
export const createClipFromCandidate = (candidateId: string) => engineFetch<any>(`/api/clips/from-candidate/${candidateId}`, { method: "POST" });
export const createManualClip = (data: { source_video_id: string; title?: string; start_time: number; end_time: number }) => engineFetch<any>("/api/clips", { method: "POST", body: JSON.stringify(data) });
export const updateClip = (clipId: string, data: Record<string, unknown>) => engineFetch<any>(`/api/clips/${clipId}`, { method: "PATCH", body: JSON.stringify(data) });
export const putClipCaptions = (clipId: string, items: Array<{ start_time: number; end_time: number; text: string }>) => engineFetch<any>(`/api/clips/${clipId}/captions`, { method: "PUT", body: JSON.stringify({ items }) });
export const resyncClipCaptions = (clipId: string) => engineFetch<any>(`/api/clips/${clipId}/captions/resync`, { method: "POST" });
export const analyzeClipCrop = (clipId: string) => engineFetch<any>(`/api/clips/${clipId}/crop/analyze`, { method: "POST" });
export const deleteClip = async (clipId: string) => { const response = await fetch(`${ENGINE_URL}/api/clips/${clipId}`, { method: "DELETE", headers: { "X-Engine-Token": engineToken } }); if (!response.ok) throw new EngineError("Gagal menghapus clip."); }; 

// ---------------------------------------------------------------- rendering (PHASE 6)
export type RenderPreset = { key: string; label: string; width: number; height: number; aspect_ratio: string };
export type RenderOutputInfo = { id: string; render_job_id: string; file_path: string; file_size_bytes: number | null; width: number | null; height: number | null; duration_seconds: number | null; cover_path?: string | null; created_at: string | null };
export type RenderJobInfo = {
  id: string; clip_id: string; clip_title: string | null; project_id: string | null; project_name: string | null;
  status: "pending" | "processing" | "completed" | "failed" | "cancelled"; progress: number; preset: string; output_filename: string;
  batch_id: string | null; message: string | null; error_code: string | null; error_message: string | null;
  created_at: string | null; started_at: string | null; finished_at: string | null; queue_position: number | null;
  render_speed?: number | null; estimated_seconds?: number | null; estimated_output_bytes?: number | null;
  preview_only?: boolean; preview_expires_at?: string | null; quality?: "full" | "720p";
  output: RenderOutputInfo | null;
};
export type RenderPresetsResponse = { presets: RenderPreset[]; encoding: { container: string; video_codec: string; crf: number; x264_preset: string; audio_codec: string; audio_bitrate: string; pix_fmt: string; faststart: boolean }; max_batch: number; timeout_seconds: number };
export const getRenderPresets = () => engineFetch<RenderPresetsResponse>("/api/render/presets");
export type RenderRequest = { preset?: string; filename?: string; quality?: "full" | "720p"; variants?: string[] };
export const renderClip = (clipId: string, data: RenderRequest) => engineFetch<RenderJobInfo & { jobs?: RenderJobInfo[] }>(`/api/clips/${clipId}/render`, { method: "POST", body: JSON.stringify(data) });
export const renderBatch = (items: Array<RenderRequest & { clip_id: string }>) => engineFetch<{ batch_id: string; jobs: RenderJobInfo[] }>("/api/render/batch", { method: "POST", body: JSON.stringify({ items }) });
export const getRenderJobs = (params: { status?: string; clip_id?: string; project_id?: string } = {}) => {
  const query = new URLSearchParams();
  Object.entries(params).forEach(([key, value]) => { if (value) query.set(key, value); });
  const suffix = query.toString() ? `?${query.toString()}` : "";
  return engineFetch<{ items: RenderJobInfo[]; queue_length: number }>(`/api/render/jobs${suffix}`);
};
export const getRenderJob = (renderJobId: string) => engineFetch<RenderJobInfo>(`/api/render/jobs/${renderJobId}`);
export const cancelRenderJob = (renderJobId: string) => engineFetch<RenderJobInfo>(`/api/render/jobs/${renderJobId}/cancel`, { method: "POST" });
export const deleteRenderJob = async (renderJobId: string) => {
  const response = await fetch(`${ENGINE_URL}/api/render/jobs/${renderJobId}`, { method: "DELETE", headers: { "X-Engine-Token": engineToken } });
  if (!response.ok) { const body = await response.json().catch(() => null); throw new EngineError(body?.error?.message || "Gagal menghapus riwayat render.", body?.error?.code); }
};
export const deleteRenderOutput = async (outputId: string) => {
  const response = await fetch(`${ENGINE_URL}/api/render/outputs/${outputId}`, { method: "DELETE", headers: { "X-Engine-Token": engineToken } });
  if (!response.ok) { const body = await response.json().catch(() => null); throw new EngineError(body?.error?.message || "Gagal menghapus output render.", body?.error?.code); }
};
export const renderOutputUrl = (outputId: string, kind: "file" | "download" | "cover" = "file") => `${ENGINE_URL}/api/render/outputs/${outputId}/${kind}?token=${encodeURIComponent(engineToken)}`;
export type MusicTrack = { id: string; title: string; original_filename: string; duration_seconds: number | null; file_size_bytes: number; created_at: string | null };
export type BrandAsset = { id: string; name: string; original_filename: string; mime_type: string; width: number; height: number; file_size_bytes: number; created_at: string | null };
export const getMusic = () => engineFetch<{ items: MusicTrack[] }>("/api/music");
export const uploadMusic = async (file: File, title?: string) => uploadLibraryFile<MusicTrack>("/api/music", file, title);
export const deleteMusic = (id: string) => engineDelete(`/api/music/${id}`, "Gagal menghapus musik.");
export const getAssets = () => engineFetch<{ items: BrandAsset[] }>("/api/assets");
export const uploadAsset = async (file: File, name?: string) => uploadLibraryFile<BrandAsset>("/api/assets", file, name);
export const deleteAsset = (id: string) => engineDelete(`/api/assets/${id}`, "Gagal menghapus aset.");
async function uploadLibraryFile<T>(path: string, file: File, label?: string): Promise<T> {
  const form = new FormData(); form.append("file", file, file.name); if (label) form.append(path.includes("music") ? "title" : "name", label);
  const response = await fetch(`${ENGINE_URL}${path}`, { method: "POST", headers: { "X-Engine-Token": engineToken }, body: form });
  const body = await response.json().catch(() => null); if (!response.ok) throw new EngineError(body?.error?.message || "Upload gagal.", body?.error?.code); return body as T;
}
export type AICopy = { platform: string; language: string; provider: string; model: string; generated_at: string; result: { titles: string[]; hooks: string[]; description: string; hashtags: string[]; cta: string } };
export const generateAICopy = (clipId: string, data: { platform?: string; language?: string } = {}) => engineFetch<AICopy>(`/api/clips/${clipId}/ai-copy`, { method: "POST", body: JSON.stringify(data) });

// ---------------------------------------------------------------- PHASE 8: pro editor, smart captions, AI+
export type CaptionWord = { start_time: number; end_time: number; word: string; highlight_group?: number };
export type CaptionTemplateItem = { id: string; name: string; mode: string; style: Record<string, any>; is_builtin: boolean };
export type TranscriptWordItem = { word: string; start_time: number; end_time: number; probability: number | null; segment_index: number };
export type TimelineFrames = { start_time: number; end_time: number; frames: Array<{ time: number; image: string }> };
export type ProviderModels = { provider: string; base_url: string; count: number; models: Array<{ id: string; label: string }> };

export const getTranscriptWords = (videoId: string) => engineFetch<{ transcript_id: string | null; available: boolean; words: TranscriptWordItem[] }>(`/api/videos/${videoId}/transcript/words`);
export const alignTranscriptWords = (videoId: string, data: { model?: string; language?: string } = {}) => engineFetch<{ job_id: string; video_id: string; status: string }>(`/api/videos/${videoId}/transcript/align-words`, { method: "POST", body: JSON.stringify(data) });
export const getCaptionTemplates = () => engineFetch<{ items: CaptionTemplateItem[]; modes: string[] }>("/api/caption-templates");
export const createCaptionTemplate = (data: { name: string; mode: string; style: Record<string, any> }) => engineFetch<CaptionTemplateItem>("/api/caption-templates", { method: "POST", body: JSON.stringify(data) });
export const deleteCaptionTemplate = async (templateId: string) => {
  const response = await fetch(`${ENGINE_URL}/api/caption-templates/${templateId}`, { method: "DELETE", headers: { "X-Engine-Token": engineToken } });
  if (!response.ok) { const body = await response.json().catch(() => null); throw new EngineError(body?.error?.message || "Gagal menghapus template.", body?.error?.code); }
};
export const splitCaption = (clipId: string, captionId: string, splitTime: number) => engineFetch<any>(`/api/clips/${clipId}/captions/${captionId}/split`, { method: "POST", body: JSON.stringify({ split_time: splitTime }) });
export const mergeCaptions = (clipId: string, captionIds: string[]) => engineFetch<any>(`/api/clips/${clipId}/captions/merge`, { method: "POST", body: JSON.stringify({ caption_ids: captionIds }) });
export async function downloadCaptionFile(clipId: string, format: "srt" | "vtt") {
  const response = await fetch(`${ENGINE_URL}/api/clips/${clipId}/captions/export?format=${format}`, { headers: { "X-Engine-Token": engineToken } });
  if (!response.ok) { const body = await response.json().catch(() => null); throw new EngineError(body?.error?.message || "Gagal export subtitle.", body?.error?.code); }
  const disposition = response.headers.get("content-disposition") || "";
  const match = /filename="?([^";]+)"?/i.exec(disposition);
  const blob = await response.blob();
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = match?.[1] || `captions.${format}`;
  document.body.appendChild(anchor);
  anchor.click();
  anchor.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), 2000);
}
export async function importCaptions(clipId: string, file: File, mode: "replace" | "append", apply: boolean): Promise<any> {
  const form = new FormData();
  form.append("file", file, file.name);
  const response = await fetch(`${ENGINE_URL}/api/clips/${clipId}/captions/import?mode=${mode}&apply=${apply}`, { method: "POST", headers: { "X-Engine-Token": engineToken }, body: form });
  const body = await response.json().catch(() => null);
  if (!response.ok) throw new EngineError(body?.error?.message || "Gagal import subtitle.", body?.error?.code);
  return body;
}
export const getWaveform = (videoId: string) => engineFetch<{ duration: number; peaks: number[]; bucket_seconds: number }>(`/api/videos/${videoId}/waveform`);
export const getTimelineFrames = (videoId: string, start: number, end: number, count = 12) => engineFetch<TimelineFrames>(`/api/videos/${videoId}/timeline-frames?start=${start}&end=${end}&count=${count}`);
export const previewRenderClip = (clipId: string, preset?: string) => engineFetch<RenderJobInfo>(`/api/clips/${clipId}/preview-render`, { method: "POST", body: JSON.stringify(preset ? { preset } : {}) });
export const getAIProviders = () => engineFetch<{ providers: Array<{ provider: string; label: string; default_base_url: string; default_model: string }>; active: { provider: string; model: string; base_url: string }; fallback: { enabled: boolean; provider: string; model: string } }>("/api/ai/providers");
export const getProviderModels = (provider: string, params: { base_url?: string; api_key?: string } = {}) => {
  const query = new URLSearchParams();
  if (params.base_url) query.set("base_url", params.base_url);
  if (params.api_key) query.set("api_key", params.api_key);
  return engineFetch<ProviderModels>(`/api/ai/providers/${provider}/models${query.toString() ? `?${query.toString()}` : ""}`);
};
export const startAutoPipeline = (videoId: string, data: Record<string, unknown>) => engineFetch<{ job_id: string; video_id: string; status: string; needs_transcription: boolean }>(`/api/videos/${videoId}/auto-clip-pipeline`, { method: "POST", body: JSON.stringify(data) });
export const cancelPipelineJob = (jobId: string) => engineFetch<any>(`/api/auto-pipeline/jobs/${jobId}/cancel`, { method: "POST" });

// ---------------------------------------------------------------- videos (PHASE 2)
export type SourceVideo = {
  id: string; project_id: string; original_filename: string; stored_path: string; source_type: "upload" | "direct_url" | "platform";
  source_url: string | null; checksum_sha256: string | null; mime_type: string | null; status: string; error_message: string | null;
  audio_status: string; file_size_bytes: number | null; duration_seconds: number | null; width: number | null; height: number | null;
  fps: number | null; video_codec: string | null; audio_codec: string | null; has_audio: boolean; thumbnail_path: string | null; created_at: string | null;
  has_transcript?: boolean;
};
export type ImportJob = { id: string; type: string; status: "pending" | "processing" | "completed" | "failed" | "cancelled"; progress: number; message: string; error: { code: string; message: string } | null; result: { source_video?: SourceVideo; transcript_id?: string; video_id?: string; segments?: number; words?: number; language?: string; duration?: number; candidates?: number; windows?: number; failed_windows?: number; rejected?: number; candidate_ids?: string[]; clip_ids?: string[]; transcribed?: boolean; needs_transcription?: boolean; detection_job_id?: string; transcription_job_id?: string; provider?: string; model?: string } | null }; 

export const getVideos = (projectId: string) => engineFetch<{ items: SourceVideo[] }>(`/api/projects/${projectId}/videos`);
export const deleteVideo = async (videoId: string) => {
  const response = await fetch(`${ENGINE_URL}/api/videos/${videoId}`, { method: "DELETE", headers: { "X-Engine-Token": engineToken } });
  if (!response.ok) throw new EngineError("Gagal menghapus video.");
};
export const importVideoFromUrl = (projectId: string, data: { url: string; source_type: "direct_url" | "platform"; filename?: string; allow_duplicate?: boolean }) =>
  engineFetch<{ job_id: string; source_video_id: string; status: string }>(`/api/projects/${projectId}/videos/from-url`, { method: "POST", body: JSON.stringify(data) });
export const getImportJob = (jobId: string) => engineFetch<ImportJob>(`/api/video-import-jobs/${jobId}`);
export const cancelImportJob = (jobId: string) => engineFetch<ImportJob>(`/api/video-import-jobs/${jobId}/cancel`, { method: "POST" });
export const videoAssetUrl = (videoId: string, asset: "thumbnail" | "file") => `${ENGINE_URL}/api/videos/${videoId}/${asset}?token=${encodeURIComponent(engineToken)}`;

export type JobHistoryItem = { id: string; type: string; status: "pending" | "processing" | "completed" | "failed" | "cancelled"; progress: number; message: string; result: any; error: { code: string; message: string } | null; meta?: Record<string, any>; created_at: string; updated_at: string; source?: "memory" | "history" };
export const getJob = (jobId: string) => engineFetch<ImportJob>(`/api/jobs/${jobId}`);
export const cancelJob = (jobId: string) => engineFetch<ImportJob>(`/api/jobs/${jobId}/cancel`, { method: "POST" });
export const getJobs = (params: { type?: string; limit?: number } = {}) => {
  const query = new URLSearchParams();
  if (params.type) query.set("type", params.type);
  if (params.limit) query.set("limit", String(params.limit));
  return engineFetch<{ items: JobHistoryItem[] }>(`/api/jobs${query.toString() ? `?${query.toString()}` : ""}`);
};
export type CaptionTranslation = { language: string; language_label: string; items: Array<{ start_time: number; end_time: number; text: string }>; count: number; provider: string; model: string; generated_at: string };
export const translateCaptions = (clipId: string, targetLanguage: string) => engineFetch<CaptionTranslation>(`/api/clips/${clipId}/captions/translate`, { method: "POST", body: JSON.stringify({ target_language: targetLanguage }) });
export const applyCaptionTranslation = (clipId: string, bilingual: boolean) => engineFetch<any>(`/api/clips/${clipId}/captions/translate/apply`, { method: "POST", body: JSON.stringify({ bilingual }) });

// ---------------------------------------------------------------- transcription (PHASE 3)
export type TranscriptSegment = { id: string; index: number; start_time: number; end_time: number; text: string };
export type Transcript = {
  id: string; source_video_id: string; model_name: string; language: string | null; language_probability: number | null;
  status: string; created_at: string | null; completed_at: string | null; segment_count: number; segments: TranscriptSegment[];
  duration: number; word_count: number; word_timestamp_count?: number;
};
export type TranscriptionOptions = {
  available: boolean; models: string[]; default_model: string; device: string; compute_type: string;
  loaded_models: string[]; languages: { code: string; name: string }[];
};
export const getTranscriptionOptions = () => engineFetch<TranscriptionOptions>("/api/transcription/options");
export const getVideoTranscription = (videoId: string) => engineFetch<{ transcript: Transcript | null }>(`/api/videos/${videoId}/transcription`);
export const startTranscription = (videoId: string, data: { model: string; language: string }) =>
  engineFetch<{ job_id: string; video_id: string; model: string; language: string; status: string }>(`/api/videos/${videoId}/transcribe`, { method: "POST", body: JSON.stringify(data) });
export const deleteTranscript = async (transcriptId: string) => {
  const response = await fetch(`${ENGINE_URL}/api/transcripts/${transcriptId}`, { method: "DELETE", headers: { "X-Engine-Token": engineToken } });
  if (!response.ok) throw new EngineError("Gagal menghapus transkrip.");
};

// ---------------------------------------------------------------- reliability (PHASE 7)
export type WhisperModelInfo = { model: string; downloaded: boolean; bytes: number; estimated_mb: number; loaded: boolean; active: boolean };
export type BackupInfo = { name: string; bytes: number; modified_at: string; manifest: any };
export const getStorageSummary = () => engineFetch<any>("/api/storage/summary");
export const cleanupStorage = (dryRun = false) => engineFetch<{ dry_run: boolean; removed: number; freed_bytes: number; items: Array<{ path: string; bytes: number }> }>("/api/storage/cleanup", { method: "POST", body: JSON.stringify({ dry_run: dryRun }) });
export const getWhisperModels = () => engineFetch<{ items: WhisperModelInfo[]; available: boolean }>("/api/models/whisper");
export const downloadWhisperModel = (model: string) => engineFetch<{ job_id: string; model: string }>(`/api/models/whisper/${model}/download`, { method: "POST" });
export const getBackups = () => engineFetch<{ items: BackupInfo[] }>("/api/storage/backups");
export const createBackup = () => engineFetch<BackupInfo>("/api/storage/backup", { method: "POST" });
export const restoreBackup = (name: string) => engineFetch<{ restored: string; manifest: any; tables: number }>(`/api/storage/backups/${encodeURIComponent(name)}/restore`, { method: "POST" });
export const rotateEngineToken = () => engineFetch<{ token: string; rotated_at: string }>("/api/security/rotate-token", { method: "POST" });
export const getLogTail = (lines = 200) => engineFetch<{ lines: string[]; count: number }>(`/api/logs/tail?lines=${lines}`);
export const savePreference = (key: string, value: unknown) => engineFetch<{ items: Record<string, unknown> }>("/api/settings/preferences", { method: "PUT", body: JSON.stringify({ key, value }) });
async function engineDelete(path: string, fallback: string) {
  const response = await fetch(`${ENGINE_URL}${path}`, { method: "DELETE", headers: { "X-Engine-Token": engineToken } });
  if (!response.ok) { const body = await response.json().catch(() => null); throw new EngineError(body?.error?.message || fallback, body?.error?.code); }
}
export const deleteWhisperModel = (model: string) => engineDelete(`/api/models/whisper/${model}`, "Gagal menghapus model.");
export const deleteBackup = (name: string) => engineDelete(`/api/storage/backups/${encodeURIComponent(name)}`, "Gagal menghapus backup.");

/** Upload streaming via XHR agar progres upload nyata dan bisa dibatalkan. */
export function uploadVideoFile(projectId: string, file: File, onProgress: (ratio: number) => void, allowDuplicate = false): { promise: Promise<{ job_id: string }>; abort: () => void } {
  const xhr = new XMLHttpRequest();
  const promise = new Promise<{ job_id: string }>((resolve, reject) => {
    xhr.open("POST", `${ENGINE_URL}/api/projects/${projectId}/videos/upload${allowDuplicate ? "?allow_duplicate=true" : ""}`);
    xhr.setRequestHeader("X-Engine-Token", engineToken);
    xhr.upload.onprogress = (event) => { if (event.lengthComputable) onProgress(event.loaded / event.total); };
    xhr.onload = () => {
      let body: any = null;
      try { body = JSON.parse(xhr.responseText); } catch { /* ignore */ }
      if (xhr.status >= 200 && xhr.status < 300) resolve(body as { job_id: string });
      else reject(new EngineError(body?.error?.message || `Upload gagal (HTTP ${xhr.status})`, body?.error?.code));
    };
    xhr.onerror = () => reject(new EngineError("Tidak dapat terhubung ke Local Engine saat upload.", "ENGINE_OFFLINE"));
    xhr.onabort = () => reject(new EngineError("Upload dibatalkan.", "UPLOAD_ABORTED"));
    const form = new FormData();
    form.append("file", file, file.name);
    xhr.send(form);
  });
  return { promise, abort: () => xhr.abort() };
}
