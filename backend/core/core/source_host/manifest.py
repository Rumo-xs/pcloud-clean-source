"""外部影视源 v1 插件的发现与 manifest 解析（纯文件系统，不 spawn、不触网）。

与 `backend/api/plugin/registry.py` 的关系：
  registry 是 **legacy 视角**（读顶层 `exec` / 字符串列表 capabilities），服务插件管理页；
  本模块是 **协议 v1 视角**（读 `protocol_version` / `transport` / 字典式 capabilities），
  只认声明了 `protocol_version` 的插件。两者互不依赖，同一个插件目录可以同时被两边看到。

发现规则与 registry 保持一致：只扫 `<PROJECT_ROOT>/external/Plugin/<plugin_id>/` 同层。
"""
from __future__ import annotations

import json
import logging
import os
import sys
from dataclasses import dataclass, field

from src.base.paths import PROJECT_ROOT
from src.core.source_host import protocol as P

_log = logging.getLogger('source_host.manifest')

PLUGIN_ROOT = os.path.join(PROJECT_ROOT, 'external', 'Plugin')

# `.py` 入口的解释器候选（与 plugins/waiwushuyuan.py 的源码直跑纪律一致）
_PY_CANDIDATES = [
    os.path.join(PROJECT_ROOT, '.venv', 'Scripts', 'python.exe'),
]

# 子进程 env 白名单（规范 §7：不下发宿主全量环境，避免凭据泄漏进子进程）
_ENV_ALLOW = ('PATH', 'PATHEXT', 'SYSTEMROOT', 'SYSTEMDRIVE', 'WINDIR',
              'TEMP', 'TMP', 'HOMEDRIVE', 'HOMEPATH', 'USERPROFILE',
              'NUMBER_OF_PROCESSORS', 'PROCESSOR_ARCHITECTURE')


@dataclass
class SourceManifest:
    """一个 v1 影视源插件的静态描述（不触网、不执行）。"""
    plugin_id: str
    dir: str
    name: str = ''
    version: str = ''
    summary: str = ''
    homepage: str = ''
    protocol_version: str = ''
    min_host_version: str = ''
    transport: dict = field(default_factory=dict)
    capabilities: dict = field(default_factory=dict)
    content_class: str = 'general'
    disclaimer: str = ''
    credentials: list = field(default_factory=list)
    exec_path: str = ''                     # transport.exec 解析后的绝对路径
    error: str = ''

    @property
    def kind(self) -> str:
        return str(self.transport.get('type') or 'stdio').lower()

    @property
    def args(self) -> list:
        raw = self.transport.get('args') or []
        return [str(a) for a in raw] if isinstance(raw, list) else []

    @property
    def is_adult(self) -> bool:
        return str(self.content_class or '').strip().lower() == P.ADULT_CLASS

    @property
    def compatible(self) -> bool:
        """协议 MAJOR 一致且宿主版本不低于 min_host_version。"""
        if self.error:
            return False
        if not P.majors_compatible(self.protocol_version, P.PROTOCOL_VERSION):
            return False
        return _version_ok(self.min_host_version)

    @property
    def unavailable_reason(self) -> str:
        if self.error:
            return self.error
        if not P.majors_compatible(self.protocol_version, P.PROTOCOL_VERSION):
            return ('协议版本不兼容：插件 %s，宿主 %s'
                    % (self.protocol_version, P.PROTOCOL_VERSION))
        if not _version_ok(self.min_host_version):
            return ('需要宿主 >= %s，当前 %s'
                    % (self.min_host_version, P.HOST_VERSION))
        return ''

    def build_command(self) -> list:
        """构造启动命令；`.py` 入口自动前置项目 venv 解释器。

        规范要求宿主**不**追加 `--json`（那由 transport 决定），这里也不追加。
        """
        if not self.exec_path:
            return []
        cmd = [self.exec_path]
        if self.exec_path.lower().endswith('.py'):
            # `-u`：stdout 不缓冲 —— NDJSON 帧必须逐条到达，否则宿主读不到响应
            cmd = [_python_exe(), '-u', self.exec_path]
        cmd.extend(self.args)
        return cmd

    def child_env(self) -> dict:
        """白名单化后的子进程环境 —— 强制 UTF-8、不缓冲、不写 pyc。"""
        env = {k: os.environ[k] for k in _ENV_ALLOW if k in os.environ}
        env['PYTHONIOENCODING'] = 'utf-8'
        env['PYTHONUTF8'] = '1'
        env['PYTHONUNBUFFERED'] = '1'
        env['PYTHONDONTWRITEBYTECODE'] = '1'
        return env

    def to_dict(self) -> dict:
        return {
            'id': self.plugin_id,
            'name': self.name or self.plugin_id,
            'version': self.version,
            'summary': self.summary,
            'homepage': self.homepage,
            'protocol_version': self.protocol_version,
            'content_class': self.content_class,
            'disclaimer': self.disclaimer,
            'credentials': self.credentials,
            'capabilities': self.capabilities,
            'compatible': self.compatible,
            'error': self.unavailable_reason,
        }


def _python_exe() -> str:
    for cand in _PY_CANDIDATES:
        if cand and os.path.isfile(cand):
            return cand
    return sys.executable or 'python'


def _version_tuple(text: str) -> tuple:
    parts = []
    for chunk in str(text or '').split('.'):
        digits = ''.join(ch for ch in chunk if ch.isdigit())
        parts.append(int(digits) if digits else 0)
    return tuple(parts) or (0,)


def _version_ok(min_version: str) -> bool:
    """宿主版本是否满足插件要求的最低版本（空 = 无要求）。"""
    if not min_version:
        return True
    cur, need = _version_tuple(P.HOST_VERSION), _version_tuple(min_version)
    for i in range(max(len(cur), len(need))):
        a = cur[i] if i < len(cur) else 0
        b = need[i] if i < len(need) else 0
        if a != b:
            return a > b
    return True


def load(plugin_dir: str, plugin_id: str = '') -> SourceManifest | None:
    """读单个插件目录的 manifest；非 v1 插件（无 protocol_version）返回 None。"""
    pid = plugin_id or os.path.basename(plugin_dir.rstrip(os.sep))
    mf_path = os.path.join(plugin_dir, 'plugin.json')
    if not os.path.isfile(mf_path):
        return None
    try:
        with open(mf_path, 'r', encoding='utf-8') as f:
            raw = json.load(f)
    except Exception as e:
        _log.warning('source manifest 解析失败 %s: %s', mf_path, e)
        return None
    if not isinstance(raw, dict) or not raw.get('protocol_version'):
        return None

    caps = raw.get('capabilities')
    info = SourceManifest(
        plugin_id=pid,
        dir=plugin_dir,
        name=str(raw.get('name') or pid).strip(),
        version=str(raw.get('version') or ''),
        summary=str(raw.get('summary') or '').strip(),
        homepage=str(raw.get('homepage') or ''),
        protocol_version=str(raw['protocol_version']).strip(),
        min_host_version=str(raw.get('min_host_version') or '').strip(),
        transport=raw.get('transport') or {},
        capabilities=caps if isinstance(caps, dict) else {},
        content_class=str(raw.get('content_class') or 'general').strip(),
        disclaimer=str(raw.get('disclaimer') or ''),
        credentials=raw.get('credentials') if isinstance(raw.get('credentials'), list) else [],
    )
    if info.kind != 'stdio':
        info.error = '暂不支持的传输类型: %s' % info.kind
    else:
        info.exec_path = _resolve_exec(plugin_dir, info.transport)
        if not info.exec_path:
            info.error = ('未找到启动文件：%s'
                          % (info.transport.get('exec') or '(transport.exec 为空)'))
    if not info.capabilities:
        info.error = info.error or 'capabilities 未声明'
    return info


def _resolve_exec(plugin_dir: str, transport: dict) -> str:
    """把 transport.exec 解析成绝对路径（相对插件目录）。"""
    rel = str((transport or {}).get('exec') or '').strip()
    if not rel:
        return ''
    cand = rel if os.path.isabs(rel) else os.path.normpath(os.path.join(plugin_dir, rel))
    return cand if os.path.isfile(cand) else ''


def discover() -> list[SourceManifest]:
    """扫描全部 v1 影视源插件（不存在目录/非 v1 插件 → 跳过，绝不抛异常）。"""
    if not os.path.isdir(PLUGIN_ROOT):
        return []
    found: list[SourceManifest] = []
    try:
        entries = sorted(os.listdir(PLUGIN_ROOT))
    except OSError as e:
        _log.warning('扫描插件目录失败: %s', e)
        return []
    for entry in entries:
        if entry.startswith('.') or entry.startswith('_'):
            continue
        sub = os.path.join(PLUGIN_ROOT, entry)
        if not os.path.isdir(sub):
            continue
        info = load(sub, entry)
        if info is not None:
            found.append(info)
    return found


def get(plugin_id: str) -> SourceManifest | None:
    """按 id 取单个源（不存在返回 None）。"""
    if not plugin_id:
        return None
    sub = os.path.join(PLUGIN_ROOT, plugin_id)
    if not os.path.isdir(sub):
        return None
    return load(sub, plugin_id)
