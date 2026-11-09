@echo off
rem SteelSight-AI v3 — double-click de cai dat tu dong (Python, venv, PyTorch CUDA, TensorRT)
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0setup.ps1" %*
echo.
pause
