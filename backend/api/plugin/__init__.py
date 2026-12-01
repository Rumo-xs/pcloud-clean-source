"""backend.api.plugin — 外部应用插件域（可选扩展，缺失不影响软件运行）

插件真实物理根目录固定为项目 `external/Plugin`：每个插件一个子目录，
自述文件为 `head.json`（字段见 backend/api/plugin/manifest.py）。

★ 本域**不认识任何具体插件**：
  - 插件元信息 / 能力 / 凭据声明 / 前端入口 / TTS 引擎参数 / ASR 子模块，全部来自 `head.json`；
  - 插件自带的 Python 代码由 `adapters.py` 按清单声明**动态加载**（不进入主程序源码树）；
  - 插件自带的 API 蓝图由插件 `build_blueprint()` 提供，宿主只负责注册；
  - 找不到任何插件时返回空列表，不抛错、不阻塞其它域。

本域只保留「通用能力」：
- registry.py   纯文件系统发现（head.json 优先，plugin.json 回退）
- manifest.py   清单解析 / 能力归一 / 凭据元信息 / ui 与 adapters 声明
- adapters.py   插件代码加载器（包装配 / 蓝图收集 / TTS 引擎 / ASR 子模块）
- ui_assets.py  模板助手 plugin_assets(role) —— 前端资源按角色注入
- routes/       通用管理接口（status/detail）+ TTS 门面 + 插件静态挂载
- plugins/      TTS 门面用的通用件（tts_text / tts_audio / tts_jobs / tts_engines…）

职责边界：本域只负责“插件资产发现与调用”，不允许 plugins/ 之外的路径被当作可执行文件。
"""
