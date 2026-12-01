import os
from werkzeug.security import generate_password_hash, check_password_hash
from src.base.config.config_manager import ConfigManager


def validate_password_strength(password):
    """密码强度校验：至少 8 位，含字母和数字"""
    if len(password) < 8:
        return False, "密码长度至少 8 位"
    has_alpha = any(c.isalpha() for c in password)
    has_digit = any(c.isdigit() for c in password)
    if not has_alpha or not has_digit:
        return False, "密码必须包含字母和数字"
    weak_passwords = ['password123', 'admin123', '12345678', 'qwerty123']
    if password.lower() in weak_passwords:
        return False, "密码过于简单，请使用更复杂的密码"
    return True, None

class UserManager:
    def __init__(self):
        self.cfg = ConfigManager()

    def _get_admin_allowed_paths(self):
        """admin 用户拥有所有用户的允许目录 + 项目根目录"""
        paths = [os.path.abspath('.')]
        try:
            users = self.cfg.get_users()
            for uname, udata in users.items():
                for p in udata.get('allowed_paths', []):
                    ap = os.path.abspath(p)
                    if ap not in paths:
                        paths.append(ap)
        except Exception:
            pass
        return paths

    def authenticate(self, username, password):
        admin = self.cfg.get_admin_account()
        if username == admin['username'] and check_password_hash(admin['password_hash'], password):
            return {'username': username, 'role': 'admin', 'permissions': 'all', 'allowed_paths': self._get_admin_allowed_paths()}
        users = self.cfg.get_users()
        user = users.get(username)
        if user and check_password_hash(user['password_hash'], password):
            return {'username': username, 'role': 'user', **user}
        return None

    def get_user_info(self, username):
        admin = self.cfg.get_admin_account()
        if username == admin['username']:
            return {'username': username, 'role': 'admin', 'permissions': 'all', 'allowed_paths': self._get_admin_allowed_paths()}
        user = self.cfg.get_user(username)
        if user:
            result = dict(user)
            result['role'] = 'user'
            result['username'] = username
            return result
        return None

    def add_user(self, username, password, permissions, allowed_paths, path_map=None,
                 skip_strength=False):
        # 密码强度校验（skip_strength=True 仅供初始化内置 admin 使用：
        # 初始密码 <REDACTED_WEAK_VALUE> 不满足强度规则，但必须能建出来 —— 见 config_manager.DEFAULT_ADMIN_PASSWORD）
        if not skip_strength:
            is_valid, error_msg = validate_password_strength(password)
            if not is_valid:
                raise ValueError(error_msg)
        users = self.cfg.get_users()
        users[username] = {
            "password_hash": generate_password_hash(password),
            "permissions": permissions,
            "allowed_paths": allowed_paths,
            "path_map": path_map or {}
        }
        self.cfg.save_users(users)

    def delete_user(self, username):
        users = self.cfg.get_users()
        if username in users:
            del users[username]
            self.cfg.save_users(users)
            return True
        return False

    def update_user(self, username, **kwargs):
        users = self.cfg.get_users()
        if username in users:
            for k, v in kwargs.items():
                if k == 'password':
                    # 密码强度校验
                    is_valid, error_msg = validate_password_strength(v)
                    if not is_valid:
                        raise ValueError(error_msg)
                    users[username]['password_hash'] = generate_password_hash(v)
                else:
                    users[username][k] = v
            self.cfg.save_users(users)
            return True
        return False

    def check_permission(self, username, action):
        info = self.get_user_info(username)
        if info is None:
            return False
        if info['role'] == 'admin':
            return True
        perms = info.get('permissions', {})
        return perms.get(action, False)

    def check_path_allowed(self, username, path):
        info = self.get_user_info(username)
        if info is None:
            return False
        if info['role'] == 'admin':
            return True
        allowed = info.get('allowed_paths', [])
        abs_path = os.path.abspath(path)
        for ap in allowed:
            abs_ap = os.path.abspath(ap)
            # 检查路径是否在允许目录下（必须是子路径，不能是前缀匹配）
            if abs_path.startswith(abs_ap + os.sep) or abs_path == abs_ap:
                return True
        return False