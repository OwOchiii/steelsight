# ============================================================================
# SteelSight-AI v3 — Build app desktop thanh .exe (PyInstaller onedir).
# Chay sau khi da setup.bat (can .venv). Ket qua: dist\SteelSightAI\SteelSightAI.exe
# ============================================================================
$ErrorActionPreference = "Stop"
$ROOT = Split-Path -Parent $MyInvocation.MyCommand.Path
$VPY  = Join-Path $ROOT ".venv\Scripts\python.exe"

if (-not (Test-Path $VPY)) { Write-Host "[LOI] Chua co .venv - chay setup.bat truoc." -ForegroundColor Red; exit 1 }

Write-Host "=== Build .exe (PyInstaller, vai phut)... ===" -ForegroundColor Cyan
& $VPY -m PyInstaller --noconfirm --clean (Join-Path $ROOT "steelsight.spec")
if ($LASTEXITCODE -ne 0) { Write-Host "[LOI] Build that bai." -ForegroundColor Red; exit 1 }

$dist = Join-Path $ROOT "dist\SteelSightAI"

# Dat data/ va models/ CANH exe (ghi duoc; KHONG dong goi trong bundle).
Write-Host "=== Sao chep models/ + data/ canh exe ===" -ForegroundColor Cyan
New-Item -ItemType Directory -Force (Join-Path $dist "models") | Out-Null
New-Item -ItemType Directory -Force (Join-Path $dist "data") | Out-Null
New-Item -ItemType Directory -Force (Join-Path $dist "data\evidence") | Out-Null

# Model: copy .pt/.onnx (KHONG copy .engine - build rieng tung GPU o lan chay dau).
Get-ChildItem (Join-Path $ROOT "models") -Filter *.pt | Copy-Item -Destination (Join-Path $dist "models") -Force
Get-ChildItem (Join-Path $ROOT "models") -Filter *.onnx -ErrorAction SilentlyContinue | Copy-Item -Destination (Join-Path $dist "models") -Force

# Cau hinh mac dinh (KHONG copy users.db / violations.db - moi may tu tao).
Copy-Item (Join-Path $ROOT "data\cameras.json") (Join-Path $dist "data") -Force -ErrorAction SilentlyContinue
Copy-Item (Join-Path $ROOT "data\settings.json") (Join-Path $dist "data") -Force -ErrorAction SilentlyContinue

Write-Host "`n=== XONG ===" -ForegroundColor Green
Write-Host "App: $dist\SteelSightAI.exe" -ForegroundColor Green
Write-Host "Phat hanh: nen nguyen thu muc 'dist\SteelSightAI' gui cho may khac." -ForegroundColor Green
