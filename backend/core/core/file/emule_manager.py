import os
import re
import threading
import subprocess
import time
import logging

try:
    import requests
    from requests.auth import HTTPBasicAuth
except ImportError:
    requests = None
    HTTPBasicAuth = None
from urllib.parse import urljoin, urlparse

logger = logging.getLogger(__name__)

DEFAULT_CONFIG = {
    'emule_path': 'bin/emule/emule.exe',
    'webui_host': '127.0.0.1',
    'webui_port': 4711,
    'webui_username': '',
    'webui_password': '<USER>',
}


class EmuleManager:
    def __init__(self, config=None):
        self._lock = threading.Lock()
        self._process = None
        cfg = dict(DEFAULT_CONFIG)
        if config:
            cfg.update(config)
        self.config = cfg

        self._webui_base = f'http://{cfg["webui_host"]}:{cfg["webui_port"]}/'
        self._auth = None
        if cfg['webui_username']:
            self._auth = HTTPBasicAuth(cfg['webui_username'], cfg['webui_password'])
        self._emule_exe = self._resolve_emule_path()

    def _resolve_emule_path(self):
        path = self.config['emule_path']
        if os.path.isfile(path):
            return os.path.abspath(path)
        if path == DEFAULT_CONFIG['emule_path']:
            return os.path.abspath(path)
        return path

    def _webui_get(self, path='', timeout=10):
        url = urljoin(self._webui_base, path)
        return requests.get(url, auth=self._auth, timeout=timeout)

    def _webui_post(self, path='', data=None, timeout=10):
        url = urljoin(self._webui_base, path)
        return requests.post(url, auth=self._auth, data=data, timeout=timeout)

    def start(self):
        with self._lock:
            if self.is_running():
                return True, 'eMule 已在运行中'
            exe = self._emule_exe
            if not os.path.isfile(exe):
                return False, f'eMule 可执行文件不存在: {exe}'
            try:
                startupinfo = None
                if os.name == 'nt':
                    startupinfo = subprocess.STARTUPINFO()
                    startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
                self._process = subprocess.Popen(
                    [exe],
                    startupinfo=startupinfo,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                return True, 'eMule 启动成功'
            except Exception as e:
                logger.exception('启动 eMule 失败')
                return False, f'启动 eMule 失败: {e}'

    def stop(self):
        with self._lock:
            try:
                self._webui_get('?shutdowneMule', timeout=5)
                time.sleep(2)
            except Exception:
                pass
            try:
                if self._process is not None:
                    self._process.terminate()
                    try:
                        self._process.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        self._process.kill()
                    self._process = None
                    return True, 'eMule 已关闭'
            except Exception:
                pass
            killed = self._kill_emule_processes()
            if killed:
                return True, 'eMule 进程已终止'
            return False, '未找到 eMule 进程'

    def _kill_emule_processes(self):
        try:
            if os.name == 'nt':
                subprocess.run(
                    ['taskkill', '/f', '/im', 'emule.exe'],
                    capture_output=True, timeout=5
                )
                return True
            else:
                subprocess.run(
                    ['pkill', '-f', 'emule'],
                    capture_output=True, timeout=5
                )
                return True
        except Exception:
            return False

    def is_running(self):
        try:
            if os.name == 'nt':
                result = subprocess.run(
                    ['tasklist', '/fi', 'IMAGENAME eq emule.exe', '/nh'],
                    capture_output=True, text=True, timeout=5
                )
                return 'emule.exe' in result.stdout.lower()
            else:
                result = subprocess.run(
                    ['pgrep', '-f', 'emule'],
                    capture_output=True, timeout=5
                )
                return result.returncode == 0
        except Exception:
            return False

    def is_webui_accessible(self):
        try:
            resp = self._webui_get(timeout=5)
            return resp.status_code == 200
        except Exception:
            return False

    def add_ed2k(self, ed2k_link):
        if not ed2k_link or not ed2k_link.startswith('ed2k://'):
            return False, '无效的 ed2k 链接'
        try:
            resp = self._webui_post('', data={'ed2k_link': ed2k_link}, timeout=10)
            if resp.status_code == 200:
                return True, 'ed2k 链接已通过 WebUI 添加'
        except Exception as e:
            logger.warning('WebUI 添加 ed2k 失败，尝试文件方式: %s', e)
        try:
            return self._add_ed2k_via_file(ed2k_link)
        except Exception as e:
            logger.exception('文件方式添加 ed2k 失败')
            return False, f'添加 ed2k 链接失败: {e}'

    def _add_ed2k_via_file(self, ed2k_link):
        candidates = []
        emule_dir = os.path.dirname(self._emule_exe)
        if emule_dir:
            candidates.append(os.path.join(emule_dir, 'ED2KLinksFile.txt'))
            candidates.append(os.path.join(emule_dir, 'config', 'ED2KLinksFile.txt'))
        incoming_dirs = [
            os.path.join(emule_dir, 'incoming'),
        ]
        for d in incoming_dirs:
            if os.path.isdir(d):
                candidates.append(os.path.join(d, 'ED2KLinksFile.txt'))
        links_file = None
        for candidate in candidates:
            dir_name = os.path.dirname(candidate)
            if dir_name and not os.path.exists(dir_name):
                try:
                    os.makedirs(dir_name, exist_ok=True)
                except Exception:
                    continue
            links_file = candidate
            break
        if not links_file:
            links_file = 'ED2KLinksFile.txt'
        try:
            with open(links_file, 'a', encoding='utf-8') as f:
                f.write(ed2k_link.strip() + '\r\n')
            return True, f'ed2k 链接已写入 {links_file}'
        except Exception as e:
            return False, f'写入链接文件失败: {e}'

    def list_downloads(self):
        if not self.is_running():
            return []
        try:
            resp = self._webui_get(timeout=10)
            if resp.status_code != 200:
                return []
            return self._parse_downloads(resp.text)
        except Exception:
            return []

    def _parse_downloads(self, html):
        downloads = []
        table = self._find_download_table(html)
        if not table:
            return downloads
        rows = re.findall(r'<tr[^>]*>(.*?)</tr>', table, re.DOTALL | re.IGNORECASE)
        for row in rows:
            cells = re.findall(r'<td[^>]*>(.*?)</td>', row, re.DOTALL | re.IGNORECASE)
            if len(cells) < 4:
                continue
            name = self._clean_cell(cells[0]) if len(cells) > 0 else ''
            size = self._clean_cell(cells[1]) if len(cells) > 1 else ''
            progress = self._clean_cell(cells[2]) if len(cells) > 2 else ''
            status = ''
            speed = ''
            if len(cells) > 3:
                raw = self._clean_cell(cells[3])
                progress_bar = re.search(r'<div[^>]*class="[^"]*progress[^"]*"[^>]*>.*?</div>', row, re.DOTALL | re.IGNORECASE)
                if not progress_bar:
                    progress_bar = re.search(r'<div[^>]*style="[^"]*width:\s*(\d+%)[^"]*"[^>]*>', row, re.DOTALL | re.IGNORECASE)
                status_match = re.search(r'(下载中|正在下载|Downloading|等待中|等待|Queued|已完成|Complete|暂停|Paused|错误|Error|进行中)', raw, re.IGNORECASE)
                if status_match:
                    status = status_match.group(1)
                speed_match = re.search(r'(\d+[\s.]?\d*\s*(?:KB|MB|GB|kB|MB|GB)/s)', raw, re.IGNORECASE)
                if speed_match:
                    speed = speed_match.group(1)
                if not name:
                    name = raw
            if name and name not in [d['name'] for d in downloads]:
                downloads.append({
                    'name': name,
                    'size': size,
                    'progress': progress,
                    'status': status,
                    'speed': speed,
                })
        return downloads

    def _find_download_table(self, html):
        patterns = [
            r'<table[^>]*id=["\']download_list["\'][^>]*>(.*?)</table>',
            r'<table[^>]*id=["\']downloads["\'][^>]*>(.*?)</table>',
            r'<table[^>]*class=["\'][^"\']*download[^"\']*["\'][^>]*>(.*?)</table>',
            r'<table[^>]*>(.*?)</table>',
        ]
        for pattern in patterns:
            match = re.search(pattern, html, re.DOTALL | re.IGNORECASE)
            if match:
                return match.group(1)
        return None

    def _clean_cell(self, cell_text):
        text = re.sub(r'<[^>]+>', ' ', cell_text)
        text = re.sub(r'&nbsp;', ' ', text)
        text = re.sub(r'\s+', ' ', text).strip()
        return text

    def get_global_stats(self):
        stats = {
            'connected': False,
            'server': '',
            'upload_speed': '',
            'download_speed': '',
            'total_uploads': '',
            'total_downloads': '',
            'shared_files': '',
        }
        if not self.is_running():
            return stats
        try:
            resp = self._webui_get(timeout=10)
            if resp.status_code != 200:
                return stats
            html = resp.text
            conn_match = re.search(
                r'(?:已连接|Connected|eDonkey|eMule)[^<]*?(?:连接|Connected)?\s*:\s*(是|Yes|否|No|True|False)',
                html, re.IGNORECASE
            )
            if conn_match:
                val = conn_match.group(1).lower()
                stats['connected'] = val in ('是', 'yes', 'true')
            conn_match2 = re.search(
                r'id=["\'](?:connection_state|conn_state|status)["\'][^>]*>(.*?)<',
                html, re.IGNORECASE
            )
            if conn_match2:
                val = conn_match2.group(1).strip().lower()
                stats['connected'] = val in ('connected', '已连接', 'true', 'yes')
            server_match = re.search(
                r'(?:服务器|Server)[^<]*?:\s*(.*?)(?:<br|<BR|<\s*/|$)',
                html
            )
            if server_match:
                stats['server'] = server_match.group(1).strip()
            up_match = re.search(
                r'(?:上传速度|上载速度|UL[:：]?|Upload\s*Speed)[^<]*?:\s*([^<]*)',
                html, re.IGNORECASE
            )
            if up_match:
                stats['upload_speed'] = up_match.group(1).strip()
            down_match = re.search(
                r'(?:下载速度|DL[:：]?|Download\s*Speed)[^<]*?:\s*([^<]*)',
                html, re.IGNORECASE
            )
            if down_match:
                stats['download_speed'] = down_match.group(1).strip()
            return stats
        except Exception:
            return stats

    def get_status(self):
        running = self.is_running()
        webui_ok = False
        if running:
            try:
                webui_ok = self.is_webui_accessible()
            except Exception:
                pass
        return {
            'running': running,
            'webui_accessible': webui_ok,
            'emule_path': self._emule_exe,
            'webui_url': self._webui_base,
        }
