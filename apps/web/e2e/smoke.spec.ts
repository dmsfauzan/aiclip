import fs from "node:fs";
import path from "node:path";
import { expect, test } from "@playwright/test";

const ENGINE = "http://127.0.0.1:8787";
const TOKEN = "e2e-token-0123456789abcdef0123456789abcdef";
const headers = { "X-Engine-Token": TOKEN, "Origin": "http://localhost:3000" };
const root = path.resolve(__dirname, "..", "..", "..");
const sample = path.join(root, ".e2e", "fixtures", "sample-e2e.mp4");
const outputFile = path.join(root, ".e2e", "output", "e2e-hasil.mp4");

test.describe.configure({ mode: "serial" });

test("dashboard memuat status engine & realtime", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByRole("heading", { name: /Good morning, creator/i })).toBeVisible();
  await expect(page.getByText("Connected").first()).toBeVisible({ timeout: 30_000 });
  await expect(page.locator("aside").getByText("Local-first processing", { exact: false })).toBeVisible();
});

test("membuat project dari UI", async ({ page }) => {
  await page.goto("/projects");
  await page.getByPlaceholder("Nama project").fill("E2E Project");
  await page.getByRole("button", { name: "Buat Project" }).click();
  await expect(page.getByText("Project berhasil dibuat dan disimpan ke SQLite.")).toBeVisible();
  await expect(page.getByRole("heading", { name: "E2E Project" })).toBeVisible();
});

test("import video dari komputer & metadata tampil", async ({ page }) => {
  await page.goto("/import-video");
  await expect(page.getByRole("heading", { name: "Import Video" })).toBeVisible();
  // Tunggu daftar project termuat dan project tujuan terpilih otomatis
  await expect(page.locator("#project")).not.toHaveValue("", { timeout: 30_000 });
  await page.locator('input[type="file"]').setInputFiles(sample);
  await expect(page.getByText("Video berhasil diimpor dan diproses.")).toBeVisible({ timeout: 60_000 });
  await expect(page.getByText("sample-e2e.mp4").first()).toBeVisible();
  await expect(page.getByText("640×360").first()).toBeVisible();
  await expect(page.getByText("WAV siap").first()).toBeVisible();
});

test("ai settings page terbuka", async ({ page }) => {
  await page.goto("/ai-settings");
  await expect(page.getByText("Local LLM (Ollama)")).toBeVisible();
});

test("clip editor: caption, safe area, render clip -> render queue selesai", async ({ page, request }) => {
  const projectsResponse = await request.get(`${ENGINE}/api/projects`, { headers });
  expect(projectsResponse.ok()).toBeTruthy();
  const projects = await projectsResponse.json();
  const project = projects.items.find((item: { name: string }) => item.name === "E2E Project");
  expect(project).toBeTruthy();
  const videosResponse = await request.get(`${ENGINE}/api/projects/${project.id}/videos`, { headers });
  const videos = await videosResponse.json();
  const video = videos.items[0];
  expect(video).toBeTruthy();

  const createdResponse = await request.post(`${ENGINE}/api/clips`, {
    headers,
    data: { source_video_id: video.id, title: "E2E Clip", start_time: 0, end_time: 1.8 },
  });
  expect(createdResponse.ok()).toBeTruthy();
  const clip = await createdResponse.json();

  await page.goto(`/clip-editor?clip=${clip.id}`);
  await expect(page.locator("#clipTitle")).toHaveValue("E2E Clip", { timeout: 30_000 });

  // Tambah caption manual lalu simpan
  await page.getByRole("button", { name: "Subtitle", exact: true }).click();
  await page.getByRole("button", { name: /Tambah di playhead/ }).click();
  const textarea = page.getByPlaceholder("Teks caption...");
  await expect(textarea).toBeVisible();
  await textarea.fill("Halo dari E2E");
  await page.getByRole("button", { name: "Simpan Caption" }).click();
  await expect(page.getByText("Caption tersimpan.")).toBeVisible();

  // Tab PHASE 9 tersedia: Audio, Overlay, AI Copy
  await page.getByRole("button", { name: "Audio", exact: true }).click();
  await expect(page.getByText("Background music")).toBeVisible();
  await page.getByRole("button", { name: "Overlay", exact: true }).click();
  await expect(page.getByText("Hook headline")).toBeVisible();
  await page.getByRole("button", { name: "AI Copy", exact: true }).click();
  await expect(page.getByRole("button", { name: /Generate AI Copy/ })).toBeVisible();

  // Kembali ke Trim & Rasio, aktifkan safe area, lalu render
  await page.getByRole("button", { name: /Trim & Rasio/ }).click();
  await page.getByRole("button", { name: "Safe area" }).click();
  await expect(page.getByText("Tampilan frame")).toBeVisible();
  await page.getByRole("button", { name: "Render Clip", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Render Clip" })).toBeVisible();
  await page.locator("#renderFilename").fill("e2e-hasil");
  await page.getByRole("button", { name: "Mulai Render" }).click();
  await expect(page.getByText(/render diantrekan/i)).toBeVisible();
  await page.getByRole("link", { name: "Buka Render Queue" }).click();
  await expect(page).toHaveURL(/\/render-queue/);
  await expect(page.getByText("E2E Clip").first()).toBeVisible({ timeout: 20_000 });
  await expect(page.getByText("Selesai").first()).toBeVisible({ timeout: 120_000 });
  await expect(page.getByRole("button", { name: "Putar" }).first()).toBeVisible();
  await expect.poll(() => fs.existsSync(outputFile), { timeout: 15_000 }).toBe(true);
  await page.getByRole("button", { name: "Putar" }).first().click();
  await expect(page.locator("video").first()).toBeVisible();
});

test("application settings: storage, backup, log", async ({ page }) => {
  await page.goto("/settings");
  await expect(page.getByRole("heading", { name: "Storage & Model Manager" })).toBeVisible();
  await expect(page.getByText(/Disk C:/)).toBeVisible({ timeout: 30_000 });
  await expect(page.getByRole("heading", { name: "Backup & Restore Database" })).toBeVisible();
  await page.getByRole("button", { name: "Buat Backup" }).click();
  await expect(page.getByText(/Backup dibuat:/)).toBeVisible();
  await expect(page.locator("li").filter({ hasText: "aiclip-backup-" }).first()).toBeVisible();
  await page.getByRole("button", { name: "Muat Log" }).click();
  await expect(page.locator("pre")).toContainText("Local Engine");
  await expect(page.getByRole("heading", { name: "Notifikasi" })).toBeVisible();
  await expect(page.getByRole("button", { name: "Rotasi Session Token" })).toBeVisible();
});
