"""插件发现（registry）：扫描 external/Plugin 下子目录，读取清单 / 可执行文件。

设计目标：
- 插件是“可选的”，不存在 → 返回空列表，进程与其它域零影响。
- 目录约定：`<项目根>/external/Plugin/<plugin_id>/`，清单优先 `head.json`（回退 `plugin.json`）。
- registry 只做纯文件系统发现，不做任何子进程调用，因此可以安全地被
  backend/core 的 worker（字幕任务）与 mtxt recognizer 轻量导入。
- **插件 id / 名称 / 能力 / 前端入口一律来自清单**，本文件不出现任何具体插件名。
"""
from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass, field
from typing import Optional

from src.base.paths import PROJECT_ROOT

from . import manifest as plugin_manifest

_log = logging.getLogger('plugin_registry')

# 插件物理根目录（唯一权威路径）
PLUGIN_ROOT = os.path.join(PROJECT_ROOT, 'external', 'Plugin')

# 可执行扩展名白名单
_EXE_EXTS = ('.exe', '.bat', '.cmd', '.py', '.jar')


@dataclass
class PluginInfo:
    """一次发现得到的插件静态信息（不触网、不执行）。"""
    id: str
    dir: str                          # 插件绝对目录
    name: str = ''
    version: str = ''
    summary: str = ''
    exec_file: str = ''               # 可执行文件绝对路径（相对 manifest.exec 解析）
    manifest_path: str = ''           # head.json / plugin.json 绝对路径（可能为空）
    capabilities: list = field(default_factory=list)  # 能力标记
    manifest: dict = field(default_factory=dict)      # 原始 manifest 打码副本
    builtin_adapter: bool = False     # 清单声明了宿主内置适配模块
    available: bool = False           # exe / 启动文件是否存在
    error: str = ''
    protocol_version: str = ''        # 非空 = 声明了外部影视源协议 v1（长驻会话型）
    exec_args: list = field(default_factory=list)  # manifest.transport.args
    kind: str = 'generic'             # tts | asr | source | books_source | generic
    ui: dict = field(default_factory=dict)        # {assets, entries:[{name,path,kind}]}
    credentials: list = field(default_factory=list)  # 仅元信息，绝不含值

    def to_dict(self) -> dict:
        """序列化给前端展示（不暴露磁盘完整目录结构，dir 改为相对路径）。"""
        rel = self.dir
        root_norm = os.path.normcase(os.path.abspath(PLUGIN_ROOT))
        try:
            if os.path.normcase(os.path.abspath(self.dir)).startswith(root_norm):
                rel = '@Plugin/' + os.path.relpath(self.dir, PLUGIN_ROOT).replace(os.sep, '/')
        except Exception:
            pass
        return {
            'id': self.id,
            'dir': rel,
            'name': self.name,
            'version': self.version,
            'summary': self.summary,
            'exec': os.path.basename(self.exec_file) if self.exec_file else '',
            'exec_args': self.exec_args,
            'available': self.available,
            'capabilities': self.capabilities,
            'builtin_adapter': self.builtin_adapter,
            'protocol_version': self.protocol_version,
            'kind': self.kind,
            'ui': self.ui,
            'credentials': self.credentials,
            'manifest_file': os.path.basename(self.manifest_path) if self.manifest_path else '',
            'error': self.error,
        }


def _find_exec(dir_path: str, manifest: dict) -> Optional[str]:
    """按 manifest.exec → manifest.transport.exec → 目录内首个可执行文件，解析启动文件。

    为什么必须同时看 `transport.exec`：那是**外部影视源协议 v1** 声明入口的位置
    （`{"transport": {"type": "stdio", "exec": "main.py", "args": ["--serve"]}}`）。
    若只看顶层 `exec`，v1 插件会掉进下面的兜底分支 —— 而兜底按
    `(not .exe, 文件名长度)` 排序取第一个，**必然误选最短的叶子模块**
    （实测会选中解密辅助脚本而不是入口 main.py）。
    """
    exe_rel = (manifest.get('exec') or '').strip()
    if not exe_rel:
        transport = manifest.get('transport')
        if isinstance(transport, dict):
            exe_rel = str(transport.get('exec') or '').strip()
    if exe_rel:
        cand = os.path.join(dir_path, exe_rel)
        if os.path.isfile(cand):
            return cand
        return None
    # 无入口声明：目录下挑选单个可执行文件（exe 优先）
    cands = []
    for fn in os.listdir(dir_path):
        if not fn.lower().endswith(_EXE_EXTS):
            continue
        cands.append(os.path.join(dir_path, fn))
    if not cands:
        return None
    cands.sort(key=lambda p: (not p.lower().endswith('.exe'), len(p)))
    return cands[0]


def _capability_list(manifest: dict) -> list:
    """能力标记归一（两类插件共存）。

    - **legacy CLI 插件**：`capabilities` 是字符串列表
      （TTS / ASR / 书源类插件都是这个形态）
    - **协议 v1 影视源插件**：`capabilities` 是**字典式开关**
      （`{"search": true, "subtitle": false, ...}`，见协议规范 §2）

    对字典必须只取**真值键**：直接 `list(caps)` 得到的是 keys，
    会把 `subtitle: false` / `proxy_fetch: false` 也列出来 —— 管理页
    就会把"明确不支持"显示成"支持"。
    """
    caps = manifest.get('capabilities')
    if isinstance(caps, dict):
        return [str(k) for k, v in caps.items() if v]
    if isinstance(caps, str):
        return [caps]
    if isinstance(caps, list):
        return [str(c) for c in caps]
    return []


def _load_manifest(dir_path: str) -> dict:
    """读取插件清单：head.json 优先，回退 plugin.json（由 manifest 模块统一处理）。"""
    data = plugin_manifest.load(dir_path)
    if not data:
        path = plugin_manifest.head_path(dir_path)
        if path:
            _log.warning('插件清单解析失败或为空: %s', path)
    return data


def _discover_one(dir_path: str, plugin_id: str) -> PluginInfo:
    manifest = _load_manifest(dir_path)
    exec_file = _find_exec(dir_path, manifest)
    caps = _capability_list(manifest)
    transport = manifest.get('transport') if isinstance(manifest.get('transport'), dict) else {}
    info = PluginInfo(
        id=plugin_id,
        dir=dir_path,
        name=(manifest.get('name') or plugin_id).strip(),
        version=str(manifest.get('version') or ''),
        summary=(manifest.get('summary') or '').strip(),
        exec_file=exec_file or '',
        manifest_path=manifest.get('_manifest_path', ''),
        capabilities=caps,
        manifest=manifest,
        # 清单声明了 adapters.python 才算"宿主有内置适配"，不再硬编码插件 id
        builtin_adapter=bool(plugin_manifest.adapter_modules(manifest)),
        available=bool(exec_file and os.path.isfile(exec_file)),
        protocol_version=str(manifest.get('protocol_version') or '').strip(),
        exec_args=[str(a) for a in (transport.get('args') or [])]
        if isinstance(transport.get('args'), list) else [],
        kind=plugin_manifest.kind_of(manifest),
        ui=plugin_manifest.ui_spec(manifest),
        credentials=plugin_manifest.credential_specs(manifest),
    )
    if not exec_file:
        info.error = '未在插件目录中找到可执行文件（建议补充 head.json 的 exec 字段）'
    for problem in plugin_manifest.validation_errors(plugin_id, manifest):
        info.error = (info.error + '; ' if info.error else '') + problem
    return info


def discover_plugins() -> list[PluginInfo]:
    """扫描 external/Plugin 下所有子目录插件（纯静态发现，稳定顺序：先内置适配）。

    不存在目录/空目录 → 返回 []，绝不抛异常。
    """
    if not os.path.isdir(PLUGIN_ROOT):
        return []
    plugins: list[PluginInfo] = []
    try:
        entries = sorted(os.listdir(PLUGIN_ROOT))
    except OSError as e:
        _log.warning('扫描插件目录失败: %s', e)
        return []
    for entry in entries:
        sub = os.path.join(PLUGIN_ROOT, entry)
        if not os.path.isdir(sub):
            continue
        if entry.startswith('.') or entry.startswith('_'):
            continue
        info = _discover_one(sub, entry)
        # 清单里的 id 必须等于目录名：不一致的目录不是有效插件（常见于临时改名/备份副本），
        # 若放行会导致「目录已改走、插件路由却还在」（蓝图按清单 id 注册）。
        declared = str(info.manifest.get('id') or '').strip()
        if declared and declared != entry:
            _log.warning('跳过插件目录 %s：head.json 的 id=%s 与目录名不一致', entry, declared)
            continue
        plugins.append(info)
    plugins.sort(key=lambda p: (not p.builtin_adapter, p.id))
    return plugins


# ===== 内置插件便捷访问（每次即时发现；目录清单很小，开销可忽略） =====

def get_plugin(plugin_id: str):
    """按 id 返回插件静态信息（不存在 → None）。"""
    for p in discover_plugins():
        if p.id == plugin_id:
            return p
    return None


def get_plugins() -> list[PluginInfo]:
    """返回全部发现结果（即时扫描：外部插件放入目录后无需重启即可被发现）。"""
    return discover_plugins()


def require_plugin(plugin_id: str) -> PluginInfo:
    """找不到可用插件时抛 RuntimeError（用于业务入口校验，错误信息面向用户）。"""
    p = get_plugin(plugin_id)
    if p is None:
        raise RuntimeError(
            f'未检测到 {plugin_id} 插件：请在项目 external/Plugin 目录放置该插件后重启软件'
        )
    if not p.available:
        raise RuntimeError(
            f'{p.name} 插件可执行文件不存在：{p.exec_file or "（未配置 exec）"}'
        )
    return p
