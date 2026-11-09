#!/usr/bin/env bash
# SteelSight-AI (DEMO) — chay app tren Linux. Mo dashboard trong trinh duyet.
#   Chay:  ./run.sh   (hoac: bash run.sh)
set -e
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
VPY="$ROOT/.venv/bin/python"

# Chua co moi truong (vd vua copy demo sang may khac) -> tu cai dat truoc.
if [ ! -x "$VPY" ]; then
    echo "Chua co moi truong .venv -> dang chay cai dat tu dong (lan dau, vai phut)..."
    bash "$ROOT/setup.sh"
fi
if [ ! -x "$VPY" ]; then
    echo "[LOI] Cai dat that bai. Hay chay ./setup.sh va xem thong bao loi."
    exit 1
fi

exec "$VPY" "$ROOT/run.py"
