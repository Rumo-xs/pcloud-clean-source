# Smedia 1.0.0 构建方案（Cython + Electron）

> 目标：把现有 pcloud 后端变成可分发的桌面应用 **Smedia 1.0.0**。
> 自有 Python 代码 Cython 编译为 `.pyd`，桌面前端用 Electron 承载现有 Web UI，
> CLI 一行命令启动后端，局域网设备用浏览器访问同一个后端。
>
> **边界前提（用户给定）**：插件、模型、可执行程序三者互不绑定；
> `data/` 与构建无关，构建过程不读取任何用户数据；用户数据与 exe 同级。

## 变更记录

| 版本 | 变更 | 原因 |
|---|---|---|
| v1 | 初稿：Cython pyd + 复用 `.venv` 全量 6.2G | — |
| v2 | 更名 **Smedia 1.0.0**；运行时拆「基础包 + 能力包（torch 按需）」；源码树用户数据已清理（含门禁脚本）；补充根 `huanchun/`、`.trash/` 两个仍在地盘外的实测发现 | 用户指出：6G 是 torch 撑起来的，本地模型应当是设置页里可选安装的依赖，不该是所有人的固定成本 |
| v3 | **撤销 P1-3「相对路径收敛」**：根 `huanchun/`（缓存）与 `.trash/`（垃圾站）判定为**运行时文件数据**，不属源码库范畴，不迁移、不改路径；§7/§8/§10 相应改写 | 用户明确：这两处是缓存与垃圾站，属于文件数据类型，不属于源码库的范畴 |

---

## 0. 结论

- **可行，且比 PyInstaller 全量打包更稳**。理由不是体积小，而是：
  `torch / onnxruntime / funasr / aiortc` 这些 C 扩展**完全不碰**，只编译自有 `.py`；
  运行时仍是**真正的 CPython 解释器**，于是 `.pth`、`site`、`importlib`、
  插件按源码加载全部保持原生语义。
- **基础安装包不应含 torch**。`torch` 4.4G 只服务本地 ASR/超分，改为
  「能力包（capability pack）」按需安装 → 基础包从 6.2G 降到 **~700MB**。
- 真正的风险不是 Cython，而是**入口与路径**：`sys.executable`、`runpy.run_path`、
  `__file__` 四层 dirname、`_venv_guard` 强制 re-exec、以及一批**相对 CWD 的数据路径**。
  这部分必须先改（Phase 1），否则 Cython 化了也起不来、或者数据落错地方。

---

## 1. 目标 / 非目标

**目标**

1. 发布物是一棵树，双击/CLI 即可跑，不要求目标机装 Python。
2. `backend/` 下业务代码不以 `.py` 形式出现在发布物中（仅白名单 2–3 个桩文件）。
3. 同一份后端同时服务：Electron 窗口（本机）+ 局域网浏览器（手机/平板/电视）。
4. 插件目录、模型目录、能力包、程序本体可**各自独立替换/升级**，互不触发重装。
5. 构建脚本零接触 `data/`、`huanchun/`、`external/`、`mods/`。

**非目标**

- 不做单文件 exe（模型 13G，单文件自解压在启动时不可接受）。
- 不做安装器/写注册表（绿色目录，解压即用）。
- 不改业务逻辑、不做功能裁剪。Cython 化必须是**语义等价迁移**。
- 不保护到"无法逆向"——`.pyd` 是提高门槛，不是绝对防护。

---

## 2. 六层解耦契约（"不绑定"的可验证定义）

| 层 | 内容 | 位置 | 版本来源 | 升级影响 |
|---|---|---|---|---|
| **L0 引导层** | `smedia.exe`（CLI 包装器） | 与 exe 同级 | `VERSION` | 独立替换 |
| **L1 程序层** | `app/**.pyd`、`runtime/`（base）、`frontend/web/`、`ui/` | 同级 | `VERSION` | 整体替换，不动 L2–L5 |
| **L2 能力包** | `runtime/packs/<id>/`（torch / funasr / onnxruntime…） | runtime 内、独立目录 | `pack.json` | 装/卸即增删目录，不动 L1 |
| **L3 插件层** | `external/Plugin/<id>/`（`head.json` + `plugin_src/*.py`） | 外部 | 各插件 `head.json` | 单独增删，无需重装 |
| **L4 模型层** | `mods/`（whisper/funasr/translate/superres） | 外部 | 各模型 manifest | 单独替换，缺失即降级 |
| **L5 数据层** | `data/`（用户库、日志、播放进度、刮削库） | 外部 | 无 | 升级永不触碰 |

**契约校验**：`smedia.exe --doctor` 打印六层路径 + 版本 + 可写性。
L2/L3/L4 缺失 → 启动继续（现有代码已是"失败即降级"）；L5 只读 → 明确报错而非静默。

**构建期强制**：`os.walk` 根只允许 `backend/`、`frontend/web/`、`.venv/`、`build_tools/`；
对 L2–L5 的任何路径写入都视为构建失败。

---

## 3. 产物布局

```
Smedia-1.0.0/
├── smedia.exe                 # 控制台入口：解析参数 → 启动后端 → 可选拉起 UI
├── VERSION                    # 各层版本清单（JSON）
├── app/                       # Cython 产物：backend/**.pyd（无 .py）
├── runtime/
│   ├── python.exe / python312.dll / Lib/      # 基础解释器 + 核心依赖（~450MB）
│   ├── boot.py                                # ≤20 行：挂载 packs → 调 web_main.main()
│   └── packs/                                 # 能力包（初始为空）
│       └── asr-local/  Lib/site-packages/  pack.json
├── frontend/web/              # Jinja 模板 + js + css（必须外部：后端渲染 + 插件挂钩）
├── ui/                        # Electron 壳（smedia-ui.exe + resources/app.asar）
├── external/                  # 插件（发布包内为空目录 + README）
├── mods/                      # 模型（发布包内为空目录 + README）
└── data/                      # 首次运行由 ensure_dirs() 创建，构建不产出
```

> `frontend/web` 不能进 asar：它是 **Jinja 模板**，由 Python 后端 `render_template` 读取；
> Electron 只加载 `http://127.0.0.1:<port>/`，不参与渲染。

---

## 4. 现状事实（实测，非推测）

| 事实 | 证据 | 对方案的影响 |
|---|---|---|
| 后端 406 个 `.py` / 81k 行 / 79 个 `__init__.py` | `find backend -name "*.py"` | 编译 327 个叶子模块 |
| **`pkg/__init__.pyd` 不可用** | 探针：`t_pkg/__init__.cp312-win_amd64.pyd` → `ImportError: ... (PyInit_t_pkg)` | CPython 按**包名**找导出符号，Cython 编 `__init__` 只产 `PyInit___init__` ⇒ 79 个 `__init__.py` 保留源码 |
| MSVC 2022 BuildTools + Win SDK 10.0.26100 已装 | `vswhere -latest -requires ...VC.Tools.x86.x64` | Cython 可直接编译 |
| `.venv` = 6.0G：torch 4.4G / PyQt5 275M / llvmlite 116M / cv2 113M / base 148M | `du -sh` | 基础包只留核心依赖；torch 等进能力包 |
| 12 处 `sys.executable`、3 处 `-m` 子进程、1 处 `runpy.run_path` | grep | 冻结后全部断链 |
| 全项目 **0 处** `inspect.*` / `get_type_hints` | grep | Cython 最大的签名内省风险不存在 |
| 28 处 `@dataclass`、7 个 async 文件、2 处模块级 `__getattr__` | grep | P0 样本必须覆盖 |
| 插件用 `spec_from_file_location` 按文件路径加载 | `api/plugin/adapters.py:56` | 真 CPython 即可零改动兼容 |
| **源码树用户数据已清理**（2026-10-24）：51 个文件 / 51.7KB 迁至 `data/_migrated_legacy/2026-10-24/`，sha256 全对；`backend/` 下 `.db/.json/.log` 计数 = 0 | `scripts/migrate_source_tree_data.py` + `MANIFEST.json` | 构建不再有凭据泄漏面 |
| 门禁脚本已就位 | `scripts/check_source_tree_data.py` → `[OK]` | 进构建流水线第一步 |
| 根 `huanchun/` 904M 仍在写（最新 2026-10-24 03:14） | `du -sh huanchun/*` → hls 530M / video_info_cache 203M / meicap 133M / thumbnails 24M | **运行时文件数据（缓存）**，与源码库无关。构建白名单不含它，天然不入包；不迁移、不改路径 |
| 根 `.trash/` 5.0G | `git check-ignore .trash` → 无（已补 `.gitignore`） | **运行时文件数据（垃圾站）**，同上。已加忽略规则避免误入库；实体保持原位 |
| Node 22.22 / npm 10.9.7；Electron 未装 | `node -v` | 需 `npm i -D electron electron-builder` |
| 前端 9.1M，服务端渲染（Jinja），无 index.html | `ls frontend/web` | Electron 只做浏览器壳 |
| 基线路由数 **654** | `create_app()` 实测 | 编译后必须 ≥654 |

---

## 5. 架构决策

### 5.1 运行时：基础包 + 能力包（torch 按需）

| 方案 | 基础体积 | 装本地能力后 | 三方库风险 | 插件源码加载 | 结论 |
|---|---|---|---|---|---|
| **A. Cython pyd + 分层 runtime（本方案）** | **~700MB** | +4.6G | 低（原封不动） | ✅ 原生 | **采用** |
| B. PyInstaller onedir 全打包 | ~6–7G | 同 | 高（torch/funasr hook 地狱） | ⚠ 需 `sys._MEIPASS` 补丁 | 否 |
| C. Nuitka standalone | ~5G | 同 | 中高 | ⚠ 需 data-dir 规则 | 否 |

**分层内容**

| 层 | 内容 | 体积 |
|---|---|---|
| runtime base | CPython 3.12 标准库 + Flask/waitress/jinja2/requests/Pillow/SQLAlchemy/flask-compress/pycryptodome/psutil/beautifulsoup4/aiohttp 等 Web 与文件域依赖 | ~450MB |
| pack `asr-local` | torch(+cu126)/torchaudio/funasr/faster-whisper/transformers/sentencepiece/onnxruntime-gpu/av/ctranslate2/librosa | ~4.6GB |
| pack `superres` | torch/opencv-python/onnxruntime | ~4.7GB（与 asr-local 共享 torch 时可复用） |

**能力包机制（P3b 的核心）**

1. 目录：`runtime/packs/<id>/Lib/site-packages/` + `pack.json`（`id/version/requires/enabled/installed_at`）。
2. 挂载：`runtime/boot.py` 在**任何业务 import 之前**扫描 `packs/*/pack.json`，
   对 `enabled=true` 的包 `site.addsitedir(packs/<id>/Lib/site-packages)`（会处理包内 `.pth`）。
3. 安装：`pip install --target <packs>/<id>/Lib/site-packages --upgrade <pkgs>`，
   先装到 `packs/.staging/<id>` 再 rename（失败不留半成品）。
4. 卸载：删目录即可，不执行 `pip uninstall`（不碰基础 runtime）。
5. 检测/降级：现有代码已用 `try: import torch except ImportError` 与懒加载，
   pack 缺失时本地引擎从能力矩阵里消失，云 ASR / 插件引擎仍可用。
6. 现有落点：`model_registry.py:284 _pip_install`（`sys.executable -m pip install`）与
   `engine_service.py:337 install_engine_async` 是已有安装入口，改造为写 pack 目录；
   设置页 `/settings/aihub` 增加「本地能力」卡片（已装/未装/体积/安装/卸载）。
7. **已知坑**：`onnxruntime` 与 `onnxruntime-gpu` 装在同一目录会静默降级 CPU
   （本机已踩过：CPU 包的 `onnxruntime.dll` 覆盖 GPU 包）⇒ 同一 pack 内只允许一个
   onnxruntime 变体，安装前先清同名目录。

### 5.2 入口：双 exe，一个后端

```
smedia.exe --ui               # 默认：起后端 + 拉起 Electron
smedia.exe --headless         # 只跑服务（NAS/开机自启/远程机），打印局域网 URL
smedia.exe --port 5099 --no-window
smedia.exe --doctor           # 打印各层路径/版本/可写性，不启动服务
```

- `smedia.exe`：**控制台子系统**，PyInstaller `--onedir` 打的薄启动器，内部只有 20 行
  `subprocess.Popen(runtime\python.exe, [boot.py, *args])`，**不含业务代码**。
  exe 与 `.pyd` 版本因此解耦。
- `ui/smedia-ui.exe`：Electron `--dir` 绿色产物，只开窗口加载 `http://127.0.0.1:<port>`。
  端口由 `smedia.exe` 通过 `--url` 传入，不读配置、不猜端口。

Electron 不能当唯一入口：GUI 子系统拿不到 stdout，`--headless` 场景（NAS/开机自启）不可用。

### 5.3 端口与握手

1. 读 `data/join/cx_join/server_config.json` 的 `host/port`（默认 5000）；被占用则 +1 递增（上限 +20）。
2. 后端就绪写 `data/runtime.json`（`{pid, port, started_at, mode}`），供 `--status`/第二实例 attach。
3. 拉起 UI：`smedia-ui.exe --url http://127.0.0.1:<实际端口>`。
4. 后端退出 → 关 UI；UI 关闭 → 后端继续跑（`--ui-exit=stop` 可选）。

### 5.4 Electron 壳职责（≤200 行）

单实例锁、`BrowserWindow`（记忆窗口尺寸）、`will-navigate` 外链走系统浏览器、
`setPermissionRequestHandler`（media / fullscreen）、下载、托盘、后端健康轮询
（`GET /api/health` 不存在则退化为 TCP connect）、后端异常时显示"重连中"。
**不做** preload 注入业务 API（前端是普通网页，注入会与现有 JS 冲突）。

---

## 6. 分阶段计划

### Phase 0 · 可行性门禁（不改业务代码，产出探针报告）

| # | 探针 | 通过标准 |
|---|---|---|
| P0-1 | Cython 编译样本：`@dataclass` + Flask Blueprint + `async def` + 模块级 `__getattr__` | 5 个样本全部 import 成功、属性可得 |
| P0-2 | 编译 `backend/core/base/paths.py` | pyd 内 `__file__` 仍推出正确 `PROJECT_ROOT` |
| P0-3 | 包内子模块 pyd 化（`__init__.py` 保源码） | `importlib.import_module('backend.api.video.routes')` 成功且 `bp` 是 Blueprint |
| P0-4 | pyd 宿主中加载外部插件源码 | `spec_from_file_location` 成功，`build_blueprint()` 可调 |
| P0-5 | `.venv/base/python.exe` 与 `.venv/Scripts/python.exe` ABI 一致 | 同一 pyd 两者均可 import |

**Gate**：5/5 通过才进入 P1；失败则把该模块加入"保留源码"白名单，不硬上。
产出：`build/probe/REPORT.md`（失败清单即最终例外清单）。

### Phase 1 · 运行时可注入（改代码，不改行为）

新增 `backend/core/base/runtime.py`（≤90 行，仅依赖 stdlib）：

```python
is_frozen() -> bool          # SMEDIA_FROZEN=1 或 sys.frozen
app_root() -> str            # SMEDIA_HOME > exe 所在目录(frozen) > 源码树四层 dirname
python_exe() -> str          # frozen: <root>/runtime/python.exe；dev: sys.executable
spawn_module(mod, args)      # 统一 -m 子进程
spawn_script(path, args)     # 统一脚本子进程
```

**不做：相对路径改写（v2 的 P1-3，已撤销）**

`hls_manager` / `video_info_extractor` / `security_scanner` / `thumbnail` / `aria2`
等 6 处用的是相对 CWD 的 `'huanchun/...'`，指向的是**缓存与临时文件**，
属于运行时文件数据，不属源码库治理范围，**保持原样**。

- 路径确定性已有保证：`web_main` 在模块导入期就 `os.chdir(PROJECT_ROOT)`，
  `smedia.exe` 启动子进程时显式 `cwd=app_root`，两者一致 ⇒ 相对路径稳定落在 app 根。
- 副产物：缓存与 `data/`（用户数据）物理分开，删缓存不会误伤用户库。
- 唯一约束写进 P5 验收：**launcher 必须设 `cwd=app_root` 且 `web_main` 的 chdir 不得提前移除**。

**验收**：开发态 `python web_main.py` 行为不变；`SMEDIA_HOME=<临时目录>` 启动后
所有写入（含缓存）落在该目录；12 处 `sys.executable` 全部经 `python_exe()`，无残留。

### Phase 2 · Cython 编译链

`build_tools/cython_build.py`：

- 输入 `backend/**/*.py`；输出 `build/app/backend/**`（**源树不动，不原地覆盖**）。
- 编译 327 个叶子模块（406 − 79 `__init__`）。
- 保留源码白名单：全部 `__init__.py`、`backend/_venv_guard.py`、`runtime/boot.py`。
- 排除：`backend/entry/gui/**`（tkinter，Electron 替代）、`backend/entry/launcher.py`。
- 指令：`language_level=3, binding=True, embedsignature=True, always_allow_keywords=True, annotation_typing=False`。
- 并行 `nthreads=min(8, cpu)`；失败即停并输出失败模块清单。
- 随行资源：`stopwords.txt`、`go2rtc.yaml`、`phone.html`（按相对路径复制）。

**验收**：`app/` 下 `.py` == 白名单；runtime 解释器可 `import backend.entry.web_main`；
路由数 ≥ 654；`check_source_tree_data.py` 通过。

### Phase 3a · runtime base 组装

复制 `.venv/base/` → `runtime/`（148M），site-packages 只取核心依赖白名单
（Flask 系 / requests / Pillow / SQLAlchemy / waitress / pycryptodome / psutil /
beautifulsoup4 / aiohttp / jinja2 / lxml 等，以**实际 import 图**为准，不靠猜）。
生成 `runtime/boot.py`：

```python
import os, site, sys
_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_packs = os.path.join(_root, 'runtime', 'packs')
for _id in (sorted(os.listdir(_packs)) if os.path.isdir(_packs) else []):
    _sp = os.path.join(_packs, _id, 'Lib', 'site-packages')
    if os.path.isdir(_sp):
        site.addsitedir(_sp)          # 必须在业务 import 之前
sys.path.insert(0, os.path.join(_root, 'app'))
os.environ.setdefault('SMEDIA_HOME', _root)
from backend.entry.web_main import main
raise SystemExit(main(sys.argv[1:]))
```

**验收**：`runtime\python.exe runtime\boot.py --headless --port 5099` 起服务；
`/api/auth/login` 200；`--doctor` 报告 `asr-local: 未安装`。

### Phase 3b · 能力包机制

`backend/api/aihub/` 新增 pack 管理（或复用 engine_service）：`list/install/uninstall`；
`--target` 安装 + staging 目录 + `pack.json`；设置页加「本地能力」卡片。
**验收**：装完 `asr-local` 后本地引擎出现在字幕/听书页；删目录后回到只有云引擎；
基础 runtime 的 `site-packages` 文件数不变。

### Phase 4 · Electron 壳

`ui/`（独立 npm 工程）：`package.json` + `main.js` + `electron-builder.yml`。
`npx electron-builder --win --x64 --dir` → 重命名为 `ui/`，无安装器。

**验收**：`smedia.exe --ui` → 窗口打开 → 管理员登录 → 视频播放页有画面。

### Phase 5 · 组装 + 端到端验收

`build_tools/assemble.py` → `dist/Smedia-1.0.0/`，写 `VERSION`。

**验收清单**

1. `smedia.exe --doctor`：六层路径/版本正确。
2. 干净机器（无 Python、无 VS）解压即启动。
3. `--headless --port 5099` + 手机同网段访问登录成功。
4. `--ui` 窗口打开、登录、视频播放页有画面。
5. **插件热插**：丢一个 TTS 插件 → 重启 → `/api/plugin/tts/engines` 出现该引擎。
6. **插件全删** → 仍能启动，TTS 入口降级隐藏。
7. **模型替换**：清空 `mods/` → 启动正常、`/api/aihub/summary` 报缺失；放回 → 可用。
8. **能力包**：不装 pack 时基础功能全通；装 `asr-local` 后本地 ASR 可用；删 pack 后回退。
9. **数据隔离**：`data/` 置空 → 首次启动自动建库、建默认管理员。
10. **泄漏检查**：`app/` 下无 `.py`（白名单除外）；全包搜 `admin123`/`users.json` 无命中；
    `check_source_tree_data.py` 通过。
11. **缓存落点**：从桌面快捷方式启动（CWD 不是程序目录）→ 缩略图/视频信息缓存仍写在
    `<app_root>/huanchun/`，`data/` 里不出现 `huanchun` 以外的污染。验证
    `cwd=app_root` 与 `os.chdir(PROJECT_ROOT)` 两条都在。
12. `--stop` / Ctrl+C：go2rtc、stream_ws、超分子进程全部退出，无孤儿。

---

## 7. 必改点清单

| 文件 | 位置 | 改法 | 阶段 |
|---|---|---|---|
| `backend/core/base/runtime.py` | 新建 | `is_frozen/app_root/python_exe/spawn_*` | P1 |
| `backend/core/base/paths.py` | 15 | `PROJECT_ROOT = app_root()`；补 `TRASH_DIR` | P1 |
| `backend/_venv_guard.py` | 89 | 首行 `if is_frozen(): return` | P1 |
| `backend/entry/web_main.py` | 357 | 模块级 `app = create_app()` → 懒创建（import 不应有副作用） | P1 |
| `backend/entry/web_main.py` | 359–636 | `if __name__=='__main__':` 抽成 `main(argv=None) -> int` | P1 |
| `backend/api/superres/superres_service.py` | 61 | `[sys.executable,'-m',...]` → `spawn_module` | P1 |
| `backend/core/core/file/stream_ws_manager.py` | 23,74 | 脚本入口改 `spawn_module`；发布时保留 `stream_ws_server.py` 源码 | P1 |
| `backend/core/core/source_host/manifest.py` | 133 | `_python_exe()` → `runtime.python_exe()` | P1 |
| `backend/core/core/engine/model_registry.py` | 284–288 | `_pip_install` 改为写 pack 目录 | P3b |
| `backend/core/core/engine/engine_downloader.py` | 107–110 | 同上 | P3b |
| `backend/core/core/engine/local_translation_downloader.py` | 340 | `python_exe()` | P1 |
| `backend/core/core/task/subtitle_translate.py` | 103 | `python_exe()` | P1 |
| `backend/core/control/hardware/env_diagnoser.py` | 96,324 | 上报 `python_exe()` | P1 |
| `backend/api/admin/services/engine_service.py` | 18,337 | `python_exe()`；接入 pack 安装 | P1/P3b |
| 15 处 `__file__` 自算路径 | grep | 收敛到 `paths.py` / `app_root()` | P1 |
| 根 4 个 shim（`web_main.py`/`launcher.py`/`gui_main.py`/`mini.py`） | — | 仅开发态保留，不发布 | P5 |
| `manage.py` | — | 不发布（按命令行特征杀进程对冻结 exe 不成立） | P5 |

---

## 8. 风险表

| 风险 | 面 | 对策 | 何时验证 |
|---|---|---|---|
| `__init__.pyd` 符号名不匹配 | 79 包 | 保留 `__init__.py`（**已实测**） | 已证 |
| `@dataclass` 注解被当类型 | 28 处 | `annotation_typing=False` + P0-1 | P0 |
| PEP 562 模块级 `__getattr__` | 2 处 | P0-1 覆盖；失败则保留源码 | P0 |
| async/await 语义 | 7 文件 | P0-1 覆盖 | P0 |
| 冻结后 `sys.executable` = exe | 12 处 | `runtime.python_exe()` | P1 |
| `-m` 子进程断链 | 3 处 | `spawn_module` | P1 |
| 插件源码加载失效 | 全插件体系 | 保留真 CPython | P0-4 |
| 模板/静态目录错位 | 全站 | `WEB_DIR` 走 `app_root()` | P1 |
| 相对 CWD 的缓存路径落错位置 | 6 处（`'huanchun/...'`） | **不改代码**：靠 `web_main` 的 `os.chdir(PROJECT_ROOT)` + launcher `cwd=app_root` 保证确定性；P5 验收里锁死这两条 | P5 |
| 核心依赖白名单漏包 → ImportError | 运行时 | 用 import 图扫描生成白名单，不手写 | P3a |
| pack 安装半途失败 | 能力包 | staging 目录 + rename 原子提交 | P3b |
| `onnxruntime` / `-gpu` 同目录冲突 | 能力包 | 同 pack 只允许一个变体，装前清目录 | P3b |
| 编译后 traceback 无行号 | 排障 | 日志已带模块名；需要时保留 PDB | 全期 |

---

## 9. 体积与耗时估算

| 项 | 体积 | 备注 |
|---|---|---|
| `app/**.pyd` | 25–40M | 327 模块 |
| `runtime/` base | ~450M | 解释器 148M + 核心依赖 |
| `frontend/web` | 9.1M | |
| `ui/`（Electron） | 150–180M | `--dir` 绿色 |
| **基础包合计** | **≈ 650–700M** | 不含 torch，可直接分发 |
| pack `asr-local` | +4.6G | 设置页按需装（torch cu126 ≈2.5G 下载） |
| pack `superres` | +0.3G | 复用 torch 时 |
| Cython 全量编译 | 10–25 min | 8 线程；增量可只编改动模块 |
| Electron 打包 | 2–5 min | |

---

## 10. 明确不纳入构建治理的运行时文件

判定口径：**源码库只治理"会被打进发布包的代码与资源"**。以下两类是运行时产生的
**文件数据**，既不是源码，也不该按源码的标准清理或搬迁。

| 项 | 性质 | 处置 |
|---|---|---|
| 根 `huanchun/` 904M（hls 530M / video_info_cache 203M / meicap 133M / thumbnails 24M） | 运行时**缓存**，可重建 | 保持原位。构建白名单不含它；`.gitignore` 已含 `huanchun/` |
| 根 `.trash/` 5.0G | 运行时**垃圾站**（删除待恢复） | 保持原位。已补 `.trash/` 忽略规则，避免误入库 |

**唯一约束**：上面两类依赖 CWD = app 根，所以 launcher 必须 `cwd=app_root`，
`web_main` 的 `os.chdir(PROJECT_ROOT)` 不得移除。这条进 P5 验收，不改业务代码。

**门禁边界**：`check_source_tree_data.py` 只扫 `backend/`、`src/`（会被打包的代码树），
不扫根 `huanchun/`、`.trash/`、`data/` —— 后者按定义就是数据区。

---

## 11. 其他待办

| 项 | 现状 | 建议 |
|---|---|---|
| `frontend_src/build_ts.bat` 两条红线 | 见 2026-10-24 前端记录 | 与本次构建无关，动前端前先定夺 |
