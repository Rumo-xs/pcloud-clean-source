import os
import sys
import subprocess
import time
import threading

try:
    import requests
except ImportError:
    requests = None

from src.base.paths import ARIA2_DHT_FILE, BIN_DIR, JOIN_DIR


class Aria2Manager:
    RPC_URL = 'http://localhost:16800/jsonrpc'
    RPC_SECRET = 'PyCloudSecret'

    def __init__(self, base_path=None):
        self.base_path = base_path or os.getcwd()
        self._process = None
        self._running = False
        self._lock = threading.Lock()
        self._session = requests.Session() if requests else None
        self._find_aria2c()

    def _find_aria2c(self):
        if sys.platform == 'win32':
            candidates = [
                os.path.join(BIN_DIR, 'aria2c.exe'),
                os.path.join(BIN_DIR, 'aria2c'),
            ]
        else:
            candidates = [
                os.path.join(BIN_DIR, 'aria2c'),
                os.path.join(BIN_DIR, 'aria2c.exe'),
            ]
        for path in candidates:
            if os.path.isfile(path):
                self.aria2c_path = path
                return
        self.aria2c_path = 'aria2c'

    def _rpc_call(self, method, params=None):
        payload = {
            'jsonrpc': '2.0',
            'id': '1',
            'method': method,
            'params': [f'token:{self.RPC_SECRET}'] + (params or [])
        }
        try:
            resp = self._session.post(self.RPC_URL, json=payload, timeout=5)
            data = resp.json()
            if 'error' in data:
                raise RuntimeError(f"Aria2 RPC error: {data['error']}")
            return data.get('result')
        except requests.ConnectionError:
            return None
        except Exception:
            return None

    def is_running(self):
        if self._process is None:
            return False
        if self._process.poll() is not None:
            with self._lock:
                self._running = False
                self._process = None
            return False
        result = self._rpc_call('aria2.getVersion')
        if result is None:
            with self._lock:
                self._running = False
            return False
        with self._lock:
            self._running = True
        return True

    def start(self):
        with self._lock:
            if self._process is not None and self._process.poll() is None:
                return
            self._running = False
            self._process = None

        download_dir = os.path.join(self.base_path, 'huanchun', 'downloads')
        os.makedirs(download_dir, exist_ok=True)

        session_dir = JOIN_DIR
        os.makedirs(session_dir, exist_ok=True)
        session_path = os.path.join(session_dir, 'aria2_session.txt')
        if not os.path.isfile(session_path):
            open(session_path, 'w').close()

        dht_path = ARIA2_DHT_FILE

        cmd = [
            self.aria2c_path,
            '--enable-rpc',
            '--rpc-listen-port=16800',
            f'--rpc-secret={self.RPC_SECRET}',
            f'--dir={download_dir}',
            '--max-connection-per-server=16',
            '--max-concurrent-downloads=5',
            '--continue=true',
            '--seed-time=0',
            '--bt-max-peers=100',
            '--listen-port=16801-16809',
            '--dht-listen-port=16801',
            '--dht-listen-addr6=::1',
            '--enable-dht=true',
            '--enable-dht6=true',
            '--dht-file-path=' + dht_path,
            '--dht-bootstrap-node=router.bittorrent.com:6881',
            '--dht-bootstrap-node=router.utorrent.com:6881',
            '--dht-bootstrap-node=dht.transmissionbt.com:6881',
            '--enable-peer-exchange=true',
            '--bt-enable-lpd=true',
            '--bt-request-peer-speed-limit=100K',
            '--bt-tracker-timeout=60',
            '--bt-tracker-connect-timeout=30',
            '--bt-stop-timeout=0',
            '--user-agent=Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36',
            '--peer-id-prefix=-TR3000-',
            '--bt-tracker=http://t.acg.rip:6699/announce,http://tr.bangumi.moe:6969/announce,http://tk1.trackershq.com:80/announce,https://tracker.nanoha.org:443/announce,http://t.overflow.best:6969/announce,http://tracker.bt4g.com:2095/announce,http://tracker.acgs.one:6969/announce,http://1337.abcvg.info:80/announce,http://tracker2.itzmx.com:6961/announce,http://open.acgtracker.com:1096/announce',
            f'--save-session={session_path}',
            f'--input-file={session_path}',
        ]

        startupinfo = None
        if sys.platform == 'win32':
            startupinfo = subprocess.STARTUPINFO()
            startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            creationflags = subprocess.CREATE_NO_WINDOW
        else:
            creationflags = 0

        self._process = subprocess.Popen(
            cmd,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            startupinfo=startupinfo,
            creationflags=creationflags,
            cwd=self.base_path,
        )
        self._running = True

        for _ in range(10):
            time.sleep(0.5)
            result = self._rpc_call('aria2.getVersion')
            if result is not None:
                return
        raise RuntimeError('Aria2c failed to start within timeout')

    def stop(self):
        with self._lock:
            if self._process is None:
                return
            try:
                self._rpc_call('aria2.shutdown')
            except Exception:
                pass
            try:
                self._process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self._process.kill()
                self._process.wait()
            self._process = None
            self._running = False

    def add_uri(self, uri, save_dir=None):
        params = [[uri]]
        if save_dir:
            params.append({'dir': save_dir})
        return self._rpc_call('aria2.addUri', params)

    def add_torrent(self, file_path, save_dir=None):
        if not os.path.isfile(file_path):
            raise FileNotFoundError(f'Torrent file not found: {file_path}')
        with open(file_path, 'rb') as f:
            import base64
            torrent_data = base64.b64encode(f.read()).decode('utf-8')
        params = [torrent_data]
        if save_dir:
            params.append({'dir': save_dir})
        return self._rpc_call('aria2.addTorrent', params)

    def remove(self, gid, delete_files=False):
        method = 'aria2.removeDownloadResult' if delete_files else 'aria2.remove'
        if not gid:
            return False
        return self._rpc_call(method, [gid])

    def pause(self, gid):
        return self._rpc_call('aria2.pause', [gid])

    def resume(self, gid):
        return self._rpc_call('aria2.unpause', [gid])

    def pause_all(self):
        return self._rpc_call('aria2.pauseAll')

    def resume_all(self):
        return self._rpc_call('aria2.unpauseAll')

    def list_tasks(self):
        all_tasks = []
        for method in ['aria2.tellActive', 'aria2.tellWaiting', 'aria2.tellStopped']:
            if method == 'aria2.tellWaiting':
                result = self._rpc_call(method, [0, 100])
            elif method == 'aria2.tellStopped':
                result = self._rpc_call(method, [0, 100])
            else:
                result = self._rpc_call(method)
            if result:
                all_tasks.extend(result)
        seen = set()
        unique = []
        for t in all_tasks:
            gid = t.get('gid', '')
            if gid and gid not in seen:
                seen.add(gid)
                unique.append(t)
        return [self._parse_task(t) for t in unique]

    def get_task(self, gid):
        result = self._rpc_call('aria2.tellStatus', [gid])
        if not result:
            return None
        return self._parse_task(result)

    def get_global_stats(self):
        stats = self._rpc_call('aria2.getGlobalStat')
        if not stats:
            return {
                'download_speed': 0,
                'upload_speed': 0,
                'active_tasks': 0,
                'waiting_tasks': 0,
                'total_tasks': 0,
            }
        return {
            'download_speed': int(stats.get('downloadSpeed', 0)),
            'upload_speed': int(stats.get('uploadSpeed', 0)),
            'active_tasks': int(stats.get('numActive', 0)),
            'waiting_tasks': int(stats.get('numWaiting', 0)),
            'total_tasks': int(stats.get('numActive', 0)) + int(stats.get('numWaiting', 0)) + int(stats.get('numStopped', 0)),
        }

    def _parse_task(self, raw):
        files = []
        for f in raw.get('files', []):
            files.append({
                'path': f.get('path', ''),
                'size': int(f.get('length', 0)),
                'progress': (int(f.get('completedLength', 0)) / max(int(f.get('length', 1)), 1)) * 100,
            })

        total_length = int(raw.get('totalLength', 0))
        completed_length = int(raw.get('completedLength', 0))

        status_map = {
            'active': 'active',
            'waiting': 'waiting',
            'paused': 'paused',
            'error': 'error',
            'complete': 'complete',
            'removed': 'removed',
        }

        name = ''
        bittorrent = raw.get('bittorrent', {})
        if bittorrent:
            info = bittorrent.get('info', {})
            name = info.get('name', '')
        if not name and files:
            name = os.path.basename(files[0]['path'])

        return {
            'gid': raw.get('gid', ''),
            'name': name,
            'status': status_map.get(raw.get('status', ''), 'waiting'),
            'progress': (completed_length / max(total_length, 1)) * 100,
            'download_speed': int(raw.get('downloadSpeed', 0)),
            'upload_speed': int(raw.get('uploadSpeed', 0)),
            'total_length': total_length,
            'completed_length': completed_length,
            'connected_peers': int(raw.get('connections', 0)),
            'connections': int(raw.get('connections', 0)),
            'error_message': raw.get('errorMessage', None),
            'files': files,
        }
