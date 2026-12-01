"""backend/api/misc/routes/__init__.py

把 11 个子 Blueprint（auth/env/share/user_data/search/favorites/recent/qr_connect/security/ai_settings/download）
全部嵌套注册到 misc_bp（url_prefix=''），对外只暴露一个 'bp' = misc_bp，给 discover_blueprints 用。
内部 11 个 bp 保持各自原名字，保证 url_for('auth.xxx') / url_for('env.xxx') 不变。

子 bp url_prefix 严格对齐 backend/entry/web_main.py 的旧 register_blueprint 约定：
  auth_bp       -> register 时 url_prefix='/api/auth'        (web_main.py:217)
  env_bp        -> register 时 url_prefix='/api/env'         (web_main.py:224)
  share_bp      -> register 时 url_prefix='/api/share'       (web_main.py:225)
  user_data_bp  -> 自带 url_prefix='/api/user'               (web_main.py:227, register 时无前缀)
  search_bp     -> register 时 url_prefix='/api'             (web_main.py:228, 路由内部是 /search -> /api/search)
  favorites_bp  -> 自带 url_prefix='/api/favorites'          (web_main.py:229, register 时无前缀)
  recent_bp     -> 自带 url_prefix='/api/recent'             (web_main.py:230, register 时无前缀)
  qr_connect_bp -> register 时 url_prefix='/api/qr_connect'  (web_main.py:231)
  security_bp   -> register 时 url_prefix='/api/security'    (web_main.py:237)
  ai_bp         -> 自带路由前缀 /api/ai/...                   (web_main.py:239, register 时无前缀)
  download_bp   -> register 时 url_prefix='/api/download'    (路由内部是 /add /status ... -> /api/download/add ...)

去重策略：当前仍然采用旧注册（web_main.py from api_grop.xxx import xxx_bp）生效，
discover_blueprints 返回的 misc_bp 暂不实际注册（等 Task 2-15 收尾切换）。
"""
from flask import Blueprint
from .auth import auth_bp
from .env import env_bp
from .share import share_bp
from .user_data import user_data_bp
from .search import search_bp
from .favorites import favorites_bp
from .recent import recent_bp
from .qr_connect import qr_connect_bp
from .security import security_bp
from .ai_settings import ai_bp
from .download import download_bp
from .inventory import inventory_bp

misc_bp = Blueprint('misc', __name__, url_prefix='')
misc_bp.register_blueprint(auth_bp, url_prefix='/api/auth')
misc_bp.register_blueprint(env_bp, url_prefix='/api/env')
misc_bp.register_blueprint(share_bp, url_prefix='/api/share')
# user_data_bp/favorites_bp/recent_bp/inventory_bp 自带 url_prefix，不传 url_prefix 参数避免覆盖
misc_bp.register_blueprint(user_data_bp)
misc_bp.register_blueprint(search_bp, url_prefix='/api')
misc_bp.register_blueprint(favorites_bp)
misc_bp.register_blueprint(recent_bp)
misc_bp.register_blueprint(qr_connect_bp, url_prefix='/api/qr_connect')
misc_bp.register_blueprint(security_bp, url_prefix='/api/security')
# ai_bp/inventory_bp 路由自带 /api/settings/ 前缀，外层传空前缀
misc_bp.register_blueprint(ai_bp, url_prefix='')
misc_bp.register_blueprint(download_bp, url_prefix='/api/download')
misc_bp.register_blueprint(inventory_bp, url_prefix='')

bp = misc_bp

__all__ = [
    'bp',
    'misc_bp',
    'auth_bp',
    'env_bp',
    'share_bp',
    'user_data_bp',
    'search_bp',
    'favorites_bp',
    'recent_bp',
    'qr_connect_bp',
    'security_bp',
    'ai_bp',
    'download_bp',
]
