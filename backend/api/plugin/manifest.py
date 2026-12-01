"""插件清单（head.json）—— 插件自述与宿主契约的唯一入口。

设计约束（与 AGENTS.md「插件缺失绝不影响主程序」同一口径）：

1. **唯一权威**：`external/Plugin/<id>/head.json`。老插件只有 `plugin.json` 时回退读取
   （两者字段同名同义），保证不一次性打断存量插件。
2. **宿主零硬编码**：插件 id / 名称 / 版本 / 凭据声明 / 前端入口 **一律从清单读**。
   主程序源码里不得出现具体插件名（registry 的 BUILTIN_ADAPTER_IDS 已按此移除）。
3. **凭据只声明不落值**：head.json 只描述 `credentials: [{key,label,type,required}]`，
   真实值由插件自己保存（如插件目录里的 credentials.json），宿主只透传不落盘。
4. **前端归属插件**：`ui.assets` 指向插件目录下的静态资源子目录（默认 `web`），
   由宿主以只读方式挂到 `/plugin-assets/<id>/...`；页面本体不在主程序源码树里。

字段（v1，全部可选除 id/name）：

    schema        "pcloud.plugin.head/1"
    id            目录名，必须一致
    name          展示名
    version       语义版本
    kind          tts | asr | source | books_source | generic（决定前端入口归类）
    summary       一句话说明
    homepage      来源站点（可为空）
    exec          可执行入口（相对插件目录）；transport.exec 同义
    transport     {type:"stdio", exec, args}
    capabilities  list | dict（dict 时取值为真的键）
    credentials   [{key,label,type,required}]
    adapters      {python:[模块名]} —— 宿主据此判断是否存在内置适配
    ui            {assets:"web", entries:[{name,path,kind}]}
    api           {auth:"login"|"admin"|"none", prefix:"/api/plugin/<id>"}
                  —— 注册蓝图时据此兜底鉴权（默认 login；none 必须显式声明）
    content_class / notes
"""
from __future__ import annotations

import json
import os
import re
from typing import Optional

HEAD_FILE = 'head.json'
LEGACY_FILE = 'plugin.json'
SCHEMA_V1 = 'pcloud.plugin.head/1'

# 插件 id（= 目录名）只允许这套字符，避免路径穿越与大小写歧义
PLUGIN_ID_RE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$')

_KNOWN_KINDS = {'tts', 'asr', 'source', 'books_source', 'subtitle', 'generic'}


def head_path(plugin_dir: str) -> str:
    """返回该插件实际生效的清单路径（head.json 优先，回退 plugin.json；都没有则空串）。"""
    for name in (HEAD_FILE, LEGACY_FILE):
        p = os.path.join(plugin_dir, name)
        if os.path.isfile(p):
            return p
    return ''


def load(plugin_dir: str) -> dict:
    """读取并规整清单；解析失败/不存在 → 空 dict（调用方按"无清单"降级）。"""
    path = head_path(plugin_dir)
    if not path:
        return {}
    try:
        with open(path, 'r', encoding='utf-8') as f:
            data = json.load(f)
    except Exception:
        return {}
    if not isinstance(data, dict):
        return {}
    data.setdefault('_manifest_path', path)
    data.setdefault('_manifest_file', os.path.basename(path))
    return data


def capability_list(manifest: dict) -> list:
    """能力声明兼容三种写法：list / dict(取真值键) / 单字符串。"""
    caps = manifest.get('capabilities')
    if isinstance(caps, dict):
        return [str(k) for k, v in caps.items() if v]
    if isinstance(caps, str):
        return [caps]
    if isinstance(caps, list):
        return [str(c) for c in caps]
    return []


def api_spec(manifest: dict) -> dict:
    """插件 HTTP 接口的访问契约（`api` 段，协议 v1.1 新增）。

    ```
    "api": { "auth": "login", "prefix": "/api/plugin/<id>" }
    ```

    - `auth`：`login`（默认）/ `admin` / `none`。
      **默认必须是 login** —— 插件忘写鉴权时由宿主兜底，而不是默认敞开。
    - `prefix`：宿主注册蓝图时使用的 url_prefix。留空则用插件 `build_blueprint()`
      返回的（可能是 ''，表示路由自带完整路径），再缺省为 `/api/plugin/<id>`。

    只做规整与白名单收敛：非法 auth 一律落回 `login`，绝不放宽。
    """
    spec = manifest.get('api')
    if not isinstance(spec, dict):
        spec = {}
    auth = str(spec.get('auth') or 'login').strip().lower()
    if auth not in ('login', 'admin', 'none'):
        auth = 'login'
    return {
        'auth': auth,
        'prefix': str(spec.get('prefix') or '').strip(),
    }


def credential_specs(manifest: dict) -> list:
    out = []
    for item in manifest.get('credentials') or []:
        if not isinstance(item, dict):
            continue
        key = str(item.get('key') or '').strip()
        if not key:
            continue
        out.append({
            'key': key,
            'label': str(item.get('label') or key),
            'type': str(item.get('type') or 'text'),
            'required': bool(item.get('required')),
        })
    return out


def adapter_modules(manifest: dict) -> list:
    """宿主内置适配模块名列表（空 = 纯外部插件，宿主只用通用协议驱动）。"""
    adapters = manifest.get('adapters')
    if isinstance(adapters, dict):
        mods = adapters.get('python') or []
    elif isinstance(adapters, list):
        mods = adapters
    else:
        mods = []
    return [str(m) for m in mods if isinstance(m, str) and m.strip()]


def ui_spec(manifest: dict) -> dict:
    """前端归属声明：静态资源目录 + 入口。

    条目字段：
        name    展示名
        path    相对 ui.assets 的路径
        kind    page（独立页面）| script（注入到宿主槽位的脚本）| style
        role    宿主槽位角色名（kind=script/style 时用；宿主只认角色，不认插件名）
        styles  随脚本一起注入的样式（相对 ui.assets）
    """
    ui = manifest.get('ui') if isinstance(manifest.get('ui'), dict) else {}
    assets = str(ui.get('assets') or 'web').strip().strip('/') or 'web'
    entries = []
    for item in ui.get('entries') or []:
        if not isinstance(item, dict):
            continue
        path = str(item.get('path') or '').strip().lstrip('/')
        if not path:
            continue
        styles = [str(s).strip().lstrip('/') for s in (item.get('styles') or [])
                  if isinstance(s, str) and str(s).strip()]
        entries.append({
            'name': str(item.get('name') or path),
            'path': path,
            'kind': str(item.get('kind') or 'page'),
            'role': str(item.get('role') or '').strip(),
            'styles': styles,
        })
    return {'assets': assets, 'entries': entries}


def kind_of(manifest: dict) -> str:
    kind = str(manifest.get('kind') or '').strip()
    if kind in _KNOWN_KINDS:
        return kind
    # 未声明时按能力猜一个粗分类，仅用于前端归类展示
    caps = set(capability_list(manifest))
    if any(c.startswith('tts') for c in caps):
        return 'tts'
    if any(c.startswith('asr') for c in caps):
        return 'asr'
    if any(c.startswith('books_source') for c in caps):
        return 'books_source'
    if manifest.get('protocol_version'):
        return 'source'
    return 'generic'


def validation_errors(plugin_id: str, manifest: dict) -> list:
    """清单自检：返回人类可读的问题列表（空 = 通过）。仅告警，不阻断加载。"""
    errs = []
    if not manifest:
        return ['缺少 head.json / plugin.json']
    if not PLUGIN_ID_RE.match(plugin_id or ''):
        errs.append('目录名不是合法插件 id（允许字母数字、下划线、连字符）')
    mid = str(manifest.get('id') or '').strip()
    if not mid:
        errs.append('head.json 缺少 id')
    elif mid != plugin_id:
        errs.append('id 与目录名不一致：%s != %s' % (mid, plugin_id))
    if not str(manifest.get('name') or '').strip():
        errs.append('head.json 缺少 name')
    ui = manifest.get('ui')
    if ui is not None and not isinstance(ui, dict):
        errs.append('ui 必须是对象')
    for item in (manifest.get('credentials') or []):
        if isinstance(item, dict) and not item.get('key'):
            errs.append('credentials 存在缺少 key 的条目')
    return errs


def exec_entry(plugin_dir: str, manifest: dict) -> Optional[str]:
    """解析可执行入口的绝对路径（exec 或 transport.exec），不存在返回 None。"""
    rel = manifest.get('exec')
    if not rel:
        transport = manifest.get('transport')
        if isinstance(transport, dict):
            rel = transport.get('exec')
    if not rel:
        return None
    path = os.path.normpath(os.path.join(plugin_dir, str(rel)))
    if not os.path.isfile(path):
        return None
    return path
