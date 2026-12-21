<#
.SYNOPSIS
  Menjalankan E2E Playwright (dashboard -> project -> import -> clip + caption -> render -> render queue).
  Membutuhkan: scripts\setup.ps1 sudah dijalankan, node_modules + browser Chromium Playwright terpasang,
  serta port 3000 dan 8787 bebas (tutup dev server yang sedang berjalan).
#>
$ErrorActionPreference = "Continue"
$Root = Split-Path -Parent $PSScriptRoot
$WebDir = Join-Path $Root "apps\web"

Push-Location $WebDir
try {
    if (-not (Test-Path (Join-Path $WebDir "node_modules\@playwright\test"))) {
        & npm.cmd install --no-audit --no-fund
    }
    if (-not (Test-Path (Join-Path $env:LOCALAPPDATA "ms-playwright"))) {
        Write-Host "Memasang browser Chromium untuk Playwright..." -ForegroundColor Yellow
        & npx.cmd playwright install chromium
    }
    & npx.cmd playwright test
    $code = $LASTEXITCODE
}
finally {
    Pop-Location
}
exit $code
