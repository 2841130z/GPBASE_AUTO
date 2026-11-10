@echo off
chcp 65001 >nul
cd /d "%~dp0"
if exist "GPBase启动器.exe" (
    "GPBase启动器.exe"
) else (
    if exist ".venv\Scripts\python.exe" (
        ".venv\Scripts\python.exe" app.py
    ) else (
        echo 还没安装环境，请先双击 安装环境.bat
        pause
    )
)
