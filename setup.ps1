# ============================================================================
# SteelSight-AI v3 — BỘ CÀI TỰ ĐỘNG cho Windows + GPU NVIDIA
# Chạy bằng: setup.bat  (hoặc: powershell -ExecutionPolicy Bypass -File setup.ps1)
#
# Tự động: (1) tìm/cài Python 3.10 -> (2) tạo venv riêng -> (3) cài PyTorch CUDA
# -> (4) cài thư viện -> (5) kiểm tra GPU -> (6) build TensorRT engine cho ĐÚNG
# GPU của máy này -> (7) tạo shortcut ngoài Desktop.
#
# Tham số:  -SkipEngine   bỏ qua bước build TensorRT (build sau trong app cũng được)
# ============================================================================
param([switch]$SkipEngine)

$ErrorActionPreference = "Stop"
$ROOT = Split-Path -Parent $MyInvocation.MyCommand.Path
$VENV = Join-Path $ROOT ".venv"
$VPY  = Join-Path $VENV "Scripts\python.exe"

function Step($n, $msg) { Write-Host "`n=== [$n/7] $msg ===" -ForegroundColor Cyan }
function Fail($msg) { Write-Host "`n[LOI] $msg" -ForegroundColor Red; exit 1 }

Write-Host "==========================================" -ForegroundColor Yellow
Write-Host "  SteelSight AI v3 - Cai dat tu dong" -ForegroundColor Yellow
Write-Host "==========================================" -ForegroundColor Yellow

# ---------------------------------------------------------------- 1. Python 3.10
Step 1 "Tim Python 3.10"
function Get-Py310 {
    try {
        $v = & py -3.10 --version 2>$null
        if ($LASTEXITCODE -eq 0 -and $v -match "3\.10") { return "py" }
    } catch {}
    return $null
}
$pyCmd = Get-Py310
if (-not $pyCmd) {
    Write-Host "Chua co Python 3.10 -> dang cai tu dong..."
    $installed = $false
    # Cach 1: winget (co san tren Windows 10/11 moi)
    try {
        & winget install -e --id Python.Python.3.10 --silent --accept-package-agreements --accept-source-agreements
        if ($LASTEXITCODE -eq 0) { $installed = $true }
    } catch {}
    # Cach 2: tai truc tiep tu python.org
    if (-not $installed) {
        Write-Host "winget khong kha dung -> tai tu python.org (~28MB)..."
        $exe = Join-Path $env:TEMP "python-3.10.11-amd64.exe"
        Invoke-WebRequest "https://www.python.org/ftp/python/3.10.11/python-3.10.11-amd64.exe" -OutFile $exe
        Start-Process $exe -ArgumentList "/quiet", "InstallAllUsers=0", "PrependPath=1", "Include_launcher=1" -Wait
    }
    # PATH vua thay doi -> nap lai cho phien nay
    $env:Path = [Environment]::GetEnvironmentVariable("Path", "Machine") + ";" +
                [Environment]::GetEnvironmentVariable("Path", "User")
    $pyCmd = Get-Py310
    if (-not $pyCmd) { Fail "Khong cai duoc Python 3.10. Cai thu cong tu python.org roi chay lai setup.bat" }
}
& py -3.10 --version
Write-Host "Python 3.10 OK" -ForegroundColor Green

# ---------------------------------------------------------------- 2. venv
Step 2 "Tao moi truong ao (.venv)"
if (-not (Test-Path $VPY)) {
    & py -3.10 -m venv $VENV
    if ($LASTEXITCODE -ne 0) { Fail "Tao venv that bai." }
}
& $VPY -m pip install --upgrade pip --quiet
Write-Host "venv OK: $VENV" -ForegroundColor Green

# ---------------------------------------------------------------- 3. GPU?
Step 3 "Kiem tra GPU NVIDIA"
$hasGpu = $false
try { & nvidia-smi --query-gpu=name --format=csv,noheader 2>$null | ForEach-Object { Write-Host "  GPU: $_" }; if ($LASTEXITCODE -eq 0) { $hasGpu = $true } } catch {}
if (-not $hasGpu) {
    Write-Host "KHONG thay GPU NVIDIA (nvidia-smi). Se cai ban CPU - chay duoc nhung cham." -ForegroundColor Yellow
    Write-Host "Neu may CO card NVIDIA: cai driver tu nvidia.com roi chay lai setup.bat" -ForegroundColor Yellow
}

# ---------------------------------------------------------------- 4. PyTorch (TRUOC ultralytics!)
Step 4 "Cai PyTorch $(if ($hasGpu) {'CUDA (GPU)'} else {'CPU'})"
# Thu tu QUAN TRONG: torch CUDA phai vao truoc, neu khong ultralytics keo torch CPU tu PyPI.
if ($hasGpu) {
    # cu128: ho tro GPU Blackwell (RTX 50xx) va cac dong cu hon. Dung ban cu128 moi nhat.
    & $VPY -m pip install torch torchvision --index-url https://download.pytorch.org/whl/cu128
    if ($LASTEXITCODE -ne 0) {
        Write-Host "Ban cu128 loi -> thu cu126..." -ForegroundColor Yellow
        & $VPY -m pip install torch torchvision --index-url https://download.pytorch.org/whl/cu126
        if ($LASTEXITCODE -ne 0) { Fail "Cai PyTorch CUDA that bai (kiem tra mang)." }
    }
} else {
    & $VPY -m pip install torch torchvision
    if ($LASTEXITCODE -ne 0) { Fail "Cai PyTorch that bai." }
}

# ---------------------------------------------------------------- 5. Thu vien
Step 5 "Cai thu vien ung dung"
& $VPY -m pip install -r (Join-Path $ROOT "requirements.txt")
if ($LASTEXITCODE -ne 0) { Fail "Cai requirements.txt that bai." }
# EasyOCR (doc so ao phan quang): --no-deps de KHONG keo opencv-python-headless/torch CPU
# de len ban CUDA; phu thuoc con lai da co trong requirements.txt.
& $VPY -m pip install --no-deps easyocr
if ($LASTEXITCODE -ne 0) { Write-Host "[CANH BAO] Cai easyocr loi - tinh nang so ao se tat." -ForegroundColor Yellow }
if ($hasGpu) {
    & $VPY -m pip install -r (Join-Path $ROOT "requirements-gpu.txt")
    if ($LASTEXITCODE -ne 0) { Fail "Cai requirements-gpu.txt that bai." }
} else {
    # May khong GPU: cai onnxruntime CPU de chay .onnx tren CPU.
    & $VPY -m pip install -r (Join-Path $ROOT "requirements-cpu.txt")
    if ($LASTEXITCODE -ne 0) { Fail "Cai requirements-cpu.txt that bai." }
}

# Xac nhan torch nhin thay GPU
$cudaOk = & $VPY -c "import torch; print('1' if torch.cuda.is_available() else '0')"
if ($hasGpu -and $cudaOk -ne "1") {
    Write-Host "[CANH BAO] Co nvidia-smi nhung torch.cuda=False (driver cu?). App se chay CPU." -ForegroundColor Yellow
}
if ($cudaOk -eq "1") {
    $gpuName = & $VPY -c "import torch; print(torch.cuda.get_device_name(0))"
    Write-Host "PyTorch CUDA OK: $gpuName" -ForegroundColor Green
}

# ---------------------------------------------------------------- 6. TensorRT engine
Step 6 "Build TensorRT engine cho GPU nay"
if ($cudaOk -eq "1" -and -not $SkipEngine) {
    Write-Host "Build .engine tu model .pt (3-5 phut, chi lam 1 lan)..."
    & $VPY (Join-Path $ROOT "scripts\build_engine.py")
    if ($LASTEXITCODE -ne 0) {
        Write-Host "[CANH BAO] Build engine loi - app van chay tot bang .pt/.onnx (GPU)." -ForegroundColor Yellow
        Write-Host "Co the build lai sau: vao Dashboard -> Cai dat -> Build TensorRT." -ForegroundColor Yellow
    }
} elseif ($SkipEngine) {
    Write-Host "Bo qua theo yeu cau (-SkipEngine)."
} else {
    Write-Host "Khong co GPU -> bo qua (TensorRT can GPU NVIDIA)."
}

# ---------------------------------------------------------------- 7. Shortcut
Step 7 "Tao shortcut Desktop"
try {
    $ws = New-Object -ComObject WScript.Shell
    $lnk = $ws.CreateShortcut((Join-Path $ws.SpecialFolders("Desktop") "SteelSight AI.lnk"))
    $lnk.TargetPath = Join-Path $ROOT "run.bat"
    $lnk.WorkingDirectory = $ROOT
    $lnk.IconLocation = Join-Path $ROOT "assets\steelsight.ico"
    $lnk.Description = "SteelSight AI - Giam sat an toan lao dong"
    $lnk.Save()
    Write-Host "Da tao 'SteelSight AI' ngoai Desktop." -ForegroundColor Green
} catch { Write-Host "[CANH BAO] Khong tao duoc shortcut: $_" -ForegroundColor Yellow }

Write-Host "`n==========================================" -ForegroundColor Green
Write-Host "  CAI DAT HOAN TAT!" -ForegroundColor Green
Write-Host "  Chay app:  run.bat  (hoac shortcut 'SteelSight AI' ngoai Desktop)" -ForegroundColor Green
Write-Host "  Dashboard: http://127.0.0.1:8765" -ForegroundColor Green
Write-Host "==========================================" -ForegroundColor Green
