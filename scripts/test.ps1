<#
.SYNOPSIS
  Menjalankan seluruh test PHASE 1 (pytest + TypeScript + Next build opsional).
#>
[CmdletBinding()]
param(
    [switch]$SkipWebBuild
)

$ErrorActionPreference = "Continue"
$Root = Split-Path -Parent $PSScriptRoot
$Python = Join-Path $Root "local-engine\.venv\Scripts\python.exe"
$WebDir = Join-Path $Root "apps\web"
$failed = $false

Write-Host "==> pytest (local-engine)" -ForegroundColor Cyan
& $Python -m pytest (Join-Path $Root "local-engine\tests") -q
if ($LASTEXITCODE -ne 0) { $failed = $true }

Write-Host "==> tsc --noEmit (apps/web)" -ForegroundColor Cyan
Push-Location $WebDir
& npm.cmd run typecheck
if ($LASTEXITCODE -ne 0) { $failed = $true }

if (-not $SkipWebBuild) {
    Write-Host "==> next build (apps/web)" -ForegroundColor Cyan
    $env:NEXT_DIST_DIR = ".next-build"
    & npm.cmd run build
    if ($LASTEXITCODE -ne 0) { $failed = $true }
    Remove-Item Env:\NEXT_DIST_DIR -ErrorAction SilentlyContinue
}
Pop-Location

if ($failed) {
    Write-Host "TEST GAGAL" -ForegroundColor Red
    exit 1
}
Write-Host "SEMUA TEST LULUS" -ForegroundColor Green
exit 0
