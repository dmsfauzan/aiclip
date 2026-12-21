<#
.SYNOPSIS
  Menjalankan lint backend (ruff) dan frontend (ESLint).
#>
$ErrorActionPreference = "Continue"
$Root = Split-Path -Parent $PSScriptRoot
$Ruff = Join-Path $Root "local-engine\.venv\Scripts\ruff.exe"
$failed = $false

if (-not (Test-Path $Ruff)) {
    Write-Host "ruff belum terpasang. Jalankan scripts\setup.ps1 terlebih dahulu." -ForegroundColor Red
    exit 1
}

Write-Host "==> ruff (local-engine)" -ForegroundColor Cyan
Push-Location (Join-Path $Root "local-engine")
& $Ruff check app tests alembic
if ($LASTEXITCODE -ne 0) { $failed = $true }
Pop-Location

Write-Host "==> eslint (apps/web)" -ForegroundColor Cyan
Push-Location (Join-Path $Root "apps\web")
& npx.cmd eslint .
if ($LASTEXITCODE -ne 0) { $failed = $true }
Pop-Location

if ($failed) { Write-Host "LINT GAGAL" -ForegroundColor Red; exit 1 }
Write-Host "LINT LULUS" -ForegroundColor Green
exit 0
