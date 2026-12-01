# frontend_src — pcloud 前端 TypeScript 源

本目录是 pcloud 前端 JS 的 **TypeScript 唯一事实源**，与 `frontend/`（Flask 静态根）**平级**。

> 为什么不放 `frontend/web/ts/`：`backend/entry/web_main.py` 用 `Flask(static_folder=WEB_DIR, static_url_path='')`，
> 意味着 **整个 `frontend/web/` 都是静态根**，放进去的 `.ts` 源码可被 `http://host/ts/foo.ts` 直接下载。
> 放到 `frontend_src/` 可 **彻底避开静态暴露面**，且 **零后端改动**。

## 目录结构

```
frontend_src/
├── tsconfig.json     # tsc 配置（module: "none"，target: ES2019，无打包器）
├── package.json      # 唯一 devDependency: typescript
├── build_ts.bat      # 编译脚本（纯 cmd，禁 PowerShell）
├── archive_baseline.py  # 迁移前基线归档门禁（编译前运行，见硬约束 #11）
├── check_theme_guard.py # theme/ 永久排除区 sha256 守卫（编译后运行）
├── verify_tokens.py  # token 级等价校验器（基线 vs 产物，忽略空白/注释）
├── README.md         # 本文件
└── ts/               # TS 源码，镜像 frontend/web/js/ 的相对路径
    ├── globals.d.ts  # 全局符号契约（Top-20 + 原生桥）；declare global {} 以 export {} 结尾
    ├── vivo_caps.ts  # T0 建链样板
    ├── utils.ts      # T1 首批
    ├── i18n.ts       # T1 首批
    ├── keymap.ts     # T1 首批
    ├── csrf_guard.ts # T1 首批
    ├── shortcuts.ts  # T1 第 2 批
    └── gallery.ts    # T1 第 3 批
```

**src ↔ out 镜像规则**（文件名与目录名严禁改，否则模板 `{{ asset('js/xxx.js') }}` 与 `assets.py` 的 `BUNDLES` 会失效）：

| TS 源 | 编译产物 |
|---|---|
| `frontend_src/ts/vivo_caps.ts` | `frontend/web/js/vivo_caps.js` |
| `frontend_src/ts/filter/runtime.ts` | `frontend/web/js/filter/runtime.js` |
| `frontend_src/ts/player_pc/api.ts` | `frontend/web/js/player_pc/api.js` |

## 三步工作流

```bat
:: 1. 改 TS 源：编辑 frontend_src\ts\**.ts
:: 2. 编译（在 frontend_src\ 下）
build_ts.bat
:: 3. 重启服务（assets.py 的 asset_version() 带 lru_cache，不重启看不到新 ?v=）
python manage.py restart
```

首次使用需先装依赖：

```bat
cd /d <APP_ROOT>\frontend_src
npm install
```

## 硬约束（踩了就是静默失效）

1. **禁止引入打包器**（webpack/vite/rollup/esbuild）。项目无模块系统，`js/filter/*` 加载 **顺序敏感**
   （`color/*` 必须排在 `runtime` 之前，违反即开滤镜黑屏）。`tsconfig` 的 `module: "none"` 是护城河：
   它会主动拦住误引 `import`/`export` 的迁移，**不要为了"更现代"而绕过它**。
2. **产物名/目录名必须与迁移前完全一致**（`tsc` 默认 `foo.ts → foo.js`，天然满足）。
   模板 `{{ asset('js/xxx.js') }}` + `assets.py:asset_version()` 按 **文件内容 sha256** 出 `?v=`。
3. **改 TS 后必须重跑 `build_ts.bat`**，`.js` 产物 **禁止手改**（下次编译会被覆盖）。
4. **编译后不自动重启服务**（`AGENTS.md` 约定），请手动 `python manage.py restart`。
5. **不依赖 PATH**：`build_ts.bat` 显式探测 Node 绝对路径（本机 PATH 里的 node 有转发器桩陷阱）。
6. **`target` 必须是 `ES2019`，不能下调到 `ES2017`**：源码里有 `catch {}`（可选 catch 绑定），
   `ES2017` 下 `tsc` 会把它降级成 `catch (_a) {}` 并插入合成变量 `_a`，**破坏 token 级等价**
   （`shortcuts.ts` 的 `loadSettings`/`saveSettings` 就踩过）。`ES2019` 对当前目标环境无风险。
7. **`build_ts.bat` 必须存为 `UTF-8 with BOM`**。脚本内含中文注释/提示；若以无 BOM 的 UTF-8 保存，
   `cmd.exe` 会按本机 ANSI 代码页（GBK）解读字节，中文注释里的尾字节会与后续字符拼接成 **乱码或
   行尾残留字节**，轻则注释显示为乱码，重则吞掉行尾换行、把下一行命令"粘"进来导致脚本静默跑偏。
   Git 侧无强制，靠编辑器存盘格式保证——**改脚本前先确认编码为 UTF-8 with BOM**。
8. **`tsconfig` 的 `target` 选取准则 =「不产生 tsc 合成变量」，不是「最保守」**。判据是产物
   与基线 **token 级等价**：若某 target 让 `tsc` 插入任何合成标识符（`_a`/`_b`/`__spreadArray`/
   `__assign` 等 helper）或改写语法结构，就必须上调 target，直到产物不再出现合成变量为止。
   当前最低可行值是 `ES2019`（见第 6 条），**不要**为了"更兼容老浏览器"而下调。
9. **`globals.d.ts` 的符号登记必须同时覆盖两种形态**：`var X`（裸标识符形态，供源码里
   `X.foo()` 直接引用）**与** `Window.X`（显式挂载形态，供 `window.X = ...` / `window.X?.foo()`
   引用）。只登记其一会在 `tsc --noEmit` 时漏报/误报——漏登记 `var` 报 "Cannot find name 'X'"，
   漏登记 `Window` 报 "Property 'X' does not exist on type 'Window & typeof globalThis'"。
   两者是**不同的声明合并目标**，无法互相替代。
10. **`theme/` 为永久排除区** —— `frontend/web/js/theme/`（`index.js` + `theme-toggle.js`）是
   **ESM 子系统**（唯一 `<script type="module">` 入口，`layout.html:137`，全站每页加载）。
   **禁止在 `frontend_src/ts/` 下创建 `theme/` 目录、禁止将其纳入迁移**。该目录在
   `tsconfig.json` 中**整目录 exclude**（`"ts/theme/**"`），原地 `.js` 由 `tsc` 保留不动
   （已实测 `tsc` 不清理 `outDir`）。原因：`module:"none"` **对"依赖齐全的 ESM"不设防**，
   一旦 `theme-toggle.ts` 存在，`tsc` 会 `EXIT=0` **静默产出 CJS**（`require(...)` + 可选链
   降级），浏览器运行时必崩。若需改动主题逻辑，**直接改 `frontend/web/js/theme/*.js` 原地文件**。
   > 防回归：`check_theme_guard.py` 校验两个 `.js` 的 sha256（`build_ts.bat` 编译成功分支已接入）。
   > 详见 `deliverables/software-company/ts-migration-plan.md` 例外登记 **N-23**（§10.1）。
11. **迁移前基线归档是构建硬门禁（编译前）** —— `archive_baseline.py` 在 `tsc` **之前**运行，
   把「即将被覆盖」的 `frontend/web/js/*.js` 的当前磁盘字节归档到
   `deliverables/software-company/ts-migration-baseline/pre-migration-originals/`（`_orig_<名>.js`），
   并追加登记到 `MANIFEST.json`（`kind: "orig"`）。
   - 「即将被覆盖」的集合 = **`ts/**/*.ts` 中每个非 `.d.ts`、非 `ts/theme/**` 的源，在
     `frontend/web/js/` 下的同名 `.js`**（已实测与 `tsc --listFiles` 的 program 集合**完全一致**）。
     注意：该集合由**磁盘上已存在的 `.ts`** 推导 —— 尚未写成 `.ts` 的文件不会被本次编译覆盖，
     故无需归档；一旦 `ts/foo.ts` 创建，编译前 `archive_baseline.py` 即会快照 `frontend/web/js/foo.js`。
   - **幂等**：已归档且 sha 一致 → 跳过；基线已存在但磁盘不同 → 视为迁移后产物，保留原基线不覆盖。
   - **失败即中止**：存在「将被覆盖、无基线、且无法归档」时 `exit /b 1` 硬中止（编译不会发生）。
   - **历史债保护（tracked 已改）**：无基线但 git 报告该文件已 `M`（此前批次已迁移，磁盘字节已是 tsc 产物）→
     归入 **HISTORICAL** 分类，**不自动归档**（避免把产物当原版写入），不阻断构建；其原版需从 git 恢复
     或显式 `--allow-modified` 接受现状。
   - **溯源保护（untracked / git 状态未知）**：无基线 **且** 目标未被 git 跟踪（`??`，或 git 不可用/路径在库外）
     → 归入 **UNKNOWN** 分类，**不自动归档**。原因：未被跟踪的 `.js` 既可能是原版、也可能**已是 tsc 产物**，
     git 无法证明；若误当原版归档，会造出**永远绿的假守卫**（产物 vs 产物必然 token 等价）。
     需先纳入 git，或显式 `--allow-untracked` 接受现状。
   - **判据总表**（无基线时门禁如何决策是否归档）：

     | git 状态 | 含义 | 默认动作 |
     |---|---|---|
     | `clean`（tracked 无改动） | 与原版一致 → 真·迁移前原版 | **归档** |
     | `modified`（tracked + ` M`） | 已被此前编译覆盖 → 磁盘是产物 | 跳过（HISTORICAL，需 `--allow-modified`） |
     | `untracked`（`??`） | 无法证明是原版还是产物 | 跳过（UNKNOWN，需 `--allow-untracked`） |
     | `unknown`（git 不可用/库外） | 无法判定 | 跳过（UNKNOWN，需 `--allow-untracked`） |

   - Python 缺失时**只 WARN 不阻断**（与 theme 守卫一致）。
   - 手动用法：`python archive_baseline.py [--dry-run] [--force] [--allow-modified] [--allow-untracked] [--target <rel.js>]`。
   - **环境变量覆盖（仅供手动/自动化测试）**：
     - `PCLOUD_ARCHIVE_ORIGINALS_DIR`：覆盖 `_orig_*.js` 输出目录
       （默认 `deliverables/software-company/ts-migration-baseline/pre-migration-originals/`）。
     - `PCLOUD_ARCHIVE_MANIFEST_PATH`：覆盖 `MANIFEST.json` 账本路径
       （默认 `deliverables/software-company/ts-migration-baseline/MANIFEST.json`）。
     - ⚠️ **split-brain 风险**：若只设其一，`_orig_` 与账本会落到不同位置 —— 写出的基线
       **不会被登记**（孤儿基线，且退出码仍为 0 的假阳）。要么两个都设，要么都不设。
     - **生产路径由 `build_ts.bat` 在归档门禁前强制清空这两个变量**（`set "VAR="`），
       保证 `[2/6]` 归档恒走默认值；故外部 env 无法影响真实构建。仅当手动执行
       `archive_baseline.py` 做隔离测试时才需自行设置。

## 迁移验收门禁（每个文件都必须全过）

1. `tsc --noEmit` 全工程 **0 error**（不得隐藏任何 warning）。
2. `node --check <产物>` 返回码 0。
3. **token 级等价**：`python verify_tokens.py <迁移前基线.js> <产物.js>`
   → `equal=True`（忽略空白/注释，逐 token 比对；比纯文本 diff 强，且能抓出
   `function`↔箭头函数、`.includes`↔`.indexOf`↔`const el =` 这类"看着等价实则不等价"的改动）。
4. `sha256(产物)[:8] == assets.py:asset_version()`（版本链闭环）。
5. Flask `test_client` `GET` 对应路径 → **200**，且字节数与产物一致。
6. **不引入非 `?v=` 的 URL 形式**：产物中**禁止**出现硬编码的 `/js/xxx.js` 路径字符串
   （那会绕过 `asset()` 的内容哈希机制，重新落入 SW 缓存陷阱——见下一节）。
   只允许 `/api/...` 等非静态资源端点，或由 `asset()` 在模板层注入的带 `?v=` 的 URL。

## ⚠️ 已知部署陷阱：Service Worker 缓存（**已修复**，保留记录）

`frontend/web/templates/layout.html:56-57` 曾用 **裸路径**（无 `{{ asset() }}`）加载
`/js/shortcuts.js` 与 `/js/main.js`；而 `frontend/web/static/service-worker.js`：

- 把 `/js/shortcuts.js` 列入 `STATIC_ASSETS` 预缓存；
- `fetch` 走 **cache-first**：命中缓存即返回 **且不重新校验**；
- `CACHE_NAME = 'pycloud-v2'` 是**静态字符串**，部署时不 bump。

**后果**：已装 SW 的浏览器会**长期继续运行旧版 `shortcuts.js`**，即使后端已更新内容。
`asset()` 加载的 `utils.js`/`csrf_guard.js` 因带 `?v=` 不受影响，但 `shortcuts.js`/`main.js` 会。

**修复（方案 A，两步，已落地）**：

1. 模板层：`layout.html:56-57`、`settings.html:2471`、`settings_video-mgr.html:1267` 四处裸路径
   全部改为 `{{ asset(...) }}` —— 资源 URL 从此带内容哈希 `?v=`，与 SW 缓存键天然解耦。
2. SW 层：`service-worker.js` 的 `STATIC_ASSETS` 移出 `/js/shortcuts.js`、`/js/main.js`、
   `/static/js/main.js`（前两者真 URL 已带 `?v=`，预缓存一个永不命中的键无意义；后者仅 SW 引用、
   无模板加载，且与 `/js/main.js` 是近似重复的 fork）。

**过渡路径（已装 SW 的用户）**：页面 HTML 本身是 `navigate` 请求，而 SW 对 `navigate` 走
**network-first 且不缓存 HTML** → 每次导航都拿到新 HTML → 新 HTML 里 `?v=` 已变 → SW 对新键未命中
→ 回源取新文件。**无过渡窗口、无残留**。`CACHE_NAME` 与 fetch 策略**均未改动**。

> 交叉核对脚本：`frontend_src/static_assets_xref.py`（对照 `STATIC_ASSETS` 全量 × 模板裸路径，
> 输出 `_static_assets_xref.txt`）。当前真 P0 交集 = **空**（`/js/**` 可迁移集合已全部走 `asset()`）。

## 回滚

删除 `frontend/web/js/` 下对应 `.js` 并切回原版即可；本目录不产出任何后端改动，删除 `frontend_src/` 即完全回滚。
