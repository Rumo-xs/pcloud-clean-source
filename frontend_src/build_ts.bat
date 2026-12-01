@echo off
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
REM
REM  编码/行尾（硬约束 #7 / .gitattributes）：本文件必须为 UTF-8 with BOM +
REM    CRLF 行尾。修改后请复核前 3 字节为 EF BB BF 且无 bare LF。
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
echo [1/8] 使用 Node: %NODE_EXE%
for /f "delims=" %%v in ('"%NODE_EXE%" --version') do echo       version: %%v

REM ---------- 2. 定位本地 tsc（不依赖 npx） ----------
set "TSC_JS=%~dp0node_modules\typescript\bin\tsc"
if not exist "%TSC_JS%" (
    echo [ERROR] 未找到本地 tsc: %TSC_JS%
    echo         请先在 %~dp0 下执行:  npm install
    exit /b 1
)
echo [2/8] 本地 tsc: %TSC_JS%

REM ---------- 3. 归档门禁（编译前！） ----------
REM 必须跑在 tsc 之前：本步把「即将被 tsc 覆盖」的 frontend\web\js\*.js 的
REM 当前磁盘字节归档到 pre-migration-originals\ 并登记 MANIFEST.json。
REM 覆盖发生在编译时，一旦错过就没有第二次机会 —— 故归档必须先于编译。
REM 失败即 exit /b 1 硬中止（与 theme 守卫同风格）。
REM Python 缺失时只 WARN 不阻断（与下方 theme 守卫语义一致）。
REM 强制清空测试用 env 覆盖，保证【生产路径恒定走默认值】。
REM 这两项仅对「手动 pytest/单文件测试」有意义；若被外部 env 继承进构建，
REM 会造成 originals 与 manifest 指向不同位置（split-brain）、甚至把 _orig_ 写进真目录。
REM 用 set "VAR=" 而非 set VAR= ：后者尾随空格会进入变量值。请勿删除本段。
set "PCLOUD_ARCHIVE_ORIGINALS_DIR="
set "PCLOUD_ARCHIVE_MANIFEST_PATH="
echo [3/8] 归档门禁：编译前保存将被覆盖的基线（archive_baseline.py）...
set "PY_EXE=%~dp0..\.venv\Scripts\python.exe"
if exist "%PY_EXE%" (
    "%PY_EXE%" "%~dp0archive_baseline.py"
    if errorlevel 1 (
        echo.
        echo [ERROR] 归档门禁失败！存在「将被覆盖但无基线且无法归档」的文件。
        echo         已中止编译，避免丢失迁移前原版。
        echo         请检查 deliverables\software-company\ts-migration-baseline\
        echo         pre-migration-originals\ 是否可写后重试。
        exit /b 1
    )
) else (
    echo [WARN] 未找到 Python: %PY_EXE%
    echo        跳过归档门禁。请手动执行: python frontend_src\archive_baseline.py
)

REM ---------- 4. 裸调用覆盖度门禁（防「模板裸调用缺失 declare global」的静默缺口） ----------
REM 背景：TS 不检查 HTML 模板、也不检查字符串字面量内的名字，故模板 onclick="foo()"
REM （无 window. 前缀）对 tsc 完全不可见。若 foo 只登记在 interface Window 而漏了
REM declare global 的 var/function，则缺失时构建照常 EXIT=0（静默缺口）；
REM 一旦此后有 .ts 内部裸引用 foo，即 TS2304，而 noEmitOnError:true 会让 tsc
REM 拒绝覆盖产物 ⇒ 构建静默失败、旧产物看似未变。
REM 本步扫描「已迁移 .js 所在的模板」的裸调用名，要求差集为空。
echo [4/8] 裸调用覆盖度门禁：校验模板裸调用名已登记 declare global（check_naked_calls.py）...
if exist "%PY_EXE%" (
    "%PY_EXE%" "%~dp0check_naked_calls.py" --strict
    if errorlevel 1 (
        echo.
        echo [ERROR] 裸调用覆盖度门禁失败！存在「被模板裸调用但未登记 declare global」的符号。
        echo         请在 frontend_src\ts\globals.d.ts 的 declare global 块内补 var/function 声明。
        exit /b 1
    )
) else (
    echo [WARN] 未找到 Python: %PY_EXE%
    echo        跳过裸调用门禁。请手动执行: python frontend_src\check_naked_calls.py --strict
)

REM ---------- 5. globals 契约守卫（防共享契约被并发写入静默损坏） ----------
REM 编译前先验 globals.d.ts 的结构完整性（花括号配对 / 无 interface 成员混入
REM declare global / export {} 在位 / LF-only）—— 该文件是全库唯一写热点，多批次
REM 并行时易被并发改写而静默损坏。损坏会让 declare global 语义整体失效，但 tsc
REM 未必报错（缺 export {} 时文件退化为全局脚本，声明反而"能用"，掩盖问题）。
REM globals.d.ts 也是 [[两种声明形态不可互换]] 的载体：declare global 内的
REM var/function 同时满足 window.X 与裸引用；interface Window 只满足前者。
echo [5/8] globals 契约守卫：校验 globals.d.ts 结构完整性（check_globals_contract.py）...
if exist "%PY_EXE%" (
    "%PY_EXE%" "%~dp0check_globals_contract.py"
    if errorlevel 1 (
        echo.
        echo [ERROR] globals.d.ts 契约结构损坏！已中止编译。
        echo         常见原因：并发写入导致花括号失配 / 丢失结尾 export {}。
        echo         修复后重试；若刚完成一次 git 合并，请优先检查本文件。
        exit /b 1
    )
) else (
    echo [WARN] 未找到 Python: %PY_EXE%
    echo        跳过 globals 守卫。请手动执行: python frontend_src\check_globals_contract.py
)

REM ---------- 6. 编译 ----------
echo [6/8] 编译 frontend_src\ts 到 frontend\web\js ...
"%NODE_EXE%" "%TSC_JS%" -p "%~dp0tsconfig.json" %*
if errorlevel 1 (
    echo.
    echo [ERROR] tsc 编译失败，已中止（未产出半成品，noEmitOnError: true）。
    exit /b 1
)

REM ---------- 7. theme 守卫（防 tsc 误产 CJS 覆盖 ESM 原件） ----------
REM theme/ 是永久排除区（硬约束 #10 / 计划 N-23）：其 .js 必须字节不变。
REM 本步校验 frontend\web\js\theme\*.js 的 sha256 与基线一致；不一致即中止。
echo [7/8] theme 守卫：校验 frontend\web\js\theme\*.js 未被 tsc 污染 ...
if exist "%PY_EXE%" (
    "%PY_EXE%" "%~dp0check_theme_guard.py"
    if errorlevel 1 (
        echo.
        echo [ERROR] theme/ 守卫失败！theme 下的 .js 已被改动（疑似 tsc 误产 CJS）。
        echo         请检查 tsconfig.json 是否仍排除 "ts/theme/**"，
        echo         以及 frontend_src\ts\theme\ 是否被误创建。
        exit /b 1
    )
) else (
    echo [WARN] 未找到 Python: %PY_EXE%
    echo        跳过 theme 守卫。请手动执行: python frontend_src\check_theme_guard.py
)

REM ---------- 8. 打印产物清单 + 重启提示 ----------
echo [8/8] 产物清单（frontend\web\js\ 顶层 *.js）：
dir /b "%~dp0..\frontend\web\js\*.js"

echo [BUILD-OK] TS 编译完成。
echo.
echo [OK] TS 编译完成。若服务在运行，请手动执行 python manage.py restart
echo       （静态资源版本号带 lru_cache，需重启才生效）
echo.

endlocal
exit /b 0
