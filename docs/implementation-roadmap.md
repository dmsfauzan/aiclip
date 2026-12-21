# Implementation Roadmap — AI Video Clipper

Prinsip: satu phase harus **berjalan dan teruji** sebelum lanjut. Setiap phase memiliki deliverable, acceptance criteria, dan test.

Legenda: `[x]` selesai · `[ ]` belum.

Status saat ini: **PHASE 1-9 selesai** - alur lengkap MVP lokal + reliability/QA + Pro Editor & Smart Captions + Creator Polish. Berikutnya: backlog lanjutan di bawah.

---

## PHASE 1 — Foundation `[x]`

**Deliverable**

- [x] Monorepo: `apps/web`, `local-engine`, `data`, `output`, `docs`, `scripts`.
- [x] Setup otomatis Windows tanpa admin: `scripts/setup.ps1` (uv, Python 3.12, FFmpeg, venv, dependensi).
- [x] Next.js + TypeScript + Tailwind + Zustand + komponen shadcn-style, dark mode, sidebar 8 menu.
- [x] FastAPI Local Engine + SQLite/SQLAlchemy dengan 11 tabel.
- [x] Session token, validasi Host/Origin, proteksi DNS rebinding, whitelist path.
- [x] REST: health, status, dashboard, projects, AI settings/test, preferences, jobs.
- [x] WebSocket progress + job registry (pending/processing/completed/failed/cancelled).
- [x] AI Provider Manager: Ollama + 9Router (OpenAI-compatible), API key terenkripsi.
- [x] Halaman aktif: Dashboard, Projects, AI Settings, Application Settings.
- [x] Halaman Phase 2–6 berstatus jelas (bukan data dummy).
- [x] Dokumentasi: README, architecture.md, roadmap, `.env.example`.
- [x] Test: 23 pytest + TypeScript strict + Next production build.

**Acceptance criteria**

- [x] `scripts\setup.ps1` selesai tanpa admin dan FFmpeg/FFprobe terdeteksi.
- [x] `scripts\dev.ps1` menjalankan engine `127.0.0.1:8787` dan web `localhost:3000`.
- [x] Dashboard menampilkan status engine, FFmpeg, dan provider AI secara nyata.
- [x] Project dapat dibuat/dihapus dari UI dan persisten setelah restart.
- [x] Request tanpa token/Origin salah/Host asing ditolak (diuji otomatis).
- [x] API key 9Router tersimpan terenkripsi dan tidak dikembalikan penuh.
- [x] Test suite lulus.

---

## PHASE 2 — Video Processing `[x]`

**Deliverable**

- [x] `POST /api/projects/{id}/videos/upload` (streaming multipart, validasi ekstensi + ukuran, simpan ke `data/uploads/{project}/{video}`).
- [x] `POST /api/projects/{id}/videos/from-url` — direct video URL HTTPS dan platform URL (yt-dlp, konten publik, tanpa DRM/login).
- [x] Proteksi SSRF: hanya HTTPS, tolak kredensial di URL, tolak hostname/IP private/link-local, validasi ulang setiap redirect, batas ukuran saat streaming.
- [x] `ffprobe` JSON metadata: durasi, resolusi, fps (`30000/1001`), codec, audio, ukuran, checksum SHA-256.
- [x] Thumbnail via FFmpeg → `data/thumbnails/{video_id}/preview.jpg`.
- [x] Ekstraksi audio WAV 16 kHz mono → `data/work/{video_id}/audio.wav` (video tanpa audio tetap valid, `audio_status=unavailable`).
- [x] Preview video di UI (`FileResponse` dengan dukungan Range + token media) dan thumbnail.
- [x] Halaman Import Video: tab Upload File (drag & drop, progress XHR, cancel) dan Import dari Link; daftar video per project, metadata, preview, hapus.
- [x] Hapus video + seluruh file terkait (source, thumbnail, audio) dengan konfirmasi.
- [x] Job import dengan progress + cancel (`/api/video-import-jobs/{id}`).
- [x] Migrasi ringan SQLite untuk kolom baru `source_videos` pada database yang sudah ada.

**Acceptance criteria**

- [x] Import MP4 valid berhasil end-to-end (metadata, thumbnail, WAV) — diuji otomatis dengan video uji FFmpeg.
- [x] File non-video/ekstensi salah/durasi berlebih/rusak ditolak dengan pesan jelas; file dibersihkan.
- [x] File asli tidak diubah; file kerja terpisah di `data/work`.
- [x] Restart engine tidak menghilangkan metadata (SQLite).
- [x] URL private/local/`http`/kredensial/non-video ditolak; redirect aman diikuti; progress download tercatat.
- [x] Test: keamanan URL & SSRF, parsing FFprobe, sanitasi nama remote, downloader + redirect, upload end-to-end, hapus video.

**Catatan / batasan**

- Import platform membutuhkan `yt-dlp` dan koneksi internet; hanya konten publik. Pengguna bertanggung jawab mematuhi ToS platform dan hak cipta.
- Belum ada deteksi duplikat checksum di UI (checksum sudah disimpan untuk fase berikutnya).
- GPU GT 710 tidak dipakai; semua pemrosesan FFmpeg berjalan di CPU.

**Risiko**: ukuran file besar (mitigasi: streaming upload/download, batas `MAX_VIDEO_SIZE_MB`), disk penuh, URL publik yang berubah-ubah. Sisa disk ±23 GB saat inisialisasi.

---

## PHASE 3 — Transcription `[x]`

**Deliverable**

- [x] Faster-Whisper 1.1.1 lokal (CPU `int8` default; GPU opsional via `WHISPER_DEVICE=cuda`). Dependensi dipin: `faster-whisper==1.1.1`, `av==14.1.0` (PyAV 19 tidak kompatibel dengan `metadata_errors`), `requests==2.32.3`.
- [x] Pilihan model (`tiny`, `base`, `small`, `medium`, `large-v3`), bahasa auto/manual (15 bahasa umum).
- [x] Job transkripsi async (`type=transcription`) + progress berbasis timestamp segmen + cancel (`/api/jobs/{id}/cancel`); hanya satu transkripsi berjalan sekaligus (`409 TRANSCRIPTION_IN_PROGRESS`).
- [x] Simpan `transcripts` (model, bahasa terdeteksi + probabilitas, status, waktu) & `transcript_segments` (`segment_index`, `start_time`, `end_time`, `text`) di SQLite.
- [x] Transcript viewer (`/transcription`): pilih project/video/model/bahasa, progress + cancel, daftar segmen bertimestamp, klik segmen → seek video, highlight segmen aktif, salin teks, hapus transkrip.
- [x] Halaman menu baru **Transcription** di sidebar (8 menu awal tetap, kini 9).
- [x] Cache model di `data/models` (unduh sekali dari Hugging Face saat pertama dipakai); status ketersediaan Whisper di `/api/status` dan dashboard.
- [x] Recovery: transkrip berstatus `processing` saat engine mati ditandai `failed` pada startup; job gagal/dibatalkan menghapus baris transkrip parsial.

**Acceptance criteria**

- [x] Transkripsi nyata berhasil end-to-end dengan model `tiny` pada video uji bersuara (bahasa `en` terdeteksi, 21 kata, 1 segmen `0.0–10.0`, tersimpan di SQLite).
- [x] Segmen disimpan berurutan (indeks = urutan), hanya segmen berteks yang disimpan, timestamp dari Faster-Whisper.
- [x] Cancel sebelum/saat proses ditandai `cancelled` dan transkrip parsial dihapus (diuji dengan model palsu).
- [x] Model di-cache: pemanggilan kedua tidak mengunduh ulang.
- [x] Video tanpa audio ditolak dengan `422 AUDIO_UNAVAILABLE`.
- [x] Test otomatis: 5 test transkripsi (total 59 pytest) — opsi, validasi, alur penuh model palsu, bahasa manual + cancel, audio tidak tersedia.

**Catatan / batasan**

- Belum ada timestamp per kata (word-level) dan export SRT/VTT; kandidat untuk backlog Clip Editor/Subtitle (PHASE 5).
- Target performa < ±2 menit untuk audio 1 menit (model `small`, CPU) belum diukur pada mesin ini; pengukuran nyata yang dilakukan hanya model `tiny` (audio 9 detik ≈ 1 detik proses setelah model termuat).
- Model default `small` (±480 MB) belum diunduh di mesin pengembangan; `tiny` (±75 MB) sudah tersimpan di `data/models`.
- GPU GT 710 tidak mendukung CUDA modern → CPU `int8`. Disk tersisa ±23 GB sebelum model; cukup untuk `small`/`medium`.

---

## PHASE 4 — AI Clip Detection `[x]`

**Deliverable**

- [x] Sliding window transkrip (`windowing.py`): ±90 dtk, overlap 25%, batas selalu di batas segmen, segmen raksasa jadi window sendiri, progres selalu maju.
- [x] Prompt terstruktur (`prompts.py`): seluruh segmen jendela dengan indeks global & timestamp, kriteria, rubrik skor 0–100, skema JSON ketat, catatan "bukan jaminan viral"; prompt perbaikan untuk output invalid.
- [x] Validasi output AI (`parser.py`): ekstraksi JSON toleran (code fence/teks), fallback indeks dari timestamp, clamp skor 0–100, fallback judul, `start_time`/`end_time`/transcript dihitung server dari segmen, indeks harus di dalam jendela, penyesuaian durasi ke target (trim/perpanjang di batas segmen, toleransi `CLIP_DURATION_TOLERANCE`).
- [x] Repair 1x bila output bukan JSON; jendela yang tetap gagal dilewati; semua jendela gagal → job `failed` `AI_OUTPUT_INVALID` tanpa menghapus kandidat lama.
- [x] Deduplikasi lintas jendela (overlap > 50% → skor tertinggi menang), urut skor, batas `max_candidates` (3–15).
- [x] Simpan `clip_candidates` lengkap (title, hook, reason, score, transcript, start/end/duration, preset, provider, model); deteksi ulang **replace** hanya setelah hasil baru tervalidasi & tersimpan.
- [x] Target durasi: 15–30, 30–60, 60–90, custom (5–600 dtk, min < max).
- [x] Provider AI: `AIProviderManager.complete(json_mode=True)` + timeout `AI_REQUEST_TIMEOUT_SECONDS` (Ollama `format=json`, 9Router `response_format=json_object`).
- [x] Endpoint opsi/deteksi/daftar/hapus + job `clip_detection` (progress per jendela, cancel, 409/422/503/404 jelas, aktivitas ganda ditolak 409).
- [x] Halaman `/ai-clip-detection` fungsional: pilih project/video (blokir + tautan ke Transcription bila belum ditranskrip), preset + custom, jumlah kandidat, status provider, progress + cancel, kartu kandidat (badge skor + label estimasi, hook, alasan, transkrip expand, salin, hapus, putar kandidat di video dengan auto-pause di `end_time`), tombol Clip Editor nonaktif berlabel PHASE 5.
- [x] Metadata `has_transcript` per video untuk UI; pembacaan `ai_settings` tidak lagi menulis ke DB (mencegah lock SQLite saat job latar berjalan).

**Acceptance criteria**

- [x] Kandidat selalu berada di dalam durasi video & target (toleransi), batas = batas segmen, transcript server-side.
- [x] Score 0–100 konsisten dengan rubrik prompt (clamp di server).
- [x] Transkrip panjang diproses per jendela ±90 dtk (tidak ada request yang membawa seluruh transkrip).
- [x] Output AI invalid ditangani (repair 1x, partial failure tidak menjatuhkan job, kandidat lama aman saat gagal total).
- [x] Provider mati/API key kosong/model kosong → error jelas sebelum job dibuat.
- [x] Cancel menghentikan deteksi tanpa menyimpan kandidat parsial.
- [x] Test otomatis: 22 test baru (total 81 pytest), `tsc --noEmit` dan `next build` hijau.
- [x] Smoke test live: upload video bersuara → transkripsi `tiny` (5 segmen, 27 dtk) → deteksi via provider 9Router-compatible (mock server OpenAI-compatible di 127.0.0.1:20129 dengan API key) → job `completed`, kandidat tersimpan (skor 82, 0.0–16.0 dtk), halaman `/ai-clip-detection` ter-render.

**Catatan / batasan**

- Ollama tidak terpasang di mesin pengembangan saat implementasi; jalur Ollama diuji lewat unit test payload (`format=json`, timeout) dan provider 9Router diuji live memakai mock OpenAI-compatible. 9Router asli di mesin ini memerlukan API key yang tidak tersedia untuk pengujian.
- Kualitas kandidat sangat bergantung pada model LLM yang dipilih; UI menampilkan skor sebagai estimasi kualitas internal, bukan jaminan viral.
- `max_concurrent_imports` di konfigurasi belum ditegakkan sebagai pembatas antrean (masih backlog).
- Belum ada edit kandidat manual / pembuatan objek `clips` — menjadi tugas PHASE 5 (Clip Editor).

---

## PHASE 5 — Clip Editor + Subtitle + Smart Crop `[x]`

**Deliverable**

- [x] Clip draft dari kandidat AI (`POST /api/clips/from-candidate/{id}`, idempoten) atau manual (`POST /api/clips`), caption otomatis dari transkrip video.
- [x] Edit judul, `start_time`, `end_time`, durasi real-time, validasi `0 ≤ start < end ≤ durasi video` dan durasi minimal 1 dtk; tersimpan di `clips`.
- [x] Caption editor (`/api/clips/{id}/captions` PUT + `resync`): teks + waktu, tambah/hapus/urutkan, ambil waktu dari playhead, validasi overlap/urutan/rentang, flag `edited`; **trim menggeser & memotong caption otomatis** (editan dipertahankan), generate ulang hanya lewat tombol resync.
- [x] Style subtitle tersimpan di `clips.caption_style`: font (Arial, Impact, Segoe UI, Verdana, Tahoma, Georgia, Trebuchet MS), ukuran 24–120, bold, uppercase, warna teks/outline/background (hex `#RRGGBB`), tebal outline 0–10, opacity background 0–0.85, posisi atas/tengah/bawah, margin vertikal 3–30%.
- [x] Preview di `/clip-editor`: video asli dipotong sesuai rasio (`9:16` / `1:1` / `16:9`) dan rencana crop, overlay subtitle HTML dengan style live (sebelum disimpan), pemutaran terbatas rentang klip + loop, slider posisi.
- [x] Smart Crop OpenCV: sampling frame via FFmpeg (maks. `CROP_MAX_FRAMES=120`, fps adaptif, scale ≤960 px), detektor **YuNet ONNX jika `data/models/face_detection_yunet.onnx` ada → fallback Haar cascade** bawaan OpenCV, pilih wajah terbesar/stabil, smoothing moving average 5 + interpolasi fokus, clamp ke batas frame, **fallback center crop** bila tanpa wajah/gagal; hasil `crop_data` (geometri + keyframe) disimpan ke `clips.crop_data`.
- [x] Ganti rasio → rencana crop lama dihapus, mode kembali `center`; mode `face` ditolak `409 CROP_NOT_ANALYZED` bila analisis tidak menemukan wajah.
- [x] Dependency `opencv-python-headless==4.11.0.86` (dipin; OpenCV 5.x menghapus `CascadeClassifier`), `setup.ps1` mengunduh model YuNet opsional (switch `-SkipFaceModel`).
- [x] Hapus clip (cascade caption; kandidat AI tetap ada), daftar clip per project/video, deep link `/clip-editor?candidate=<id>` / `?clip=<id>`, tombol **Buka Clip Editor** di halaman AI Clip Detection.

**Acceptance criteria**

- [x] Kandidat → clip draft dengan caption otomatis; klip manual juga bisa.
- [x] Edit start/end tervalidasi, durasi tampil real-time dan tersimpan; trim menggeser/memotong caption dan mempertahankan `edited`.
- [x] Caption dapat diedit tanpa merusak caption lain; data invalid ditolak tanpa mengubah data lama; resync mengembalikan caption otomatis.
- [x] Style subtitle tersimpan dan terlihat di preview (overlay HTML).
- [x] Preview menampilkan crop sesuai rasio + subtitle aktif mengikuti waktu; auto-pause/loop di akhir klip.
- [x] Smart crop: tidak ada wajah / gagal → fallback center dengan `fallback_reason`; ketiga rasio bekerja; ganti rasio menginvalidasi rencana crop lama.
- [x] Test otomatis: 26 test baru (total 107 pytest), `tsc --noEmit` dan `next build` hijau.
- [x] Smoke test live: upload video bersuara → transkripsi `tiny` → `POST /api/clips` (9 caption otomatis, 20 dtk) → PATCH style (Impact 72px `#00FF00`, posisi top) → trim 2–18 dtk (caption 9 → 8 bergeser) → `crop/analyze` memakai **detektor YuNet** (32 frame, tanpa wajah → fallback center) → halaman `/clip-editor` ter-render.

**Catatan / batasan**

- Akurasi face tracking nyata belum diuji dengan video berisi wajah asli di mesin ini (video uji FFmpeg `testsrc` tidak memiliki wajah); jalur fallback center, pemilihan wajah, smoothing, dan pemuatan YuNet/Haar diuji lewat unit test + smoke analisis nyata. Verifikasi visual dengan wajah asli disarankan sebelum PHASE 6.
- Preview crop di browser memakai perhitungan geometri yang dicerminkan di `apps/web/lib/crop.ts` (harus selaras dengan `app/smart_crop/geometry.py`); hasil render final tetap ditentukan backend pada PHASE 6.
- Klip belum dirender menjadi file video (PHASE 6). Timeline visual berbasis slider + daftar segmen, bukan multi-track.
- Menambah/mengubah rasio tidak otomatis menganalisis ulang crop (pengguna menekan tombol analisis).

---

## PHASE 6 — Rendering `[x]`

**Deliverable**

- [x] `app/rendering/`: `presets.py` (tiktok 1080×1920, square 1080×1080, landscape 1920×1080; preset wajib cocok dengan rasio clip), `ass.py` (subtitle ASS dari caption + `caption_style`, PlayRes = resolusi output, warna/alpha/posisi/box background), `crop_expr.py` (simplifikasi keyframe RDP + ekspresi `crop=w:h:x='…':y='…'` beranimasi), `builder.py` (argumen FFmpeg list, tanpa shell), `runner.py` (progress, cancel, timeout, verifikasi FFprobe, pindah ke `output/`), `queue.py` (`RenderQueue` 1 worker + posisi antrean), `repo.py`, `service.py`, `app/api/rendering.py`.
- [x] Filter graph: trim (`-ss`/`-t`) → crop (animasi keyframe atau center) → `scale=W:H:flags=lanczos` → `subtitles=captions.ass` (libass) → `libx264` CRF 20 preset `veryfast`, `yuv420p`, AAC 192k 48 kHz stereo, `+faststart`; video tanpa audio memakai `anullsrc` agar tetap punya track audio.
- [x] Progress nyata dari `-progress pipe:1` (`out_time_us`), cancel (terminate → kill, hapus file parsial), timeout `RENDER_TIMEOUT_SECONDS`.
- [x] Verifikasi output via FFprobe (resolusi = preset, stream video+audio, durasi ±0,75 dtk, ukuran > 0) sebelum status `completed`.
- [x] Nama file dari pengguna: disanitasi, dipaksa `.mp4`, default `{slug-judul}-{preset}.mp4`, kolisi → `nama-2.mp4`, `nama-3.mp4`, disimpan di `output/`.
- [x] Batch (maks. `RENDER_MAX_BATCH=20`, validasi semua item dulu, `batch_id`), tolak clip duplikat/aktif (`409 RENDER_ALREADY_ACTIVE`), antrean berurutan.
- [x] Riwayat `render_jobs` (kolom baru via migrasi ringan: `batch_id`, `error_code`, `message`) + `render_outputs`; recovery startup menandai job terputus `failed` (`ENGINE_RESTARTED`).
- [x] API: presets, render clip, batch, list/detail job, cancel, hapus riwayat (file tetap), hapus output (file hilang), stream output (Range) & download; token query media diperluas ke endpoint output.
- [x] UI: halaman `/render-queue` (ringkasan status, daftar job + progress + cancel, putar modal, unduh, salin path, render ulang, hapus riwayat/output, **Render Semua Clip Project**); Clip Editor: tombol **Render Clip** (modal preset terkunci + nama file) dan checkbox + **Render Terpilih (N)**; peringatan bila ada perubahan editor belum disimpan.

**Acceptance criteria**

- [x] Render satu clip → MP4 H.264/AAC 1080×1920 di `output/`; diuji otomatis (pytest, video uji 1,2 dtk) dan live smoke (11,85 dtk → file 777 KB, 1080×1920, h264 yuv420p, aac 48 kHz stereo, durasi 11,84 dtk, progress tengah render teramati 46,1%).
- [x] Subtitle terbakar: file ASS valid (PlayRes, alignment, warna/alpha, box background, escape teks, uppercase, Bold) + dipakai FFmpeg/libass pada render nyata tanpa error.
- [x] Smart crop: rencana `face` beranimasi (keyframe bergerak) dan center crop keduanya dirender; clip tanpa `crop_data` memakai center.
- [x] Batch berurutan dengan progress per job; cancel job `pending` → `cancelled` tanpa output; cancel job `processing` (unit test fake process) menghentikan proses; timeout & kegagalan FFmpeg/verifikasi terstruktur.
- [x] Nama file traversal `../../evil.mp4` tersimpan aman sebagai `output/evil.mp4`; render ulang nama sama → `Hasil Uji-2.mp4`.
- [x] Riwayat persisten; hapus riwayat tidak menghapus file; hapus output menghapus file; job terputus ditandai gagal saat startup.
- [x] Test otomatis: 25 test baru (total 132 pytest), `tsc --noEmit` dan `next build` hijau.

**Catatan / batasan**

- Target performa < ±2 menit untuk video 30 dtk 1080×1920 di CPU belum diukur; pengukuran nyata: video 11,85 dtk (640×360 → 1080×1920, preset veryfast) selesai dalam hitungan detik pada mesin ini.
- Kesesuaian visual subtitle/crop di video akhir belum diverifikasi dengan menonton langsung; verifikasi dilakukan via file ASS + ffprobe + render nyata tanpa error. Disarankan cek satu hasil render secara manual.
- Urutan render satu per satu (tidak paralel) untuk menjaga CPU; "buka folder output" diganti tombol **Salin Path** (browser tidak bisa membuka Explorer).
- Tidak ada track audio terpisah/watermark/multi-segmen; backlog lanjutan ada di bawah.

---

## PHASE 7 — Polish & Reliability `[x]`

**Deliverable**

- [x] **Realtime**: WebSocket client (`apps/web/lib/ws.ts`, auto-reconnect 1→15 dtk, status di store & sidebar), event `job.created/updated` → store + refresh instan Render Queue (polling fallback), toast global (`stores/toast-store.ts`, `<Toaster/>`), notifikasi browser + beep untuk job latar selesai (toggle di Application Settings).
- [x] **Storage & Model Manager**: `GET /api/storage/summary` (ukuran folder + disk), `POST /api/storage/cleanup` (dry-run; hapus work/render, crops, work/thumbnail/upload yatim; `output/` aman), `GET /api/models/whisper`, `POST /api/models/whisper/{model}/download` (job `model_download` + progres ukuran), `DELETE /api/models/whisper/{model}` (`409 MODEL_IN_USE` bila termuat).
- [x] **Import reliability**: `core/disk.py` + guard ruang disk pada upload/URL/yt-dlp/render/model (`DISK_RESERVE_MB`), `MAX_CONCURRENT_IMPORTS` (default 2, `409 IMPORT_BUSY`), deteksi duplikat checksum SHA-256 → `DUPLICATE_VIDEO` + dialog konfirmasi "Tetap impor?" (`allow_duplicate=true`).
- [x] **Alembic**: `alembic.ini`, `alembic/env.py`, `0001_baseline` (11 tabel) + `0002_clip_fill_mode`; DB lama tanpa `alembic_version` di-stamp baseline lalu upgrade; `init_db` menjalankan `upgrade head` (migrasi ringan lama dihapus).
- [x] **Backup & Restore**: `POST /api/storage/backup` (SQLite online backup → zip + manifest, retensi `BACKUP_KEEP`), list, delete, `POST /api/storage/backups/{name}/restore` (validasi zip tanpa path traversal, tolak bila job aktif/model termuat, backup `pre-restore-*.zip`, `dispose_db` → replace → `upgrade head`); UI di Application Settings.
- [x] **Keamanan**: `POST /api/security/rotate-token` (file ditulis atomik + ACL `icacls`), `secure_secret_file` untuk token/Fernet/backup, `GET /api/logs/tail` dengan redaksi token/API key, uvicorn `--no-access-log`, header `X-Frame-Options`/CSP di engine + header keamanan & `poweredByHeader:false` di Next; `Sec-Fetch-Site` tidak lagi memblokir fetch sah `localhost:3000 → 127.0.0.1:8787` (proteksi via Origin allowlist + token) — bug nyata ditemukan oleh E2E.
- [x] **Kualitas visual**: `clips.fill_mode` (`crop`/`blur`) + filter blur-fill FFmpeg (split/boxblur/overlay) + preview blur di editor; toggle **Safe area** 9:16 (preferensi `show_safe_area`); `pick_face` mengabaikan wajah < 4% frame; ambang YuNet `FACE_SCORE_THRESHOLD`.
- [x] **QA**: `ruff` (`local-engine/ruff.toml`, seluruh temuan diperbaiki), ESLint 9 + `eslint-config-next` (`apps/web/eslint.config.mjs`, 0 error), `scripts/lint.ps1`, `scripts/e2e.ps1`, server E2E terisolasi `.e2e/` (`scripts/e2e-server.ps1`), Playwright (`apps/web/playwright.config.ts`, `e2e/smoke.spec.ts`), GitHub Actions `ci.yml` + `e2e.yml` (workflow_dispatch).
- [x] Dashboard memperbaiki race token: data dimuat setelah token tersedia (tidak ada lagi error "Session token tidak valid" palsu saat halaman pertama dibuka).

**Acceptance criteria**

- [x] 149 test backend lulus (17 test baru PHASE 7), `ruff` bersih, ESLint 0 error, `tsc --noEmit` lulus, `next build` sukses.
- [x] Playwright E2E lulus lokal: 6 test (dashboard + realtime, buat project, import video + metadata, AI Settings, Clip Editor caption → safe area → Render Clip → Render Queue selesai + Putar, Application Settings storage/backup/log) dalam ±35 dtk.
- [x] Render mode `blur` menghasilkan 1080×1920 nyata via FFmpeg; mode `crop` tidak berubah.
- [x] Backup/restore roundtrip mengembalikan data; restore ditolak saat job aktif; arsip rusak ditolak `INVALID_BACKUP`.
- [x] Rotasi token: token lama 403, token baru 200, file & state engine terbarui.
- [x] Alembic: DB baru → 11 tabel + versi `0002_clip_fill_mode`; DB lama → stamp baseline + upgrade, data lama utuh.
- [x] Duplikat video: unggahan kedua `DUPLICATE_VIDEO`, dengan `allow_duplicate=true` berhasil; `IMPORT_BUSY` dan `INSUFFICIENT_DISK_SPACE` terverifikasi.
- [x] Workflow CI belum dijalankan di GitHub pada sesi ini (file ditambahkan; verifikasi pertama terjadi saat push memicu Actions).

**Catatan / batasan**

- Uji wajah asli belum dilakukan otomatis (tidak ada aset wajah berlisensi di repo); checklist manual: impor video berwajah → Smart Crop → periksa ringkasan "Wajah terdeteksi" & preview → render → tonton hasil. Test opsional dapat ditambah dengan menaruh `local-engine/tests/assets/face_sample.jpg` (belum dibuat).
- E2E memakai `next dev` (bukan build produksi) agar cepat; build produksi diverifikasi terpisah lewat `next build` di CI.
- Workflow `e2e.yml` dijalankan manual (workflow_dispatch) untuk menghemat menit CI.

---

## Backlog Teknis (setelah Phase 7)

- **PHASE 8 — Pro Editor & Smart Captions `[x]`**: word-level timestamps + template highlight/karaoke, timeline waveform + filmstrip + drag trim + snap, split/merge caption, undo/redo, shortcut, export/impor SRT/VTT, draft render 480p + TTL, ETA/kecepatan render, model provider dinamis, fallback provider, auto pipeline transkripsi → deteksi → top clips. Test: 21 test Phase 8 (total 170 pytest) + 6 E2E Playwright.
- **PHASE 9 - Creator Polish `[x]`**: audio polish, overlay headline/watermark/progress bar, multi-variant+720p+pola nama, AI Copy, cover JPG, template manager, zoom timeline, drag caption, auto-save draft. Test: 14 test Phase 9 (total 184 pytest) + 6 E2E.
- **Backlog berikutnya**: GPU encoding (NVENC/QSV/AMF), packaging desktop (Tauri/Electron), speaker diarization, terjemahan subtitle, B-roll, project bundle export/import.
- Auto-reframe multi-wajah + subject tracking; preset encoding GPU (NVENC/QSV) opsional.
- Normalisasi loudness, background music + ducking, B-roll/logo/headline overlay.
- Packaging desktop (Tauri/Electron/MSI) + tray + auto-start engine.
- Project bundle export/import, speaker diarization, terjemahan subtitle.

## PHASE 9 - Creator Polish `[x]`

- Audio: loudnorm -14 LUFS, fade in/out, background music library lokal (upload pengguna) + ducking + loop, validasi `AUDIO_ASSET_MISSING`.
- Overlay: hook headline (ASS terpisah), watermark logo (4 sudut, opacity, lebar %) + brand asset library, progress bar beranimasi.
- Render: multi-variant rasio dalam satu batch, kualitas 720p dengan skala subtitle proporsional, pola nama file (`render_naming_pattern`).
- AI Copy: judul/hook/deskripsi/hashtag/CTA per platform, default bahasa transkrip, fallback provider, repair JSON, simpan di `clips.ai_copy`.
- Cover JPG otomatis per render final + endpoint unduh, ikut terhapus bersama output.
- Editor: template manager (simpan/hapus custom), timeline zoom 1×–6×, drag/resize blok caption (undo), auto-save draft lokal + pulihkan.
- Migrasi `0004_phase9_creator_polish`. Test: 14 test Phase 9 (total 184 pytest) + 6 E2E Playwright (termasuk cek tab Audio/Overlay/AI Copy).

## Definition of Done (setiap phase)

1. Fitur berjalan end-to-end di Windows.
2. Error ditangani dengan pesan jelas + log.
3. Test inti lulus; `scripts\test.ps1` hijau.
4. Dokumentasi diperbarui (README + architecture/roadmap).
5. Tidak ada endpoint shell, tidak ada data dummy untuk fitur inti, tidak ada pengiriman video ke eksternal.
