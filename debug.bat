@echo off
rem SteelSight-AI - chay app KEM cua so console go loi (dong console = tat app)
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    echo Chua co moi truong .venv - hay chay setup.bat truoc.
    pause
    exit /b 1
)
start "SteelSight DEBUG" cmd /k "chcp 65001 >nul & .venv\Scripts\python.exe desktop.py --debug"
