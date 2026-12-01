"""外部影视源协议 v1 —— 常量、方法表、能力交集（纯数据，无 IO、无 flask）。

规范唯一事实来源：`docs/外部影视源插件协议规范_v1_2026-09-18.md`
本模块只放"写死的约定"，任何涉及进程/文件/网络的逻辑都不在这里。
"""
from __future__ import annotations

PROTOCOL_VERSION = '1.0'
HOST_NAME = 'pcloud'
HOST_VERSION = '2.0.0'

# ===== JSON-RPC 标准错误码 =====
PARSE_ERROR = -32700
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602
INTERNAL_ERROR = -32603

# ===== 协议专有错误码（规范 §9）=====
NEED_AUTH = -32001
NEED_CAPTCHA = -32002
UPSTREAM_LIMIT = -32003
GONE = -32004
EXPIRED = -32005
NOT_IMPLEMENTED = -32006
NEED_PROXY_FETCH = -32007

RPC_MESSAGES = {
    PARSE_ERROR: 'Parse error',
    INVALID_REQUEST: 'Invalid Request',
    METHOD_NOT_FOUND: 'Method not found',
    INVALID_PARAMS: 'Invalid params',
    INTERNAL_ERROR: 'Internal error',
    NEED_AUTH: 'credential required',
    NEED_CAPTCHA: 'captcha required',
    UPSTREAM_LIMIT: 'upstream rate limited',
    GONE: 'content gone',
    EXPIRED: 'playable expired',
    NOT_IMPLEMENTED: 'capability not implemented',
    NEED_PROXY_FETCH: 'proxy_fetch not granted',
}

# 宿主对每个错误码的动作（规范 §9），供 UI 文案与重试策略共用
RPC_ACTIONS = {
    NEED_AUTH: 'prompt_credential',
    NEED_CAPTCHA: 'block_30s',
    UPSTREAM_LIMIT: 'backoff',
    GONE: 'grey_out',
    EXPIRED: 're_resolve_once',
    NOT_IMPLEMENTED: 'degrade_capability',
    NEED_PROXY_FETCH: 'deny_capability',
}

# ===== 方法表（规范 §3，15 个）=====
M_INITIALIZE = 'initialize'
M_INITIALIZED = 'initialized'
M_SHUTDOWN = 'shutdown'
M_EXIT = 'exit'
M_FILTERS = 'source.filters'
M_BROWSE = 'source.browse'
M_SEARCH = 'source.search'
M_DETAIL = 'source.detail'
M_RESOLVE = 'source.resolve'
M_PREVIEW = 'source.preview'
M_SUBTITLE = 'source.subtitle'
M_CATALOG_PAGE = 'source.catalog.page'
M_HEALTH = 'source.health'
M_CANCEL = '$/cancelRequest'
M_LOG = '$/log'
M_GET_CONFIG = 'host/getConfig'

# 能力键 → 依赖的方法（宿主只对已声明能力发起调用）
CAPABILITY_METHODS = {
    'filters': M_FILTERS,
    'browse': M_BROWSE,
    'search': M_SEARCH,
    'detail': M_DETAIL,
    'resolve': M_RESOLVE,
    'preview': M_PREVIEW,
    'subtitle': M_SUBTITLE,
    'sideload': M_CATALOG_PAGE,
}

# 建议超时（规范 §8）
TIMEOUTS = {
    M_INITIALIZE: 10.0,
    M_SHUTDOWN: 3.0,
    M_FILTERS: 5.0,
    M_BROWSE: 10.0,
    M_SEARCH: 10.0,
    M_DETAIL: 10.0,
    M_RESOLVE: 15.0,
    M_PREVIEW: 8.0,
    M_SUBTITLE: 8.0,
    M_CATALOG_PAGE: 60.0,
    M_HEALTH: 8.0,
}
DEFAULT_TIMEOUT = 10.0

# 宿主白名单（规范 §10：最终能力 = manifest ∩ initialize ∩ 本表）
HOST_GRANTED = {
    'browse': True,
    'search': True,
    'detail': True,
    'resolve': True,
    'preview': True,
    'subtitle': True,
    'filters': True,
    'sideload': True,
    'playback_modes': ['proxy', 'direct'],
    'proxy_fetch': False,      # 危险能力，默认拒（规范 §7）
}

# 宿主侧配额
MAX_CONCURRENCY = 4            # 每插件并发上限（规范 §7）
FAILURE_TRIP = 5               # 连续失败 N 次 → 冷却
COOLDOWN_SECONDS = 300
IDLE_TIMEOUT = 300.0           # 连续空闲 N 秒回收子进程

# 内容分级：adult 默认不加载（规范 §7）
ADULT_CLASS = 'adult'


def timeout_for(method: str) -> float:
    """取方法的建议超时（未知方法用默认值）。"""
    return TIMEOUTS.get(method, DEFAULT_TIMEOUT)


def intersect_capabilities(*caps: dict) -> dict:
    """三路能力取交集（manifest ∩ initialize ∩ 宿主白名单）。

    值的语义分三类，逐类合并：
      - bool：任一为假 → 整体剔除（"未声明 = 不支持"）
      - list：取交集，空集 → 剔除（如 playback_modes）
      - 其它（dict/str）：取第一份非空值（如 sideload 的 {"mode": "explicit"}）

    只出现在部分集合里的键一律剔除 —— 只有三边都认的能力才交给 UI。
    """
    sets = [c for c in caps if isinstance(c, dict)]
    if not sets:
        return {}
    keys = set(sets[0])
    for s in sets[1:]:
        keys &= set(s)
    out: dict = {}
    for key in sorted(keys):
        vals = [s[key] for s in sets]
        if any(v is False or v is None or v == '' for v in vals):
            continue
        if all(isinstance(v, list) for v in vals):
            merged = [x for x in vals[0] if all(x in v for v in vals[1:])]
            if not merged:
                continue
            out[key] = merged
            continue
        first = next((v for v in vals if v), None)
        if first is None:
            continue
        out[key] = first
    return out


def protocol_major(version) -> str:
    """取协议版本的主版本号（'1.0' → '1'；非法输入返回 ''）。"""
    if not isinstance(version, str):
        return ''
    return version.strip().split('.')[0]


def majors_compatible(a, b) -> bool:
    """MAJOR 相同即兼容（MINOR 向前兼容，规范 §10）。"""
    ma, mb = protocol_major(a), protocol_major(b)
    return bool(ma) and ma == mb


# ===== 虚拟 URI（规范 §5.1）=====
# 形如 `src://<plugin_id>/<item_id>[#<vid>]`。宿主**不解析 item_id 的语义**，
# 只按 plugin_id 路由、把 item_id 原样回传给插件；这里只做"拆出路由所需的三段"。

SRC_SCHEME = 'src'


def build_src_uri(plugin_id: str, item_id: str, vid: str = '') -> str:
    """拼虚拟 URI（vid 为空时不带 `#`）。"""
    uri = '%s://%s/%s' % (SRC_SCHEME, plugin_id, item_id)
    return '%s#%s' % (uri, vid) if vid else uri


def parse_src_uri(raw: str):
    """拆虚拟 URI，返回 `(plugin_id, item_id, vid)`；无法解析时返回三个空串。

    宽容度对齐插件侧：接受 `src://p/i#v`、`src://p/i`、`p/i#v`、裸 `i`。
    裸 item_id 无法定位插件，因此**要求 src:// 形式或显式 plugin_id**。
    """
    text = (raw or '').strip()
    if not text:
        return '', '', ''
    vid = ''
    if '#' in text:
        text, vid = text.split('#', 1)
    if text.lower().startswith(SRC_SCHEME + '://'):
        text = text[len(SRC_SCHEME) + 3:]
    if '/' not in text:
        return '', text, vid.strip()
    pid, item = text.split('/', 1)
    return pid.strip(), item.strip(), vid.strip()
