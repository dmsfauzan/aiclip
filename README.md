# AI Video Clipper — Local AI Studio

Aplikasi **AI Video Clipper** yang berjalan sepenuhnya lokal di Windows: impor video panjang → transkripsi → deteksi klip dengan AI → edit → render video pendek (TikTok / Reels / Shorts / Square / Landscape). Tidak ada server cloud, tidak ada login, tidak ada data video yang dikirim keluar.

> **Status: PHASE 1–6 selesai — alur lengkap sudah berfungsi.** Import video (upload / link) → metadata FFprobe, thumbnail, ekstraksi audio, preview → transkripsi lokal Faster-Whisper → deteksi kandidat klip kontekstual dengan AI (Ollama / 9Router) → Clip Editor (trim, subtitle, style, Smart Crop OpenCV) → **rendering FFmpeg** (H.264/AAC MP4, subtitle terbakar, smart crop beranimasi, single & batch, progress, cancel) ke folder `output/`. Lihat [docs/implementation-roadmap.md](docs/implementation-roadmap.md).

---

## 1. Prasyarat

| Kebutuhan | Versi | Catatan |
|---|---|---|
| Windows | 10/11 x64 | Diuji di Windows 11 |
| Node.js | 20+ | Tersedia di `C:\laragon\bin\nodejs` |
| Python | 3.12+ | Diunduh otomatis oleh `scripts/setup.ps1` (tidak mengganggu Python Laragon) |
| FFmpeg / FFprobe | terbaru | Diunduh otomatis ke `.tools\ffmpeg\bin` |
| Ollama | opsional | Untuk analisis transkrip dengan LLM lokal |
| 9Router | opsional | OpenAI-compatible API di `http://127.0.0.1:20128/v1` |

Tidak perlu hak admin dan tidak ada perubahan PATH global.

---

## 2. Instalasi

Jalankan dari root project (`C:\laragon\www\aiclip`):

```powershell
powershell -ExecutionPolicy Bypass -File scripts\setup.ps1
```

Yang dilakukan script:

1. Mengunduh `uv` ke `.tools\uv`.
2. Memasang Python 3.12 managed ke `.tools\python`.
3. Membuat `local-engine\.venv` dan memasang `local-engine\requirements.txt`.
4. Mengunduh FFmpeg + FFprobe static ke `.tools\ffmpeg\bin`.
5. Memasang dependensi `opencv-python-headless` untuk Smart Crop.
6. Mengunduh model YuNet (~230 KB) ke `data\models\face_detection_yunet.onnx` jika tersedia; bila dilewati/gagal, Smart Crop memakai Haar cascade bawaan OpenCV.
7. Menyiapkan `data\`, `output\`, `logs\`.

Jika `node_modules` belum ada, `scripts\dev.ps1` otomatis menjalankan `npm install` di `apps\web`.

Konfigurasi opsional: salin `.env.example` → `.env` (sudah dibuat otomatis) lalu sesuaikan. **Jangan pernah commit `.env`.**

---

## 3. Menjalankan Aplikasi

```powershell
powershell -ExecutionPolicy Bypass -File scripts\dev.ps1
```

Perintah ini membuka dua jendela PowerShell:

| Service | URL | Keterangan |
|---|---|---|
| Frontend (Next.js) | http://localhost:3000 | Buka di browser |
| Local Engine (FastAPI) | http://127.0.0.1:8787 | Hanya loopback |

Opsi: `-NoWeb` (engine saja), `-NoEngine` (web saja). Hentikan dengan `Ctrl+C` di tiap jendela.

Menjalankan manual:

```powershell
# Engine
cd local-engine
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8787

# Web
cd apps\web
npm run dev
```

---

## 4. Fitur yang Berfungsi (PHASE 1)

| Halaman | Status | Fungsi nyata |
|---|---|---|
| Dashboard | Aktif | Statistik nyata dari SQLite, status engine, FFmpeg/FFprobe, AI provider, 5 project terakhir, auto-refresh 15 detik |
| Projects | Aktif | Buat, lihat, hapus project; tersimpan di SQLite |
| AI Settings | Aktif | Pilih provider (Ollama / 9Router), model ID, base URL, API key (terenkripsi & dimasking), temperature, max token, **Test Connection**, Simpan |
| Application Settings | Aktif | Preferensi lokal (rasio default, model Whisper, target durasi) + info runtime engine |
| Clip Editor | Aktif | Clip draft dari kandidat/manual, trim, caption, style subtitle, preview overlay, rasio, Smart Crop YuNet/Haar/center fallback |
| Import Video | Aktif | Upload file (drag & drop, progress, cancel) atau import dari link; FFprobe metadata, thumbnail, ekstraksi audio WAV 16 kHz mono, preview video, hapus video |
| Transcription | Aktif | Faster-Whisper lokal: pilih video, model (`tiny`–`large-v3`), bahasa otomatis/manual; progress + cancel; transkrip bertimestamp disimpan di SQLite; transcript viewer dengan klik segmen untuk seek video; salin teks; hapus transkrip |
| AI Clip Detection | Aktif | Analisis transkrip kontekstual (sliding window ±90 dtk, overlap 25%) dengan provider AI aktif; preset target 15–30 / 30–60 / 60–90 / Custom; progress + cancel; kartu kandidat (judul, skor estimasi, hook, alasan, transkrip, rentang waktu); putar kandidat di video (auto-pause di akhir); salin & hapus kandidat |
| Clip Editor | Aktif | Buat clip dari kandidat AI / manual; trim `start_time`–`end_time` + judul dengan validasi; caption otomatis dari transkrip yang dapat diedit (teks & waktu, tambah/hapus/urutkan/resync); style subtitle (font, ukuran, bold, uppercase, warna teks/outline/background, opacity, posisi, margin) dengan preview langsung; Smart Crop 9:16 / 1:1 / 16:9 (OpenCV YuNet → Haar cascade → fallback center) beserta preview crop + overlay subtitle di video |
| Render Queue | Aktif | Antrean render FFmpeg (1 worker): ringkasan status, progress nyata + cancel, putar/unduh output, salin path, render ulang, hapus riwayat/output, **Render Semua Clip Project** (batch) |

Halaman placeholder **tidak** menampilkan data dummy dan menjelaskan phase terkait.

### Import Video (PHASE 2)

Buka **Import Video**, pilih project tujuan, lalu pilih salah satu tab:

1. **Upload File** — pilih/drag & drop video (`.mp4 .mov .mkv .webm .avi .m4v .mts .m2ts .ts`, maks. `MAX_VIDEO_SIZE_MB` default 4096 MB). Upload streaming dengan progress nyata dan tombol batal.
2. **Import dari Link** — tempel URL:
   - **Direct video URL** — URL HTTPS yang langsung menunjuk ke file video (`Content-Type: video/*`).
   - **Platform URL (yt-dlp)** — YouTube, Vimeo, TikTok, dll. Hanya konten publik; tanpa login, tanpa bypass DRM. Dapat dimatikan via `ENABLE_YTDLP_IMPORT=false`.

Setelah file masuk, Local Engine otomatis menjalankan pipeline: validasi → checksum SHA-256 → FFprobe metadata → thumbnail JPG → ekstraksi audio WAV 16 kHz mono → simpan metadata ke SQLite. Hasil tampil sebagai kartu video berisi nama file, ukuran, durasi, resolusi, frame rate, codec, thumbnail, dan preview video (klik thumbnail).

Keamanan import URL: hanya HTTPS (`ALLOW_HTTP_IMPORTS=false` default), kredensial di URL ditolak, hostname lokal/private dan IP private/link-local ditolak (proteksi SSRF), setiap redirect divalidasi ulang (maks. `MAX_REDIRECTS`), ukuran dibatasi saat streaming meski server tidak mengirim `Content-Length`.

Struktur file:

```text
data/uploads/{project_id}/{video_id}/source-asli.mp4   # file video sumber
data/work/{video_id}/audio.wav                         # audio untuk Whisper (Phase 3)
data/thumbnails/{video_id}/preview.jpg                 # thumbnail
```

### Transcription (PHASE 3)

Buka **Transcription** di sidebar:

1. Pilih project dan video sumber (video harus memiliki audio; `audio_status=ready`).
2. Pilih **model Whisper** (`tiny`, `base`, `small`, `medium`, `large-v3`) dan **bahasa** (Deteksi otomatis atau manual: Indonesia, English, Melayu, Mandarin, Jepang, Korea, dll).
3. Klik **Mulai Transkripsi**. Progress dan tombol **Batalkan** tersedia; hanya satu transkripsi berjalan pada satu waktu.

Cara kerja:

- Audio yang ditranskripsi adalah `data/work/{video_id}/audio.wav` (WAV 16 kHz mono, hasil PHASE 2). Transkripsi tidak memakai video langsung sehingga cepat dan hemat.
- Model diunduh sekali dari Hugging Face ke `data/models` saat pertama dipakai (butuh internet), lalu di-cache di memori. Setelah terunduh, transkripsi 100% lokal/offline.
- Default: model `small`, device `cpu`, compute type `int8` (cocok untuk mesin tanpa GPU CUDA). Dapat diubah via `.env`: `WHISPER_MODEL`, `WHISPER_DEVICE`, `WHISPER_COMPUTE_TYPE`, `WHISPER_BEAM_SIZE`, `WHISPER_VAD_FILTER`.
- Hasil disimpan di tabel `transcripts` (model, bahasa terdeteksi + probabilitas, status) dan `transcript_segments` (`segment_index`, `start_time`, `end_time`, `text`).
- Di transcript viewer: klik segmen untuk melompat ke timestamp di video; segmen aktif ter-highlight mengikuti pemutaran; **Salin teks** dan **Hapus** transkrip tersedia.

Ukuran model perkiraan (disk ±23 GB di mesin ini): `tiny` ±75 MB, `base` ±145 MB, `small` ±480 MB, `medium` ±1.5 GB, `large-v3` ±3 GB. Untuk CPU, `tiny`/`base`/`small` direkomendasikan.

Endpoint:

```http
GET    /api/transcription/options
POST   /api/videos/{video_id}/transcribe     { "model": "small", "language": "auto" }
GET    /api/videos/{video_id}/transcription
DELETE /api/transcripts/{transcript_id}
GET    /api/jobs/{job_id}                    (status/progress transkripsi)
POST   /api/jobs/{job_id}/cancel
```

### Rendering FFmpeg (PHASE 6)

Render clip dari **Clip Editor** (tombol **Render Clip** di panel editor, atau centang beberapa clip lalu **Render Terpilih (N)**), atau dari **Render Queue** (**Render Semua Clip Project**). Pantau progress di halaman **Render Queue**.

Preset output (harus cocok dengan rasio clip di editor):

| Preset | Resolusi | Rasio |
|---|---|---|
| `tiktok` | 1080×1920 | 9:16 |
| `square` | 1080×1080 | 1:1 |
| `landscape` | 1920×1080 | 16:9 |

Cara kerja:

- Setiap job menyimpan snapshot clip (trim, caption, style, rencana crop) saat mulai dirender; edit clip di tengah render tidak memengaruhi hasil.
- **Subtitle terbakar**: caption + `caption_style` diubah menjadi file ASS (libass) dengan `PlayRes` = resolusi output sehingga ukuran font/outline/background/posisi sama dengan preview; font memakai font sistem Windows (Arial, Impact, Segoe UI, Verdana, Tahoma, Georgia, Trebuchet MS).
- **Smart crop beranimasi**: keyframe fokus dari `crop_data` disederhanakan (Ramer–Douglas–Peucker) lalu diubah menjadi ekspresi `crop=w:h:x='…':y='…'` FFmpeg yang menginterpolasi fokus per frame; clip tanpa rencana crop memakai center crop.
- **Encoding**: `libx264` (CRF 20, preset `veryfast`), `yuv420p`, AAC 192k 48 kHz stereo, `+faststart`; video tanpa audio mendapat track audio hening agar kompatibel dengan platform.
- **Antrean**: satu FFmpeg berat diproses pada satu waktu (`RenderQueue`); job `pending` menampilkan posisi antrean. Progress dibaca dari `-progress pipe:1` (`out_time_us`).
- **Cancel** menghentikan proses FFmpeg dan menghapus file parsial. **Timeout** (`RENDER_TIMEOUT_SECONDS`) menghentikan job dengan `RENDER_TIMEOUT`.
- **Verifikasi**: hasil dicek dengan FFprobe (resolusi = preset, ada video+audio, durasi ±0,75 dtk) sebelum dipindahkan ke `output/`.
- **Nama file**: diatur pengguna, disanitasi, dipaksa `.mp4`; jika nama sudah ada menjadi `nama-2.mp4`, `nama-3.mp4`, dst. Output di `output/` (root project).
- **Batch**: maksimal `RENDER_MAX_BATCH` (20) clip; semua item divalidasi dulu; clip yang masih aktif dirender ditolak `409 RENDER_ALREADY_ACTIVE`.
- **Recovery**: job `pending`/`processing` yang terputus karena engine berhenti ditandai `failed` (`ENGINE_RESTARTED`) saat startup; workdir sementara dibersihkan.
- Bagian dari FFmpeg (`subtitles`, `crop`, `libx264`, `aac`) sudah terverifikasi tersedia pada build gyan.dev essentials yang diunduh `scripts/setup.ps1`.

Endpoint:

```http
GET    /api/render/presets
POST   /api/clips/{clip_id}/render          { "preset": "tiktok", "filename": "nama-file" }
POST   /api/render/batch                    { "items": [ { "clip_id": "...", "preset": "...", "filename": "..." } ] }
GET    /api/render/jobs?status=&clip_id=&project_id=
GET    /api/render/jobs/{job_id}
POST   /api/render/jobs/{job_id}/cancel
DELETE /api/render/jobs/{job_id}             (riwayat; file output tetap)
DELETE /api/render/outputs/{output_id}       (baris + file di output/)
GET    /api/render/outputs/{output_id}/file       (stream video, dukung Range)
GET    /api/render/outputs/{output_id}/download   (attachment)
```

Konfigurasi `.env`: `RENDER_CRF=20`, `RENDER_X264_PRESET=veryfast`, `RENDER_AUDIO_BITRATE=192k`, `RENDER_TIMEOUT_SECONDS=3600`, `RENDER_MAX_BATCH=20`.

### Clip Editor & Smart Crop (PHASE 5)

Buka **Clip Editor** di sidebar, atau klik **Buka Clip Editor** pada kartu kandidat di halaman AI Clip Detection.

Fitur:

- Buat clip draft dari kandidat AI (idempoten) atau buat manual dari video + start/end.
- Preview video dalam rasio `9:16`, `1:1`, atau `16:9`; video otomatis dibatasi pada rentang klip dan dapat di-loop.
- Edit judul, start, end, dan durasi; validasi tetap berada di dalam durasi video dan minimal 1 detik.
- Caption otomatis dibuat dari `transcript_segments`, waktunya relatif terhadap awal klip, dipecah maksimal 8 kata / ±48 karakter. Saat trim, caption digeser dan dipotong otomatis; editan manual dipertahankan.
- Caption dapat ditambah, dihapus, diurutkan, diedit teks/waktu, disimpan, atau **Sinkronkan ulang dari transkrip** (menimpa editan manual dengan konfirmasi browser).
- Style subtitle: Arial/Impact/Segoe UI/Verdana/Tahoma/Georgia/Trebuchet MS, ukuran 24–120 px, bold, uppercase, warna teks, outline + tebal, background + opacity, posisi atas/tengah/bawah, margin vertikal.
- Preview subtitle dirender sebagai overlay HTML langsung di atas video dengan style yang sedang diedit (sebelum disimpan).
- Smart Crop: analisis frame via FFmpeg (maks. 120 frame), detektor YuNet ONNX jika `data/models/face_detection_yunet.onnx` ada, fallback Haar cascade, smoothing fokus, interpolasi frame kosong, fallback center jika tidak ada wajah. Hasil keyframe disimpan di `clips.crop_data`.
- Ganti rasio otomatis menghapus rencana crop lama dan mengembalikan mode Center; jalankan analisis ulang untuk rasio baru.

Endpoint:

```http
GET    /api/clips?project_id=&video_id=
POST   /api/clips
POST   /api/clips/from-candidate/{candidate_id}
GET    /api/clips/{clip_id}
PATCH  /api/clips/{clip_id}
DELETE /api/clips/{clip_id}
PUT    /api/clips/{clip_id}/captions
POST   /api/clips/{clip_id}/captions/resync
POST   /api/clips/{clip_id}/crop/analyze
GET    /api/clips/editor/options
```

Data disimpan di `clips`, `clip_captions`, dan `clips.crop_data`; belum dirender menjadi file output sampai PHASE 6.

### AI Clip Detection (PHASE 4)

Buka **AI Clip Detection** di sidebar:

1. Pilih project dan video. Video **harus sudah memiliki transkrip** (jalankan dulu di halaman Transcription); jika belum, tombol deteksi diblokir dan diarahkan ke `/transcription`.
2. Pastikan provider AI aktif (chip di panel menampilkan provider, model, dan status). Atur di **AI Settings** bila perlu.
3. Pilih target durasi: `15-30`, `30-60`, `60-90`, atau `Custom` (5–600 detik, min < max). Atur jumlah kandidat maksimum (3–15).
4. Klik **Deteksi Klip dengan AI**. Progress per jendela tampil dan dapat dibatalkan.
5. Hasil berupa kartu kandidat terurut skor: judul, skor (estimasi kualitas — **bukan jaminan viral**), rentang waktu, durasi, hook, alasan, transkrip. **Putar kandidat** memutar video dari `start_time` dan berhenti otomatis di `end_time`.

Cara kerja:

- Transkrip dikelompokkan menjadi jendela ±`CLIP_WINDOW_SECONDS` (default 90 dtk) dengan overlap `CLIP_WINDOW_OVERLAP` (default 25%); batas jendela selalu di batas segmen sehingga konteks percakapan terjaga.
- Tiap jendela dianalisis berurutan oleh provider AI (`json_mode` aktif: Ollama `format=json`, 9Router `response_format=json_object`) dengan prompt yang memuat seluruh segmen jendela, kriteria, rubrik skor 0–100, dan skema JSON.
- Output AI divalidasi ketat: indeks segmen harus ada di jendela; `start_time`/`end_time` dan teks transkrip dihitung server dari segmen (bukan dari AI); durasi disesuaikan otomatis ke batas segmen agar masuk target (±`CLIP_DURATION_TOLERANCE`); output bukan JSON diperbaiki 1x, bila tetap gagal hanya jendela itu yang dilewati.
- Kandidat lintas jendela di-dedupe (overlap > 50% → skor tertinggi menang), diurutkan skor, dibatasi `max_candidates`.
- **Deteksi ulang mengganti kandidat lama** video tersebut, tetapi hanya setelah hasil baru tervalidasi dan tersimpan; jika job gagal/dibatalkan, kandidat lama tetap utuh.
- Kandidat disimpan di tabel `clip_candidates` (judul, `start_time`, `end_time`, `duration`, `hook`, `reason`, `score`, `transcript_text`, preset target, provider, model).

Konfigurasi `.env`: `CLIP_WINDOW_SECONDS=90`, `CLIP_WINDOW_OVERLAP=0.25`, `CLIP_MAX_CANDIDATES=8`, `CLIP_DURATION_TOLERANCE=0.2`, `CLIP_MAX_CANDIDATES_PER_WINDOW=3`, `AI_REQUEST_TIMEOUT_SECONDS=180`.

Endpoint:

```http
GET    /api/clip-detection/options
POST   /api/videos/{video_id}/detect-clips
GET    /api/videos/{video_id}/clip-candidates
DELETE /api/clip-candidates/{candidate_id}
DELETE /api/videos/{video_id}/clip-candidates
```

### AI Provider

- **Ollama (default)** — `http://127.0.0.1:11434`, model bebas (mis. `qwen2.5:7b`). Semua tetap lokal.
- **9Router** — default `http://127.0.0.1:20128/v1`, OpenAI-compatible `/chat/completions` dan `/models`. API key dapat diisi di UI (tersimpan terenkripsi Fernet di SQLite) atau via environment `NINE_ROUTER_API_KEY`. Model ID diatur pengguna.
- Jika provider tidak tersedia, UI menampilkan pesan yang jelas (tidak crash). Aplikasi tetap dapat dipakai tanpa 9Router.

---

## 5. Struktur Project

```text
aiclip/
├── apps/web/                  # Next.js + React + TS + Tailwind + Zustand
│   ├── app/                   # Halaman (App Router) + route /api/engine-config
│   ├── components/            # Sidebar, UI primitives, placeholder phase
│   ├── lib/                   # engine.ts (API client), types, utils
│   └── stores/                # Zustand store
├── local-engine/              # FastAPI + SQLite + AI Provider Manager
│   ├── app/
│   │   ├── api/               # health, projects, settings, jobs (+ws), videos, transcription, clip_detection
│   │   ├── core/              # config, security, jobs, paths, errors, logging
│   │   ├── ai/                # config, manager, providers/{base,local_llm,nine_router}
│   │   ├── storage/           # db, models, repo, crypto
│   │   ├── video_import.py    # pipeline import: upload, direct URL, yt-dlp, FFprobe, thumbnail, audio
│   │   ├── transcription/     # service.py: Faster-Whisper, progress, cancel, persistensi transkrip
│   │   ├── clip_detection/    # windowing, prompts, parser (validasi+repair), repo, service (job, dedupe, persist)
│   │   ├── clips/             # schemas, captions, repo, service (trim, style, resync, crop)
│   │   ├── smart_crop/        # geometry + analyzer (FFmpeg, YuNet/Haar, smoothing, fallback)
│   │   └── rendering/         # presets, ass, crop_expr, builder, runner, queue, repo, service
│   ├── models/                # Model Whisper (Phase 3)
│   ├── tests/                 # pytest
│   └── requirements.txt
├── data/                      # aiclip.db, engine-token.json, secrets/, uploads/ (runtime)
├── output/                    # Hasil render video (Phase 6)
├── logs/                      # engine.log, setup.log
├── docs/                      # architecture.md, implementation-roadmap.md
├── scripts/                   # setup.ps1, dev.ps1, test.ps1
├── .tools/                    # uv, python 3.12, ffmpeg (diunduh setup)
├── .env.example
└── README.md
```

---

## 6. Database Lokal

SQLite di `data\aiclip.db`: `projects`, `source_videos`, `transcripts`, `transcript_segments`, `clip_candidates`, `clips`, `clip_captions`, `render_jobs`, `render_outputs`, `ai_settings`, `local_preferences`.

File video asli dan hasil render disimpan di folder (`data\uploads`, `output\`), bukan di database.

---

## 7. Keamanan Local Engine

- Bind hanya ke `127.0.0.1` (jangan ubah ke `0.0.0.0`).
- Header `Host` wajib `localhost` / `127.0.0.1` / `[::1]` → mitigasi DNS rebinding.
- `Origin` wajib ada di `ALLOWED_ORIGINS`; `Sec-Fetch-Site: cross-site` ditolak; CORS terbatas.
- Session token acak di `data\engine-token.json` (atau env `ENGINE_TOKEN`), wajib untuk semua `/api/*` kecuali `/api/health` dan untuk WebSocket. Frontend mengambilnya lewat route server `/api/engine-config`.
- Path file divalidasi harus di dalam `data/` atau `output/`; nama file disanitasi untuk Windows.
- Tidak ada endpoint untuk menjalankan shell command. FFmpeg nanti dipanggil dengan argumen array, `shell=False`.
- API key 9Router dienkripsi Fernet (`data\secrets\fernet.key`) dan hanya dikembalikan dalam bentuk hint `••••1234`.
- Swagger/OpenAPI dimatikan di engine.

---

## 8. Test

```powershell
powershell -ExecutionPolicy Bypass -File scripts\test.ps1
```

`next build` di dalam script memakai folder `.next-build`, terpisah dari `.next` milik `next dev`, jadi test build aman dijalankan walau dev server sedang berjalan.

Atau terpisah:

```powershell
cd local-engine; .\.venv\Scripts\python.exe -m pytest tests -q     # 132 test (termasuk render FFmpeg nyata)
cd apps\web; npm run typecheck; npm run build
```

Cakupan test Phase 1: health/status, token, Host, Origin, WebSocket auth, CRUD project + validasi, masking API key, test koneksi gagal dengan rapi, preferensi, job lifecycle, enkripsi, path traversal, sanitasi nama file.

Cakupan test Phase 2: validasi skema URL & kredensial, blokir IP/hostname private (SSRF), DNS rebinding, parsing FFprobe (fps `30000/1001`, audio-only, durasi berlebih), sanitasi nama file remote, download direct + redirect + progress, penolakan non-video, upload end-to-end (metadata, thumbnail, WAV, preview, hapus), file rusak, ekstensi tidak didukung, ukuran berlebih, dan token query khusus endpoint media.

Cakupan test Phase 3: opsi transkripsi (model/bahasa/availability), validasi video/model/bahasa, alur transkripsi penuh dengan model palsu (segmen bertimestamp, deteksi bahasa, word count, hapus transkrip), bahasa manual, pembatalan job, dan penolakan video tanpa audio. Alur nyata Faster-Whisper diuji manual dengan model `tiny` (lihat roadmap).

Cakupan test Phase 4: sliding window (overlap, cakupan segmen, segmen raksasa), ekstraksi & perbaikan JSON, validasi kandidat (indeks di luar jendela, tukar urutan, clamp skor, fallback judul, transcript server-side, fallback waktu→indeks), penyesuaian durasi ke target, dedupe overlap + batas kandidat, opsi preset/custom, isi prompt, `json_mode` + timeout provider Ollama & 9Router, serta integrasi API dengan provider palsu: opsi, 409 tanpa transkrip, 422 preset/model, 503 9Router tanpa key, alur penuh + replace + hapus, repair & kegagalan sebagian jendela, semua jendela invalid mempertahankan kandidat lama, dan cancel yang tidak menyimpan kandidat parsial.

Cakupan test Phase 6 (25 test): preset & validasi kecocokan rasio, generator ASS (PlayRes, alignment, konversi warna/alpha, box background vs outline, escape teks, uppercase, caption kosong), simplifikasi keyframe RDP + batas jumlah + ekspresi crop (konstanta, piecewise, clamp), builder argumen FFmpeg (audio/silent/anullsrc, dimensi preset), slug & sanitasi nama file, parser progress, runner dengan proses palsu (progress, cancel, exit non-zero + stderr, timeout, output hilang, resolusi salah), serta integrasi API + FFmpeg nyata: render `tiktok` end-to-end (ffprobe 1080×1920 h264/aac, Range 206, download attachment, token query), crop beranimasi + subtitle ASS, nama sama → sufiks `-2`, traversal `../../evil.mp4` aman, batch berurutan + cancel job pending + aturan hapus riwayat/output, duplikat clip aktif → 409, video tanpa audio mendapat track audio hening, dan recovery job terputus.

Cakupan test Phase 5 (26 test): pemecahan caption panjang + pergeseran waktu relatif, batas klip, cap jumlah caption, geser/potong caption saat trim (flag `edited` dipertahankan), validasi caption (overlap, urutan, durasi, teks), validasi style (warna hex, font, rentang), geometri crop ketiga rasio dari sumber landscape/portrait/square, `center_plan`, interpolasi `crop_at` + clamp, pemilihan wajah terbesar/terdekat, interpolasi & smoothing fokus, fallback center, detektor YuNet/Haar, ekstraksi frame nyata + pembersihan folder sementara, serta integrasi API: clip dari kandidat (idempoten) + caption otomatis, clip manual + validasi rentang, style partial merge, trim menggeser/memotong caption, PUT caption + penolakan data invalid tanpa mengubah data lama, resync + 409 tanpa transkrip, ganti rasio mereset crop, `CROP_NOT_ANALYZED`, analisis crop fallback center pada video nyata, dan hapus clip (cascade caption, kandidat tetap ada).

---

## 9. Troubleshooting

| Masalah | Solusi |
|---|---|
| Dashboard "Local Engine offline" | Pastikan jendela engine berjalan dan `http://127.0.0.1:8787/api/health` dapat dibuka. Jalankan `scripts\dev.ps1`. |
| `INVALID_TOKEN` / 403 | Token berubah/hilang. Restart engine (token dibuat ulang di `data\engine-token.json`), lalu reload browser. |
| `ORIGIN_NOT_ALLOWED` | Jalankan web di port yang terdaftar (`3000`/`3100`) atau tambahkan origin ke `ALLOWED_ORIGINS` di `.env`. |
| Port 8787/3000 terpakai | Ubah `ENGINE_PORT` (engine) atau jalankan `npm run dev -- -p 3100` dan tambahkan origin baru. |
| FFmpeg tidak terdeteksi | Jalankan `scripts\setup.ps1 -SkipPython` atau set `FFMPEG_BINARY`/`FFPROBE_BINARY`. |
| Setup gagal mengunduh | Cek koneksi internet; ulangi `scripts\setup.ps1 -Force`. |
| Ollama "tidak tersedia" | Normal bila Ollama belum berjalan. Jalankan `ollama serve` lalu klik Test Connection. |
| 9Router gagal | Cek `base_url` (`/v1`), API key, dan model ID. Status error ditampilkan di halaman AI Settings. |
| Import URL: `URL_SCHEME_NOT_ALLOWED` | Gunakan `https://`. `http://` hanya jika `ALLOW_HTTP_IMPORTS=true` di `.env`. |
| Import URL: `PRIVATE_HOST_BLOCKED` | URL mengarah ke localhost/jaringan lokal dan sengaja ditolak (proteksi SSRF). Gunakan URL publik. |
| Import URL: `NOT_A_VIDEO` | URL tidak langsung menunjuk ke file video. Untuk halaman platform pilih jenis sumber **Platform URL (yt-dlp)**. |
| Import platform gagal | Pastikan video publik, bukan DRM/login, dan `yt-dlp` terpasang (`scripts\setup.ps1`). Pesan error yt-dlp terakhir ada di `logs\engine.log`. |
| Transkripsi gagal saat memuat model | Butuh internet saat model pertama kali diunduh ke `data\models`. Cek koneksi, lalu coba lagi; detail error di `logs\engine.log`. |
| Transkripsi lambat di CPU | Gunakan model `tiny`/`base`/`small`, atau kurangi `WHISPER_BEAM_SIZE` (mis. `1`). Video panjang sebaiknya memakai `base`/`small`. |
| `AUDIO_UNAVAILABLE` | Video tidak memiliki audio atau ekstraksi audio gagal saat import; impor ulang video yang memiliki audio. |
| `TRANSCRIPTION_IN_PROGRESS` | Tunggu transkripsi yang sedang berjalan selesai atau batalkan dulu. |
| Deteksi: `TRANSCRIPT_NOT_READY` | Video belum ditranskrip. Jalankan transkripsi di halaman Transcription terlebih dahulu. |
| Deteksi: `AI_PROVIDER_UNAVAILABLE` / `AI_MODEL_NOT_CONFIGURED` | Provider mati, API key 9Router kosong, atau model belum diatur. Buka AI Settings lalu Test Connection. |
| Deteksi: `AI_OUTPUT_INVALID` / `NO_CLIP_CANDIDATES` | Model AI tidak mengembalikan JSON valid / tidak menemukan klip yang layak. Coba model lain atau target durasi lain; kandidat lama tetap aman. |
| Deteksi: `CLIP_DETECTION_IN_PROGRESS` | Masih ada deteksi berjalan; tunggu atau batalkan dulu. |
| Editor: `INVALID_CLIP_RANGE` | Start/end di luar durasi video, start ≥ end, atau durasi < 1 detik. Perbaiki nilai trim. |
| Editor: `INVALID_CAPTIONS` / `VALIDATION_ERROR` | Caption overlap, tidak terurut, di luar durasi klip, atau teks kosong. Perbaiki atau klik **Urutkan**. |
| Editor: `CROP_NOT_ANALYZED` | Mode Smart Face membutuhkan analisis yang menemukan wajah. Klik **Analisis Smart Crop**; bila tidak ada wajah, gunakan Center Crop. |
| Editor: `FACE_DETECTION_UNAVAILABLE` | OpenCV belum terpasang (`scripts\setup.ps1`). Smart Crop butuh `opencv-python-headless==4.11.0.86` (OpenCV 5.x menghapus `CascadeClassifier`). |
| Smart Crop selalu fallback center | Video tidak mengandung wajah yang terdeteksi, atau model YuNet tidak ada dan Haar tidak menemukan wajah. Periksa ringkasan "Wajah terdeteksi" di tab Smart Crop. |
| Render: `PRESET_ASPECT_MISMATCH` | Preset yang dipilih rasionya beda dengan clip. Ganti rasio clip di Clip Editor dulu, atau biarkan preset default. |
| Render: `RENDER_ALREADY_ACTIVE` | Clip yang sama masih menunggu/dirender. Tunggu selesai atau batalkan job di Render Queue. |
| Render: `FFMPEG_FAILED` / `RENDER_OUTPUT_INVALID` | Lihat pesan error di kartu job dan `logs\engine.log` (tail stderr FFmpeg). Periksa video sumber & pengaturan subtitle. |
| Render: `ENGINE_RESTARTED` | Engine berhenti saat render berjalan. Klik **Render Ulang** di Render Queue. |
| Render lambat | CPU tanpa GPU: preset `veryfast` CRF 20 dipakai default. Naikkan `RENDER_CRF` (mis. 23) atau biarkan antrean berjalan satu per satu. |
| Subtitle tidak muncul di video hasil | Pastikan caption klip tidak kosong dan font tersedia di Windows; cek job tidak gagal. File ASS dibuat di workdir sementara saat render. |
| Deteksi lambat dengan Ollama | Di CPU tanpa GPU (GT 710), gunakan model kecil 3–4B (mis. `qwen2.5:3b`) atau 9Router; kurangi `CLIP_WINDOW_SECONDS` tidak disarankan karena konteks makin pendek. |
| `npm install` lambat | Hanya sekali; `node_modules` disimpan di `apps\web`. |

Log: `logs\engine.log` (rotating) dan `logs\setup.log`.

---

## 10. Tahapan Berikutnya

Lihat [docs/implementation-roadmap.md](docs/implementation-roadmap.md) dan [docs/architecture.md](docs/architecture.md).

- **Phase 2** — Selesai: import video (upload/link), FFprobe metadata, thumbnail, ekstraksi audio, preview.
- **Phase 3** — Selesai: Faster-Whisper lokal, transkrip + timestamp, transcript viewer.
- **Phase 4** — Selesai: AI Clip Detection kontekstual (sliding window), kandidat klip dengan skor estimasi.
- **Phase 5** — Selesai: Clip editor, subtitle editor, smart crop OpenCV YuNet/Haar dengan fallback center.
- **Phase 6** — Selesai: Rendering FFmpeg, subtitle burn-in, preset output, batch, progress, cancel, export ke `output/`.
- **Backlog** — lihat bagian "Backlog Teknis" di roadmap (mis. migrasi Alembic, export SRT, multi-wajah, packaging desktop).
- **Phase 6** — Rendering FFmpeg, preset rasio, batch, progress, cancel, export.

Semua fitur dirancang untuk penggunaan pribadi/internal — tanpa pembayaran, login, lisensi, langganan, atau pengiriman video ke server eksternal.
