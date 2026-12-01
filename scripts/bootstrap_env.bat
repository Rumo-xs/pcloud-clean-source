@echo off
chcp 65001 >nul
setlocal
rem ============================================================
rem  bootstrap_env.bat - 一键创建 pcloud 运行环境
rem
rem  用法：双击本脚本，或在项目根目录执行 scripts\bootstrap_env.bat
rem  前置：本机已安装 Python 3.12（python --version 可查）
rem ============================================================

cd /d "%~dp0.."
echo [1/4] 检查 Python
python --version >nul 2>&1
if errorlevel 1 (
    echo [ERROR] 未找到 Python 3.12，请先安装并加入 PATH。
    exit /b 1
)

echo [2/4] 创建虚拟环境 .venv
if not exist ".venv\Scripts\python.exe" (
    python -m venv .venv
    if errorlevel 1 (
        echo [ERROR] venv 创建失败。
        exit /b 1
    )
)

echo [3/4] 安装依赖（214 个包）
.venv\Scripts\python.exe -m pip install --upgrade pip
.venv\Scripts\pip install -r requirements.txt
if errorlevel 1 (
    echo [WARN] 部分依赖安装失败，常见原因是 torch 的 CUDA 版本。
    echo        如需 GPU 支持，先执行：
    echo        .venv\Scripts\pip install torch==2.6.0+cu124 torchaudio==2.6.0+cu124 torchvision==0.21.0+cu124 --index-url https://download.pytorch.org/whl/cu124
    echo        再重新执行本脚本。
)

echo [4/4] 完成
echo 运行 start.bat 或 .venv\Scripts\python.exe manage.py start 启动服务。
pause
