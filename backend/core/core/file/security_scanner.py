"""文件安全扫描 - ClamAV 扫描逻辑（clamdscan/clamscan 模式）"""
from src.base.paths import JOIN_CX_DIR
import os
import json
import time
import shutil
import logging
import subprocess
import threading

from .security_quarantine import SecurityQuarantineMixin

logger = logging.getLogger('file_security')

# 隔离区根目录
QUARANTINE_DIR = os.path.join('huanchun', 'quarantine')
# 安全数据库路径
SECURITY_DB_PATH = os.path.join(JOIN_CX_DIR, 'file_security.json')


class ScanResult:
    """扫描结果对象"""
    def __init__(self, clean=True, threat_name=None, raw_output='', scanner=''):
        self.clean = clean
        self.threat_name = threat_name or ''
        self.raw_output = raw_output
        self.scanner = scanner
        self.scanned_at = time.strftime('%Y-%m-%d %H:%M:%S')

    def to_dict(self):
        return {
            'clean': self.clean,
            'threat_name': self.threat_name,
            'raw_output': self.raw_output,
            'scanner': self.scanner,
            'scanned_at': self.scanned_at,
        }

    @classmethod
    def from_dict(cls, data):
        r = cls(
            clean=data.get('clean', True),
            threat_name=data.get('threat_name', ''),
            raw_output=data.get('raw_output', ''),
            scanner=data.get('scanner', ''),
        )
        r.scanned_at = data.get('scanned_at', r.scanned_at)
        return r


class FileSecurityDB:
    """文件安全信息数据库"""
    _lock = threading.Lock()

    def __init__(self, db_path=None):
        self.db_path = db_path or SECURITY_DB_PATH
        self._ensure_db()

    def _ensure_db(self):
        os.makedirs(os.path.dirname(self.db_path), exist_ok=True)
        if not os.path.exists(self.db_path):
            with open(self.db_path, 'w', encoding='utf-8') as f:
                json.dump({}, f, indent=4)

    def _read(self):
        try:
            with open(self.db_path, 'r', encoding='utf-8') as f:
                return json.load(f)
        except Exception as e:
            logger.error(f'读取安全数据库失败: {e}')
            return {}

    def _write(self, data):
        try:
            with open(self.db_path, 'w', encoding='utf-8') as f:
                json.dump(data, f, indent=4, ensure_ascii=False)
        except Exception as e:
            logger.error(f'写入安全数据库失败: {e}')

    def get(self, file_path):
        """获取指定文件的安全信息"""
        key = self._normalize_key(file_path)
        db = self._read()
        return db.get(key)

    def set(self, file_path, record):
        """设置文件安全信息"""
        key = self._normalize_key(file_path)
        with self._lock:
            db = self._read()
            db[key] = record
            self._write(db)

    def remove(self, file_path):
        """删除文件安全记录"""
        key = self._normalize_key(file_path)
        with self._lock:
            db = self._read()
            if key in db:
                del db[key]
                self._write(db)

    def list_all(self):
        """列出所有安全记录"""
        return self._read()

    def list_by_status(self, status):
        """按状态列出记录"""
        db = self._read()
        return {k: v for k, v in db.items() if v.get('status') == status}

    @staticmethod
    def _normalize_key(file_path):
        """标准化文件路径作为键"""
        return os.path.normpath(os.path.abspath(file_path)).replace('\\', '/')


class FileSecurityScanner(SecurityQuarantineMixin):
    """文件安全扫描器

    组合 SecurityQuarantineMixin 提供完整的扫描 + 隔离区管理功能。
    """

    def __init__(self, clamav_path='', quarantine_dir=None):
        self.clamav_path = clamav_path
        self.quarantine_dir = quarantine_dir or QUARANTINE_DIR
        self.db = FileSecurityDB()
        self._ensure_quarantine_dir()

    def _ensure_quarantine_dir(self):
        os.makedirs(self.quarantine_dir, exist_ok=True)

    def is_clamav_available(self):
        """检查 ClamAV 是否可用"""
        if self.clamav_path and os.path.exists(self.clamav_path):
            return True
        # 检查系统 PATH 中的 clamscan/clamdscan
        for cmd in ['clamdscan', 'clamscan']:
            if shutil.which(cmd):
                return True
        return False

    def scan_file(self, file_path):
        """
        扫描单个文件
        返回 ScanResult 对象
        """
        if not os.path.exists(file_path):
            logger.warning(f'扫描文件不存在: {file_path}')
            return ScanResult(clean=True, raw_output='文件不存在', scanner='none')

        if not self.is_clamav_available():
            logger.warning('ClamAV 未安装，跳过扫描')
            return ScanResult(clean=True, raw_output='ClamAV 未安装', scanner='none')

        # 先标记为扫描中
        self._update_status(file_path, 'scanning', scanner='clamav')

        # 尝试使用 clamdscan（守护进程模式，更快）
        scanner_cmd = None
        if shutil.which('clamdscan'):
            scanner_cmd = ['clamdscan', '--no-summary', file_path]
        elif shutil.which('clamscan'):
            scanner_cmd = ['clamscan', '--no-summary', file_path]
        elif self.clamav_path and os.path.exists(self.clamav_path):
            scanner_cmd = [self.clamav_path, '--no-summary', file_path]

        if not scanner_cmd:
            return ScanResult(clean=True, raw_output='无可用扫描器', scanner='none')

        try:
            result = subprocess.run(
                scanner_cmd,
                capture_output=True,
                text=True,
                timeout=300,
                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0)
            )
            output = (result.stdout or '') + (result.stderr or '')
            clean = result.returncode == 0

            threat_name = ''
            if not clean:
                # 解析威胁名称
                for line in output.splitlines():
                    if 'FOUND' in line:
                        parts = line.split(':')
                        if len(parts) >= 2:
                            threat_name = parts[1].strip().replace(' FOUND', '')
                        break

            scan_result = ScanResult(
                clean=clean,
                threat_name=threat_name,
                raw_output=output,
                scanner='clamav'
            )

            # 更新数据库：扫描通过则 register_safe，否则标记 dangerous
            if clean:
                self.register_safe(file_path, scan_result=scan_result)
            else:
                status = 'dangerous'
                self._update_status(file_path, status, scan_result=scan_result)

            return scan_result

        except subprocess.TimeoutExpired:
            logger.error(f'扫描超时: {file_path}')
            self._update_status(file_path, 'pending', raw_output='扫描超时')
            return ScanResult(clean=False, raw_output='扫描超时', scanner='clamav')
        except Exception as e:
            logger.error(f'扫描异常: {e}')
            self._update_status(file_path, 'pending', raw_output=str(e))
            return ScanResult(clean=False, raw_output=str(e), scanner='clamav')

    def _update_status(self, file_path, status, scan_result=None, scanner=''):
        """更新文件安全状态到数据库"""
        record = self.db.get(file_path) or {}
        record['status'] = status
        record['scanner'] = scanner or record.get('scanner', '')
        record['updated_at'] = time.strftime('%Y-%m-%d %H:%M:%S')
        if scan_result:
            record['scan_result'] = scan_result.raw_output
            record['threat_name'] = scan_result.threat_name
            record['scanned_at'] = scan_result.scanned_at
        self.db.set(file_path, record)

    def register_safe(self, file_path, scan_result=None):
        """
        扫描通过后显式登记为 safe
        只有 safe 状态的文件才能被 approve_file() 放行
        """
        record = self.db.get(file_path) or {}
        record['status'] = 'safe'
        record['registered_safe_at'] = time.strftime('%Y-%m-%d %H:%M:%S')
        if scan_result:
            record['scan_result'] = scan_result.raw_output
            record['threat_name'] = scan_result.threat_name
            record['scanned_at'] = scan_result.scanned_at
        self.db.set(file_path, record)
        logger.info(f'文件已登记为安全: {file_path}')
        return True
