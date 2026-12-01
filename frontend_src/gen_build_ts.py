# -*- coding: utf-8 -*-
"""Generate frontend_src/build_ts.bat.

Encoding strategy (important — this is a Windows cmd pitfall):
  cmd.exe parses .bat files using the *system ANSI codepage* (CP936 on zh-CN
  Windows) UNLESS the file starts with a UTF-8 BOM — in which case modern
  cmd.exe (Win10+) parses it as UTF-8. We therefore emit the file as
  **UTF-8 with BOM**. Combined with `chcp 65001` inside the script, Chinese
  text and the checkmark render correctly and are not mojibake'd.

  (A UTF-8 *without* BOM .bat gets mangled into mojibake and can even break
  parsing; that is exactly the bug this helper avoids.)

This script is a build-time helper only; not part of the runtime.
Run:  .venv\\Scripts\\python.exe frontend_src\\gen_build_ts.py
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "build_ts.bat")

BAT = r"""@echo off
REM ============================================================
REM  build_ts.bat - pcloud 前端 TypeScript 编译脚本（纯 cmd，禁用 PowerShell）
REM
REM  用法：
REM    build_ts.bat              正常编译（产物落 frontend\web\js\）
REM    build_ts.bat --noEmit     只做类型检查，不产出文件
REM
REM  契约（见 AGENTS.md 第六节）：
REM    - 本项目禁用 PowerShell，所有脚本必须是 .bat / .py
REM    - 不依赖 PATH（本机 PATH 里的 node 有转发器桩陷阱），显式用绝对路径
REM    - 编译后绝不自动重启服务（assets.py 带 lru_cache，需用户手动重启）
REM ============================================================
setlocal
chcp 65001 >nul

REM ---------- 1. 定位 Node（探测两个已知绝对路径，取存在的第一个） ----------
set "NODE_EXE="
set "CAND1=%USERPROFILE%\.workbuddy\binaries\node\versions\22.22.2-3\node.exe"
set "CAND2=C:\Program Files\nodejs\node.exe"

if exist "%CAND1%" set "NODE_EXE=%CAND1%"
if not defined NODE_EXE if exist "%CAND2%" set "NODE_EXE=%CAND2%"

if not defined NODE_EXE (
    echo [ERROR] 未找到可用的 Node 可执行文件。已探测：
    echo         %CAND1%
    echo         %CAND2%
    exit /b 1
)
echo [1/4] 使用 Node: %NODE_EXE%
for /f "delims=" %%v in ('"%NODE_EXE%" --version') do echo       version: %%v

REM ---------- 2. 定位本地 tsc（不依赖 npx） ----------
set "TSC_JS=%~dp0node_modules\typescript\bin\tsc"
if not exist "%TSC_JS%" (
    echo [ERROR] 未找到本地 tsc: %TSC_JS%
    echo         请先在 %~dp0 下执行:  npm install
    exit /b 1
)

REM ---------- 3. 编译 ----------
echo [2/4] 编译 frontend_src\ts 到 frontend\web\js ...
"%NODE_EXE%" "%TSC_JS%" -p "%~dp0tsconfig.json" %*
if errorlevel 1 (
    echo.
    echo [ERROR] tsc 编译失败，已中止（未产出半成品，noEmitOnError: true）。
    exit /b 1
)

REM ---------- 4. 打印产物清单 + 重启提示 ----------
echo [3/4] 编译成功，产物清单（frontend\web\js\ 顶层 *.js）：
dir /b "%~dp0..\frontend\web\js\*.js"

echo [4/4] 完成。
echo.
echo [OK] TS 编译完成。若服务在运行，请手动执行 python manage.py restart
echo       （静态资源版本号带 lru_cache，需重启才生效）
echo.

endlocal
exit /b 0
"""


def main() -> int:
    with open(OUT, "w", encoding="utf-8-sig", newline="\r\n") as f:
        f.write(BAT)
    with open(OUT, "rb") as f:
        head = f.read(3)
    print("written:", OUT)
    print("bytes:", os.path.getsize(OUT))
    print("startswith UTF-8 BOM:", head == b"\xef\xbb\xbf")
    return 0


if __name__ == "__main__":
    sys.exit(main())
