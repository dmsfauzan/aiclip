// Cermin dari app/smart_crop/geometry.py untuk preview crop di browser.
export const TARGET_RATIOS: Record<string, [number, number]> = {
  "9:16": [1080, 1920],
  "1:1": [1080, 1080],
  "16:9": [1920, 1080],
};

export type CropKeyframe = { time: number; x: number; y: number };
export type CropPlan = {
  mode: string; aspect_ratio: string; source_width: number; source_height: number;
  crop_width: number; crop_height: number; keyframes: CropKeyframe[];
  frames_analyzed?: number; faces_found?: number; fallback_reason?: string | null; detector?: string | null;
};
export type CropRect = { x: number; y: number; cropW: number; cropH: number; srcW: number; srcH: number };

export function targetDimensions(aspect: string): [number, number] {
  return TARGET_RATIOS[aspect] ?? TARGET_RATIOS["9:16"];
}

function even(value: number) { const rounded = Math.round(value); return Math.max(2, rounded - (rounded % 2)); }

export function cropSize(srcW: number, srcH: number, aspect: string): [number, number] {
  const [tw, th] = targetDimensions(aspect);
  const ratio = tw / th;
  const evenW = srcW - (srcW % 2), evenH = srcH - (srcH % 2);
  if (srcW / srcH > ratio) return [Math.min(even(srcH * ratio), evenW), evenH];
  return [evenW, Math.min(even(srcW / ratio), evenH)];
}

function clamp(value: number, min: number, max: number) { return Math.min(Math.max(value, min), Math.max(min, max)); }

export function centerRect(aspect: string, srcW: number, srcH: number): CropRect {
  const [cw, ch] = cropSize(srcW, srcH, aspect);
  return { x: Math.max(0, Math.floor((srcW - cw) / 2)), y: Math.max(0, Math.floor((srcH - ch) / 2)), cropW: cw, cropH: ch, srcW, srcH };
}

/** Posisi crop pada waktu relatif `t` (detik) untuk rencana crop tersimpan, atau center bila belum ada. */
export function cropAt(plan: CropPlan | null | undefined, t: number, aspect: string, srcW: number, srcH: number): CropRect {
  const fallback = centerRect(aspect, srcW, srcH);
  if (!plan || !Array.isArray(plan.keyframes) || plan.keyframes.length === 0) return fallback;
  const cw = plan.crop_width || fallback.cropW, ch = plan.crop_height || fallback.cropH;
  const sw = plan.source_width || srcW, sh = plan.source_height || srcH;
  const keys = [...plan.keyframes].sort((a, b) => a.time - b.time);
  let x = keys[0].x, y = keys[0].y;
  if (t >= keys[keys.length - 1].time) { x = keys[keys.length - 1].x; y = keys[keys.length - 1].y; }
  else if (t > keys[0].time) {
    for (let i = 0; i < keys.length - 1; i++) {
      const a = keys[i], b = keys[i + 1];
      if (t >= a.time && t <= b.time) {
        const ratio = b.time <= a.time ? 0 : (t - a.time) / (b.time - a.time);
        x = a.x + (b.x - a.x) * ratio; y = a.y + (b.y - a.y) * ratio;
        break;
      }
    }
  }
  return { x: Math.round(clamp(x, 0, sw - cw)), y: Math.round(clamp(y, 0, sh - ch)), cropW: cw, cropH: ch, srcW: sw, srcH: sh };
}

export function formatTimecode(seconds: number) {
  const total = Math.max(0, seconds);
  const m = Math.floor(total / 60), s = Math.floor(total % 60);
  return `${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`;
}
