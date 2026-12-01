"""插件静态资源（只读挂载）：`/plugin-assets/<plugin_id>/<path>`。

为什么需要它：插件的前端页面（外部书院阅读器、影视源专用控件…）属于插件自己的产物，
放在 `external/Plugin/<id>/<ui.assets>/` 下，主程序源码树里不留副本。宿主只做
"按清单声明的目录做只读映射"，不解析、不拼接、不缓存内容。

安全约束（任一不满足 → 404，绝不回落到别的目录）：
1. `plugin_id` 必须匹配 `^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$`，且该目录真实存在；
2. 只允许访问 `<plugin_dir>/<ui.assets>/` 之内的文件（normpath 后前缀校验，
   再交给 werkzeug 的 safe_join 兜底）；
3. 拒绝 `.` / `..` 段、拒绝隐藏文件（`.` 开头）、拒绝绝对路径与盘符；
4. 扩展名白名单：只放行前端资源，杜绝把插件里的 .py / .exe / 凭据文件当静态资源读走；
5. 需登录（未登录返回 401，而不是 302 到登录页 —— 静态资源拿到 HTML 会直接语法错误）。
"""
from __future__ import annotations

import os

from flask import Blueprint, abort, send_from_directory, session

from backend.api.plugin import manifest as plugin_manifest
from backend.api.plugin.registry import PLUGIN_ROOT

bp = Blueprint('plugin_assets', __name__)

# 只放行前端资源；.json 也放行（插件自带的配置/文案），但凭据文件靠"隐藏文件 + 扩展名"双重挡
_ALLOWED_EXT = {
    '.html', '.htm', '.js', '.mjs', '.css', '.json', '.map',
    '.png', '.jpg', '.jpeg', '.gif', '.webp', '.svg', '.ico', '.avif',
    '.woff', '.woff2', '.ttf', '.otf', '.txt', '.md',
}


def _resolve_asset_root(plugin_id: str) -> str:
    """返回该插件声明的静态根绝对路径；不存在/越界 → 空串。"""
    if not plugin_manifest.PLUGIN_ID_RE.match(plugin_id or ''):
        return ''
    plugin_dir = os.path.join(PLUGIN_ROOT, plugin_id)
    if not os.path.isdir(plugin_dir):
        return ''
    ui = plugin_manifest.ui_spec(plugin_manifest.load(plugin_dir))
    assets_rel = ui.get('assets') or 'web'
    root = os.path.normpath(os.path.join(plugin_dir, assets_rel))
    # assets 目录必须落在插件目录内（防 head.json 里写 ../../..）
    plugin_norm = os.path.normcase(os.path.abspath(plugin_dir))
    root_norm = os.path.normcase(os.path.abspath(root))
    if not root_norm.startswith(plugin_norm + os.sep):
        return ''
    if not os.path.isdir(root):
        return ''
    return root


def _safe_rel_path(sub: str) -> str:
    """规整相对路径；含非法段返回空串。"""
    rel = (sub or '').replace('\\', '/').strip('/')
    if not rel:
        return ''
    parts = []
    for seg in rel.split('/'):
        if not seg or seg in ('.', '..'):
            return ''
        if seg.startswith('.'):        # 隐藏文件（.env / .credentials / .git…）
            return ''
        if ':' in seg:                 # 盘符 / ADS
            return ''
        parts.append(seg)
    if os.path.splitext(parts[-1])[1].lower() not in _ALLOWED_EXT:
        return ''
    return '/'.join(parts)


@bp.route('/plugin-assets/<plugin_id>/<path:sub>', methods=['GET'])
def plugin_asset(plugin_id: str, sub: str):
    if not session.get('username'):
        return ('', 401)

    root = _resolve_asset_root(plugin_id)
    if not root:
        abort(404)
    rel = _safe_rel_path(sub)
    if not rel:
        abort(404)

    target = os.path.normpath(os.path.join(root, rel.replace('/', os.sep)))
    if not os.path.normcase(target).startswith(os.path.normcase(root) + os.sep):
        abort(404)
    if not os.path.isfile(target):
        abort(404)

    # 插件更新后立刻生效：插件资源没有主程序那套 ?v= 版本号机制，
    # 且 Flask 的 SEND_FILE_MAX_AGE_DEFAULT 会盖掉 max_age=0，这里直接写死响应头。
    resp = send_from_directory(root, rel, max_age=0)
    resp.headers['Cache-Control'] = 'no-cache'
    resp.headers['X-Content-Type-Options'] = 'nosniff'
    return resp


@bp.route('/plugin/<plugin_id>/<path:page>', methods=['GET'])
def plugin_page(plugin_id: str, page: str):
    """通用插件页面入口：`/plugin/<id>/<page>`。

    宿主不认识具体插件，只按该插件 head.json 里 `ui.entries` **已声明**的页面白名单放行
    —— 未声明的路径一律 404，避免插件目录里的任意 HTML 被当成页面打开。
    """
    if not session.get('username'):
        abort(401)

    plugin_dir = os.path.join(PLUGIN_ROOT, plugin_id or '')
    if not plugin_manifest.PLUGIN_ID_RE.match(plugin_id or '') or not os.path.isdir(plugin_dir):
        abort(404)

    rel_req = (page or '').replace('\\', '/').strip('/')
    declared = {e['path'] for e in plugin_manifest.ui_spec(plugin_manifest.load(plugin_dir))['entries']
                if e.get('kind') == 'page'}
    if rel_req not in declared:
        abort(404)

    root = _resolve_asset_root(plugin_id)
    if not root:
        abort(404)
    rel = _safe_rel_path(rel_req)
    if not rel:
        abort(404)

    resp = send_from_directory(root, rel, max_age=0)
    resp.headers['X-Content-Type-Options'] = 'nosniff'
    resp.headers['Cache-Control'] = 'no-cache'
    return resp
