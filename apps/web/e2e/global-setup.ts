import { spawnSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";

/** Siapkan folder E2E bersih + video uji 2 detik (dengan audio) memakai FFmpeg project. */
export default async function globalSetup() {
  const root = path.resolve(__dirname, "..", "..", "..");
  const e2eDir = path.join(root, ".e2e");
  const ffmpeg = path.join(root, ".tools", "ffmpeg", "bin", "ffmpeg.exe");
  if (!fs.existsSync(ffmpeg)) {
    throw new Error("FFmpeg project tidak ditemukan di .tools/ffmpeg/bin. Jalankan scripts/setup.ps1 terlebih dahulu.");
  }
  // data/output/logs dibersihkan oleh e2e-server.ps1 sebelum SQLite dibuka.
  fs.mkdirSync(path.join(e2eDir, "fixtures"), { recursive: true });
  const sample = path.join(e2eDir, "fixtures", "sample-e2e.mp4");
  const result = spawnSync(
    ffmpeg,
    [
      "-y", "-loglevel", "error",
      "-f", "lavfi", "-i", "testsrc=size=640x360:rate=25:duration=2",
      "-f", "lavfi", "-i", "sine=frequency=440:duration=2",
      "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", sample,
    ],
    { encoding: "utf8" },
  );
  if (result.status !== 0) {
    throw new Error(`Gagal membuat video uji E2E: ${result.stderr}`);
  }
}
