#!/usr/bin/env bash
# ============================================================================
# SteelSight-AI (DEMO) — BỘ CÀI TỰ ĐỘNG cho Linux (Ubuntu).
# Tương đương setup.bat/setup.ps1 của Windows.
#   Chạy:  bash setup.sh        (hoặc: ./setup.sh  sau khi chmod +x)
# Tự động: python3 -> venv -> PyTorch (CUDA nếu có GPU, ngược lại CPU)
#          -> thư viện -> build TensorRT engine (chỉ khi có GPU NVIDIA).
# ============================================================================
set -e
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
VENV="$ROOT/.venv"
VPY="$VENV/bin/python"

echo "=========================================="
echo "  SteelSight AI (DEMO) - cai dat tu dong (Linux)"
echo "=========================================="

# ---------------------------------------------------------------- 1. Python 3
PY="$(command -v python3 || true)"
if [ -z "$PY" ]; then
    echo "[LOI] Chua co python3. Cai: sudo apt install -y python3 python3-venv python3-pip"
    exit 1
fi
echo "[1/6] Python: $($PY --version)"

# ---------------------------------------------------------------- 2. venv
if [ ! -x "$VPY" ]; then
    echo "[2/6] Tao moi truong ao (.venv)..."
    if ! "$PY" -m venv "$VENV"; then
        echo "[LOI] Tao venv that bai. Cai: sudo apt install -y python3-venv"
        exit 1
    fi
fi
"$VPY" -m pip install --upgrade pip --quiet
echo "[2/6] venv OK: $VENV"

# ---------------------------------------------------------------- 3. GPU?
HAS_GPU=0
if command -v nvidia-smi >/dev/null 2>&1 && nvidia-smi -L >/dev/null 2>&1; then
    HAS_GPU=1
    echo "[3/6] GPU: $(nvidia-smi --query-gpu=name --format=csv,noheader | head -1)"
else
    echo "[3/6] KHONG thay GPU NVIDIA -> cai ban CPU (chay duoc nhung cham)."
fi

# ---------------------------------------------------------------- 4. PyTorch (TRUOC ultralytics!)
# Thu tu QUAN TRONG: torch CUDA phai vao truoc, neu khong ultralytics keo torch CPU.
if [ "$HAS_GPU" = "1" ]; then
    echo "[4/6] Cai PyTorch CUDA (cu128, ho tro Blackwell RTX 50xx)..."
    "$VPY" -m pip install torch torchvision --index-url https://download.pytorch.org/whl/cu128 \
        || "$VPY" -m pip install torch torchvision --index-url https://download.pytorch.org/whl/cu126
else
    echo "[4/6] Cai PyTorch CPU..."
    "$VPY" -m pip install torch torchvision
fi

# ---------------------------------------------------------------- 5. Thu vien
echo "[5/6] Cai thu vien ung dung..."
"$VPY" -m pip install -r "$ROOT/requirements.txt"
if [ "$HAS_GPU" = "1" ]; then
    "$VPY" -m pip install -r "$ROOT/requirements-gpu.txt"
else
    "$VPY" -m pip install -r "$ROOT/requirements-cpu.txt"
fi

# ---------------------------------------------------------------- 6. TensorRT engine
CUDA_OK="$("$VPY" -c 'import torch; print(1 if torch.cuda.is_available() else 0)' 2>/dev/null || echo 0)"
if [ "$CUDA_OK" = "1" ]; then
    echo "[6/6] Build TensorRT engine cho GPU nay (vai phut, chi lam 1 lan)..."
    "$VPY" "$ROOT/scripts/build_engine.py" || echo "[CANH BAO] Build engine loi - app van chay bang .pt/.onnx (GPU)."
else
    echo "[6/6] Khong co CUDA -> bo qua TensorRT (app chay CPU)."
fi

echo ""
echo "=========================================="
echo "  CAI DAT HOAN TAT!  Chay app:  ./run.sh"
echo "  Dashboard: http://127.0.0.1:8765"
echo "=========================================="
