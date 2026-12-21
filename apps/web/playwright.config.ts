import path from "node:path";
import { defineConfig } from "@playwright/test";

const root = path.resolve(__dirname, "..", "..");
const serverScript = path.join(root, "scripts", "e2e-server.ps1");

export default defineConfig({
  testDir: "./e2e",
  globalSetup: "./e2e/global-setup.ts",
  timeout: 180_000,
  expect: { timeout: 25_000 },
  fullyParallel: false,
  workers: 1,
  retries: 0,
  reporter: [["list"]],
  use: {
    baseURL: "http://localhost:3000",
    headless: true,
    trace: "retain-on-failure",
    screenshot: "only-on-failure",
  },
  webServer: [
    {
      command: `powershell -NoProfile -ExecutionPolicy Bypass -File "${serverScript}" -Role engine`,
      url: "http://127.0.0.1:8787/api/health",
      reuseExistingServer: false,
      timeout: 120_000,
      stdout: "pipe",
      stderr: "pipe",
    },
    {
      command: `powershell -NoProfile -ExecutionPolicy Bypass -File "${serverScript}" -Role web`,
      url: "http://localhost:3000",
      reuseExistingServer: false,
      timeout: 240_000,
      stdout: "pipe",
      stderr: "pipe",
    },
  ],
});
