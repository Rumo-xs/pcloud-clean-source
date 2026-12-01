"""Gopeed 下载器服务：进程管理 + HTTP API 调用 + 后台监控 + 种子文件解析。

FR-8 合规：services 层 0 Flask 导入。配置通过 _read_server_config_direct 直接读 JSON 文件，
不依赖 current_app/session。后台监控线程可无 Flask 上下文安全运行。

本模块还包含旧版 Cili 下载器的进程管理（subprocess/HTTP），供 routes/cili.py 调用。
"""
import os
import json
import time
import logging
import subprocess
import threading
import requests
from src.base.paths import BIN_DIR, JOIN_CX_DIR

logger = logging.getLogger('gopeed')

# ========== 进程与并发控制 ==========

_gopeed_process = None
_gopeed_lock = threading.Lock()
_gopeed_exe = None
_gopeed_base_url = None

# 后台监控线程
_gopeed_monitor_thread = None
_gopeed_monitor_stop = threading.Event()
_gopeed_known_tasks = {}
_gopeed_monitor_lock = threading.Lock()

# 卡住任务检测
_stuck_task_first_seen = {}
_stuck_task_lock = threading.Lock()
STUCK_DETECTION_SECONDS = 30

# 配置缓存（供无 app context 的监控线程使用）
_gopeed_cached_port = 9999


def _get_app_dir():
    """获取应用根目录（backend/）。

    从 backend/api/download/services/gopeed_service.py 向上 4 级到达 backend/。
    """
    return os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))


def _get_gopeed_exe():
    """获取 Gopeed 可执行文件路径"""
    global _gopeed_exe
    if _gopeed_exe is None:
        _gopeed_exe = os.path.join(BIN_DIR, 'gopeed', 'gopeed.exe')
    return _gopeed_exe


def _read_server_config_direct():
    """直接读取服务器配置（无需 app context）"""
    cfg_path = os.path.join(JOIN_CX_DIR, 'server_config.json')
    try:
        if os.path.exists(cfg_path):
            with open(cfg_path, 'r', encoding='utf-8') as f:
                return json.load(f)
    except Exception as e:
        logger.debug(f'直接读取配置失败: {e}')
    return {}


def _get_base_url():
    """获取 Gopeed HTTP API 基地址"""
    global _gopeed_base_url, _gopeed_cached_port
    if _gopeed_base_url is not None:
        return _gopeed_base_url
    port = _gopeed_cached_port
    try:
        srv = _read_server_config_direct()
        port = int(srv.get('gopeed_port', _gopeed_cached_port))
        _gopeed_cached_port = port
    except Exception:
        pass
    _gopeed_base_url = f'http://127.0.0.1:{port}'
    return _gopeed_base_url


def _reset_base_url():
    """重置基地址（配置变更后调用）"""
    global _gopeed_base_url
    _gopeed_base_url = None


def _is_gopeed_running():
    """检查 Gopeed HTTP 服务是否运行"""
    try:
        resp = requests.get(f'{_get_base_url()}/api/v1/info', timeout=2)
        return resp.status_code == 200
    except Exception:
        return False


def _ensure_gopeed_running():
    """确保 Gopeed 服务已启动"""
    global _gopeed_process, _gopeed_cached_port
    if _is_gopeed_running():
        return True

    with _gopeed_lock:
        if _is_gopeed_running():
            return True

        exe = _get_gopeed_exe()
        if not os.path.exists(exe):
            logger.error(f'Gopeed 可执行文件不存在: {exe}')
            return False

        try:
            app_dir = _get_app_dir()
            srv = _read_server_config_direct()
            port = int(srv.get('gopeed_port', 9999))
            _gopeed_cached_port = port
            download_dir = os.path.join(app_dir, 'huanchun', 'downloads')

            d = srv.get('gopeed_download_dir', 'huanchun/downloads')
            if d:
                download_dir = d if os.path.isabs(d) else os.path.join(app_dir, d)

            os.makedirs(download_dir, exist_ok=True)
            data_dir = os.path.join(os.path.dirname(exe), 'data')
            os.makedirs(data_dir, exist_ok=True)

            _gopeed_process = subprocess.Popen(
                [exe, '-A', '127.0.0.1', '-P', str(port), '-d', data_dir],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=subprocess.CREATE_NO_WINDOW
            )

            for _ in range(30):
                time.sleep(0.5)
                if _is_gopeed_running():
                    logger.info('Gopeed 服务已启动')
                    _ensure_gopeed_monitor_running()
                    threading.Thread(target=_apply_optimize_config_silent, daemon=True).start()
                    return True

            logger.error('Gopeed 服务启动超时')
            return False
        except Exception as e:
            logger.error(f'启动 Gopeed 服务失败: {e}')
            return False


def stop_gopeed():
    """停止 Gopeed 服务（供 routes 层调用，避免 routes 直接使用 subprocess）"""
    global _gopeed_process
    with _gopeed_lock:
        if _gopeed_process and _gopeed_process.poll() is None:
            _gopeed_process.terminate()
            try:
                _gopeed_process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                _gopeed_process.kill()
            _gopeed_process = None
    _stop_gopeed_monitor()


def _apply_seed_config(seed_enabled):
    """应用做种配置到 Gopeed 运行时

    通过 protocolConfig.bt 修改 seedRatio/seedTime（Gopeed 正确的配置路径）。
    同时确保 maxRunning 不为 0（0 会导致所有任务都处于 pause 状态不下载）。

    Args:
        seed_enabled: True=开启做种, False=关闭做种（默认）
    """
    cfg_result = _gopeed_api('GET', '/api/v1/config')
    if not isinstance(cfg_result, dict) or not cfg_result.get('ok'):
        return False

    cfg = cfg_result.get('data', {}) or {}
    proto_cfg = cfg.get('protocolConfig') or {}
    bt_cfg = proto_cfg.get('bt') or {}

    changed = False

    if seed_enabled:
        target_ratio = 0
        target_time = 0
    else:
        target_ratio = 0.01
        target_time = 0

    if bt_cfg.get('seedRatio') != target_ratio or bt_cfg.get('seedTime') != target_time:
        bt_cfg['seedRatio'] = target_ratio
        bt_cfg['seedTime'] = target_time
        proto_cfg['bt'] = bt_cfg
        cfg['protocolConfig'] = proto_cfg
        changed = True

    max_running = cfg.get('maxRunning')
    if max_running is None or max_running == 0:
        cfg['maxRunning'] = 5
        changed = True

    if not changed:
        return True

    put_result = _gopeed_api('PUT', '/api/v1/config', cfg)
    success = isinstance(put_result, dict) and put_result.get('ok')
    if success:
        logger.info(f'Gopeed 配置已应用: seed_enabled={seed_enabled}, maxRunning={cfg["maxRunning"]}')
    else:
        logger.warning(f'Gopeed 配置应用失败: {put_result}')
    return success


def _apply_optimize_config_silent():
    """静默应用做种配置（服务启动后调用）"""
    try:
        srv_cfg = _read_server_config_direct()
        seed_enabled = srv_cfg.get('gopeed_seed_enabled', False)
        _apply_seed_config(seed_enabled)
    except Exception as e:
        logger.debug(f'应用做种配置异常: {e}')


def _gopeed_api(method, path, data=None, timeout=10):
    """调用 Gopeed REST API"""
    if not _ensure_gopeed_running():
        return {'ok': False, 'error': 'Gopeed 服务未启动'}

    url = f'{_get_base_url()}{path}'
    try:
        if method == 'GET':
            resp = requests.get(url, timeout=timeout)
        elif method == 'POST':
            resp = requests.post(url, json=data or {}, timeout=timeout)
        elif method == 'PUT':
            resp = requests.put(url, json=data or {}, timeout=timeout)
        elif method == 'DELETE':
            resp = requests.delete(url, params=data or {}, timeout=timeout)
        else:
            return {'ok': False, 'error': f'不支持的 HTTP 方法: {method}'}

        if resp.status_code in (200, 201, 202, 204):
            if resp.status_code == 204 or not resp.text:
                return {'ok': True}
            try:
                result = resp.json()
                if isinstance(result, dict) and 'code' in result:
                    if result['code'] == 0:
                        g_data = result.get('data', {})
                        if isinstance(g_data, list):
                            return {'ok': True, 'tasks': g_data}
                        elif isinstance(g_data, dict):
                            return {'ok': True, **g_data}
                        else:
                            return {'ok': True, 'data': g_data}
                    else:
                        return {'ok': False, 'error': result.get('msg', f'Gopeed 错误码: {result["code"]}')}
                return result
            except Exception:
                return {'ok': True, 'data': resp.text}
        else:
            return {'ok': False, 'error': f'HTTP {resp.status_code}', 'detail': resp.text}
    except requests.exceptions.Timeout:
        return {'ok': False, 'error': '请求超时'}
    except Exception as e:
        return {'ok': False, 'error': str(e)}


def _gopeed_request_no_start(method, path, data=None, timeout=10):
    """直接请求 Gopeed API，不触发自动启动（用于监控线程）"""
    url = f'{_get_base_url()}{path}'
    try:
        if method == 'GET':
            resp = requests.get(url, timeout=timeout)
        elif method == 'POST':
            resp = requests.post(url, json=data or {}, timeout=timeout)
        elif method == 'PUT':
            resp = requests.put(url, json=data or {}, timeout=timeout)
        elif method == 'DELETE':
            resp = requests.delete(url, params=data or {}, timeout=timeout)
        else:
            return None

        if resp.status_code in (200, 201, 202, 204):
            if resp.status_code == 204 or not resp.text:
                return {}
            try:
                return resp.json()
            except Exception:
                return {'data': resp.text}
        return None
    except Exception:
        return None


# ========== 后台监控与安全扫描 ==========

def _start_gopeed_monitor():
    """启动下载任务监控线程"""
    global _gopeed_monitor_thread
    if _gopeed_monitor_thread and _gopeed_monitor_thread.is_alive():
        return
    _gopeed_monitor_stop.clear()
    _gopeed_monitor_thread = threading.Thread(
        target=_gopeed_monitor_loop, daemon=True, name='GopeedMonitor'
    )
    _gopeed_monitor_thread.start()
    logger.info('Gopeed 监控线程已启动')


def _stop_gopeed_monitor():
    """停止下载任务监控线程"""
    _gopeed_monitor_stop.set()
    if _gopeed_monitor_thread:
        _gopeed_monitor_thread.join(timeout=3)
    logger.info('Gopeed 监控线程已停止')


def _ensure_gopeed_monitor_running():
    """确保监控线程已启动"""
    if _gopeed_monitor_thread is None or not _gopeed_monitor_thread.is_alive():
        _start_gopeed_monitor()


def _gopeed_monitor_loop():
    """监控循环：定期检查任务状态，处理已完成任务，检测卡住任务"""
    while not _gopeed_monitor_stop.is_set():
        try:
            if _is_gopeed_running():
                _check_and_process_completed_tasks()
                _detect_and_clean_stuck_tasks()
        except Exception as e:
            logger.error(f'监控循环异常: {e}')
        _gopeed_monitor_stop.wait(10)


def _get_task_file_paths(task):
    """从 Gopeed 任务中提取下载文件路径列表

    从任务元数据 meta.opts.path 获取下载目录，不依赖 Flask session。
    """
    paths = []
    meta = task.get('meta') or {}
    opts = meta.get('opts') or {}
    res = meta.get('res') or {}
    files = res.get('files') or []
    download_dir = opts.get('path', '')

    for f in files:
        p = f.get('path')
        if p and os.path.exists(p):
            paths.append(p)
            continue
        name = f.get('name')
        if name:
            p2 = os.path.join(download_dir, name) if download_dir else name
            if os.path.exists(p2):
                paths.append(p2)

    if not paths:
        mp = meta.get('path')
        if mp and os.path.exists(mp):
            paths.append(mp)

    if not paths:
        name = task.get('name')
        if name:
            p = os.path.join(download_dir, name) if download_dir else name
            if os.path.exists(p):
                paths.append(p)

    return paths


def _check_and_process_completed_tasks():
    """检查并处理已完成的任务"""
    result = _gopeed_request_no_start('GET', '/api/v1/tasks', timeout=10)
    if result is None:
        return

    tasks = []
    if isinstance(result, list):
        tasks = result
    elif isinstance(result, dict):
        if result.get('ok') is False and 'error' in result:
            return
        tasks = result.get('tasks', result.get('list', result.get('data', [])))

    with _gopeed_monitor_lock:
        for task in tasks:
            task_id = task.get('id')
            status = (task.get('status') or '').lower()
            if not task_id:
                continue
            prev_status = _gopeed_known_tasks.get(task_id, {}).get('status', '')
            _gopeed_known_tasks[task_id] = task
            if status == 'done' and prev_status != 'done':
                threading.Thread(
                    target=_process_completed_task, args=(task,), daemon=True
                ).start()


def _is_task_stuck(task):
    """判断任务是否处于卡住状态（Gopeed种子解析bug导致）"""
    status = (task.get('status') or '').lower()
    if status not in ('wait', 'idle'):
        return False

    is_created = task.get('isCreated', False)
    if is_created:
        return False

    meta = task.get('meta') or {}
    res = meta.get('res')
    if res is not None:
        return False

    name = task.get('name', '')
    progress = task.get('progress') or {}
    downloaded = progress.get('downloaded', 0)

    if downloaded == 0 and (name == 'unknown' or not name):
        return True

    return False


def _detect_and_clean_stuck_tasks():
    """检测并清理卡住的下载任务"""
    result = _gopeed_request_no_start('GET', '/api/v1/tasks', timeout=10)
    if result is None:
        return

    tasks = []
    if isinstance(result, list):
        tasks = result
    elif isinstance(result, dict):
        if result.get('ok') is False and 'error' in result:
            return
        tasks = result.get('tasks', result.get('list', result.get('data', [])))

    now = time.time()
    to_remove = []

    with _stuck_task_lock:
        for task in tasks:
            task_id = task.get('id')
            if not task_id:
                continue

            if _is_task_stuck(task):
                if task_id not in _stuck_task_first_seen:
                    _stuck_task_first_seen[task_id] = now
                    logger.info(f'检测到疑似卡住的任务 {task_id}，将在 {STUCK_DETECTION_SECONDS}秒 后自动清理')
                elif now - _stuck_task_first_seen[task_id] >= STUCK_DETECTION_SECONDS:
                    to_remove.append(task_id)
            else:
                if task_id in _stuck_task_first_seen:
                    del _stuck_task_first_seen[task_id]

        existing_ids = {t.get('id') for t in tasks if t.get('id')}
        stale_ids = [tid for tid in _stuck_task_first_seen if tid not in existing_ids]
        for tid in stale_ids:
            del _stuck_task_first_seen[tid]

    for task_id in to_remove:
        logger.warning(f'自动清理卡住的任务 {task_id}（种子解析失败）')
        _gopeed_request_no_start('DELETE', f'/api/v1/tasks/{task_id}', {'force': 'true'}, timeout=10)


def _extract_username_from_path(file_path):
    """从文件路径反推 username"""
    import re
    m = re.search(r'huanchun[\\/]users[\\/]([^\\/]+)[\\/]downloads[\\/]\.quarantine', file_path.replace('\\', '/'))
    if m:
        return m.group(1)

    try:
        users_path = os.path.join(JOIN_CX_DIR, 'users.json')
        if os.path.exists(users_path):
            with open(users_path, 'r', encoding='utf-8') as f:
                users = json.load(f)
            abs_file = os.path.abspath(file_path)
            for uname, uinfo in users.items():
                for ap in uinfo.get('allowed_paths', []):
                    abs_ap = os.path.abspath(ap)
                    if abs_file.startswith(abs_ap + os.sep) or abs_file.startswith(abs_ap + '/'):
                        return uname
    except Exception as e:
        logger.debug(f'反向匹配 username 失败: {e}')

    return 'unknown'


def _process_completed_task(task):
    """处理单个已完成的任务：扫描并登记安全状态"""
    try:
        srv = _read_server_config_direct()
        enabled = srv.get('gopeed_downloader_enabled', srv.get('cili_downloader_enabled', False))
        if not enabled:
            return

        file_paths = _get_task_file_paths(task)
        if not file_paths:
            logger.warning(f"任务 {task.get('id')} 完成，但未找到下载文件")
            return

        from src.core.file.file_security import get_scanner
        scanner = get_scanner()
        security_scan = srv.get('security_scan_enabled', True)
        task_id = task.get('id', '')

        for file_path in file_paths:
            if not os.path.exists(file_path):
                continue

            username = _extract_username_from_path(file_path)

            record = scanner.db.get(file_path) or {}
            record.update({
                'status': 'pending',
                'source': 'download',
                'task_id': task_id,
                'username': username,
                'original_path': file_path,
                'quarantined_at': time.strftime('%Y-%m-%d %H:%M:%S'),
            })
            scanner.db.set(file_path, record)
            logger.info(f'任务 {task_id} 文件已登记到隔离区: {file_path} (user={username})')

            if security_scan and scanner.is_clamav_available():
                scan_result = scanner.scan_file(file_path)
                if scan_result.clean:
                    logger.info(f'任务 {task_id} 文件扫描通过，已登记为 safe，等待用户手动放行: {file_path}')
                else:
                    logger.warning(
                        f'任务 {task_id} 文件扫描发现威胁: {scan_result.threat_name}'
                    )
            else:
                logger.info(f'任务 {task_id} 文件待用户手动扫描: {file_path}')
    except Exception as e:
        logger.error(f'处理完成任务失败: {e}')


# ========== Tracker 加速配置 ==========

_DEFAULT_TRACKERS = [
    'udp://tracker.opentrackr.org:1337/announce',
    'udp://open.demonii.com:1337/announce',
    'udp://open.stealth.si:80/announce',
    'udp://open.tracker.cl:1337/announce',
    'udp://exodus.desync.com:6969/announce',
    'udp://explodie.org:6969/announce',
    'udp://tracker.torrent.eu.org:451/announce',
    'udp://tracker.dler.org:6969/announce',
    'udp://tracker.qu.ax:6969/announce',
    'udp://tracker.wildkat.net:6969/announce',
    'udp://tracker.nyaa.vc:6969/announce',
    'udp://tracker.auctor.tv:6969/announce',
    'udp://tracker.publictracker.xyz:6969/announce',
    'udp://tracker.opentorrent.top:6969/announce',
    'udp://tracker.nexusstream.eu:6969/announce',
    'udp://tracker.skyts.net:6969/announce',
    'udp://tracker.peerfect.org:6969/announce',
    'udp://tracker.tiny-vps.com:6969/announce',
    'udp://tracker.gmi.gd:6969/announce',
    'udp://tracker.ilibr.org:6969/announce',
    'udp://tracker.bluefrog.pw:2710/announce',
    'udp://tracker-udp.gbitt.info:80/announce',
    'udp://retracker01-msk-virt.corbina.net:80/announce',
    'udp://p4p.arenabg.com:1337/announce',
    'udp://opentor.org:2710/announce',
    'udp://t.overflow.biz:6969/announce',
    'udp://torrentclub.online:1984/announce',
    'udp://open.tracker.ink:6969/announce',
    'udp://tracker.corpscorp.online:80/announce',
    'udp://tracker.teambelgium.net:6969/announce',
    'https://tracker.bt4g.com:443/announce',
    'https://tracker.foreverpirates.co:443/announce',
    'https://tracker.zhuqiy.com:443/announce',
    'http://tracker.bt4g.com:2095/announce',
    'http://tracker.mywaifu.best:6969/announce',
    'http://tracker.renfei.net:8080/announce',
    'http://bt1.archive.org:6969/announce',
    'http://bt2.archive.org:6969/announce',
    'wss://tracker.openwebtorrent.com:443/announce',
]


def apply_optimize_config(seed_enabled):
    """优化 Gopeed 全局下载配置（供 routes 层调用，避免 routes 直接操作 HTTP）。

    返回 (success: bool, changes: dict, message: str)。
    """
    _ensure_gopeed_running()

    cfg_result = _gopeed_api('GET', '/api/v1/config')
    if not isinstance(cfg_result, dict) or not cfg_result.get('ok'):
        return False, {}, '读取Gopeed配置失败'

    cfg = cfg_result.get('data', {}) or {}
    proto_cfg = cfg.get('protocolConfig') or {}
    bt_cfg = proto_cfg.get('bt') or {}

    changes = {}

    if cfg.get('maxRunning', 0) < 5:
        cfg['maxRunning'] = 5
        changes['maxRunning'] = 5

    target_ratio = 0 if seed_enabled else 0.01
    target_time = 0
    if bt_cfg.get('seedRatio') != target_ratio or bt_cfg.get('seedTime') != target_time:
        bt_cfg['seedRatio'] = target_ratio
        bt_cfg['seedTime'] = target_time
        changes['protocolConfig.bt.seedRatio'] = target_ratio
        changes['protocolConfig.bt.seedTime'] = target_time

    existing_trackers = bt_cfg.get('trackers') or []
    if not existing_trackers:
        bt_cfg['trackers'] = list(_DEFAULT_TRACKERS)
        changes['protocolConfig.bt.trackers'] = len(_DEFAULT_TRACKERS)

    proto_cfg['bt'] = bt_cfg
    cfg['protocolConfig'] = proto_cfg

    if not changes:
        return True, changes, '配置已是最优，无需修改'

    put_result = _gopeed_api('PUT', '/api/v1/config', cfg)
    if isinstance(put_result, dict) and put_result.get('ok'):
        seed_status = '开启' if seed_enabled else '关闭'
        logger.info(f'Gopeed 全局配置已优化: {changes}')
        return True, changes, f'配置已优化（做种已{seed_status}，DHT/PEX默认启用）'
    return False, changes, '保存配置失败'


# ========== Cili Downloader（旧版磁力下载兼容）==========

_downloader_process = None
_downloader_lock = threading.Lock()
_downloader_port = 8765
_downloader_base_url = f"http://127.0.0.1:{_downloader_port}"
_downloader_exe = None


def _get_downloader_exe():
    """获取 Cili 下载器可执行文件路径"""
    global _downloader_exe
    if _downloader_exe is None:
        _downloader_exe = os.path.join(BIN_DIR, 'cili_downloader', 'downloader.exe')
    return _downloader_exe


def _is_downloader_running():
    """检查 Cili 下载器 HTTP 服务是否运行"""
    try:
        resp = requests.get(f"{_downloader_base_url}/api/health", timeout=2)
        return resp.status_code == 200 and resp.json().get('ok')
    except Exception:
        return False


def _ensure_downloader_running():
    """确保 Cili 下载器服务已启动"""
    global _downloader_process
    if _is_downloader_running():
        return True

    with _downloader_lock:
        if _is_downloader_running():
            return True

        exe = _get_downloader_exe()
        if not os.path.exists(exe):
            logger.error(f"下载器可执行文件不存在: {exe}")
            return False

        try:
            env = os.environ.copy()
            app_dir = _get_app_dir()
            download_base = os.path.join(app_dir, 'huanchun', 'downloads')
            os.makedirs(download_base, exist_ok=True)
            env['DOWNLOADER_BASE_DIR'] = download_base

            _downloader_process = subprocess.Popen(
                [exe, 'serve', '--port', str(_downloader_port), '--scanner', 'none'],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                env=env,
                creationflags=subprocess.CREATE_NO_WINDOW
            )

            for _ in range(30):
                time.sleep(0.5)
                if _is_downloader_running():
                    logger.info("磁力下载器服务已启动")
                    return True

            logger.error("下载器服务启动超时")
            return False
        except Exception as e:
            logger.error(f"启动下载器服务失败: {e}")
            return False


def _downloader_api(method, path, data=None, timeout=10):
    """调用 Cili 下载器内部 API"""
    if not _ensure_downloader_running():
        return {'ok': False, 'error': '下载器服务未启动'}

    url = f"{_downloader_base_url}{path}"
    try:
        if method == 'GET':
            resp = requests.get(url, timeout=timeout)
        elif method == 'POST':
            resp = requests.post(url, json=data or {}, timeout=timeout)
        else:
            return {'ok': False, 'error': f'不支持的 HTTP 方法: {method}'}

        if resp.status_code in (200, 202):
            return resp.json()
        else:
            return {'ok': False, 'error': f'HTTP {resp.status_code}'}
    except requests.exceptions.Timeout:
        return {'ok': False, 'error': '请求超时'}
    except Exception as e:
        return {'ok': False, 'error': str(e)}


def stop_downloader():
    """停止 Cili 下载器服务（供 routes 层调用，避免 routes 直接使用 subprocess）"""
    global _downloader_process
    with _downloader_lock:
        if _downloader_process and _downloader_process.poll() is None:
            _downloader_process.terminate()
            try:
                _downloader_process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                _downloader_process.kill()
            _downloader_process = None
