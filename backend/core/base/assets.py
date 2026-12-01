# -*- coding: utf-8 -*-
"""静态资源版本号（cache-busting）单一事实源。

设计：
  - 版本号 = 文件内容 sha256 前 8 位 → **内容变才变**，无需手工维护版本串
  - 模板侧：通过 context_processor 注入 `asset()` / `asset_v()` 助手
  - JS 侧：动态加载器用 `asset_src()` 读取自身 src 的 ?v= 并继承给子模块，
           从而消灭 JS 里的手写版本串

用法（模板）：
    <script src="{{ asset('js/filter.js') }}"></script>
    <link href="{{ asset('css/style.css') }}" rel="stylesheet">
    <!-- 只要版本号时 -->
    <script>window.FOO_V = '{{ asset_v('js/foo.js') }}';</script>
"""
import hashlib
import os
from functools import lru_cache

from backend.core.base.paths import PROJECT_ROOT

ASSET_ROOT = os.path.join(PROJECT_ROOT, 'frontend', 'web')
_EMPTY = '0'


@lru_cache(maxsize=8192)
def asset_version(rel_path: str) -> str:
    """返回资源内容的版本号（sha256 前 8 位）。文件不存在时返回 '0'。

    带缓存：进程内只读一次；改了文件需重启服务（本项目后端本就不热重载）。
    """
    if not rel_path:
        return _EMPTY
    rel = str(rel_path).replace('\\', '/').lstrip('/')
    p = os.path.join(ASSET_ROOT, rel.replace('/', os.sep))
    try:
        with open(p, 'rb') as f:
            return hashlib.sha256(f.read()).hexdigest()[:8]
    except OSError:
        return _EMPTY


def asset_url(rel_path: str, version: str = None) -> str:
    """返回带版本串的资源 URL，如 /js/filter.js?v=1a2b3c4d。

    version 显式传入时不查文件（用于给一组文件统一打同一个版本）。
    """
    rel = str(rel_path or '').replace('\\', '/')
    url = '/' + rel.lstrip('/')
    v = version if version else asset_version(rel)
    return '%s?v=%s' % (url, v) if v and v != _EMPTY else url


def bundle_version(*rel_paths: str) -> str:
    """把多个文件的内容哈希**合并**成一个版本号。

    loader + 其全部子模块挂同一个版本串时用它：任一子模块变化都会让整串变化，
    避免"loader 换版了但子模块没换"的缓存不一致。
    """
    if not rel_paths:
        return _EMPTY
    h = hashlib.sha256()
    for rel in rel_paths:
        h.update(asset_version(rel).encode())
    return h.hexdigest()[:8]


# 声明为 bundle 的入口文件 → 其依赖来源（目录 或 具体文件路径）。
# 命中后 asset_url() 自动返回【入口 + 全部依赖】的合并哈希，
# 于是模板无需写成 bundle_v(a, b, c, ...)，改任一依赖都会让 URL 变化；
# 而被 loader 动态注入的子资源则可直接继承 loader 自身的 ?v=，无需 asset map。
BUNDLES = {
    # loader + 同目录全部子模块
    'js/filter.js':          ['js/filter'],
    'js/guaxiao.js':         ['js/guaxiao'],
    # 注：'js/guaxiao/__index.js' 死键已于 v4 删除 —— 该文件在磁盘上不存在
    # （仅 .trash/ 有回收站副本），4 个模板全部请求 asset('/js/guaxiao.js')，
    # 无人请求 __index.js（实测 GET → 404），是 guaxiao.js 拆分前的历史残留。
    # loader + 它注入的若干独立文件
    'js/floating_player.js': ['js/filter_presets_data.js', 'js/audio_fx.js', 'js/filter'],
    'js/video_pc_inline.js': ['js/transcode.js'],
    # 播放器模块 loader：子模块由 loader 用自身 ?v= 注入，
    # 必须在 BUNDLES 声明依赖，否则改子模块不会改变加载器 URL → 浏览器吃旧缓存
    'js/player_pc_xg_inline.js':     ['js/player_pc'],
    'js/player_mobile_xg_inline.js': ['js/player_mobile'],
    'js/cili_inline.js':     ['lib/xgplayer.min.js', 'lib/xgplayer.min.css',
                              'lib/xgplayer-hls.min.js'],
    # v4 修复：7 个 loader 改为动态透传 ?v=，登记子模块目录以驱动内容哈希
    'js/file_inline.js':             ['js/file'],
    'js/player_pc_inline.js':        ['js/player_pc'],
    'js/player_mobile_inline.js':    ['js/player_mobile'],
    'js/player_source_inline.js':    ['js/player_source'],
    'js/player_source_m_inline.js':  ['js/player_source_m'],
    'js/player_swipe_inline.js':     ['js/player_swipe'],
    'js/player_swipe_xg_inline.js':  ['js/player_swipe'],
}


def _bundle_members(rel_path: str):
    rel = str(rel_path).replace('\\', '/').lstrip('/')
    deps = BUNDLES.get(rel)
    if not deps:
        return None
    members = [rel]
    for d in deps:
        base = os.path.join(ASSET_ROOT, d.replace('/', os.sep))
        if os.path.isdir(base):                      # 目录 → 递归收集
            for dp, _dn, fns in os.walk(base):
                _dn[:] = [d for d in _dn if not d.startswith('.')]   # 跳过 .trash 等点目录
                for fn in sorted(fns):
                    if fn.endswith(('.js', '.css')):
                        members.append(os.path.relpath(os.path.join(dp, fn), ASSET_ROOT)
                                       .replace(os.sep, '/'))
        elif os.path.isfile(base):                   # 具体文件
            members.append(d)
    return members


def asset_url(rel_path: str, version: str = None) -> str:
    """返回带版本串的资源 URL，如 /js/filter.js?v=1a2b3c4d。

    - version 显式传入时直接用（用于给一组文件统一打同一个版本）
    - 若 rel_path 是 BUNDLES 里声明的入口 → 用"入口 + 全部子模块"的合并哈希
    - 否则用该文件自身内容的哈希
    """
    rel = str(rel_path or '').replace('\\', '/')
    url = '/' + rel.lstrip('/')
    if version:
        return '%s?v=%s' % (url, version)
    members = _bundle_members(rel)
    v = bundle_version(*members) if members else asset_version(rel)
    return '%s?v=%s' % (url, v) if v and v != _EMPTY else url


def template_globals() -> dict:
    """注入到所有模板的上下文（由 create_app 的 context_processor 调用）。"""
    return {
        'asset': asset_url,
        'asset_v': asset_version,
        'bundle_v': bundle_version,
    }
