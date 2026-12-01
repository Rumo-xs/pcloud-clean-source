"""插件前端资源的 URL 解析（模板助手 `plugin_assets`）。

主程序不认识"哪个插件"，只认识**槽位角色**（role）。插件在自己的 head.json 里声明：

    "ui": {
      "assets": "web",
      "entries": [
        {"name": "...", "path": "x.js", "kind": "script", "role": "books_source_panel",
         "styles": ["x.css"]},
        {"name": "...", "path": "page.html", "kind": "page", "role": "books_source_reader"}
      ]
    }

模板侧：

    {% for u in plugin_assets('books_source_panel', 'style') %}<link rel="stylesheet" href="{{ u }}">{% endfor %}
    ...
    {% for u in plugin_assets('books_source_panel', 'script') %}<script src="{{ u }}"></script>{% endfor %}

语义保证：
- **插件缺失 / 未声明** → 空列表，模板不加载任何东西（天然降级，无异常）。
- **同步渲染**：URL 直接写进 HTML，脚本按模板顺序加载 —— 不会像异步 loader 那样
  破坏"工具库必须先于使用方"的时序（如分片解密器）。
- URL 带 `?v=<mtime>`：插件目录里文件改了，浏览器下次就拿到新版本，不依赖主程序重启。
"""
from __future__ import annotations

import os

from . import manifest as plugin_manifest
from .registry import PLUGIN_ROOT

ASSET_PREFIX = '/plugin-assets'


def _iter_entries(role: str, kind: str):
    """产出 (plugin_id, entry, assets_rel, abs_path)；路径不存在则跳过。"""
    if not role:
        return
    try:
        entries = sorted(os.listdir(PLUGIN_ROOT))
    except OSError:
        return
    for plugin_id in entries:
        if not plugin_manifest.PLUGIN_ID_RE.match(plugin_id or ''):
            continue
        plugin_dir = os.path.join(PLUGIN_ROOT, plugin_id)
        if not os.path.isdir(plugin_dir):
            continue
        ui = plugin_manifest.ui_spec(plugin_manifest.load(plugin_dir))
        assets_rel = ui['assets']
        assets_root = os.path.normpath(os.path.join(plugin_dir, assets_rel))
        for entry in ui['entries']:
            if entry.get('role') != role or entry.get('kind') != kind:
                continue
            rel = entry.get('path') or ''
            if not rel:
                continue
            abs_path = os.path.normpath(os.path.join(assets_root, rel.replace('/', os.sep)))
            if not os.path.normcase(abs_path).startswith(os.path.normcase(assets_root) + os.sep):
                continue
            if not os.path.isfile(abs_path):
                continue
            yield plugin_id, entry, assets_rel, abs_path


def _url(plugin_id: str, assets_rel: str, rel: str, abs_path: str) -> str:
    """拼静态 URL：`/plugin-assets/<id>/<relative path>?v=<mtime>`。

    注意 URL 里**不带 ui.assets 这一段**：资源根由插件的 head.json 决定
    （`ui.assets` 可以是 web、web_ui 或任意子目录），URL 只表达"插件内的相对文件"。
    """
    try:
        ver = int(os.path.getmtime(abs_path))
    except OSError:
        ver = 0
    url = '%s/%s/%s' % (ASSET_PREFIX, plugin_id, rel.lstrip('/'))
    return '%s?v=%d' % (url, ver) if ver else url


def plugin_assets(role: str, kind: str = 'script') -> list:
    """按槽位角色取资源 URL。

    kind='script'  → 该角色声明的脚本
    kind='style'   → 该角色声明的样式表（script 条目的 styles 字段）
    kind='page'    → 该角色声明的独立页面（通常只有一个）
    """
    if kind == 'style':
        out = []
        for plugin_id, entry, assets_rel, _abs in _iter_entries(role, 'script'):
            assets_root = os.path.normpath(os.path.join(PLUGIN_ROOT, plugin_id, assets_rel))
            for style_rel in entry.get('styles') or []:
                style_abs = os.path.normpath(os.path.join(assets_root, style_rel.replace('/', os.sep)))
                if os.path.isfile(style_abs):
                    out.append(_url(plugin_id, assets_rel, style_rel, style_abs))
        return out
    return [_url(pid, a_rel, e['path'], ab) for pid, e, a_rel, ab in _iter_entries(role, kind)]


def plugin_page_url(role: str) -> str:
    """按角色取插件页面 URL（没有则空串）。页面走通用路由 `/plugin/<id>/<page>`。"""
    for plugin_id, entry, _root, _abs in _iter_entries(role, 'page'):
        return '/plugin/%s/%s' % (plugin_id, entry['path'])
    return ''


def template_globals() -> dict:
    """注入到所有模板（与 asset()/asset_v() 同一层，见 create_app 的 context_processor）。"""
    return {
        'plugin_assets': plugin_assets,
        'plugin_page_url': plugin_page_url,
    }
