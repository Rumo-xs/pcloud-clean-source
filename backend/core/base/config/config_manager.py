import json
import os
import copy
import string
import secrets
import logging
from werkzeug.security import generate_password_hash
from src.base.paths import JOIN_DIR, JOIN_CX_DIR, JOIN_USER_DIR

logger = logging.getLogger(__name__)

# 初始管理员密码（可用环境变量 PRIVATE_CLOUD_ADMIN_PASSWORD 覆盖）。
# 固定值是为了首次装机好记；登录后应立即在「设置 → 账号」里改掉。
DEFAULT_ADMIN_PASSWORD = '<SET_VIA_ENV_ADMIN_PASSWORD>'

class ConfigManager:
    def __init__(self, base_path=None):
        # 优先使用 paths.py 中的常量，忽略传入的 base_path（兼容旧调用）
        self.base = JOIN_DIR
        self.server_cfg_path = os.path.join(JOIN_CX_DIR, 'server_config.json')
        self.admin_cfg_path = os.path.join(JOIN_CX_DIR, 'admin_account.json')
        self.users_path = os.path.join(JOIN_USER_DIR, 'users.json')
        self._config_cache = None
        self._config_cache_mtime = 0
        self._users_cache = None
        self._users_cache_mtime = 0
        self._admin_cache = None
        self._admin_cache_mtime = 0
        self._init_defaults()

    def _init_defaults(self):
        # 默认服务器配置（所有可用字段）
        default_srv = {
            "host": "0.0.0.0",
            "port": 5000,
            "hls_enabled": True,
            "hls_cache_dir": "huanchun/hls",
            "hls_max_cache_size_gb": 30,
            "hls_time": 10,
            "hls_qualities": ["720p", "1080p", "original"],
            "hls_small_video_threshold_mb": 500,
            "hls_auto_enabled": False,
            "hls_auto_watch_dir": "",
            "hls_auto_recursive": True,
            "hls_gpu": True,
            "hls_gpu_memory_mb": 2048,
            "hls_real_time_enabled": True,
            "hls_gpu_pipeline_beta": False,
            "subtitle_enabled": True,
            "subtitle_engine": "faster-whisper",
            "subtitle_model": "small",
            "subtitle_device": "auto",
            "subtitle_output_dir": "huanchun/subtitles",
            "subtitle_auto_translate": True,
            "subtitle_format": "vtt",
            "translate_mode": "local",
            "translate_target": "zh",
            "translate_ja_model": "nllb200",
            "download_source": "auto",
            "hf_token": "",
            "proxy": "",
            "auto_subtitle_enabled": False,
            "auto_subtitle_dir": "",
            "auto_subtitle_recursive": True,
            # 限速配置（0 = 不限速；仅下载侧，服务端无法限制已到达的上传）
            "download_speed_limit_kb": 0,
            # 自动媒体扫描
            "auto_scan_enabled": False,
            "auto_scan_dir": "",
            "auto_scan_interval_hours": 24,
            "auto_scan_recursive": True,
            "auto_scan_video_thumbnails": True,
            "auto_scan_gallery_index": True,
            "research_mode": False,
            # 字幕同步与说话人分离
            "subtitle_time_offset_ms": 0,
            "diarization_enabled": False,
            # 联网搜索字幕功能
            "online_subtitle_enabled": True,
            # 字幕资源库开关
            "subtitle_source_plugin_enabled": True,
            "subtitle_source_avsub_enabled": True,
            "subtitle_source_opensubtitles_enabled": False,
            "subtitle_source_shooter_enabled": False,
            # 字幕源 API 凭证
            "opensubtitles_api_key": "",
            "assrt_api_token": "",
            # 翻译API配置
            "translate_api_enabled": False,
            "translate_api_provider": "deepseek",
            "translate_api_configs": {},
            "translate_api_provider_sub": "",
        }

        if not os.path.exists(self.server_cfg_path):
            with open(self.server_cfg_path, 'w', encoding='utf-8') as f:
                json.dump(default_srv, f, indent=4)
        else:
            # 如果文件已存在，补全缺失字段
            with open(self.server_cfg_path, 'r', encoding='utf-8') as f:
                current = json.load(f)
            updated = False
            for key, value in default_srv.items():
                if key not in current:
                    current[key] = value
                    updated = True
            if updated:
                with open(self.server_cfg_path, 'w', encoding='utf-8') as f:
                    json.dump(current, f, indent=4)

        if not os.path.exists(self.admin_cfg_path):
            env_password = os.environ.get('PRIVATE_CLOUD_ADMIN_PASSWORD')
            if env_password:
                password = env_password
                logger.warning("[安全提示] 使用环境变量 PRIVATE_CLOUD_ADMIN_PASSWORD 设置管理员密码")
            else:
                # 初始密码固定 <REDACTED_WEAK_VALUE>（2026-10-25 用户指定，便于首次装机）。
                # 强度不满足 validate_password_strength，所以创建 users.json 里的 admin 时
                # 必须 skip_strength=True（见 web_main.ensure_default_admin）。
                password = DEFAULT_ADMIN_PASSWORD
                logger.warning("[安全提示] 首次启动，管理员初始密码为 %s —— 请登录后立即修改", password)

            default_admin = {
                "username": "admin",
                "password_hash": generate_password_hash(password),
                "first_login": True
            }
            with open(self.admin_cfg_path, 'w', encoding='utf-8') as f:
                json.dump(default_admin, f, indent=4)

        if not os.path.exists(self.users_path):
            with open(self.users_path, 'w', encoding='utf-8') as f:
                json.dump({}, f, indent=4)

    def get_server_config(self):
        try:
            mtime = os.path.getmtime(self.server_cfg_path)
        except OSError:
            mtime = 0
        if self._config_cache is not None and mtime == self._config_cache_mtime:
            return copy.deepcopy(self._config_cache)
        with open(self.server_cfg_path, encoding='utf-8') as f:
            config = json.load(f)
        # 再次补全缺失字段（防止手动编辑后缺失）
        defaults = {
            "host": "0.0.0.0", "port": 5000, "hls_enabled": True,
            "hls_cache_dir": "huanchun/hls", "hls_max_cache_size_gb": 30, "hls_time": 10,
            "hls_qualities": ["720p", "1080p", "original"],
            "hls_small_video_threshold_mb": 500,
            "hls_gpu": True, "hls_gpu_memory_mb": 2048, "hls_real_time_enabled": True, "hls_gpu_pipeline_beta": False,
            "subtitle_enabled": True, "subtitle_engine": "faster-whisper",
            "subtitle_model": "small", "subtitle_device": "auto",
            "subtitle_output_dir": "huanchun/subtitles", "subtitle_auto_translate": True,
            "subtitle_format": "vtt", "translate_mode": "local",
            "translate_target": "zh",
            "translate_ja_model": "nllb200",
            "download_source": "auto", "hf_token": "", "proxy": "",
            "auto_subtitle_enabled": False, "auto_subtitle_dir": "", "auto_subtitle_recursive": True,
            "download_speed_limit_kb": 0,
            "auto_scan_enabled": False, "auto_scan_dir": "", "auto_scan_interval_hours": 24,
            "auto_scan_recursive": True, "auto_scan_video_thumbnails": True, "auto_scan_gallery_index": True,
            "research_mode": False,
            "subtitle_time_offset_ms": 0, "diarization_enabled": False,
            "online_subtitle_enabled": True,
            "subtitle_source_plugin_enabled": True, "subtitle_source_avsub_enabled": True,
            "subtitle_source_opensubtitles_enabled": False, "subtitle_source_shooter_enabled": False,
            "opensubtitles_api_key": "", "assrt_api_token": "",
            # 翻译API配置（确保默认值存在，避免刷新后丢失状态）
            "translate_api_enabled": False,
            "translate_api_provider": "deepseek",
            "translate_api_configs": {},
            "translate_api_provider_sub": "",
            # 下载器配置 (Gopeed)
            "gopeed_downloader_enabled": False,
            "gopeed_auto_start": True,
            "gopeed_max_concurrent": 3,
            "gopeed_download_dir": "huanchun/downloads",
            "gopeed_port": 9999,
            # 文件安全系统配置
            "security_scan_enabled": True,
            "clamav_path": "",
            "quarantine_retention_days": 30,
            "scan_after_download": False,
            "auto_move_to_library": False,
            "library_dir": "",
            # 向后兼容：旧 cili_downloader 配置
            "cili_downloader_enabled": False,
            "cili_auto_start": True,
            "cili_max_concurrent": 3,
            "cili_default_save_dir": "",
            "cili_scan_after_download": False,
            "cili_auto_move_to_library": False,
            "cili_library_dir": "",
        }
        for key, value in defaults.items():
            if key not in config:
                config[key] = value
        self._config_cache = config
        self._config_cache_mtime = mtime
        return copy.deepcopy(config)

    def save_server_config(self, config):
        # 先读取现有配置，合并新数据，避免丢失未提交的字段
        existing = {}
        try:
            with open(self.server_cfg_path, encoding='utf-8') as f:
                existing = json.load(f)
        except (OSError, json.JSONDecodeError):
            pass
        if isinstance(config, dict):
            existing.update(config)
        else:
            existing = config
        with open(self.server_cfg_path, 'w', encoding='utf-8') as f:
            json.dump(existing, f, indent=4, ensure_ascii=False)
        self._config_cache = None
        self._config_cache_mtime = 0

    def get_admin_account(self):
        """读取管理员账号（mtime 缓存，避免每次鉴权都读盘）"""
        try:
            mtime = os.path.getmtime(self.admin_cfg_path)
        except OSError:
            mtime = 0
        if self._admin_cache is not None and mtime == self._admin_cache_mtime:
            return self._admin_cache
        with open(self.admin_cfg_path, encoding='utf-8') as f:
            admin = json.load(f)
        self._admin_cache = admin
        self._admin_cache_mtime = mtime
        return admin

    def get_users(self):
        try:
            mtime = os.path.getmtime(self.users_path)
        except OSError:
            mtime = 0
        if self._users_cache is not None and mtime == self._users_cache_mtime:
            return self._users_cache
        with open(self.users_path, encoding='utf-8') as f:
            users = json.load(f)
        self._users_cache = users
        self._users_cache_mtime = mtime
        return users

    def save_users(self, users):
        with open(self.users_path, 'w', encoding='utf-8') as f:
            json.dump(users, f, indent=4)
        self._users_cache = None
        self._users_cache_mtime = 0

    def get_user(self, username):
        users = self.get_users()
        return users.get(username)