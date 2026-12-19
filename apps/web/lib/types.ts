export type EngineStatus = {
  engine: { status: string; version: string; host: string; port: number; uptime_seconds: number; db: { status: string; tables: number; missing_tables: string[] } };
  tools: { ffmpeg: ToolStatus; ffprobe: ToolStatus };
  ai: { available: boolean; provider: string; model: string; message: string; api_key_configured: boolean; base_url: string };
  features: Record<string, { available: boolean; phase: number; label: string }>;
};
export type ToolStatus = { available: boolean; path: string | null; version: string | null };
export type Project = { id: string; name: string; description: string; status: string; video_count: number; clip_count: number; created_at: string; updated_at: string };
export type ClipCandidate = { id: string; project_id: string; source_video_id: string; transcript_id: string; title: string; start_time: number; end_time: number; duration: number; hook: string; reason: string; score: number; transcript: string; target_duration_preset: string; provider: string; model: string; created_at: string | null };
export type DetectionOptions = { presets: { key: string; label: string; target_min?: number | null; target_max?: number | null }[]; custom: { min: number; max: number }; default_preset: string; max_candidates: { min: number; max: number; default: number }; window_seconds: number; window_overlap: number; provider: { provider: string; model: string; base_url: string; model_configured: boolean; api_key_configured: boolean; available: boolean; message: string; latency_ms: number | null } }; 
export type AISettings = { provider: "ollama" | "9router"; model: string; base_url: string; api_key_configured: boolean; api_key_hint?: string; temperature: number; max_tokens: number | null; available_providers: string[]; api_key_from_env?: boolean; defaults?: Record<"ollama" | "9router", { base_url: string; model: string }> };
