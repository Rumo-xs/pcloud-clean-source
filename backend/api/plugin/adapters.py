"""插件适配模块加载器：把「插件自带的 Python 代码」加载成宿主可用的模块/蓝图。

设计约束（与 head.json 契约配套）：

1. 插件在 `head.json` 的 `adapters.python` 里声明**相对插件目录**的包/文件，
   例如 `"plugin_src"` 或 `"plugin_src/__init__.py"`。
2. 加载时用 importlib 按**文件路径**装配成独立包（模块名 `pcloud_plugin_<id>`），
   不往 `sys.path` 里塞插件目录 —— 否则插件里的 `utils.py` / `config.py` 会顶掉
   主程序同名模块（曾有一款常驻服务型插件因此踩坑：裸顶层导入把它们挤进了 sys.modules）。
3. 兼容过渡态：`adapters.python` 若写成 `backend.api.plugin.plugins.xxx`（主程序模块名），
   按普通模块 import —— 这是尚未迁出的老插件，迁移完成后改回相对路径即可。
4. **失败即降级**：目录不存在 / 导入异常 / 没有 build_blueprint → 返回 None，
   主程序照常启动（插件是可选能力）。
"""
from __future__ import annotations

import importlib
import importlib.util
import logging
import os
import sys
import threading
from typing import Optional

from . import manifest as plugin_manifest
from .registry import discover_plugins, get_plugin

_log = logging.getLogger('plugin_adapters')

_LOCK = threading.Lock()
_CACHE: dict = {}          # plugin_id -> module | None
_FAILED: dict = {}         # plugin_id -> 失败原因（避免每次请求都重试导入）


def _module_name(plugin_id: str) -> str:
    return 'pcloud_plugin_' + plugin_id.replace('-', '_').replace('.', '_')


def _load_from_path(plugin_id: str, plugin_dir: str, ref: str):
    """按插件内相对路径装配包/模块。"""
    target = os.path.normpath(os.path.join(plugin_dir, ref))
    plugin_norm = os.path.normcase(os.path.abspath(plugin_dir))
    if not os.path.normcase(os.path.abspath(target)).startswith(plugin_norm + os.sep):
        raise ImportError('适配模块路径越界: %s' % ref)

    if os.path.isdir(target):
        init_py = os.path.join(target, '__init__.py')
        search_paths = [target]
    elif os.path.isfile(target) and target.endswith('.py'):
        init_py = target
        search_paths = None
    else:
        raise ImportError('适配模块不存在: %s' % target)

    name = _module_name(plugin_id)
    spec = importlib.util.spec_from_file_location(
        name, init_py, submodule_search_locations=search_paths)
    if spec is None or spec.loader is None:
        raise ImportError('无法构建模块 spec: %s' % init_py)
    module = importlib.util.module_from_spec(spec)
    # 必须在 exec 前登记，包内 `from . import x` 才找得到父包
    sys.modules[name] = module
    try:
        spec.loader.exec_module(module)
    except Exception:
        sys.modules.pop(name, None)
        raise
    return module


def load_adapter(plugin_id: str):
    """加载并返回插件的适配模块；不可用 → None（结果缓存，含失败）。"""
    with _LOCK:
        if plugin_id in _CACHE:
            return _CACHE[plugin_id]
        if plugin_id in _FAILED:
            return None

        info = get_plugin(plugin_id)
        if info is None:
            _FAILED[plugin_id] = '插件不存在'
            _CACHE[plugin_id] = None
            return None

        refs = plugin_manifest.adapter_modules(info.manifest)
        if not refs:
            _CACHE[plugin_id] = None
            return None

        try:
            ref = refs[0]
            if ref.startswith('backend.') or ref.startswith('src.'):
                module = importlib.import_module(ref)          # 过渡态：老插件
            else:
                module = _load_from_path(plugin_id, info.dir, ref)
        except Exception as e:
            _FAILED[plugin_id] = str(e)
            _log.warning('插件适配模块加载失败 [%s]: %s', plugin_id, e)
            _CACHE[plugin_id] = None
            return None

        _CACHE[plugin_id] = module
        return module


def load_adapter_by_role(role: str):
    """按「能力角色」取第一个可用适配模块（宿主不认识插件名时用）。

    role 取 head.json 的 `kind`（tts / asr / source / books_source）——
    同一 kind 有多个插件时返回 id 排序第一个可用的。
    """
    for info in discover_plugins():
        if info.kind != role:
            continue
        mod = load_adapter(info.id)
        if mod is not None:
            return mod
    return None


_ASR_PARTS = {
    'api': 'api_module',
    'engine': 'engine_module',
    'media': 'media_module',
    'slicer': 'slicer_module',
    'langs': 'langs_module',
    'runtime': 'runtime_module',
}


def load_asr_part(part: str):
    """按 head.json 的 `asr` 段取插件内的 ASR 子模块。

    part: api（CLI 封装）| engine（ASR 引擎）| media（隔离工作区）|
          slicer（长音频切片）| langs（语种能力）| runtime（实例共享）

    宿主只认这些能力名，不认插件名与类名；插件缺失 → None。
    """
    key = _ASR_PARTS.get((part or '').strip())
    if not key:
        return None
    for info in discover_plugins():
        spec = (info.manifest or {}).get('asr')
        if not isinstance(spec, dict):
            continue
        sub = str(spec.get(key) or '').strip()
        if not sub:
            continue
        pkg = load_adapter(info.id)
        if pkg is None:
            continue
        try:
            return importlib.import_module(pkg.__name__ + '.' + sub)
        except Exception as e:
            _log.warning('ASR 子模块加载失败 [%s/%s]: %s', info.id, sub, e)
            return None
    return None


def load_engine(engine_id: str):
    """按 TTS 引擎 id 取插件提供的**引擎适配模块**。

    归属关系由插件 head.json 的 `tts` 段声明：
        "tts": {"engine": "<engine-id>", "adapter": "tts_engine", ...}
    - `engine`   引擎 id（缺省 = 插件 id）
    - `adapter`  plugin_src 包内的子模块名；缺省则用插件包本身（过渡态）

    找不到 / 加载失败 → None（该引擎从能力矩阵里消失，其它引擎不受影响）。
    """
    for info in discover_plugins():
        tts = (info.manifest or {}).get('tts')
        if not isinstance(tts, dict):
            continue
        if str(tts.get('engine') or info.id).strip() != (engine_id or '').strip():
            continue
        mod = load_adapter(info.id)
        if mod is None:
            return None
        sub = str(tts.get('adapter') or '').strip()
        if not sub:
            return mod
        try:
            return importlib.import_module(mod.__name__ + '.' + sub)
        except Exception as e:
            _log.warning('引擎适配模块加载失败 [%s/%s]: %s', info.id, sub, e)
            return None
    return None


def engine_ids() -> list:
    """全部已声明的 TTS 引擎 id（按 tts.order 排序，与前端切换器顺序一致）。"""
    out = []
    for info in discover_plugins():
        tts = (info.manifest or {}).get('tts')
        if not isinstance(tts, dict):
            continue
        eid = str(tts.get('engine') or info.id).strip()
        if not eid:
            continue
        try:
            order = float(tts.get('order'))
        except (TypeError, ValueError):
            order = 100.0
        out.append((order, eid))
    out.sort(key=lambda x: (x[0], x[1]))
    return [eid for _o, eid in out]


def engine_spec(engine_id: str) -> dict:
    """某个引擎在清单里声明的静态参数（head.json 的 tts 段）。"""
    for info in discover_plugins():
        tts = (info.manifest or {}).get('tts')
        if not isinstance(tts, dict):
            continue
        if str(tts.get('engine') or info.id).strip() == (engine_id or '').strip():
            return dict(tts)
    return {}


# 蓝图名 → {auth, plugin}。由 register_plugin_blueprints 填充，供 before_request 守卫查表。
_BLUEPRINT_AUTH: dict = {}


def plugin_blueprint_entries() -> list:
    """收集插件蓝图，带回插件静态信息：[(PluginInfo, blueprint, prefix), ...]。

    与 `plugin_blueprints()` 的区别只有一个：多带一个 info，
    这样注册时才能按清单里的 `api` 段决定鉴权策略。
    """
    out = []
    for info in discover_plugins():
        mod = load_adapter(info.id)
        if mod is None:
            continue
        builder = getattr(mod, 'build_blueprint', None)
        if not callable(builder):
            continue
        try:
            bp, prefix = builder()
            out.append((info, bp, prefix))
        except Exception as e:
            _log.warning('插件蓝图构建失败 [%s]: %s', info.id, e)
    return out


def plugin_blueprints() -> list:
    """兼容旧签名：[(blueprint, url_prefix), ...]。"""
    return [(bp, prefix) for _info, bp, prefix in plugin_blueprint_entries()]


def _install_api_guard(app) -> None:
    """给所有插件蓝图挂一层**宿主级**鉴权兜底（协议 v1.1）。

    为什么放在宿主而不是要求插件自己写装饰器：插件漏写 `@require_login` 就是未授权 API，
    而且全局 CSRF 守卫只拦"已登录会话"的写请求 —— 未鉴权端点连 CSRF 都不会被拦，等于全敞开。
    这里按 `request.blueprint` 精确匹配，只覆盖插件蓝图，不碰主程序路由。

    策略由清单 `api.auth` 决定：login（默认）/ admin / none（必须显式声明）。
    """
    if getattr(app, '_plugin_api_guard', False):
        return
    from flask import jsonify, redirect, request, session

    @app.before_request
    def _plugin_api_guard():
        rule = _BLUEPRINT_AUTH.get(request.blueprint or '')
        if not rule or rule['auth'] == 'none':
            return None
        if not session.get('username'):
            if request.path.startswith('/api/'):
                return jsonify({'success': False, 'code': 'ERR_UNAUTHORIZED',
                                'error': '未登录', 'plugin': rule['plugin']}), 401
            return redirect('/login')
        if rule['auth'] == 'admin' and session.get('role') != 'admin':
            return jsonify({'success': False, 'code': 'ERR_FORBIDDEN',
                            'error': '需要管理员权限', 'plugin': rule['plugin']}), 403
        return None

    app._plugin_api_guard = True


def register_plugin_blueprints(app) -> int:
    """把插件蓝图注册到 app（插件缺失/失败自动跳过）。返回注册数量。

    注册时按清单 `api` 段决定 url_prefix 与鉴权，并登记到 `_BLUEPRINT_AUTH` 供守卫查表。
    """
    count = 0
    rules = {}
    for info, bp, prefix in plugin_blueprint_entries():
        spec = plugin_manifest.api_spec(info.manifest)
        # 优先级：清单 api.prefix > build_blueprint 返回的 prefix（允许 '' 表示路由自带完整路径）
        #        > 兜底 /api/plugin/<id>
        effective = spec['prefix'] or (prefix if prefix is not None else '')
        if not spec['prefix'] and prefix is None:
            effective = '/api/plugin/' + info.id
        try:
            app.register_blueprint(bp, url_prefix=effective or '')
        except Exception as e:
            _log.warning('插件蓝图注册失败 [%s]: %s', getattr(bp, 'name', '?'), e)
            continue
        rules[bp.name] = {'auth': spec['auth'], 'plugin': info.id}
        count += 1
    _BLUEPRINT_AUTH.clear()
    _BLUEPRINT_AUTH.update(rules)
    if rules:
        _install_api_guard(app)
    return count


def adapter_status() -> dict:
    """诊断用：每个插件的适配模块状态（不含源码路径细节）。"""
    out = {}
    for info in discover_plugins():
        refs = plugin_manifest.adapter_modules(info.manifest)
        if not refs:
            out[info.id] = {'adapter': '', 'loaded': False, 'reason': '清单未声明 adapters'}
            continue
        mod = load_adapter(info.id)
        out[info.id] = {
            'adapter': refs[0],
            'loaded': mod is not None,
            'reason': _FAILED.get(info.id, ''),
            'blueprint': bool(mod is not None and callable(getattr(mod, 'build_blueprint', None))),
        }
    return out


def invalidate(plugin_id: Optional[str] = None) -> None:
    """清缓存（插件升级/清单变更后由管理接口或测试调用）。"""
    with _LOCK:
        if plugin_id:
            _CACHE.pop(plugin_id, None)
            _FAILED.pop(plugin_id, None)
            mod_name = _module_name(plugin_id)
            sys.modules.pop(mod_name, None)
        else:
            _CACHE.clear()
            _FAILED.clear()
