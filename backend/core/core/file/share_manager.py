from src.base.paths import SHARES_FILE
import os
import json
import time
import secrets
from werkzeug.security import generate_password_hash, check_password_hash

SHARES_FILE = SHARES_FILE

class ShareManager:
    def __init__(self, data_file=None):
        self.data_file = data_file or SHARES_FILE
        self._ensure_file()

    def _ensure_file(self):
        os.makedirs(os.path.dirname(self.data_file), exist_ok=True)
        if not os.path.exists(self.data_file):
            with open(self.data_file, 'w', encoding='utf-8') as f:
                json.dump({}, f)

    def _load(self):
        try:
            with open(self.data_file, 'r', encoding='utf-8') as f:
                return json.load(f)
        except (json.JSONDecodeError, FileNotFoundError):
            return {}

    def _save(self, data):
        with open(self.data_file, 'w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False, indent=2)

    def _clean_expired(self, data):
        now = time.time()
        expired = [k for k, v in data.items() if v.get('expires_at', 0) < now]
        for k in expired:
            del data[k]
        if expired:
            self._save(data)
        return data

    def create_share(self, file_path, expiration_hours=24, password=''):
        data = self._load()
        data = self._clean_expired(data)
        token = secrets.token_urlsafe(16)
        has_password = bool(password)
        password_hash = generate_password_hash(password) if password else ''
        try:
            file_size = os.path.getsize(file_path)
        except OSError:
            file_size = 0
        now = time.time()
        share_info = {
            'token': token,
            'file_path': os.path.abspath(file_path),
            'file_name': os.path.basename(file_path),
            'file_size': file_size,
            'created_at': now,
            'expires_at': now + expiration_hours * 3600,
            'has_password': has_password,
            'password_hash': password_hash,
            'download_count': 0,
        }
        data[token] = share_info
        self._save(data)
        return token

    def get_share(self, token):
        data = self._load()
        data = self._clean_expired(data)
        share = data.get(token)
        if not share:
            return None
        if share.get('expires_at', 0) < time.time():
            del data[token]
            self._save(data)
            return None
        return dict(share)

    def delete_share(self, token):
        data = self._load()
        if token in data:
            del data[token]
            self._save(data)
            return True
        return False

    def list_shares(self):
        data = self._load()
        data = self._clean_expired(data)
        return list(data.values())

    def verify_password(self, token, password):
        share = self.get_share(token)
        if not share:
            return False
        if not share.get('has_password'):
            return True
        return check_password_hash(share['password_hash'], password)

    def increment_download_count(self, token):
        data = self._load()
        if token in data:
            data[token]['download_count'] = data[token].get('download_count', 0) + 1
            self._save(data)
            return True
        return False
