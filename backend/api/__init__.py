"""backend.api: 10 领域路由入口（discover_blueprints 自动发现 + 注册）

支持两种导出协议：
- 单 bp：routes/__init__.py 导出 bp + bp_url_prefix
- 多 bp：routes/__init__.py 导出 DOMAIN_BLUEPRINTS = [(bp, url_prefix), ...]

迁移完成后，所有领域通过 discover_blueprints() 统一注册。
"""
from __future__ import annotations
import importlib
from flask import Blueprint

# 11 领域及其默认 url_prefix 映射
DOMAIN_URL_PREFIXS = {
    'video': '/api/video',
    'guaxiao': '',  # guaxiao 路由本身已带 /api/guaxiao 前缀，外层不再加
    'admin': '/api/admin',
    'file': '/api/file',
    'download': '',  # 多 bp 领域，各 bp 自带 prefix
    'books': '',     # 多 bp 领域
    'subtitle': '/api/subtitle',
    'media': '',     # 多 bp 领域
    'transcode': '/api/transcode',
    'misc': '',  # misc 领域子 bp 已自带 /api/xxx 前缀，外层不再加前缀
    'mtxt': '',  # mtxt 有声小说，路由本身已带 /api/mtxt 前缀
    'superres': '/api/superres',  # PC 端 ESPCN 超分推流
    'plugin': '/api/plugin',  # 外部应用插件（external/Plugin，可选，缺失不影响运行）
    'aihub': '/api/aihub',  # 识别/翻译/模型统一状态中心（summary/config）
    'source': '/api/source',  # 外部影视源（协议 v1，长驻 NDJSON 会话，见 core/source_host）
    'system': '/api/system',  # 宿主自身状态：退出前的后台任务检查
}

# 已迁移到新结构的领域
MIGRATED_DOMAINS = {
    'video', 'guaxiao', 'admin', 'file', 'download',
    'books', 'subtitle', 'media', 'transcode', 'misc',
    'mtxt', 'superres', 'plugin', 'aihub', 'source', 'system',
}


def discover_blueprints(base_package='backend.api') -> list[tuple[Blueprint, str]]:
    """自动发现已迁移领域的 Blueprint，返回 (bp, url_prefix) 列表。

    协议：
    - 优先查找 DOMAIN_BLUEPRINTS（多 bp 领域）
    - 否则查找 bp + bp_url_prefix（单 bp 领域）
    """
    blueprints: list[tuple[Blueprint, str]] = []
    for domain in MIGRATED_DOMAINS:
        try:
            routes_init = importlib.import_module(f'{base_package}.{domain}.routes')
            # 优先：多 bp 协议
            if hasattr(routes_init, 'DOMAIN_BLUEPRINTS'):
                for bp, prefix in routes_init.DOMAIN_BLUEPRINTS:
                    if isinstance(bp, Blueprint):
                        blueprints.append((bp, prefix))
            # 次选：单 bp 协议
            elif hasattr(routes_init, 'bp') and isinstance(routes_init.bp, Blueprint):
                url_prefix = getattr(routes_init, 'bp_url_prefix', DOMAIN_URL_PREFIXS.get(domain, ''))
                blueprints.append((routes_init.bp, url_prefix))
        except (ModuleNotFoundError, AttributeError) as e:
            # 领域骨架未搭完或导入失败，skip 但记录
            import logging
            logging.getLogger(__name__).warning(
                "discover_blueprints: 领域 %s 导入失败: %s", domain, e
            )
            pass
    return blueprints


__all__ = ['discover_blueprints', 'DOMAIN_URL_PREFIXS', 'MIGRATED_DOMAINS']
