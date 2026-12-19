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

// ---------------------------------------------------------------- videos (PHASE 2)
export type SourceVideo = {
  id: string; project_id: string; original_filename: string; stored_path: string; source_type: "upload" | "direct_url" | "platform";
  source_url: string | null; checksum_sha256: string | null; mime_type: string | null; status: string; error_message: string | null;
  audio_status: string; file_size_bytes: number | null; duration_seconds: number | null; width: number | null; height: number | null;
  fps: number | null; video_codec: string | null; audio_codec: string | null; has_audio: boolean; thumbnail_path: string | null; created_at: string | null;
  has_transcript?: boolean;
};
export type ImportJob = { id: string; type: string; status: "pending" | "processing" | "completed" | "failed" | "cancelled"; progress: number; message: string; error: { code: string; message: string } | null; result: { source_video?: SourceVideo; transcript_id?: string; video_id?: string; segments?: number; language?: string; duration?: number; candidates?: number; windows?: number; failed_windows?: number; rejected?: number; candidate_ids?: string[]; provider?: string; model?: string } | null }; 

export const getVideos = (projectId: string) => engineFetch<{ items: SourceVideo[] }>(`/api/projects/${projectId}/videos`);
export const deleteVideo = async (videoId: string) => {
  const response = await fetch(`${ENGINE_URL}/api/videos/${videoId}`, { method: "DELETE", headers: { "X-Engine-Token": engineToken } });
  if (!response.ok) throw new EngineError("Gagal menghapus video.");
};
export const importVideoFromUrl = (projectId: string, data: { url: string; source_type: "direct_url" | "platform"; filename?: string }) =>
  engineFetch<{ job_id: string; source_video_id: string; status: string }>(`/api/projects/${projectId}/videos/from-url`, { method: "POST", body: JSON.stringify(data) });
export const getImportJob = (jobId: string) => engineFetch<ImportJob>(`/api/video-import-jobs/${jobId}`);
export const cancelImportJob = (jobId: string) => engineFetch<ImportJob>(`/api/video-import-jobs/${jobId}/cancel`, { method: "POST" });
export const videoAssetUrl = (videoId: string, asset: "thumbnail" | "file") => `${ENGINE_URL}/api/videos/${videoId}/${asset}?token=${encodeURIComponent(engineToken)}`;

export const getJob = (jobId: string) => engineFetch<ImportJob>(`/api/jobs/${jobId}`);
export const cancelJob = (jobId: string) => engineFetch<ImportJob>(`/api/jobs/${jobId}/cancel`, { method: "POST" });

// ---------------------------------------------------------------- transcription (PHASE 3)
export type TranscriptSegment = { id: string; index: number; start_time: number; end_time: number; text: string };
export type Transcript = {
  id: string; source_video_id: string; model_name: string; language: string | null; language_probability: number | null;
  status: string; created_at: string | null; completed_at: string | null; segment_count: number; segments: TranscriptSegment[];
  duration: number; word_count: number;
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

/** Upload streaming via XHR agar progres upload nyata dan bisa dibatalkan. */
export function uploadVideoFile(projectId: string, file: File, onProgress: (ratio: number) => void): { promise: Promise<{ job_id: string }>; abort: () => void } {
  const xhr = new XMLHttpRequest();
  const promise = new Promise<{ job_id: string }>((resolve, reject) => {
    xhr.open("POST", `${ENGINE_URL}/api/projects/${projectId}/videos/upload`);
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
