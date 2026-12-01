import logging

logger = logging.getLogger(__name__)


def verify_login(username: str, password: str, user_manager) -> dict | None:
    """
    纯函数：验证用户名密码（不依赖 Flask，不操作 session）
    :param username: 用户名
    :param password: 明文密码
    :param user_manager: UserManager 实例（由 routes 层传入，保证可单测）
    :return: user_info dict（含 username/role/...）或 None
    """
    if not user_manager:
        return None
    return user_manager.authenticate(username, password)


def verify_admin_login(username: str, password: str, user_manager) -> dict | None:
    """
    纯函数：验证管理员登录（必须是 admin 角色）
    """
    user_info = verify_login(username, password, user_manager)
    if user_info and user_info.get('role') == 'admin':
        return user_info
    return None


def build_user_session_info(user_info: dict) -> dict:
    """
    纯函数：生成要写入 session 的用户信息结构
    返回 {'username': xxx, 'role': xxx}
    """
    return {
        'username': user_info.get('username'),
        'role': user_info.get('role'),
    }


def build_captcha_config(config_manager) -> dict:
    """
    纯函数：从 config_manager 取验证码配置
    :param config_manager: ConfigManager 实例（由 routes 层传入）
    :return: {'site_key': str, 'enabled': bool}
    """
    if not config_manager:
        return {'site_key': '', 'enabled': False}
    srv_cfg = config_manager.get_server_config()
    site_key = srv_cfg.get('recaptcha_site_key', '')
    return {'site_key': site_key, 'enabled': bool(site_key)}


def build_current_user_info(session_username: str | None, session_role: str | None) -> tuple[dict | None, int]:
    """
    纯函数：根据 session 内容构造 current_user 响应
    :return: (response_dict, status_code)
      - 已登录: ({'username': xxx, 'role': xxx}, 200)
      - 未登录: ({'error': '未登录'}, 401)
    """
    if session_username is not None:
        return {'username': session_username, 'role': session_role}, 200
    return {'error': '未登录'}, 401


__all__ = [
    'verify_login',
    'verify_admin_login',
    'build_user_session_info',
    'build_captcha_config',
    'build_current_user_info',
]
