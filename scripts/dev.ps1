<#
.SYNOPSIS
  Menjalankan Local Engine (FastAPI) dan Frontend (Next.js) sekaligus.

.DESCRIPTION
  - Engine  : http://127.0.0.1:8787  (hanya bind ke loopback)
  - Web     : http://localhost:3000
  Jika prasyarat belum ada, jalankan dulu: scripts\setup.ps1

.PARAMETER NoWeb
  Hanya jalankan Local Engine.

.PARAMETER NoEngine
  Hanya jalankan frontend.
#>
[CmdletBinding()]
param(
    [switch]$NoWeb,
    [switch]$NoEngine
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$EngineDir = Join-Path $Root "local-engine"
$WebDir = Join-Path $Root "apps\web"
$Python = Join-Path $EngineDir ".venv\Scripts\python.exe"
$Uv = Join-Path $Root ".tools\uv\uv.exe"

function Fail([string]$Message) {
    Write-Host $Message -ForegroundColor Red
    exit 1
}

if (-not $NoEngine) {
    if (-not (Test-Path $Python)) {
        Fail "Virtualenv belum ada. Jalankan dulu: powershell -ExecutionPolicy Bypass -File scripts\setup.ps1"
    }
}

if (-not $NoWeb) {
    if (-not (Test-Path (Join-Path $WebDir "node_modules"))) {
        Write-Host "node_modules belum ada, menjalankan npm install..." -ForegroundColor Yellow
        $env:Path = "C:\laragon\bin\nodejs\node-v24;" + $env:Path
        Push-Location $WebDir
        & npm.cmd install --no-audit --no-fund
        $code = $LASTEXITCODE
        Pop-Location
        if ($code -ne 0) { Fail "npm install gagal." }
    }
}

# Pastikan folder runtime ada
foreach ($dir in @("data", "data\uploads", "data\work", "data\thumbnails", "output", "logs")) {
    New-Item -ItemType Directory -Force -Path (Join-Path $Root $dir) | Out-Null
}

if (-not $NoEngine) {
    Write-Host "Menjalankan Local Engine di http://127.0.0.1:8787 ..." -ForegroundColor Cyan
    Start-Process -FilePath "powershell.exe" `
        -WorkingDirectory $EngineDir `
        -ArgumentList @("-NoExit", "-Command", "`$Host.UI.RawUI.WindowTitle='AI Clipper - Local Engine'; & '$Python' -m uvicorn app.main:app --host 127.0.0.1 --port 8787 --no-access-log")
}

if (-not $NoWeb) {
    if (-not $NoEngine) { Start-Sleep -Seconds 2 }
    Write-Host "Menjalankan Frontend di http://localhost:3000 ..." -ForegroundColor Cyan
    Start-Process -FilePath "powershell.exe" `
        -WorkingDirectory $WebDir `
        -ArgumentList @("-NoExit", "-Command", "`$Host.UI.RawUI.WindowTitle='AI Clipper - Web'; npm.cmd run dev")
}

Write-Host ""
Write-Host "Buka http://localhost:3000" -ForegroundColor Green
Write-Host "Hentikan dengan menutup kedua jendela yang terbuka (Ctrl+C di masing-masing)."
