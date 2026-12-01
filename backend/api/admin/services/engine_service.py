"""引擎管理服务：引擎/翻译模型/ASR 云端/统一模型/分词后端 的查询与安装卸载工具。

FR-8 合规：services 层 0 Flask 导入（不使用 current_app/request/session）。
所有 subprocess/open('w'/'a') 等副作用全部下沉到此层；routes 仅做参数校验与响应组装。
"""
import os
import sys
import time
import shutil
import queue
import threading
import subprocess
import logging

logger = logging.getLogger('admin')

# ===== 分词后端安装（pip install）常量与共享状态 =====
_VENV_PYTHON = sys.executable
_PIP_MIRROR = 'https://pypi.tuna.tsinghua.edu.cn/simple'
_VALID_SEGMENTER_BACKENDS = ('jieba', 'hanlp')

_segmenter_progress = {}
_segmenter_progress_lock = threading.RLock()

from src.base.paths import LOG_SEGMENTER_DIR as _SEGMENTER_LOG_DIR


def _get_segmenter_log_path(backend):
    """返回分词后端安装日志文件路径（必要时创建目录）。"""
    os.makedirs(_SEGMENTER_LOG_DIR, exist_ok=True)
    return os.path.join(_SEGMENTER_LOG_DIR, f'{backend}_install.log')


def _is_segmenter_installed(backend):
    from src.core.engine.book_segmenter import is_backend_available
    return is_backend_available(backend)


def _install_segmenter(backend):
    """分词后端安装线程目标：实时记录 pip 输出到日志文件并更新进度状态。"""
    log_q = queue.Queue()
    tail_lines = []

    def _enqueue_output(stream, q):
        """读取流并放入队列（避免缓冲阻塞）。"""
        try:
            for line in iter(stream.readline, ''):
                q.put(line)
        except Exception:
            pass
        finally:
            try:
                stream.close()
            except Exception:
                pass

    with _segmenter_progress_lock:
        _segmenter_progress[backend] = {
            'status': 'installing',
            'log_tail': '正在启动安装进程...\n',
            'started_at': time.time(),
            'finished_at': None,
            'last_heartbeat': time.time(),
        }
    log_path = _get_segmenter_log_path(backend)
    try:
        with open(log_path, 'w', encoding='utf-8') as log_file:
            header = f'[{time.strftime("%Y-%m-%d %H:%M:%S")}] 开始安装 {backend}\n'
            log_file.write(header)
            log_file.write(f'命令: {_VENV_PYTHON} -m pip install {backend} -i {_PIP_MIRROR}\n')
            log_file.write('-' * 60 + '\n')
            log_file.flush()
            tail_lines.append(header.rstrip())

            # bufsize=1 行缓冲；不使用 --progress-bar=off，让 pip 输出下载进度
            proc = subprocess.Popen(
                [_VENV_PYTHON, '-m', 'pip', 'install', backend, '-i', _PIP_MIRROR],
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                bufsize=1,
                encoding='utf-8',
                errors='replace',
            )
            # 独立线程读取 stdout，避免缓冲阻塞
            reader_t = threading.Thread(target=_enqueue_output, args=(proc.stdout, log_q), daemon=True)
            reader_t.start()

            rc = None
            idle_seconds = 0
            while rc is None:
                rc = proc.poll()
                # 读取队列中所有可用行
                while True:
                    try:
                        line = log_q.get_nowait()
                        log_file.write(line)
                        log_file.flush()
                        stripped = line.rstrip()
                        if stripped:
                            tail_lines.append(stripped)
                            if len(tail_lines) > 30:
                                tail_lines.pop(0)
                        idle_seconds = 0
                    except queue.Empty:
                        break
                # 更新进度（即使没有新行，也每 0.5s 发心跳让前端知道进程还活着）
                with _segmenter_progress_lock:
                    if backend in _segmenter_progress:
                        _segmenter_progress[backend]['log_tail'] = '\n'.join(tail_lines[-15:])
                        _segmenter_progress[backend]['last_heartbeat'] = time.time()
                time.sleep(0.5)
                idle_seconds += 0.5

            # 进程结束，读取剩余输出
            reader_t.join(timeout=3)
            while True:
                try:
                    line = log_q.get_nowait()
                    log_file.write(line)
                    log_file.flush()
                    stripped = line.rstrip()
                    if stripped:
                        tail_lines.append(stripped)
                        if len(tail_lines) > 30:
                            tail_lines.pop(0)
                except queue.Empty:
                    break

            footer = f'\n[{time.strftime("%Y-%m-%d %H:%M:%S")}] 安装结束，返回码: {rc}\n'
            log_file.write(footer)
            tail_lines.append(footer.rstrip())
            with _segmenter_progress_lock:
                if backend in _segmenter_progress:
                    _segmenter_progress[backend]['status'] = 'success' if rc == 0 else 'failed'
                    _segmenter_progress[backend]['finished_at'] = time.time()
                    _segmenter_progress[backend]['log_tail'] = '\n'.join(tail_lines[-15:])
    except Exception as e:
        logger.error(f'segmenter install failed for {backend}: {e}', exc_info=True)
        with _segmenter_progress_lock:
            if backend in _segmenter_progress:
                _segmenter_progress[backend]['status'] = 'failed'
                _segmenter_progress[backend]['log_tail'] = str(e)
                _segmenter_progress[backend]['finished_at'] = time.time()
        try:
            with open(log_path, 'a', encoding='utf-8') as log_file:
                log_file.write(f'[{time.strftime("%Y-%m-%d %H:%M:%S")}] 异常: {e}\n')
        except Exception:
            pass


def start_segmenter_install(backend):
    """异步启动分词后端安装；若该后端正在安装中则抛 RuntimeError（route 转 409）。"""
    with _segmenter_progress_lock:
        current = _segmenter_progress.get(backend, {})
        if current.get('status') == 'installing':
            raise RuntimeError(f'{backend} 正在安装中，请等待')
    os.makedirs(_SEGMENTER_LOG_DIR, exist_ok=True)
    thread = threading.Thread(target=_install_segmenter, args=(backend,), daemon=True)
    thread.start()


def get_segmenter_status():
    """返回所有分词后端的安装状态与进度。"""
    result = {}
    for backend in _VALID_SEGMENTER_BACKENDS:
        installed = _is_segmenter_installed(backend)
        with _segmenter_progress_lock:
            progress = _segmenter_progress.get(backend, {})
        result[backend] = {
            'installed': installed,
            'installing': progress.get('status') == 'installing',
            'last_status': progress.get('status', ''),
            'last_log_tail': progress.get('log_tail', ''),
            'started_at': progress.get('started_at'),
            'finished_at': progress.get('finished_at'),
        }
    return result


def get_segmenter_progress(backend):
    """返回单个分词后端的安装进度（含日志文件尾部回退读取）。"""
    with _segmenter_progress_lock:
        progress = _segmenter_progress.get(backend, {})
    log_path = _get_segmenter_log_path(backend)
    log_tail = progress.get('log_tail', '')
    # 若内存中无日志但日志文件存在，则从文件读取末尾
    if not log_tail and os.path.isfile(log_path):
        try:
            with open(log_path, 'r', encoding='utf-8', errors='replace') as f:
                lines = f.readlines()
                log_tail = ''.join(lines[-15:])
        except Exception:
            pass
    installed = _is_segmenter_installed(backend)
    return {
        'backend': backend,
        'status': progress.get('status', 'idle'),
        'installing': progress.get('status') == 'installing',
        'installed': installed,
        'log_tail': log_tail,
        'started_at': progress.get('started_at'),
        'finished_at': progress.get('finished_at'),
        'log_file': log_path.replace('\\', '/'),
    }


def uninstall_segmenter(backend):
    """同步卸载分词后端（pip uninstall）。

    返回 dict：
      安装进程正常结束（无论返回码）：{'ok': True, 'returncode': int, 'message'|'error': str}
      超时或异常：{'ok': False, 'error': str}  —— route 返回 500 且不记访问日志
    """
    log_path = _get_segmenter_log_path(backend)
    try:
        with open(log_path, 'a', encoding='utf-8') as log_file:
            log_file.write(f'[{time.strftime("%Y-%m-%d %H:%M:%S")}] 开始卸载 {backend}\n')
            log_file.flush()
            result = subprocess.run(
                [_VENV_PYTHON, '-m', 'pip', 'uninstall', '-y', backend],
                capture_output=True,
                text=True,
                timeout=180,
            )
            log_file.write(result.stdout or '')
            if result.stderr:
                log_file.write('\n[stderr]\n' + result.stderr)
            log_file.write(f'\n[{time.strftime("%Y-%m-%d %H:%M:%S")}] 卸载结束，返回码: {result.returncode}\n')
        if result.returncode == 0:
            return {'ok': True, 'returncode': 0, 'message': f'已卸载 {backend}'}
        return {'ok': True, 'returncode': result.returncode,
                'error': result.stderr or result.stdout or '卸载失败'}
    except subprocess.TimeoutExpired:
        return {'ok': False, 'error': '卸载超时'}
    except Exception as e:
        return {'ok': False, 'error': str(e)}


# ===== 引擎与模型查询 =====

def query_all_engines():
    """获取所有引擎及其模型清单与硬件信息（供 /engine）。"""
    ENGINE_MODELS = None
    EngineDownloader = None
    ENGINE_CAPABILITIES = {}
    HardwareInfo = None

    try:
        from src.core.engine.engine_downloader import ENGINE_MODELS, EngineDownloader
    except Exception as e:
        logger.error(f"导入 engine_downloader 失败: {e}", exc_info=True)

    try:
        from src.core.engine.smart_engine import ENGINE_CAPABILITIES, HardwareInfo
    except Exception as e:
        logger.error(f"导入 smart_engine 失败: {e}", exc_info=True)

    hw = {'gpu_type': 'none', 'gpu_name': '', 'vram_total_gb': 0.0, 'vram_free_gb': 0.0}
    if HardwareInfo:
        try:
            hw = HardwareInfo.detect()
        except Exception as e:
            logger.error(f"硬件检测失败: {e}", exc_info=True)

    engines = []
    installed = []
    all_models = {}

    if ENGINE_MODELS and EngineDownloader:
        try:
            dl = EngineDownloader()
            installed = dl.list_installed_engines()
            all_models = dl.list_all_local_models()

            for eng_id, eng_info in ENGINE_MODELS.items():
                cap = ENGINE_CAPABILITIES.get(eng_id, {})
                models_list = []
                for m_name, m_info in eng_info['models'].items():
                    models_list.append({
                        'name': m_name,
                        'size': m_info.get('size', ''),
                        'speed': m_info.get('speed', ''),
                        'accuracy': m_info.get('accuracy', ''),
                        'use_case': m_info.get('use_case', ''),
                        'downloaded': m_name in all_models.get(eng_id, []),
                    })
                engines.append({
                    'id': eng_id,
                    'display': eng_info['display_name'],
                    'desc': eng_info['desc'],
                    'installed': eng_id in installed,
                    'models': models_list,
                    'capabilities': {
                        'languages': list(cap.get('languages', set())),
                        'lang_labels': cap.get('lang_labels', {}),
                    } if cap else {},
                })
        except Exception as e:
            logger.error(f"获取引擎列表失败: {e}", exc_info=True)

    return {
        'engines': engines,
        'hardware': hw,
        'installed': installed,
        'downloaded_models': all_models,
    }


def query_engine_status():
    """获取 SmartEngine 状态报告与硬件/已装引擎/可用模型/设备（供 /engine/status）。"""
    from src.core.engine.engine_downloader import EngineDownloader
    from src.core.engine.smart_engine import SmartEngine
    smart = SmartEngine()
    dl = EngineDownloader()
    report = smart.get_status_report()
    plan = smart.plan()
    return {
        'report': report,
        'decision': plan.get('decision'),
        'hardware': plan.get('hardware'),
        'installed_engines': plan.get('installed_engines'),
        'available_models': plan.get('available_models'),
        'device': plan.get('device'),
    }


def get_engine_mirrors():
    """返回引擎下载镜像列表（供 /engine/mirrors）。"""
    from src.core.engine.engine_downloader import MIRROR_DICT, MIRROR_CHOICES
    return {
        'mirrors': [{'key': k, 'label': v} for k, v in MIRROR_DICT.items()],
        'choices': MIRROR_CHOICES,
    }


def install_engine_async(engine):
    """后台线程安装引擎（不阻塞请求）。"""
    def _install():
        try:
            from src.core.engine.engine_downloader import EngineDownloader
            dl = EngineDownloader()
            dl.install_engine(engine)
        except Exception:
            pass

    threading.Thread(target=_install, daemon=True).start()


def uninstall_engine_async(engine):
    """后台线程卸载引擎（不阻塞请求）。"""
    def _uninstall():
        try:
            from src.core.engine.engine_downloader import EngineDownloader
            dl = EngineDownloader()
            dl.uninstall_engine(engine)
        except Exception:
            pass

    threading.Thread(target=_uninstall, daemon=True).start()


def download_engine_model_async(engine, model, source='auto'):
    """后台线程下载引擎模型（先确保引擎已安装，再下载模型）。"""
    def _download():
        try:
            from src.core.engine.engine_downloader import EngineDownloader
            dl = EngineDownloader()
            dl.install_engine(engine)
            dl.download_model(engine, model, source=source)
        except Exception:
            pass

    threading.Thread(target=_download, daemon=True).start()


def remove_engine_model(engine, model):
    """同步删除引擎模型，返回 bool（失败抛异常给 route 转 500）。"""
    from src.core.engine.engine_downloader import EngineDownloader
    dl = EngineDownloader()
    return dl.delete_model(engine, model)


# ===== 翻译模型管理 =====

def query_translate_models():
    """查询本地翻译模型是否已下载（供 /translate/models）。"""
    from src.core.engine.local_translator import LocalTranslator
    trans = LocalTranslator()
    models = {}
    m2m_path = trans._multilingual_local_path
    nllb_path = trans._nllb_local_path
    models['m2m100'] = os.path.exists(os.path.join(m2m_path, 'config.json'))
    models['nllb200'] = os.path.exists(os.path.join(nllb_path, 'config.json'))
    en_path = trans._model_local_path('Helsinki-NLP/opus-mt-en-zh')
    models['opus-mt-en-zh'] = os.path.exists(os.path.join(en_path, 'config.json')) or \
        os.path.exists(os.path.join(en_path, 'pytorch_model.bin'))
    return {'models': models, 'device': trans._device}


def install_translate_model_async(model_key, source='auto'):
    """后台下载翻译模型（不阻塞请求）。"""
    def _download():
        try:
            from src.core.engine.local_translator import LocalTranslator
            trans = LocalTranslator()
            trans.install_dependencies()
            if model_key == 'm2m100':
                trans.download_model('ja', source=source, model_key='m2m100')
            elif model_key == 'nllb200':
                trans.download_model('ja', source=source, model_key='nllb200')
            elif model_key == 'opus-mt-en-zh':
                trans.download_model('en', source=source)
        except Exception:
            pass

    threading.Thread(target=_download, daemon=True).start()


def remove_translate_model(model_key):
    """删除本地翻译模型目录。返回 (success: bool, error: str|None)。"""
    targets = {
        'm2m100': 'mods/translate_models/facebook_m2m100_418M',
        'nllb200': 'mods/translate_models/facebook_nllb-200-distilled-600M',
        'opus-mt-en-zh': 'mods/translate_models/Helsinki-NLP_opus-mt-en-zh',
    }
    path = targets.get(model_key, '')
    if path and os.path.exists(path):
        shutil.rmtree(path)
        return True, None
    return False, '路径不存在'


# ===== 翻译 API 配置 =====

def list_translate_api_providers():
    """列出翻译 API 供应商（供 /translate/api/providers）。"""
    from src.core.engine.ai_translator import PROVIDERS
    result = []
    for key, p in PROVIDERS.items():
        result.append({
            'key': key,
            'name': p['name'],
            'desc': p['desc'],
            'auth_fields': p['auth_fields'],
            'free_quota': p.get('free_quota', ''),
        })
    return {'success': True, 'providers': result}


def test_translate_api(provider, config):
    """测试翻译 API 连接，返回 {'success': bool, 'message': str}（不抛异常）。"""
    try:
        from src.core.engine.ai_translator import AITranslator
        ai = AITranslator()
        ok, msg = ai.test_connection(provider, config)
        return {'success': ok, 'message': msg}
    except Exception as e:
        return {'success': False, 'message': str(e)}


# ===== ASR 云端配置 =====

def list_asr_cloud_providers():
    """列出 ASR 云端供应商（供 /asr/cloud/providers）。"""
    from src.core.engine.asr_engine import ASR_PROVIDERS
    result = []
    for key, p in ASR_PROVIDERS.items():
        result.append({
            'key': key,
            'name': p['name'],
            'desc': p['desc'],
            'auth_fields': p['auth_fields'],
            'free_quota': p.get('free_quota', ''),
        })
    return {'success': True, 'providers': result}


def test_asr_cloud(provider, config):
    """测试 ASR 云端连接，返回 {'success': bool, 'message': str}（不抛异常）。"""
    try:
        from src.core.engine.asr_engine import ASRCloudEngine
        engine = ASRCloudEngine()
        ok, msg = engine.test_connection(provider, config)
        return {'success': ok, 'message': msg}
    except Exception as e:
        return {'success': False, 'message': str(e)}


# ===== 统一模型管理 =====

def list_models_registry():
    """列出统一模型注册表（供 /models/registry）。"""
    from src.core.engine.model_manager import ModelManager
    mm = ModelManager()
    models_dict = mm.get_all_models_status()
    models_list = []
    for engine_id, info in models_dict.items():
        models_list.append({
            'engine_id': engine_id,
            'display': info.get('display_name', ''),
            'description': info.get('desc', ''),
            'installed': info.get('installed', False),
            'type': info.get('type', ''),
            'downloaded_models': info.get('downloaded_models', []),
            'all_models': info.get('all_models', {}),
            'models': [
                {
                    'name': m_name,
                    'size': m_info.get('size', ''),
                    'speed': m_info.get('speed', ''),
                    'accuracy': m_info.get('accuracy', ''),
                    'use_case': m_info.get('use_case', ''),
                    'downloaded': m_name in info.get('downloaded_models', []),
                }
                for m_name, m_info in info.get('all_models', {}).items()
            ],
        })
    return {'success': True, 'models': models_list}


def get_models_mirrors():
    """返回统一模型下载镜像列表（供 /models/mirrors）。"""
    from src.core.engine.model_manager import ModelManager
    mm = ModelManager()
    return {'success': True, 'mirrors': mm.get_mirrors()}


def install_model(engine_id):
    """统一安装引擎，返回 {'success': bool, 'message': str}（不抛异常）。"""
    try:
        from src.core.engine.model_manager import ModelManager
        mm = ModelManager()
        success = mm.install_engine(engine_id)
        return {'success': success}
    except Exception as e:
        return {'success': False, 'message': str(e)}


def uninstall_model(engine_id):
    """统一卸载引擎，返回 {'success': bool, 'message': str}（不抛异常）。"""
    try:
        from src.core.engine.model_manager import ModelManager
        mm = ModelManager()
        success = mm.uninstall_engine(engine_id)
        return {'success': success}
    except Exception as e:
        return {'success': False, 'message': str(e)}


def download_model(engine_id, model_size, source='auto'):
    """统一下载模型，返回 {'success': bool, 'message': str}（不抛异常）。"""
    try:
        from src.core.engine.model_manager import ModelManager
        mm = ModelManager()
        success = mm.download_model(engine_id, model_size, source)
        return {'success': success}
    except Exception as e:
        return {'success': False, 'message': str(e)}


def delete_model(engine_id, model_size):
    """统一删除模型，返回 {'success': bool, 'message': str}（不抛异常）。"""
    try:
        from src.core.engine.model_manager import ModelManager
        mm = ModelManager()
        success = mm.delete_model(engine_id, model_size)
        return {'success': success}
    except Exception as e:
        return {'success': False, 'message': str(e)}
