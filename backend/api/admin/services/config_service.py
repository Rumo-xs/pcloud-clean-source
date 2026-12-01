"""服务器配置服务：自动媒体扫描配置的抽取/应用工具。

FR-8 合规：services 层 0 Flask 导入。
"""

# 自动扫描配置键及其默认值（与旧 admin_api.py 保持一致）
_SCAN_DEFAULTS = {
    'auto_scan_enabled': False,
    'auto_scan_dir': '',
    'auto_scan_interval_hours': 24,
    'auto_scan_recursive': True,
    'auto_scan_video_thumbnails': True,
    'auto_scan_gallery_index': True,
}


def extract_scan_config(srv_cfg):
    """从完整服务器配置中抽取自动扫描配置子集。"""
    return {key: srv_cfg.get(key, default) for key, default in _SCAN_DEFAULTS.items()}


def apply_scan_config(srv_cfg, data):
    """把 data 中存在的扫描配置键写回 srv_cfg（原地修改）。"""
    for key in _SCAN_DEFAULTS:
        if key in data:
            srv_cfg[key] = data[key]
