import os
import sys
import atexit
import logging

# 确保项目根目录在 sys.path 中（兼容 runpy.run_path / 直接启动两种方式）
# 本文件位于 backend/entry/web_main.py，向上 2 层即为项目根目录
_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
_PROJECT_ROOT = os.path.dirname(os.path.dirname(_THIS_DIR))
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)

# 统一从 paths.py 导入所有路径常量，避免 __file__ 计算导致数据分散
from src.base.paths import (
    PROJECT_ROOT, LOG_DIR, LOG_APP_FILE, JOIN_SESSIONS_DIR,
    SESSION_KEY_FILE, HUANCHUN_UPLOADS_DIR, WEB_DIR, ensure_dirs
)

# 切换到项目根目录，保证相对路径统一指向 pcloud/
os.chdir(PROJECT_ROOT)
ensure_dirs()

sys.path.insert(0, PROJECT_ROOT)
from src.base.logger.structured_logger import get_logger

log = get_logger('web_main')
log.info("=" * 60)
log.info("  私有云媒体管理系统 v1.0")
log.info("  日志文件: %s", LOG_APP_FILE)
log.info("  工作目录: %s", PROJECT_ROOT)
log.info("=" * 60)
log.info("日志系统初始化完成")

import threading
import time
import json
from urllib.parse import quote
from flask import Flask, redirect, render_template, render_template_string, session, send_file, request, jsonify, current_app, g
from flask_compress import Compress
# 所有领域蓝图通过 discover_blueprints() 统一发现注册，不再从 api_grop 导入
from src.control.access.user_manager import UserManager
from src.base.config.config_manager import ConfigManager
from src.core.media.media_scanner import MediaScanner
from src.core.task.hls_manager import HLSManager
from src.base.storage.playback_history import PlaybackHistory
from src.core.file.trash_manager import TrashManager
from src.core.file.go2rtc_manager import go2rtc
atexit.register(go2rtc.stop)  # 兜底：任何正常退出路径都确保不留 go2rtc 孤儿
from src.core.file.share_manager import ShareManager
from src.core.task.transcode_manager import TranscodeManager
from backend.webrtc_stream import WebRTCStreamManager

def _load_secret_key():
    """加载持久化的 session key，不存在则生成新的"""
    try:
        if os.path.exists(SESSION_KEY_FILE):
            with open(SESSION_KEY_FILE, 'r') as f:
                data = json.load(f)
                return bytes.fromhex(data['secret_key'])
    except Exception:
        pass
    # 生成新的 key 并保存
    secret = os.urandom(24)
    try:
        with open(SESSION_KEY_FILE, 'w') as f:
            json.dump({'secret_key': secret.hex()}, f)
    except Exception:
        pass
    return secret

def ensure_default_admin(user_mgr, config_mgr):
    """如果没有任何用户，创建默认管理员。

    密码与 ConfigManager 写进 admin_account.json 的那份**必须一致**（都取环境变量或 <REDACTED_WEAK_VALUE>）：
    以前两边各自随机生成，users.json 里那个 admin 的密码没有任何地方记录，
    一旦 admin_account.json 丢失就永久锁死（2026-10-25 记录）。
    """
    users = config_mgr.get_users()
    if not users:
        try:
            from backend.core.base.config.config_manager import DEFAULT_ADMIN_PASSWORD
        except Exception:
            DEFAULT_ADMIN_PASSWORD = '<SET_VIA_ENV_ADMIN_PASSWORD>'
        default_password = os.environ.get('PRIVATE_CLOUD_ADMIN_PASSWORD') or DEFAULT_ADMIN_PASSWORD
        # 初始密码不满足强度规则（纯数字），必须跳过校验，否则首次启动直接抛 ValueError
        user_mgr.add_user('admin', default_password, {
            'upload': True, 'download': True, 'video': True, 'gallery': True, 'torrent': True
        }, [], skip_strength=True)
        # 设置 first_login 标记
        users = config_mgr.get_users()
        if 'admin' in users:
            users['admin']['first_login'] = True
            config_mgr.save_users(users)

def create_app():
    app = Flask(__name__,
                template_folder=os.path.join(WEB_DIR, 'templates'),
                static_folder=WEB_DIR,
                static_url_path='')
    # SECRET_KEY 在下方 app.config.update 中设置

    # 确保 werkzeug 日志输出到控制台
    werkzeug_log = logging.getLogger('werkzeug')
    if not werkzeug_log.handlers:
        _sh = logging.StreamHandler(sys.stdout)
        _sh.setLevel(logging.INFO)
        _sh.setFormatter(logging.Formatter('%(asctime)s [%(levelname)s] %(name)s: %(message)s'))
        werkzeug_log.addHandler(_sh)
    werkzeug_log.setLevel(logging.INFO)
    werkzeug_log.propagate = False

    # Session 配置
    # 使用 Flask 内置签名 cookie session（而非 Flask-Session filesystem）
    # 原因：cachelib FileSystemCache 在 Windows 多线程下 os.replace() 与并发 open() 竞争，
    # 导致 session 文件偶发读失败 → Flask-Session 回退空 session → save 覆盖有效值 → 401
    # cookie session 无服务端存储、无并发问题，session 数据 < 200 bytes（远小于 4KB cookie 限制）
    app.config.update(
        SECRET_KEY=_load_secret_key(),
        SESSION_COOKIE_SECURE=False,
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE='Lax',
        PERMANENT_SESSION_LIFETIME=3600 * 24 * 7,
        TEMPLATES_AUTO_RELOAD=True
    )

    # cookie session 需要 PERMANENT_SESSION_LIFETIME 生效：登录时设 session.permanent = True
    # 见 auth.py login() 中的 session.permanent = True
    os.makedirs(JOIN_SESSIONS_DIR, exist_ok=True)

    app.config['UPLOAD_FOLDER'] = HUANCHUN_UPLOADS_DIR
    os.makedirs(app.config['UPLOAD_FOLDER'], exist_ok=True)

    # 项目根目录（供各蓝图通过 current_app.config['ROOT_DIR'] 访问 .meta 等目录）
    app.config['ROOT_DIR'] = PROJECT_ROOT

    # HTTP gzip 压缩配置（视频流使用 send_file 返回 application/octet-stream 等类型，不在压缩列表中，不会被压缩）
    app.config['COMPRESS_MIMETYPES'] = [
        'text/html',
        'text/css',
        'text/javascript',
        'application/javascript',
        'application/json',
        'application/xml',
    ]
    app.config['COMPRESS_ALGORITHM'] = 'gzip'
    Compress(app)

    from src.base.storage.user_data import UserDataManager

# 创建管理器实例并存入 app.config
    # 轻量级管理器（无耗时操作），直接创建
    app.config['USER_MANAGER'] = UserManager()
    app.config['CONFIG_MANAGER'] = ConfigManager()
    app.config['HLS_MANAGER'] = HLSManager()
    app.config['TRASH_MANAGER'] = TrashManager()
    app.config['PLAYBACK_HISTORY'] = PlaybackHistory()
    app.config['USER_DATA_MANAGER'] = UserDataManager()
    app.config['SHARE_MANAGER'] = ShareManager()
    app.config['MEDIA_SCANNER'] = MediaScanner(app)
    app.config['TRANSCODE_MANAGER'] = TranscodeManager()
    # WebRTC 帧级直推管理器：独立于 HLS 播放链路
    # host 必须是 0.0.0.0：signal_url 用 request.host 动态拼接（支持局域网 IP 访问），
    # 若只监听 127.0.0.1，手机/局域网设备拿到的 :8090 地址连不上，建连静默挂起数分钟后才回退 raw。
    # 认证由 token 鉴权（/offer 校验）兜底，CORS 已在 manager 内放行。
    app.config['WEBRTC_STREAM'] = WebRTCStreamManager(
        host="0.0.0.0",
        max_sessions=6,              # 提高并发上限（RTX 3060 Laptop 可支撑 6+ 路硬编）
        default_bitrate=6_000_000,   # 默认码率提升到 6Mbps（原画档更清晰，减少压缩伪影导致的卡顿感）
        fps=30.0                     # 目标帧率 30fps（平衡流畅度与 GPU 负载）
    )
    # SubtitleManager 懒加载：启动时仅记录占位，首次访问时才创建
    # 原因：SubtitleManager.__init__ 会同步执行 torch 导入、nvidia-smi 调用、多模块探测，耗时 5-15 秒
    app.config['SUBTITLE_MANAGER'] = None
    app.config['_SUBTITLE_MANAGER_LOCK'] = threading.Lock()

    def _get_subtitle_manager():
        """懒加载 SubtitleManager：首次调用时创建，避免启动时阻塞 5-15 秒"""
        mgr = app.config.get('SUBTITLE_MANAGER')
        if mgr is not None:
            return mgr
        lock = app.config.get('_SUBTITLE_MANAGER_LOCK')
        with lock:
            mgr = app.config.get('SUBTITLE_MANAGER')
            if mgr is not None:
                return mgr
            log.info("首次访问字幕管理器，正在懒加载（导入 torch/funasr 约需 15 秒）...")
            from src.core.task.subtitle_manager import SubtitleManager
            mgr = SubtitleManager()
            app.config['SUBTITLE_MANAGER'] = mgr
            return mgr

    app.config['_get_subtitle_manager'] = _get_subtitle_manager

    @app.template_filter('timestamp_to_date')
    def timestamp_to_date_filter(ts):
        import datetime
        if not ts:
            return '-'
        try:
            dt = datetime.datetime.fromtimestamp(ts)
            return dt.strftime('%Y-%m-%d %H:%M')
        except Exception:
            return '-'

    # 静态资源版本号（cache-busting）单一事实源：backend/core/base/assets.py
    # 模板用法：<script src="{{ asset('js/filter.js') }}"></script>
    # 版本 = 文件内容 sha256 前 8 位 → 内容变才变，无需手工维护版本串
    from backend.core.base.assets import template_globals as _asset_template_globals
    app.context_processor(_asset_template_globals)

    # 插件前端资源：模板只写「槽位角色」，具体 URL 由插件 head.json 决定
    # 用法：{% for u in plugin_assets('books_source_panel', 'script') %}<script src="{{ u }}"></script>{% endfor %}
    from backend.api.plugin.ui_assets import template_globals as _plugin_template_globals
    app.context_processor(_plugin_template_globals)

    # 确保至少存在一个管理员账号
    ensure_default_admin(app.config['USER_MANAGER'], app.config['CONFIG_MANAGER'])

    # 注册蓝图：所有领域通过 discover_blueprints() 统一发现注册
    from backend.api import discover_blueprints
    for _bp, _prefix in discover_blueprints():
        app.register_blueprint(_bp, url_prefix=_prefix)

    # 插件自带的蓝图：按 head.json 的 adapters.python 动态加载后注册。
    # 插件目录缺失 / 导入失败 → 跳过，主程序与其余路由不受影响。
    from backend.api.plugin.adapters import register_plugin_blueprints
    try:
        _plugin_bp_count = register_plugin_blueprints(app)
        if _plugin_bp_count:
            app.logger.info('插件蓝图已注册: %d 个', _plugin_bp_count)
    except Exception as _e:
        app.logger.warning('插件蓝图注册失败（不影响主程序）: %s', _e)

    # 兼容移动端旧路径：无 /api/auth 前缀的登录路由
    from backend.api.misc.routes.auth import login, logout, current_user, csrf_token, admin_login
    app.add_url_rule('/api/login', view_func=login, methods=['POST'], endpoint='compat_login')
    app.add_url_rule('/api/logout', view_func=logout, methods=['POST'], endpoint='compat_logout')
    app.add_url_rule('/api/current_user', view_func=current_user, endpoint='compat_current_user')
    app.add_url_rule('/api/check_login', view_func=current_user, endpoint='compat_check_login')
    app.add_url_rule('/api/csrf_token', view_func=csrf_token, endpoint='compat_csrf_token')
    app.add_url_rule('/api/admin_login', view_func=admin_login, methods=['POST'], endpoint='compat_admin_login')

    # 全域 CSRF 守卫：已登录会话的写请求强制校验 token（未登录/GET 放行，sendBeacon 端点豁免）
    from src.control.security.csrf import register_csrf_guard
    register_csrf_guard(app)

    # 响应头 latin-1 安全网（必须在所有业务 after_request 之后注册也无所谓，Flask 逆序执行）
    # waitress 写响应头时强制 `res.encode("latin-1")`，任何非 ASCII 头值（中文音色名/文件名）
    # 都会抛 UnicodeEncodeError → 视图返回 200、客户端拿到 500（曾把 /api/plugin/tts/synth 打挂）。
    # Werkzeug 的 test_client 不做该校验，单测永远看不见 ⇒ 全局兜底：非 ASCII 百分号编码。
    _hdr_warned: set = set()

    @app.after_request
    def ascii_safe_headers(response):
        try:
            for hk, hv in list(response.headers.items()):
                if not isinstance(hv, str):
                    continue
                try:
                    hv.encode('latin-1')
                except UnicodeEncodeError:
                    response.headers[hk] = quote(hv, safe='')
                    if hk.lower() not in _hdr_warned:
                        _hdr_warned.add(hk.lower())
                        log.warning('响应头 %s 含非 ASCII 值，已百分号编码（waitress 只接受 latin-1）', hk)
        except Exception:
            pass
        return response

    # 静态资源缓存：CSS/JS/图片/字体 缓存7天，减少重复加载
    @app.after_request
    def add_static_cache(response):
        path = request.path
        # 插件资源例外：文件由插件自己维护，更新后必须立刻生效
        # （/plugin-assets 已在路由里写 no-cache + ?v=mtime，这里不要覆盖它）
        if path.startswith('/plugin-assets/') or path.startswith('/plugin/'):
            return response
        static_extensions = ('.css', '.js', '.png', '.jpg', '.jpeg', '.gif', '.svg', '.ico',
                             '.woff', '.woff2', '.ttf', '.eot', '.mp3', '.webp')
        if path.endswith(static_extensions):
            response.headers['Cache-Control'] = 'public, max-age=604800'
        return response

    # 字幕文件服务
    @app.route('/api/video/subtitle/file/<path:filename>')
    def serve_subtitle_file(filename):
        if 'username' not in session:
            return jsonify({'error': '未登录'}), 401
        from flask import send_from_directory
        import os
        cfg = current_app.config['CONFIG_MANAGER']
        directory = cfg.get_server_config().get('subtitle_output_dir', 'huanchun/subtitles')
        return send_from_directory(directory, filename)

    # ===== 页面路由（已拆分至 web_pages.py / web_pages_media.py）=====
    from backend.entry.web_pages import register_pages
    from backend.entry.web_pages_media import register_media_pages
    register_pages(app)
    register_media_pages(app)

    # ===== 请求日志中间件 =====
    # 不要在 before_request 就无条件打 INFO：异步端点会被前端按 retry_after 高频轮询
    # （曾把日志刷爆 —— /api/plugin/tts/synth 每 0.25s 一次，每次 2 行 INFO + 1 条访问
    # 日志落库）。改为在 after_request 按响应分级：
    #   202（异步受理，调用方在轮询）/ 显式带 X-Log-Quiet 头 → DEBUG（默认级别不输出）
    #   其余 → INFO（与原行为一致）
    _QUIET_CODES = {202}

    @app.before_request
    def _log_req():
        username = session.get('username', '未登录')
        # 注入当前用户到刮削索引存储层上下文（按用户隔离 video_metadata.db）
        try:
            from backend.core.core.guaxiao.store import set_current_user
            set_current_user(username if username != '未登录' else None)
        except Exception:
            pass

    @app.after_request
    def _log_resp(response):
        username = session.get('username', '未登录')
        quiet = (response.status_code in _QUIET_CODES
                 or response.headers.get('X-Log-Quiet') == '1')
        emit = log.debug if quiet else log.info
        emit("📨 [%s] %s %s", username, request.method, request.path)
        emit("📩 [%s] %s %s → %s", username, request.method, request.path,
             response.status_code)

        # 记录访问日志（仅记录页面访问和重要API；轮询/异步受理不记，否则统计被污染）
        if username != '未登录' and not quiet:
            path = request.path
            is_page = path in ['/file', '/video', '/gallery', '/comics', '/music', '/books',
                               '/admin/dashboard', '/admin/engines', '/share/list']
            is_api_page = path.startswith('/api/') and not (path.endswith('.css') or path.endswith('.js') or path.endswith('.png') or path.endswith('.jpg'))
            if is_page or is_api_page:
                try:
                    from backend.api.admin.services.system_service import log_access
                    action = f"{request.method} {path}"
                    log_access(username, action, request.remote_addr)
                except Exception:
                    pass

        return response

    # ===== 全局错误处理器 =====
    from werkzeug.exceptions import HTTPException
    @app.errorhandler(Exception)
    def _handle_err(e):
        # HTTP异常（404/403等）直接返回，不走错误处理
        if isinstance(e, HTTPException):
            return e
        log.error("异常 [%s]: %s", request.path, e, exc_info=True)
        if request.path.startswith('/api/'):
            return jsonify({'error': str(e), 'code': 500}), 500
        return '服务器错误', 500

    return app


# ========== 模块级别初始化（支持便携版导入） ==========
# ensure_dirs() 已在模块头部调用，此处无需重复创建目录

# 创建 Flask app（模块级别，支持 portable_main 导入）
app = create_app()

if __name__ == '__main__':
    from backend.entry.server import main as _server_main
    raise SystemExit(_server_main())
