# Architecture — AI Video Clipper (Local-First)

Status: **PHASE 1-9 selesai** — Foundation, Video Processing, Transcription, AI Clip Detection, Clip Editor + Subtitle + Smart Crop, Rendering FFmpeg, Polish & Reliability, serta Pro Editor & Smart Captions, serta Creator Polish. Dokumen ini menjelaskan arsitektur yang sudah dibangun dan arah pengembangan berikutnya.

## 1. Prinsip

1. **Local-first**: video asli, audio, transkrip, dan hasil render tidak pernah dikirim ke server eksternal.
2. **Pemisahan tanggung jawab**: UI (Next.js) tidak pernah menjalankan proses berat; semua pemrosesan di Local Engine (Python).
3. **Provider-agnostic AI**: analisis transkrip memakai `AIProviderManager`, bukan SDK tertentu.
4. **Aman secara default**: engine hanya listen `127.0.0.1`, validasi Host/Origin/token, path whitelist, tanpa endpoint shell.
5. **Bertahap**: setiap phase punya acceptance criteria dan test sebelum lanjut.

## 2. Diagram Alur

```text
┌──────────────────────────── Browser (localhost:3000) ────────────────────────────┐
│  Next.js App Router · React · TypeScript · Tailwind · Zustand                    │
│  - Dashboard, Projects, AI Settings, Application Settings (aktif)                │
│  - Import/Detection/Editor/Render (UI placeholder berstatus, Phase 2–6)          │
└───────────────┬──────────────────────────────────────────────────────────────────┘
                │ REST (JSON) + X-Engine-Token          │ WebSocket progress
                │ http://127.0.0.1:8787                 │ ws://127.0.0.1:8787/api/ws
┌───────────────▼───────────────────────────────────────▼──────────────────────────┐
│                         Local Engine (FastAPI, 127.0.0.1)                        │
│  api/        health · projects · settings · jobs · ws                            │
│  core/       config · security · jobs · paths · errors · logging                 │
│  storage/    SQLite + SQLAlchemy · repo · crypto (Fernet)                        │
│  ai/         manager · providers/{ollama, 9router} · config                      │
│  transcription/  clip_detection/  clips/  smart_crop/  rendering/   (aktif s.d. P6) │
└───────┬───────────────────────────┬───────────────────────────┬──────────────────┘
        │ subprocess (arg array)    │ HTTP local                │ SQLite
   FFmpeg / FFprobe            Ollama / 9Router            data/aiclip.db
        │                           │
   data/, output/              model LLM lokal
```

## 3. Komponen

### 3.1 Frontend (`apps/web`)

- Next.js App Router, React 19, TypeScript strict, Tailwind, komponen bergaya shadcn/ui (`components/ui.tsx`), ikon lucide-react.
- Zustand store (`stores/app-store.ts`) menyimpan status engine + daftar project, refresh otomatis tiap 15 detik.
- Token engine diambil dari route server `/api/engine-config` yang membaca `data/engine-token.json`. Token tidak di-hardcode dan tidak pernah ditulis di source.
- `lib/engine.ts` adalah satu-satunya jalur komunikasi REST; semua error dipetakan menjadi pesan yang bisa ditampilkan.

### 3.2 Local Engine (`local-engine`)

| Modul | Tanggung jawab |
|---|---|
| `app/core/config.py` | Pydantic Settings dari `.env`; resolusi path data/output/logs/tools |
| `app/core/security.py` | Pembuatan token, middleware Host/Origin/Sec-Fetch-Site/token, validasi WS |
| `app/core/jobs.py` | Job registry in-memory (pending/processing/completed/failed/cancelled) + EventBus untuk WebSocket |
| `app/core/paths.py` | Whitelist `data/` & `output/`, sanitasi nama file Windows, validasi ekstensi |
| `app/core/errors.py` | `AppError` dengan format error konsisten |
| `app/storage/db.py` | SQLite engine, WAL, foreign keys ON, session scope |
| `app/storage/models.py` | 11 tabel sesuai spesifikasi |
| `app/storage/crypto.py` | Enkripsi API key dengan Fernet; key lokal per instalasi |
| `app/ai/manager.py` | Resolusi konfigurasi provider + factory + health check |
| `app/ai/providers/*` | Implementasi Ollama dan 9Router (OpenAI-compatible) |

## 4. API (PHASE 1)

Semua endpoint di bawah `/api`. Selain `/api/health`, wajib header `X-Engine-Token`.

| Method | Path | Fungsi |
|---|---|---|
| GET | `/api/health` | Liveness publik, tanpa data sensitif |
| GET | `/api/status` | Status engine, SQLite, FFmpeg/FFprobe, AI provider, fitur per phase |
| GET | `/api/dashboard` | Statistik + 5 project terakhir |
| GET/POST | `/api/projects` | Daftar / buat project |
| GET/PATCH/DELETE | `/api/projects/{id}` | Detail / ubah / hapus project |
| GET/PUT | `/api/settings/ai` | Baca (key dimasking) / simpan konfigurasi AI |
| POST | `/api/settings/ai/test` | Test koneksi provider dengan nilai form atau tersimpan |
| GET/PUT | `/api/settings/preferences` | Preferensi lokal (key-value JSON) |
| GET | `/api/jobs`, `/api/jobs/{id}` | Status job |
| POST | `/api/jobs/{id}/cancel` | Batalkan job |
| WS | `/api/ws?token=...` | Event job real-time |
| POST | `/api/projects/{id}/videos/upload` | Upload video streaming (multipart) → job import |
| POST | `/api/projects/{id}/videos/from-url` | Import direct URL HTTPS / platform URL (yt-dlp) → job import |
| GET | `/api/projects/{id}/videos` | Daftar video project |
| GET/DELETE | `/api/videos/{id}` | Detail / hapus video + file terkait |
| GET | `/api/videos/{id}/thumbnail` | Thumbnail JPG (header token atau `?token=` untuk `<img>`) |
| GET | `/api/videos/{id}/file` | File video dengan Range request untuk preview `<video>` |
| GET | `/api/video-import-jobs/{job_id}` | Status job import |
| POST | `/api/video-import-jobs/{job_id}/cancel` | Batalkan job import |
| GET | `/api/transcription/options` | Ketersediaan Whisper, daftar model, device, bahasa |
| POST | `/api/videos/{id}/transcribe` | Mulai transkripsi `{model, language}` → job `transcription` |
| GET | `/api/videos/{id}/transcription` | Transkrip selesai terbaru + segmen bertimestamp |
| DELETE | `/api/transcripts/{id}` | Hapus transkrip |
| GET | `/api/clip-detection/options` | Preset durasi, batas kandidat, provider AI aktif + status |
| POST | `/api/videos/{id}/detect-clips` | Jalankan deteksi `{target_duration_preset, custom_min_seconds?, custom_max_seconds?, max_candidates?}` → job `clip_detection` |
| GET | `/api/videos/{id}/clip-candidates` | Daftar kandidat klip (urut skor) |
| DELETE | `/api/clip-candidates/{id}` | Hapus satu kandidat |
| DELETE | `/api/videos/{id}/clip-candidates` | Hapus semua kandidat video |
| GET | `/api/clips?project_id=&video_id=` | Daftar clip (ringkas + jumlah caption) |
| POST | `/api/clips` | Buat clip manual `{source_video_id, title?, start_time, end_time}` |
| POST | `/api/clips/from-candidate/{candidate_id}` | Buat/buka clip dari kandidat AI (idempoten) |
| GET | `/api/clips/{id}` | Detail clip: caption, `caption_style`, `crop_data`, info video |
| PATCH | `/api/clips/{id}` | Update judul, start/end, rasio, `caption_style` (merge partial), `crop_mode` |
| DELETE | `/api/clips/{id}` | Hapus clip + caption (kandidat tetap) |
| PUT | `/api/clips/{id}/captions` | Ganti seluruh caption (validasi overlap/urutan/rentang) |
| POST | `/api/clips/{id}/captions/resync` | Generate ulang caption dari transkrip |
| POST | `/api/clips/{id}/crop/analyze` | Analisis Smart Crop → simpan `crop_data` |
| GET | `/api/clips/editor/options` | Daftar font, style default, rasio, durasi minimum |
| GET | `/api/render/presets` | Preset output + encoding defaults + batas batch/timeout |
| POST | `/api/clips/{id}/render` | Render satu clip `{preset?, filename?}` → job `render` (pending) |
| POST | `/api/render/batch` | Render batch `{items:[{clip_id, preset?, filename?}]}` (maks. 20) |
| GET | `/api/render/jobs?status=&clip_id=&project_id=` | Riwayat job + output + `queue_position` |
| GET | `/api/render/jobs/{id}` | Detail job render |
| POST | `/api/render/jobs/{id}/cancel` | Batalkan job `pending`/`processing` |
| DELETE | `/api/render/jobs/{id}` | Hapus riwayat (ditolak 409 bila aktif; file output tetap) |
| DELETE | `/api/render/outputs/{id}` | Hapus baris output + file di `output/` |
| GET | `/api/render/outputs/{id}/file` | Stream output MP4 (Range; `?token=` untuk `<video>`) |
| GET | `/api/render/outputs/{id}/download` | Unduh attachment |
| GET | `/api/storage/summary` | Ukuran folder data/output/logs, DB, disk bebas/terpakai |
| POST | `/api/storage/cleanup` | Hapus file sementara yatim (`dry_run` opsional) |
| GET | `/api/storage/backups` · POST `/api/storage/backup` · DELETE `/api/storage/backups/{name}` | Kelola backup zip database |
| POST | `/api/storage/backups/{name}/restore` | Pulihkan database (ditolak bila ada job aktif / model termuat) |
| GET | `/api/models/whisper` · POST `/api/models/whisper/{model}/download` · DELETE `/api/models/whisper/{model}` | Kelola model Whisper di disk |
| POST | `/api/security/rotate-token` | Rotasi session token engine |
| GET | `/api/logs/tail?lines=200` | Log engine terbaru (token/API key diredaksi) |
| GET | `/api/videos/{id}/transcript/words` · POST `.../transcript/align-words` | Word timestamps + generate ulang |
| GET/POST | `/api/caption-templates` · PATCH/DELETE `/api/caption-templates/{id}` | Template caption bawaan & custom |
| POST | `/api/clips/{id}/captions/{caption_id}/split` · `/api/clips/{id}/captions/merge` | Pecah / gabung caption |
| GET | `/api/clips/{id}/captions/export?format=srt\|vtt` | Export subtitle |
| POST | `/api/clips/{id}/captions/import?mode=replace\|append&apply=false\|true` | Preview / import SRT/VTT |
| GET | `/api/videos/{id}/waveform` · `/api/videos/{id}/timeline-frames` | Data timeline (waveform & filmstrip) |
| POST | `/api/clips/{id}/preview-render` · GET/DELETE `/api/render/previews/{job_id}` | Draft preview 480p (TTL) |
| GET/POST | `/api/music` · DELETE `/api/music/{id}` · GET `/api/music/{id}/file` | Library musik lokal (upload pengguna) |
| GET/POST | `/api/assets` · DELETE `/api/assets/{id}` · GET `/api/assets/{id}/file` | Aset logo/watermark |
| POST | `/api/clips/{id}/ai-copy` | AI Copy (judul/hook/deskripsi/hashtag/CTA) |
| GET | `/api/render/outputs/{id}/cover` | Cover JPG hasil render |
| GET | `/api/ai/providers` · `/api/ai/providers/{provider}/models` | Daftar provider & model dinamis |
| POST | `/api/videos/{id}/auto-clip-pipeline` · GET `/api/auto-pipeline/jobs/{id}` · POST `.../cancel` | Auto pipeline transkripsi → deteksi → clip |

Format error seragam:

```json
{ "error": { "code": "PROJECT_NOT_FOUND", "message": "Project tidak ditemukan." } }
```

## 4a. Pipeline Import Video (PHASE 2)

```text
Upload (multipart streaming) ─┐
                               ├─► data/uploads/{project}/{video}/{filename}
Direct URL (HTTPS, httpx)  ────┤        │
Platform URL (yt-dlp, arg list)┘        ▼
                                 FFprobe JSON metadata + validasi stream
                                        ▼
                                 SHA-256 checksum (streaming)
                                        ▼
                          thumbnail JPG (FFmpeg, frame 10%) → data/thumbnails/{video}/
                                        ▼
                     audio WAV 16 kHz mono (FFmpeg) → data/work/{video}/audio.wav
                                        ▼
                              INSERT source_videos (SQLite) → job completed
```

- **Job**: `video_import` di JobRegistry; progres 5–70% unduh/unggah, 70–80% verifikasi, 80% probe, 82–90% thumbnail, 90–99% audio, 100% selesai. Cancel menghentikan loop unduhan/menandai job; file dibersihkan.
- **Keamanan URL (SSRF)**: skema hanya HTTPS (HTTP opsional via `ALLOW_HTTP_IMPORTS`), tolak kredensial di URL dan hostname `localhost`/`.local`/`.internal`; resolve DNS dan tolak IP private/loopback/link-local/multicast/reserved; redirect diikuti manual maks. `MAX_REDIRECTS` dan setiap tujuan divalidasi ulang; batas ukuran ditegakkan saat streaming walau tanpa `Content-Length`; batas waktu unduh; `trust_env` tidak dipakai sehingga proxy environment tidak membajak permintaan.
- **yt-dlp**: dijalankan sebagai `python -m yt_dlp` dengan argumen tetap yang disusun backend; format dibatasi `<= YTDLP_MAX_HEIGHT`; `--no-playlist`; frontend tidak pernah mengirim argumen mentah.
- **Token media**: middleware menerima `?token=` hanya untuk `GET /api/videos/{32-hex}/(thumbnail|file)` karena elemen `<img>`/`<video>` tidak dapat mengirim header.
- **File musik/audio**: ekstraksi memakai argumen FFmpeg tetap (`-map 0:a:0 -vn -ac 1 -ar 16000 -c:a pcm_s16le`), `shell=False`.
- **Batasan diketahui**: pinning IP per-koneksi belum dilakukan (validasi DNS sebelum tiap hop + validasi redirect); celah DNS rebinding sangat sempit tetapi ada. Proxy HTTP environment tidak didukung untuk import.

## 4b. Pipeline Transkripsi (PHASE 3)

```text
data/work/{video_id}/audio.wav (WAV 16 kHz mono, PHASE 2)
        │
        ▼
Faster-Whisper WhisperModel(model, device=cpu, compute_type=int8, download_root=data/models)
        │  (model diunduh sekali dari Hugging Face, lalu di-cache di memori per (model, device, compute, dir))
        ▼
model.transcribe(language=auto|kode, beam_size, vad_filter)  → generator segmen
        │  tiap segmen: progress = 15% + (seg.end / audio_duration) * 82%   (maks 97%)
        ▼
transcript_segments (segment_index, start_time, end_time, text) + transcripts (language, probability, completed)
        │
        ▼
job completed {transcript_id, segments, language}  → UI memuat ulang transcript viewer
```

- Eksekusi di thread worker (`asyncio.to_thread`) agar event loop tetap responsif; CPU-heavy sehingga hanya satu transkripsi diizinkan bersamaan.
- Cancel: flag `JobRegistry.is_cancelled` diperiksa sebelum mulai, setelah model dimuat, dan pada setiap segmen; transkrip parsial dihapus.
- Bahasa `auto` → `language=None` (Whisper mendeteksi); hasil deteksi (`info.language`, `language_probability`) disimpan.
- Startup recovery: baris `transcripts.status='processing'` yang tertinggal ditandai `failed`.
- Import `faster_whisper` dilakukan lambat (di dalam loader model) sehingga engine tetap start walau paket belum terpasang.

## 4c. Pipeline AI Clip Detection (PHASE 4)

```text
transcript_segments (completed terbaru)
        │  build_windows(window=90s, overlap=25%) — batas di batas segmen
        ▼
TranscriptWindow[0..n]  (segmen dengan indeks global, timestamp, teks)
        │  per window berurutan:
        │    build_user_prompt → AIProviderManager.complete(json_mode=True, timeout=180s)
        │    parse_candidates(): extract_json → validasi → fit_to_target → transcript server-side
        │    OutputParseError → 1x repair prompt → masih gagal: window dilewati
        ▼
merge_candidates(): dedupe overlap > 50% (skor tertinggi menang), urut skor, potong max_candidates
        ▼
replace_candidates() dalam 1 transaksi: hapus kandidat lama video → INSERT clip_candidates
        ▼
job completed {candidates, windows, failed_windows, rejected, candidate_ids, provider, model}
```

- **Keputusan validasi**: AI hanya memilih `segment_start_index`/`segment_end_index` (fallback timestamp dipetakan ke indeks). Waktu, durasi, dan teks transkrip selalu dihitung server. `fit_to_target()` memangkas/memperpanjang rentang di batas segmen agar masuk target (toleransi `CLIP_DURATION_TOLERANCE`, default ±20%); bila mustahil kandidat dibuang.
- **Job**: satu job `clip_detection` aktif pada satu waktu (`409 CLIP_DETECTION_IN_PROGRESS`); progress 5–85% per window, 90% merge, 95% simpan. Cancel dicek sebelum/sesudah setiap window dan sebelum simpan; kandidat lama baru dihapus di transaksi penyimpanan hasil baru.
- **Error**: `TRANSCRIPT_NOT_READY` (409), `AI_MODEL_NOT_CONFIGURED` (422), `AI_PROVIDER_UNAVAILABLE` (503, dari health check atau API key 9Router kosong), `AI_OUTPUT_INVALID` (422, semua window invalid), `NO_CLIP_CANDIDATES` (422, model menyatakan tidak ada yang layak). Saat gagal/dibatalkan, kandidat lama tidak berubah.
- **Provider**: `complete(..., json_mode=True)` meneruskan opsi JSON-native (Ollama `format: "json"`, 9Router `response_format: {"type":"json_object"}`) dan memakai `timeout_seconds` dari `AI_REQUEST_TIMEOUT_SECONDS` (default 180).
- **SQLite**: pembacaan `ai_settings` bersifat read-only (default dari environment dipakai bila baris belum ada) sehingga endpoint GET dan job latar tidak membuka transaksi tulis; akses DB sinkron di job dijalankan via `asyncio.to_thread` agar event loop tidak terblokir.

## 4d. Clip Editor, Caption & Smart Crop (PHASE 5)

```text
clip_candidates ──from-candidate──┐
source_video + range ──manual─────┤──► clips (draft) + clip_captions (auto dari transcript_segments)
                                  │        │
              PATCH trim/title ───┘        ├──► PUT captions (edit manual, edited=True) / POST resync
              PATCH aspect_ratio ──────────┤──► crop_data=None, crop_mode=center (analisis ulang)
              PATCH caption_style ─────────┤──► merge partial + validasi Pydantic
              POST crop/analyze ───────────┘──► smart_crop.analyzer → clips.crop_data (mode + keyframes)
```

- **Caption**: waktu relatif terhadap awal klip. `generate_captions()` memotong segmen ke rentang klip, menggeser waktu, memecah segmen panjang (≤ `CAPTION_MAX_WORDS` kata dan `CAPTION_MAX_CHARS` karakter, durasi proporsional) dan membatasi `CAPTION_MAX_ITEMS`. `adjust_captions_for_range()` dipanggil saat `start_time`/`end_time` berubah: geser `old_start − new_start`, clamp ke `[0, durasi baru]`, buang caption yang habis terpotong; flag `edited` dipertahankan. `replace_captions()` memvalidasi urutan, rentang, overlap (toleransi 2 ms) dan panjang teks sebelum mengganti seluruh baris.
- **Style**: disimpan lengkap di `clips.caption_style`; PATCH mengirim sebagian field → backend merge dengan style tersimpan (`model_dump(exclude_unset=True)`) lalu validasi ulang `CaptionStyle` (hex `#RRGGBB`, font allowlist, rentang ukuran/outline/opacity/margin).
- **Smart Crop** (`app/smart_crop/`):
  1. `analyzer.sample_frames()` mengekstrak JPEG via FFmpeg (`-i src -ss start -t dur -vf fps=…,scale='min(960,iw)':-2`, maks. `CROP_MAX_FRAMES=120`, fps adaptif ≤ 2) ke `data/work/crops/{clip}-{acak}` lalu folder dihapus di `finally`.
  2. `create_detector()` memilih `YuNetDetector` bila `data/models/face_detection_yunet.onnx` ada dan bisa dimuat, jika tidak `HaarDetector` (cascade bawaan OpenCV).
  3. `pick_face()` memilih wajah terbesar; bila ada fokus sebelumnya, wajah berukuran ≥ 50% terbesar yang terdekat dengan fokus sebelumnya dipilih agar tracking stabil.
  4. `_fill_and_clamp()` menginterpolasi fokus yang hilang, clamp agar crop tetap di dalam frame, lalu moving average jendela 5.
  5. `build_crop_plan()`/`build_face_plan()`/`center_plan()` menyusun `crop_data`: geometri (`source_*`, `crop_*`), `mode` (`face`/`center`), `keyframes[{time,x,y}]`, `frames_analyzed`, `faces_found`, `fallback_reason`, `detector`. Tanpa wajah / FFmpeg gagal / detektor error → rencana `center` dengan `fallback_reason` (endpoint tetap 200).
- **Geometri** (`geometry.py`): `crop_size()` memilih area terbesar berasio target di dalam frame (dimensi genap); `crop_at(plan, t)` menginterpolasi keyframe linear + clamp. `apps/web/lib/crop.ts` mencerminkan fungsi ini untuk preview canvas video di browser.
- **Mode crop**: `center` selalu boleh; `face` hanya bila `crop_data.mode == "face"` dan rasionya cocok, selain itu `409 CROP_NOT_ANALYZED`. Ganti `aspect_ratio` mereset `crop_data`, `crop_analyzed_at`, dan `crop_mode=center`.
- **Preview**: `<video>` asli diposisikan absolut di dalam kanvas berasio target dengan skala `lebar_kanvas / crop_width` dan offset `−x·skala, −y·skala`; overlay subtitle HTML memakai skala `font_size × lebar_kanvas / lebar_output`. Pemutaran dibatasi `[start_time, end_time]` dengan loop opsional.

## 4e. Rendering FFmpeg (PHASE 6)

```text
POST /api/clips/{id}/render | /api/render/batch
   │  validasi: clip ada, resolusi video diketahui, preset cocok dengan clip.aspect_ratio,
   │            tidak ada job aktif untuk clip yang sama (409), nama file disanitasi → .mp4
   ▼
render_jobs (pending, id = job id registry) ──► RenderQueue (asyncio.Queue + 1 worker task di lifespan)
   ▼
worker (thread via asyncio.to_thread):
   run_render → snapshot spec dari DB (trim, captions, style, crop, source path) → data/work/render/{job_id}/
   ├─ captions.ass      : ass.build_ass(captions, caption_style, preset.width, preset.height)
   └─ FFmpeg (cwd=workdir):
        -ss start -t duration -i source [-f lavfi -t duration -i anullsrc]
        -filter_complex "[0:v]crop=w:h:x='EXPR_X':y='EXPR_Y',scale=W:H:flags=lanczos,setsar=1,subtitles=captions.ass[v];
                         [0:a|1:a]aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo[a]"
        -map [v] -map [a] -c:v libx264 -preset {x264_preset} -crf {crf} -pix_fmt yuv420p
        -c:a aac -b:a {audio_bitrate} -ar 48000 -ac 2 -movflags +faststart -shortest
        -progress pipe:1  data/work/render/{job_id}/render.mp4
   ├─ progress: baris out_time_us/out_time → progress = out_time / durasi × 100 (cap 99), tiap ≥1% update DB + JobRegistry/EventBus
   ├─ cancel: registry flag dicek setiap baris → terminate/kill → hapus workdir → status cancelled
   ├─ timeout: RENDER_TIMEOUT_SECONDS → kill → RENDER_TIMEOUT
   ├─ exit ≠ 0 → FFMPEG_FAILED (tail stderr ke log + details)
   ├─ verifikasi FFprobe: resolusi = preset, ada video+audio, |durasi − target| ≤ 0,75 dtk, ukuran > 0 → selain itu RENDER_OUTPUT_INVALID
   └─ pindah ke output/<nama>.mp4 (kolisi → -2, -3, …) → INSERT render_outputs → job completed
   finally: hapus data/work/render/{job_id}
```

- **Snapshot**: spec diambil dari DB di awal job; perubahan clip setelah itu tidak memengaruhi hasil render.
- **Smart crop beranimasi**: `crop_data.keyframes` (relatif waktu klip) → `prepare_crop_keys()` (RDP tolerance 3 px, adaptif hingga ≤ 40 keyframe) → `build_axis_expression()` menghasilkan `min(max(if(lt(t,t1),v0+(v1-v0)*(t-t0)/(t1-t0),…),0),max),` per sumbu. Satu keyframe → konstanta. Tanpa rencana `face` yang valid → `center_plan()`.
- **ASS**: `PlayResX/Y` = resolusi preset sehingga `Fontsize` = px kanvas dan MarginV = `margin_v% × height`; `BorderStyle=3` + padding `12% × font_size` saat background aktif, `BorderStyle=1` dengan `Outline=outline_width` saat tidak; warna `#RRGGBB` → `&HAABBGGRR` (alpha dari `background_opacity`); file ditulis di workdir dan dirujuk relatif (`subtitles=captions.ass`) agar tidak ada masalah escaping path Windows.
- **Antrean & recovery**: `RenderQueue` dibuat di lifespan; `RenderJob.status` disimpan di SQLite sehingga riwayat persisten. Saat startup `recover_stale_render_jobs()` menghapus `data/work/render` dan menandai job `pending`/`processing` sebagai `failed` (`ENGINE_RESTARTED`).
- **Hapus**: riwayat (`DELETE /api/render/jobs/{id}`) menolak job aktif (`409 RENDER_JOB_ACTIVE`) dan tidak menyentuh file; output (`DELETE /api/render/outputs/{id}`) menghapus baris + file hanya bila path tervalidasi berada di dalam `output/`.

## 4f. Reliability & Polish (PHASE 7)

- **Realtime**: `EventBus` → `/api/ws` (token + Host/Origin divalidasi) → `apps/web/lib/ws.ts` (reconnect backoff) → Zustand `applyJobEvent` (`jobEvents`, `jobTick`, `renderTick`). Render Queue memuat ulang segera saat event `render`; saat WS connected interval polling fallback dilonggarkan ke 5 dtk. Job terminal tipe `render`/`video_import`/`model_download` memicu toast + notifikasi browser/bunyi (preferensi `notifications_enabled`, `notification_sound` di `local_preferences`).
- **Storage & model manager** (`app/api/reliability.py`): ukuran folder via `directory_size`; cleanup hanya menyentuh `work/render`, `work/crops`, work/thumbnail/upload yang tidak lagi punya baris video/project di DB. Model Whisper mengikuti layout cache Hugging Face `data/models/models--Systran--faster-whisper-{model}`; unduhan memakai `faster_whisper.utils.download_model(cache_dir=…)` di thread + polling ukuran folder untuk progres; model yang ada di `_model_cache` proses tidak bisa dihapus (`MODEL_IN_USE`).
- **Disk guard** (`app/core/disk.py`): `ensure_free_space(needed, reserve_mb=DISK_RESERVE_MB)` dipakai upload (ukuran file + cek berkala tiap 8 MB), URL (Content-Length + cek tiap 16 MB), yt-dlp, model, dan render (estimasi `durasi × 1,5 MB/dtk × 1,2 + 200 MB`, batch dijumlahkan). Kegagalan → `422 INSUFFICIENT_DISK_SPACE`.
- **Duplikat & concurrency**: setelah SHA-256 dihitung, `video_import._find_duplicate_checksum()` mencari video lain; tanpa `allow_duplicate` job gagal `DUPLICATE_VIDEO` (pesan memuat project & nama file) dan file baru dibersihkan; UI mengonfirmasi lalu mengirim ulang dengan `allow_duplicate=true`. `_ensure_import_slot()` menolak `409 IMPORT_BUSY` bila jumlah job `video_import` aktif ≥ `MAX_CONCURRENT_IMPORTS`.
- **Alembic**: `init_db()` memanggil `run_migrations(url)` — bila tabel `projects` ada tetapi `alembic_version` belum ada, DB di-`stamp("0001_baseline")` lalu `upgrade("head")`; DB baru langsung `upgrade("head")`. Revisi: `0001_baseline` (11 tabel PHASE 1–6), `0002_clip_fill_mode` (`clips.fill_mode` default `crop`). Recovery data (`transcripts` processing → failed) tetap di `_recover_stale_state`.
- **Backup/restore**: snapshot memakai `sqlite3.Connection.backup()` (aman saat WAL aktif); zip berisi `aiclip.db` + `manifest.json` (`app_version`, `created_at`, `schema_revision`, `counts`). Restore memvalidasi nama (harus di `data/backups`, `.zip`), menolak bila ada job aktif/antre atau model termuat, memeriksa isi zip (tanpa path traversal; ada `aiclip.db` dengan tabel `projects`), membuat backup `pre-restore-*.zip`, lalu `dispose_db()` → hapus `-wal/-shm` → `os.replace` → `init_db()` (upgrade). File media tidak disentuh.
- **Keamanan**: `secure_secret_file()` menjalankan `icacls /inheritance:r /grant:r <user>:F` (fallback `chmod 600`); `rotate_token()` menulis file via file sementara + `os.replace`; access log uvicorn dimatikan di `scripts/dev.ps1` (`--no-access-log`); middleware engine menambahkan `X-Frame-Options: DENY` dan `Content-Security-Policy: default-src 'none'; frame-ancestors 'none'`. `Sec-Fetch-Site: cross-site` tidak ditolak karena fetch sah `localhost:3000 → 127.0.0.1:8787` selalu cross-site; CSRF dicegah lewat whitelist Origin + token.
- **Fill mode blur**: `clips.fill_mode="blur"` → builder memakai graph `split → bg scale-increase+crop+boxblur → fg scale-decrease → overlay tengah → subtitles`; `crop_data` diabaikan. Preview editor menampilkan video `object-contain` di atas video kedua yang di-blur dan disinkronkan waktunya.
- **QA**: `local-engine/ruff.toml` + `apps/web/eslint.config.mjs`; Playwright menjalankan engine & Next dev terisolasi lewat `scripts/e2e-server.ps1` (env `DATA_DIR/OUTPUT_DIR/LOGS_DIR` = `.e2e/*`, `ENGINE_TOKEN` tetap) sehingga `data/` pengguna tidak tersentuh.

## 4g. Pro Editor & Smart Captions (PHASE 8)

- **Word timestamps**: `run_transcription` memakai `word_timestamps=True`; kata disimpan di `transcript_words` (per segmen, waktu absolut video). `generate_captions` memetakan kata ke caption (`clip_caption_words`, waktu relatif klip) berdasarkan titik tengah kata; `adjust_captions_for_range` ikut menggeser kata; split/merge mempertahankan kata bila teks cocok.
- **Mode caption di ASS** (`rendering/ass.py`): `word_highlight` → satu Dialogue per kata dengan kata aktif dibungkus `{\c&HBBGGRR&}`; `karaoke` → Dialogue kumulatif per kata; caption tanpa kata otomatis fallback ke mode normal. Preview editor meniru perilaku yang sama.
- **Template**: tabel `caption_templates` (6 bawaan di-seed migrasi `0003`), `clips.caption_mode`, `clips.caption_template_id`; PATCH clip menerima keduanya, PATCH style menyimpan `highlight_color`.
- **Timeline**: `GET /videos/{id}/waveform` menghitung peak dari `work/{id}/audio.wav` (cache `waveform.json` berisi signature ukuran+mtime+bucket); `GET /videos/{id}/timeline-frames` mengekstrak frame JPEG via FFmpeg (maks `TIMELINE_FRAMES_MAX`) dan mengembalikan data URL base64. Frontend: filmstrip + bar waveform + blok caption + playhead; drag handle trim mengubah input lokal (snap ke batas caption/kata, ambang 0,35 dtk); undo/redo menyimpan ≤50 snapshot state editor.
- **SRT/VTT**: serializer & parser murni di `clips/captions.py`; import menerima waktu relatif klip, atau waktu absolut video bila seluruh cue berada dalam `[clip.start_time, clip.end_time]` dan melebihi durasi klip; `apply=false` mengembalikan preview tanpa menulis DB; mode `append` memvalidasi gabungan (overlap → `INVALID_CAPTIONS`).
- **Draft preview**: `render_jobs.preview_only`, `preview_expires_at`; `runner._snapshot` memakai preset dimensi 270×480 / 480×480 / 854×480, `ultrafast` CRF 30, durasi `min(clip, RENDER_PREVIEW_SECONDS)`; output ke `data/work/previews/{job_id}/preview.mp4`; `cleanup_expired_previews()` menghapus file + baris job yang TTL-nya lewat (dipanggil saat startup, sebelum membuat preview, dan manual test). Hapus eksplisit via `DELETE /api/render/previews/{job_id}`.
- **Estimasi render**: `estimated_seconds` dari rata-rata `render_speed` (durasi output / waktu proses) job selesai non-preview dengan preset sama (default 0,6× realtime), `estimated_output_bytes`; `render_speed` aktual disimpan setelah selesai.
- **AI+**: `api/ai.py` mengambil daftar model dari Ollama `/api/tags` atau 9Router `/models` (API key opsional dari query atau tersimpan). Fallback provider di `clip_detection/service.py` hanya dicek sebelum job deteksi dimulai (`AI_FALLBACK_ENABLED`, `AI_FALLBACK_PROVIDER`), konfigurasi fallback dibangun dari env/default. Auto pipeline (`clip_detection/pipeline.py`): sub-job transkripsi bila belum ada transkrip → sub-job deteksi → `create_from_candidate` untuk `create_top_clips` kandidat; error tiap tahap dibungkus `PIPELINE_*`; status sub-job dapat dipantau di `/api/jobs/{id}`.
- **Migrasi**: `0003_phase8_pro_editor` (tabel `transcript_words`, `clip_caption_words`, `caption_templates`, kolom clip & render_jobs, seed template).

## 4h. Creator Polish (PHASE 9)

- **Audio** (`rendering/builder.py`): `RenderSpec` menerima `music_path`, `music_volume_db`, `music_ducking`, `music_loop`, `normalize_loudness`, `target_lufs`, `fade_in`, `fade_out`. Chain suara: `aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo` → opsional `loudnorm=I=..:TP=-1.5:LRA=11` → `afade` in/out. Musik: input `-stream_loop -1 -i` (kecuali loop off), `atrim=0:dur,asetpts=N/SR/TB`, volume dB; ducking `asplit` → `sidechaincompress=threshold=0.03:ratio=8:attack=20:release=400` → `amix=inputs=2:duration=first:normalize=0`. Video tanpa audio + musik memakai musik sebagai satu-satunya track (`anull`).
- **Overlay**: `rendering/ass.py` menambah Style `Headline` + Dialogue `0 → durasi`. Watermark: input gambar → `format=rgba,colorchannelmixer=aa=opacity,scale=lebar:-2` → `overlay` posisi 4 sudut (margin % lebar efektif). Progress bar: input `lavfi color` setinggi bar, overlay `x='-W+W*t/dur'` (klip di tepi frame) karena `drawbox w=` tidak menerima variabel waktu di build FFmpeg ini. Subtitle ASS tetap paling atas.
- **Multi-variant/quality/naming** (`rendering/service.py`): `_prepare_targets` menghasilkan satu target per varian preset; `_insert_job` menyimpan `quality`; `estimate_render_seconds` tetap per preset. `runner._snapshot` memakai `quality=720p` → preset efektif 720×1280/720×720/1280×720, menskalakan `font_size`/`outline_width` subtitle & headline dengan rasio lebar; crop_data hanya dipakai bila rasionya cocok. Pola nama dari preferensi `render_naming_pattern` via `default_output_filename`.
- **Cover**: `runner` setelah render final menjalankan FFmpeg `-ss min(1, 0.2*dur) -frames:v 1 -q:v 2` ke `output/{nama}-cover.jpg`, disimpan di `render_outputs.cover_path`; `delete_render_output` ikut menghapus file cover; `GET /api/render/outputs/{id}/cover`.
- **Media library** (`api/media_library.py`): `music_tracks` (upload audio tervalidasi FFprobe, maks 50 MB) dan `brand_assets` (upload gambar tervalidasi OpenCV, maks 5 MB); file di `data/music/{id}` & `data/assets/{id}`; route GET `/file` diizinkan lewat query token media.
- **AI Copy** (`ai/copywriting.py`): memakai `AIProviderManager` + `resolve_ai_config`, fallback provider sama seperti clip detection, `json_mode=True`, repair 1× jika JSON invalid; hasil disimpan di `clips.ai_copy`.
- **Migrasi**: `0004_phase9_creator_polish`.

## 5. Database

SQLite di `data/aiclip.db` (WAL). Tabel: `projects`, `source_videos`, `transcripts`, `transcript_segments`, `clip_candidates`, `clips`, `clip_captions`, `render_jobs`, `render_outputs`, `ai_settings`, `local_preferences`.

Keputusan penting:

- File video/render disimpan di disk (`data/uploads`, `data/work`, `output/`); DB hanya menyimpan path tervalidasi + metadata.
- `clips` (PHASE 5) menyimpan `caption_style` (JSON) dan `crop_data` (JSON: geometri + keyframe fokus) serta `crop_analyzed_at` (kolom ditambahkan lewat migrasi ringan). `clip_captions` menyimpan `sort_order`, `start_time`, `end_time` relatif terhadap awal klip, `text`, `edited`.
- `source_videos` (PHASE 2) menyimpan `source_type` (`upload`/`direct_url`/`platform`), `source_url`, `checksum_sha256`, `mime_type`, `status` (`ready`/`failed`), `audio_status` (`ready`/`unavailable`), dan `raw_metadata` (JSON FFprobe).
- Sejak PHASE 7 skema dikelola **Alembic** (`local-engine/alembic/versions/`): `0001_baseline` + `0002_clip_fill_mode`; `storage/db.py::run_migrations()` menangani DB baru maupun DB lama (stamp baseline). Menambah kolom baru = revisi baru (`alembic revision`) lalu restart engine.
- `clips.fill_mode` (`crop` | `blur`, default `crop`) ditambahkan pada PHASE 7.
- `transcript_segments` menyimpan `start_time`, `end_time`, `text` sesuai kebutuhan transkripsi.
- `clip_candidates` menyimpan `title`, `hook`, `reason`, `score`, `transcript_text`, provider & model agar hasil AI dapat diaudit.
- `ai_settings` satu baris (`id=1`); API key disimpan terenkripsi Fernet.
- `render_jobs.status` mengikuti enum yang sama dengan job registry.

## 6. Keamanan

| Risiko | Mitigasi |
|---|---|
| Akses dari jaringan lain | Uvicorn bind `127.0.0.1`; firewall tidak dibuka |
| DNS rebinding | Validasi header `Host` harus `localhost`/`127.0.0.1`/`[::1]` |
| CSRF dari situs lain | Whitelist `Origin`, tolak `Sec-Fetch-Site: cross-site`, CORS terbatas |
| Akses tanpa izin | Session token acak 64 karakter, header `X-Engine-Token`, perbandingan constant-time |
| Token bocor lewat source | Token dibuat runtime di `data/engine-token.json`; dibaca server-side Next |
| Path traversal | Resolve path + whitelist root `data/` & `output/`; sanitasi nama file Windows |
| Command injection | FFmpeg/FFprobe/yt-dlp dipanggil dengan argumen array, `shell=False`; tidak ada endpoint shell; opsi yt-dlp ditetapkan backend |
| SSRF lewat import URL | Validasi skema/hostname/IP publik, tolak kredensial, validasi ulang redirect, tanpa proxy env, batas ukuran & waktu |
| Nama file berbahaya dari URL | `sanitize_filename` + ekstensi whitelist; file disimpan di bawah `data/uploads/{project}/{video}` |
| API key tersimpan plaintext | Fernet (`data/secrets/fernet.key`), API hanya mengembalikan hint 4 karakter terakhir |
| Informasi berlebih | Swagger/OpenAPI dimatikan; log tidak mencatat token/API key |

Catatan: perlindungan ini mengasumsikan mesin pengguna tepercaya. Aplikasi bukan untuk diekspos ke jaringan publik.

## 7. Alur Job (Phase 2+)

1. Frontend membuat job via endpoint domain (mis. `POST /api/transcriptions`).
2. Engine membuat `Job` → status `pending`, mengembalikan `job_id`.
3. Worker (thread/process pool) menjalankan FFmpeg/Whisper; progres dipublikasikan ke EventBus.
4. Frontend menerima update via WebSocket (fallback polling `GET /api/jobs/{id}`).
5. Status akhir: `completed` (dengan `result`), `failed` (dengan error terstruktur), atau `cancelled`.
6. `render_jobs` menyimpan riwayat persisten; registry in-memory menyimpan maksimal 200 job terakhir.

## 8. Keputusan Teknis & Alternatif

- **SQLAlchemy tanpa Alembic (Phase 1)**: schema masih bisa berubah cepat; Alembic ditambahkan saat schema mulai dipakai data produksi (akhir Phase 2).
- **Job registry in-memory**: cukup untuk aplikasi desktop lokal; Redis/Celery tidak diperlukan dan menambah dependensi.
- **Fernet key file**: sederhana dan portabel. Windows Credential Manager dapat menjadi opsi upgrade.
- **Proxy token via Next route**: browser tetap memanggil engine langsung (sesuai arsitektur), tetapi token tidak perlu ditanam di bundle.
- **WebSocket + polling fallback**: WS untuk latensi rendah, REST untuk ketahanan.
- **Faster-Whisper via WAV hasil PHASE 2**: menghindari dekode ulang video dan tidak bergantung pada PyAV untuk input non-WAV; `av` dipin ke 14.1.0 karena faster-whisper 1.1.1 memakai argumen `metadata_errors` yang dihapus di PyAV 19.
- **Model cache per kombinasi (model, device, compute_type, models_dir)**: model berbeda tidak saling menimpa; model lama dapat dibuang manual dari `data/models`.
- **AI Clip Detection memakai indeks segmen, bukan timestamp bebas dari AI**: menjamin batas klip tidak memotong kalimat dan mencegah halusinasi waktu; fallback timestamp→indeks tetap disediakan untuk model yang tidak patuh skema.
- **Deteksi ulang = replace atomik**: kandidat lama dan baru tidak pernah tercampur; kegagalan tidak menghapus hasil sebelumnya.
- **OpenCV dipin 4.11.0.86 (`opencv-python-headless`)**: OpenCV 5.1 yang sempat terpasang menghapus `cv2.CascadeClassifier`; 4.11 sudah mendukung numpy 2 (dipakai faster-whisper).
- **Sampling frame lewat FFmpeg, bukan `cv2.VideoCapture`**: codec apa pun yang didukung FFmpeg aplikasi bisa dianalisis; OpenCV hanya membaca JPEG hasil ekstraksi.
- **Trim menggeser caption, bukan regenerate**: editan manual pengguna tidak hilang; regenerate hanya lewat aksi eksplisit `resync`.
- **Satu worker render**: CPU tanpa GPU memadai (GT 710 tidak mendukung NVENC/CUDA modern) sehingga dua encode paralel hanya memperlambat semuanya; antrean berurutan dengan posisi yang terlihat lebih dapat diprediksi.
- **File output dipindah setelah verifikasi**: file sementara di workdir dihapus otomatis; file di `output/` hanya muncul bila hasil lolos FFprobe.
- **`render_jobs.id` = job id JobRegistry**: polling `/api/jobs/{id}` (in-memory) dan `/api/render/jobs/{id}` (persisten) merujuk job yang sama; event WebSocket tetap memakai `job.updated`.
