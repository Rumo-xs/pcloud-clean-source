"""aihub 聚合目录：把识别引擎 / 翻译 / 模型的状态统一成一张只读快照。

数据来源均复用既有权威实现（不复制业务逻辑）：
- 本地 ASR 引擎与模型：admin engine_service.query_all_engines()
- 本地翻译模型：admin engine_service.query_translate_models()
- 云 ASR：server_config asr_* 键 + ASRCloudEngine.is_available()
- 外部插件引擎：plugin registry + 各插件的适配模块（account 状态带缓存）
- mtxt 引擎视图：mtxt recognizer.list_available_engines()
- 翻译 API：server_config translate_api_* 键 + AITranslator.PROVIDERS 标签

所有外部读取都被容错包裹：任何一项异常都不会让整个中心页失败。
"""
from __future__ import annotations

import logging
import threading
import time
from typing import Optional

_log = logging.getLogger('aihub_catalog')

# 进程内短缓存：summary 会触发数次本地目录扫描/子进程，TTL 8s 足够交互不卡
_CACHE_TTL = 8.0
_lock = threading.Lock()
_cache: Optional[dict] = None
_cached_at: float = 0.0

# 主程序内置的听书/转写引擎展示标签。
# 外部插件引擎的标签**不在这里写死** —— 由插件清单的 name 生成（见 mtxt_engine_labels），
# 否则插件改名/升级后这里的文案会与插件自述漂移。
_CORE_ENGINE_LABELS = {
    'auto': '自动（本地优先 → 云端共享兜底）',
    'funasr': 'FunASR（本地，中文最优）',
    'whisper': 'Whisper（本地，多语言）',
    'cloud_asr': '云端ASR（共享，需在「识别与模型-云端ASR」配置）',
}


def mtxt_engine_labels() -> dict:
    """引擎 id → 展示文案：内置引擎取常量，外部**转写**插件取插件清单 name。

    只纳入 kind=asr 的插件 —— TTS 引擎不是转写引擎，混进来会让下拉出现无效项。
    """
    labels = dict(_CORE_ENGINE_LABELS)
    try:
        from backend.api.plugin.registry import discover_plugins
        for p in discover_plugins():
            if p.kind == 'asr':
                labels[p.id] = '%s（外部应用插件）' % (p.name or p.id)
    except Exception:
        pass
    return labels


def _safe(fn, default=None):
    """容错执行；失败仅记录，不影响整个目录。"""
    try:
        return fn()
    except Exception as e:
        _log.warning('aihub 聚合项失败: %s', e, exc_info=True)
        return default


def _provider_label(provider_key: str, provider_map: dict) -> str:
    if not provider_key:
        return ''
    info = provider_map.get(provider_key)
    return (info or {}).get('name', provider_key) if isinstance(info, dict) else provider_key


def _load_local_engines() -> dict:
    """本地 ASR 引擎与模型（安装/下载状态）。失败返回空结构。"""
    def _do():
        from backend.api.admin.services import engine_service as es
        return es.query_all_engines() or {}
    data = _safe(_do, None) or {}
    return {
        'engines': data.get('engines') or [],
        'installed': data.get('installed') or [],
        'downloaded_models': data.get('downloaded_models') or {},
        'hardware': data.get('hardware') or {},
    }


def _load_cloud_asr(cfg: dict) -> dict:
    from src.core.engine.asr_engine import ASR_PROVIDERS
    provider = cfg.get('asr_cloud_provider') or ''
    enabled = bool(cfg.get('asr_cloud_enabled'))
    configs = cfg.get('asr_cloud_configs') or {}
    provider_cfgs = configs.get(provider) or [] if isinstance(configs, dict) else []
    configured = False
    for pc in provider_cfgs:
        if isinstance(pc, dict) and pc.get('api_key'):
            configured = True
            break
    # is_available 仅判配置非空（不触网）
    def _avail():
        try:
            from src.core.engine.asr_engine import ASRCloudEngine
            return ASRCloudEngine().is_available()
        except Exception:
            return False
    return {
        'enabled': enabled,
        'provider': provider,
        'provider_name': _provider_label(provider, ASR_PROVIDERS),
        'configured': configured,
        'available': bool(_safe(_avail, False)),
    }


def _load_external_asr() -> dict:
    """外部语音转写插件（按 `asr` 能力取第一个可用适配器，宿主不认插件名）。"""
    from backend.api.plugin.adapters import load_asr_part
    from backend.api.plugin.registry import discover_plugins
    api = load_asr_part('api')
    if api is None:
        return {'available': False}
    pid = getattr(api, 'PLUGIN_ID', '')
    info = next((p for p in discover_plugins() if p.id == pid), None)
    if not info or not info.available:
        return {'available': False}
    account = {'logged_in': False}
    engines: list = []
    langs: list = []
    try:
        plugin = api.get_client()
        if plugin is not None:
            st = plugin.account_status()
            account = {
                'logged_in': bool(st.get('logged_in')),
                'vivotoken_captured': bool(st.get('vivotoken_captured')),
            }
            # 引擎矩阵/语种由插件 langs 契约驱动，避免中心页文案随插件升级漂移
            cap = plugin.capabilities() or {}
            engines = cap.get('engines') or []
            langs = cap.get('source_languages') or []
    except Exception as e:
        _log.debug('vivo account status skip: %s', e)
    if not engines:
        try:
            vl = load_asr_part('langs')
            if vl is not None:
                engines = vl.build_engine_matrix()
                langs = vl.source_languages()
        except Exception:
            pass
    return {
        'available': True,
        'version': info.version,
        'account': account,
        'engines': engines,
        'source_languages': langs,
    }


def _load_mtxt(cfg: dict) -> dict:
    from backend.core.core.mtxt.recognizer import list_available_engines
    engines = _safe(list_available_engines, []) or []
    default = cfg.get('mtxt_default_engine') or 'auto'
    if default not in engines and default != 'auto':
        default = 'auto'
    labels = mtxt_engine_labels()
    return {
        'default_engine': default,
        'available_engines': [
            {'id': e, 'label': labels.get(e, e), 'available': True}
            for e in engines
        ],
        'labels': labels,
    }


def _load_translate(cfg: dict) -> dict:
    api_enabled = bool(cfg.get('translate_api_enabled'))
    provider = cfg.get('translate_api_provider') or ''
    configs = cfg.get('translate_api_configs') or {}
    provider_cfgs = configs.get(provider) or [] if isinstance(configs, dict) else []
    configured = any(
        isinstance(pc, dict) and pc.get('api_key') for pc in provider_cfgs
    )
    from src.core.engine.ai_translator import PROVIDERS
    local = _safe(_query_translate_models, None) or {}
    return {
        'api': {
            'enabled': api_enabled,
            'provider': provider,
            'provider_name': _provider_label(provider, PROVIDERS),
            'configured': configured,
            'count': sum(1 for cfgs in (configs.values() if isinstance(configs, dict) else [])
                         for c in (cfgs if isinstance(cfgs, list) else [])
                         if isinstance(c, dict) and c.get('api_key')),
        },
        'local_models': local.get('models') or {},
        'local_device': local.get('device') or '',
        'runtime': {
            'translate_mode': cfg.get('translate_mode', 'local'),
            'translate_target': cfg.get('translate_target', 'zh'),
            'translate_ja_model': cfg.get('translate_ja_model', 'nllb200'),
        },
    }


def _query_translate_models():
    from backend.api.admin.services import engine_service as es
    return es.query_translate_models()


def build_diagnostics(asr: dict, translate: dict, subtitle_enabled: bool,
                      local: dict, mtxt: dict, asr_mode: str) -> list:
    issues = []
    if not subtitle_enabled:
        issues.append({'level': 'warn', 'msg': '「字幕功能」当前处于关闭状态，可在识别引擎卡开启'})
    if asr_mode == 'cloud':
        cloud = asr.get('cloud') or {}
        if not cloud.get('configured'):
            issues.append({'level': 'warn', 'msg': '已选择云端ASR，但云服务商尚未配置密钥（管理员）'})
    else:
        eng_id = asr.get('default_engine') or ''
        if eng_id and not local.get('installed'):
            installed = local.get('installed') or []
            if eng_id not in installed:
                issues.append({'level': 'error', 'msg': f'识别引擎 {eng_id} 尚未安装（pip）'})
        if asr.get('default_model') and not asr.get('model_available'):
            issues.append({'level': 'error',
                           'msg': f'模型 {asr.get("default_engine")}/{asr.get("default_model")} 未下载，字幕识别前需下载'})
    api = translate.get('api') or {}
    if api.get('enabled') and not api.get('configured'):
        issues.append({'level': 'warn', 'msg': '已开启 API 翻译，但服务商未配置密钥（识别与模型-翻译管理）'})
    return issues


def build_summary() -> dict:
    """构造中心页只读快照（带进程内短缓存）。"""
    global _cache, _cached_at
    now = time.monotonic()
    with _lock:
        if _cache is not None and now - _cached_at < _CACHE_TTL:
            return _cache

    from src.base.config.config_manager import ConfigManager
    cfg = ConfigManager().get_server_config()
    subtitle_enabled = bool(cfg.get('subtitle_enabled', True))
    asr_mode = cfg.get('asr_mode') or 'local'

    local = _load_local_engines()
    engines = local.get('engines') or []
    installed = local.get('installed') or []
    downloaded = local.get('downloaded_models') or {}

    default_engine = cfg.get('subtitle_engine') or ''
    if not default_engine:
        # 无显式配置时沿用引擎下载器首装引擎名，保证展示不空
        default_engine = installed[0] if installed else 'faster-whisper'
    default_model = cfg.get('subtitle_model') or 'small'
    engine_installed = default_engine in installed
    model_available = bool(
        (downloaded.get(default_engine) or []) and default_model in downloaded.get(default_engine, [])
    )
    # EngineDownloader 模型名可能是目录化名称（如 whisper 引擎 'faster-whisper-small'），
    # 兜底做一次 ModelManager 权威判定
    if not model_available:
        def _mm_check():
            try:
                from src.core.engine.model_manager import ModelManager
                mm = ModelManager()
                return mm.is_model_downloaded(default_engine, default_model)
            except Exception:
                return False
        model_available = bool(_safe(_mm_check, False))

    asr = {
        'default_engine': default_engine,
        'default_model': default_model,
        'engine_installed': engine_installed,
        'model_available': model_available,
        'device': cfg.get('subtitle_device') or 'auto',
        'format': cfg.get('subtitle_format') or 'vtt',
        'output_dir': cfg.get('subtitle_output_dir') or '',
        'subtitle_enabled': subtitle_enabled,
        'asr_mode': asr_mode,
        'engines': engines,
        'cloud': _load_cloud_asr(cfg),
        'plugins': [_load_external_asr()],
        'hardware': local.get('hardware'),
    }
    mtxt = _load_mtxt(cfg)
    translate = _load_translate(cfg)
    # 键名 'vivo' 是前端既有契约（翻译引擎下拉按此取外部引擎），不要随插件分离改名
    translate['vivo'] = {'available': (asr['plugins'] or [{}])[0].get('available', False)}

    result = {
        'asr': asr,
        'mtxt': mtxt,
        'translate': translate,
        'issues': build_diagnostics(asr, translate, subtitle_enabled, local, mtxt, asr_mode),
    }
    with _lock:
        _cache = result
        _cached_at = now
    return result
