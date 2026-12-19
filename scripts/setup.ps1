<#
.SYNOPSIS
  Menyiapkan prasyarat lokal AI Video Clipper tanpa admin dan tanpa mengubah PATH global.

.DESCRIPTION
  - Mengunduh uv  -> .tools\uv\uv.exe
  - Memasang Python 3.12 (managed oleh uv) -> .tools\python
  - Mengunduh FFmpeg/FFprobe static build -> .tools\ffmpeg\bin
  - Membuat virtualenv local-engine\.venv dan memasang dependensi Python
  - Menyiapkan folder data/ output/ logs/
  - Idempoten: komponen yang sudah terpasang dilewati kecuali -Force

.PARAMETER Force
  Unduh ulang / pasang ulang semua komponen.

.PARAMETER SkipPython
  Lewati uv, Python, dan dependensi local-engine.

.PARAMETER SkipFfmpeg
  Lewati unduhan FFmpeg.

.PARAMETER SkipFaceModel
  Lewati unduhan model deteksi wajah YuNet (Smart Crop akan memakai Haar cascade offline).
#>
[CmdletBinding()]
param(
    [switch]$Force,
    [switch]$SkipPython,
    [switch]$SkipFfmpeg,
    [switch]$SkipFaceModel
)

# Catatan: Windows PowerShell 5.1 menganggap stderr dari program native sebagai
# error terminating bila ErrorActionPreference = Stop. Karena itu kita pakai
# "Continue" dan memeriksa $LASTEXITCODE secara eksplisit setelah setiap panggilan.
$ErrorActionPreference = "Continue"
$ProgressPreference = "SilentlyContinue"

$Root = Split-Path -Parent $PSScriptRoot
$Tools = Join-Path $Root ".tools"
$UvExe = Join-Path $Tools "uv\uv.exe"
$PythonDir = Join-Path $Tools "python"
$FfmpegBin = Join-Path $Tools "ffmpeg\bin"
$EngineDir = Join-Path $Root "local-engine"
$VenvDir = Join-Path $EngineDir ".venv"

# Versi yang dipin agar build dapat direproduksi
$UvVersion = "0.9.13"
$PythonVersion = "3.12"
$FfmpegUrl = "https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip"

function Write-Step([string]$Message) {
    Write-Host ""
    Write-Host "==> $Message" -ForegroundColor Cyan
}

function Write-Ok([string]$Message) {
    Write-Host "    [OK] $Message" -ForegroundColor Green
}

function Download([string]$Url, [string]$Destination) {
    Write-Host "    mengunduh $Url"
    & curl.exe -L --fail --retry 3 --retry-delay 2 -sS -o $Destination $Url
    if ($LASTEXITCODE -ne 0) {
        throw "Gagal mengunduh $Url (curl exit code $LASTEXITCODE)"
    }
}

function Invoke-Checked([string]$Exe, [string[]]$Arguments) {
    & $Exe @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "Perintah gagal ($LASTEXITCODE): $Exe $($Arguments -join ' ')"
    }
}

try {
    New-Item -ItemType Directory -Force -Path $Tools -ErrorAction Stop | Out-Null

    # ---------------------------------------------------------------- uv
    if (-not $SkipPython) {
        Write-Step "uv $UvVersion"
        if ($Force -or -not (Test-Path $UvExe)) {
            $zip = Join-Path $Tools "uv.zip"
            $extract = Join-Path $Tools "uv-extract"
            Download "https://github.com/astral-sh/uv/releases/download/$UvVersion/uv-x86_64-pc-windows-msvc.zip" $zip
            if (Test-Path $extract) { Remove-Item -Recurse -Force $extract -ErrorAction Stop }
            Expand-Archive -Path $zip -DestinationPath $extract -Force -ErrorAction Stop
            New-Item -ItemType Directory -Force -Path (Join-Path $Tools "uv") -ErrorAction Stop | Out-Null
            Copy-Item (Join-Path $extract "uv.exe") $UvExe -Force -ErrorAction Stop
            Remove-Item -Recurse -Force $extract, $zip -ErrorAction Stop
        }
        Write-Ok "uv: $(& $UvExe --version)"

        # ------------------------------------------------------------ Python 3.12
        Write-Step "Python $PythonVersion (managed oleh uv)"
        $env:UV_PYTHON_INSTALL_DIR = $PythonDir
        $env:UV_CACHE_DIR = Join-Path $Tools "uv-cache"
        $env:UV_PYTHON_DOWNLOADS = "automatic"

        $python = $null
        $existing = & $UvExe python find $PythonVersion 2>$null
        if ($LASTEXITCODE -eq 0 -and $existing) {
            $python = ([string]($existing | Select-Object -First 1)).Trim()
        }
        if ($Force -or -not $python -or -not (Test-Path $python)) {
            Write-Host "    memasang Python $PythonVersion..."
            Invoke-Checked $UvExe @("python", "install", $PythonVersion, "--install-dir", $PythonDir)
            $found = & $UvExe python find $PythonVersion
            if ($LASTEXITCODE -ne 0 -or -not $found) { throw "Python $PythonVersion tidak ditemukan setelah instalasi" }
            $python = ([string]($found | Select-Object -First 1)).Trim()
        }
        if (-not (Test-Path $python)) { throw "Python $PythonVersion tidak ditemukan di $python" }
        $pyVersion = (& $python --version 2>&1 | Out-String).Trim()
        Write-Ok "$pyVersion ($python)"

        # ------------------------------------------------------------ venv + deps
        Write-Step "Virtualenv local-engine\.venv"
        Set-Location -Path $EngineDir -ErrorAction Stop
        if ($Force -and (Test-Path $VenvDir)) { Remove-Item -Recurse -Force $VenvDir -ErrorAction Stop }
        if (-not (Test-Path (Join-Path $VenvDir "Scripts\python.exe"))) {
            Invoke-Checked $UvExe @("venv", $VenvDir, "--python", $python)
            if ($LASTEXITCODE -ne 0) { throw "uv venv gagal" }
        }
        Write-Step "Dependensi Python (local-engine\requirements.txt)"
        Invoke-Checked $UvExe @("pip", "install", "--python", (Join-Path $VenvDir "Scripts\python.exe"), "-r", (Join-Path $EngineDir "requirements.txt"))
        Write-Ok "dependensi Python terpasang"
    }

    # ---------------------------------------------------------------- FFmpeg
    if (-not $SkipFfmpeg) {
        Write-Step "FFmpeg static build"
        $ffmpeg = Join-Path $FfmpegBin "ffmpeg.exe"
        $ffprobe = Join-Path $FfmpegBin "ffprobe.exe"
        if ($Force -or -not ((Test-Path $ffmpeg) -and (Test-Path $ffprobe))) {
            $zip = Join-Path $Tools "ffmpeg.zip"
            $extract = Join-Path $Tools "ffmpeg-extract"
            Download $FfmpegUrl $zip
            if (Test-Path $extract) { Remove-Item -Recurse -Force $extract -ErrorAction Stop }
            Write-Host "    mengekstrak FFmpeg..."
            Expand-Archive -Path $zip -DestinationPath $extract -Force -ErrorAction Stop
            $binDir = Get-ChildItem -Path $extract -Recurse -Directory -Filter "bin" | Select-Object -First 1
            if (-not $binDir) { throw "Struktur arsip FFmpeg tidak dikenali" }
            New-Item -ItemType Directory -Force -Path $FfmpegBin -ErrorAction Stop | Out-Null
            Copy-Item (Join-Path $binDir.FullName "ffmpeg.exe") $ffmpeg -Force -ErrorAction Stop
            Copy-Item (Join-Path $binDir.FullName "ffprobe.exe") $ffprobe -Force -ErrorAction Stop
            Remove-Item -Recurse -Force $extract, $zip -ErrorAction Stop
        }
        $ver = (& $ffmpeg -version 2>&1 | Select-Object -First 1)
        Write-Ok "$ver"
    }

    # ---------------------------------------------------------------- model YuNet (opsional)
    if (-not $SkipFaceModel) {
        Write-Step "Model deteksi wajah YuNet (opsional, untuk Smart Crop)"
        $faceModelDir = Join-Path $Root "data\models"
        $faceModel = Join-Path $faceModelDir "face_detection_yunet.onnx"
        New-Item -ItemType Directory -Force -Path $faceModelDir -ErrorAction Stop | Out-Null
        if ($Force -or -not (Test-Path $faceModel) -or ((Get-Item $faceModel).Length -lt 100000)) {
            & curl.exe -L --fail --retry 2 -sS -m 60 -o $faceModel "https://github.com/opencv/opencv_zoo/raw/main/models/face_detection_yunet/face_detection_yunet_2023mar.onnx"
            if ($LASTEXITCODE -ne 0 -or -not (Test-Path $faceModel) -or ((Get-Item $faceModel).Length -lt 100000)) {
                if (Test-Path $faceModel) { Remove-Item $faceModel -Force -ErrorAction SilentlyContinue }
                Write-Host "    [WARN] Model YuNet gagal diunduh. Smart Crop tetap berjalan memakai Haar cascade bawaan OpenCV." -ForegroundColor Yellow
            } else {
                Write-Ok "face_detection_yunet.onnx ($([math]::Round((Get-Item $faceModel).Length / 1KB)) KB)"
            }
        } else {
            Write-Ok "model YuNet sudah ada ($([math]::Round((Get-Item $faceModel).Length / 1KB)) KB)"
        }
    }

    # ---------------------------------------------------------------- folder data
    Write-Step "Folder data"
    foreach ($dir in @("data", "data\uploads", "data\work", "data\thumbnails", "output", "logs")) {
        New-Item -ItemType Directory -Force -Path (Join-Path $Root $dir) -ErrorAction Stop | Out-Null
    }
    Write-Ok "data/, output/, logs/ siap"

    Write-Host ""
    Write-Host "Setup selesai. Jalankan aplikasi dengan:  powershell -ExecutionPolicy Bypass -File scripts\dev.ps1" -ForegroundColor Green
    exit 0
}
catch {
    Write-Host ""
    Write-Host "SETUP GAGAL: $($_.Exception.Message)" -ForegroundColor Red
    exit 1
}
