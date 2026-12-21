<#
.SYNOPSIS
  Menjalankan server terisolasi untuk E2E Playwright (data di folder .e2e, bukan data pengguna).

.PARAMETER Role
  engine = Local Engine di 127.0.0.1:8787 ; web = Next.js dev di localhost:3000
#>
param(
    [Parameter(Mandatory = $true)]
    [ValidateSet("engine", "web")]
    [string]$Role
)

$ErrorActionPreference = "Continue"
$Root = Split-Path -Parent $PSScriptRoot
$E2E = Join-Path $Root ".e2e"
$env:ENGINE_TOKEN = "e2e-token-0123456789abcdef0123456789abcdef"
$env:NEXT_TELEMETRY_DISABLED = "1"

if ($Role -eq "engine") {
    $env:DATA_DIR = Join-Path $E2E "data"
    $env:OUTPUT_DIR = Join-Path $E2E "output"
    $env:LOGS_DIR = Join-Path $E2E "logs"
    # Bersihkan sebelum engine membuka SQLite (Playwright memulai webServer setelah engine).
    foreach ($dir in @($env:DATA_DIR, $env:OUTPUT_DIR, $env:LOGS_DIR)) {
        if (Test-Path $dir) { Remove-Item -Recurse -Force -ErrorAction SilentlyContinue $dir }
        New-Item -ItemType Directory -Force -Path $dir | Out-Null
    }
    Set-Location (Join-Path $Root "local-engine")
    & ".\.venv\Scripts\python.exe" -m uvicorn app.main:app --host 127.0.0.1 --port 8787 --no-access-log
}
else {
    Set-Location (Join-Path $Root "apps\web")
    & npm.cmd run dev
}
