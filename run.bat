@echo off
rem SteelSight-AI (DEMO) — chay APP DESKTOP (cua so native, KHONG qua trinh duyet)
cd /d "%~dp0"
rem Chua co moi truong (vd vua copy demo sang may khac) -> tu cai dat truoc.
if not exist ".venv\Scripts\pythonw.exe" (
    echo Chua co moi truong .venv - dang chay setup tu dong ^(lan dau, vai phut^)...
    call "%~dp0setup.bat"
)
if not exist ".venv\Scripts\pythonw.exe" (
    echo [LOI] Cai dat that bai. Hay chay setup.bat va xem thong bao loi.
    pause
    exit /b 1
)
rem pythonw = khong hien cua so console den
start "SteelSight AI" ".venv\Scripts\pythonw.exe" desktop.py
