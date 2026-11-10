@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo ============================================
echo  GP Base 生成器 - 安装依赖
echo ============================================
echo.

where python >nul 2>nul
if errorlevel 1 (
    echo [错误] 没找到 python 命令。
    echo        请先安装 Python 3.10 或更新版本，安装时勾选 "Add python.exe to PATH"。
    echo        下载: https://www.python.org/downloads/
    echo.
    pause
    exit /b 1
)

python -V
echo.
echo 正在安装 numpy / pillow / imageio-ffmpeg ...
echo.
python -m pip install --upgrade --no-input numpy pillow imageio-ffmpeg
if errorlevel 1 (
    echo.
    echo [错误] 安装失败。如果是网络问题，可以换国内源重试：
    echo    python -m pip install -i https://pypi.tuna.tsinghua.edu.cn/simple numpy pillow imageio-ffmpeg
    echo.
    pause
    exit /b 1
)

echo.
echo 校验 ...
python -c "import numpy,PIL,imageio_ffmpeg;print('依赖 OK')"
if errorlevel 1 (
    echo [错误] 校验没通过。
    pause
    exit /b 1
)

echo.
echo 完成，现在可以双击 "GPBase启动器.exe"
echo.
pause
