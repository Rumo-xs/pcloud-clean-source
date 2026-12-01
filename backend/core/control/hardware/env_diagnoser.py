import sys
import os
import platform
import subprocess
import json
import time
import re
import threading
import logging

logger = logging.getLogger(__name__)

from src.base.paths import (
    BIN_DIR,
    SERVER_CONFIG_FILE,
    SESSION_KEY_FILE,
    USER_JOIN_USERS_FILE,
)


class EnvDiagnoser:
    MIRRORS = {
        'pypi': {
            '官方 (PyPI)': 'https://pypi.org/simple',
            '阿里云': 'https://mirrors.aliyun.com/pypi/simple/',
            '清华': 'https://pypi.tuna.tsinghua.edu.cn/simple',
            '中科大': 'https://pypi.mirrors.ustc.edu.cn/simple/',
            '华为云': 'https://repo.huaweicloud.com/repository/pypi/simple/',
        },
        'huggingface': {
            '官方 (HuggingFace)': 'https://huggingface.co',
            'HF Mirror': 'https://hf-mirror.com',
            'Xedu API': 'https://hf.xeduapi.com',
            'Ink Mirror': 'https://hf.lixk.com',
        },
        'pytorch': {
            'CUDA 12.4': 'https://download.pytorch.org/whl/cu124',
            'CUDA 12.1': 'https://download.pytorch.org/whl/cu121',
            'CPU Only': 'https://download.pytorch.org/whl/cpu',
        }
    }

    WHISPER_MODEL_SIZES = ['tiny', 'base', 'small', 'medium', 'large-v3']

    REQUIRED_PACKAGES = {
        'flask': {'pip': 'flask', 'check': 'flask', 'label': 'Flask Web框架', 'critical': True},
        'requests': {'pip': 'requests', 'check': 'requests', 'label': 'HTTP请求库', 'critical': True},
        'pillow': {'pip': 'pillow', 'check': 'PIL', 'label': '图片处理库', 'critical': True},
        'webvtt-py': {'pip': 'webvtt-py', 'check': 'webvtt', 'label': '字幕解析库', 'critical': False},
        'psutil': {'pip': 'psutil', 'check': 'psutil', 'label': '系统监控库', 'critical': False},
    }

    OPTIONAL_PACKAGES = {
        'torch': {'pip': 'torch', 'check': 'torch', 'label': 'PyTorch (AI引擎)', 'critical': False, 'note': '建议安装CUDA版以加速字幕生成'},
        'torchvision': {'pip': 'torchvision', 'check': 'torchvision', 'label': 'TorchVision (图片处理)', 'critical': False},
        'torchaudio': {'pip': 'torchaudio', 'check': 'torchaudio', 'label': 'TorchAudio (音频处理)', 'critical': False},
        'faster-whisper': {'pip': 'faster-whisper', 'check': 'faster_whisper', 'label': 'Faster Whisper (语音识别)', 'critical': False, 'note': '建议安装以使用AI字幕生成功能'},
        'openai-whisper': {'pip': 'openai-whisper', 'check': 'whisper', 'label': 'OpenAI Whisper (语音识别)', 'critical': False},
        'funasr': {'pip': 'funasr', 'check': 'funasr', 'label': 'FunASR (SenseVoice/Paraformer)', 'critical': False, 'note': '阿里达摩院语音识别引擎，中文精度最高'},
        'transformers': {'pip': 'transformers', 'check': 'transformers', 'label': 'Transformers (翻译模型)', 'critical': False},
        'sentencepiece': {'pip': 'sentencepiece', 'check': 'sentencepiece', 'label': 'SentencePiece (分词器)', 'critical': False},
        'huggingface-hub': {'pip': 'huggingface-hub', 'check': 'huggingface_hub', 'label': 'HuggingFace Hub (模型下载)', 'critical': False},
        'PyQt5': {'pip': 'PyQt5', 'check': 'PyQt5', 'label': 'PyQt5 (桌面控制台)', 'critical': False},
        'nvidia-ml-py': {'pip': 'nvidia-ml-py', 'check': 'pynvml', 'label': 'NVIDIA ML监控', 'critical': False},
    }

    def __init__(self, base_path=None):
        self.base_path = base_path or os.getcwd()
        self.result_cache = None
        self._install_progress = {}
        self._install_lock = threading.Lock()

    def run_diagnosis(self, refresh=False):
        if self.result_cache and not refresh:
            return self.result_cache
        result = {}
        result['system'] = self._check_system()
        result['gpu'] = self._check_gpu()
        result['disk'] = self._check_disk()
        result['python_packages'] = self._check_python_packages()
        result['binary_files'] = self._check_binary_files()
        result['model_files'] = self._check_model_files()
        result['config_files'] = self._check_config_files()
        result['overall'] = self._compute_overall(result)
        result['check_time'] = time.time()
        self.result_cache = result
        return result

    def _check_system(self):
        info = {}
        info['os'] = platform.system()
        info['os_version'] = platform.version()
        info['os_release'] = platform.release()
        info['architecture'] = platform.machine()
        info['python_version'] = sys.version
        info['python_path'] = sys.executable
        info['hostname'] = platform.node()
        try:
            cpu_info = subprocess.run(['wmic', 'cpu', 'get', 'name'], capture_output=True, text=True, timeout=5).stdout
            lines = [l.strip() for l in cpu_info.split('\n') if l.strip() and 'Name' not in l]
            info['cpu'] = lines[0] if lines else 'Unknown'
        except Exception:
            info['cpu'] = platform.processor() or 'Unknown'
        try:
            mem = subprocess.run(['wmic', 'OS', 'get', 'TotalVisibleMemorySize'], capture_output=True, text=True, timeout=5).stdout
            kb = [int(l.strip()) for l in mem.split('\n') if l.strip().isdigit()]
            info['ram_gb'] = round(kb[0] / 1048576, 1) if kb else 0
        except Exception:
            info['ram_gb'] = 0
        info['is_virtual_env'] = hasattr(sys, 'real_prefix') or (hasattr(sys, 'base_prefix') and sys.base_prefix != sys.prefix)
        info['venv_path'] = sys.prefix if info['is_virtual_env'] else ''
        info['is_64bit'] = sys.maxsize > 2**32
        return info

    def _check_gpu(self):
        info = {'available': False, 'name': '', 'driver': '', 'cuda_version': '', 'vram_gb': 0, 'torch_cuda': False}
        try:
            out = subprocess.run(['nvidia-smi'], capture_output=True, text=True, timeout=10)
            if out.returncode == 0:
                info['available'] = True
                for line in out.stdout.split('\n'):
                    if 'NVIDIA-SMI' in line:
                        m = re.search(r'NVIDIA-SMI\s+([\d.]+)', line)
                        if m: info['driver'] = m.group(1)
                        m = re.search(r'CUDA UMD Version:\s*([\d.]+)', line)
                        if m: info['cuda_version'] = m.group(1)
                    if 'NVIDIA GeForce' in line or 'NVIDIA RTX' in line or 'Tesla' in line:
                        m = re.search(r'(NVIDIA\s+\S+(?:\s+\S+){0,3})', line)
                        if m: info['name'] = m.group(1).strip()
                for line in out.stdout.split('\n'):
                    if 'MiB /' in line:
                        m = re.search(r'(\d+)MiB\s*/\s*(\d+)MiB', line)
                        if m: info['vram_gb'] = round(int(m.group(2)) / 1024, 1); break
        except Exception:
            pass
        try:
            from ctypes import windll
            info['is_windows'] = True
        except Exception:
            info['is_windows'] = False
        return info

    def _check_disk(self):
        info = {}
        for path, label in [(self.base_path, '程序目录'), (os.path.join(self.base_path, 'huanchun'), '数据目录')]:
            try:
                usage = subprocess.run(['wmic', 'logicaldisk', 'where', f'caption="{os.path.splitdrive(path)[0]}"',
                    'get', 'size,freespace'], capture_output=True, text=True, timeout=5).stdout
                lines = [l.strip() for l in usage.split('\n') if l.strip().replace(',','').isdigit()]
                if lines:
                    parts = lines[0].split()
                    free_bytes = int(parts[0]) if len(parts) > 0 else 0
                    total_bytes = int(parts[-1]) if len(parts) > 1 else 0
                    info[label] = {
                        'total_gb': round(total_bytes / (1024**3), 1) if total_bytes else 0,
                        'free_gb': round(free_bytes / (1024**3), 1) if free_bytes else 0,
                    }
            except Exception:
                pass
        return info

    def _check_python_packages(self):
        required = {}
        optional = {}
        for pkg_id, pkg_info in self.REQUIRED_PACKAGES.items():
            entry = {'name': pkg_info['label'], 'pip_name': pkg_info['pip'], 'critical': pkg_info['critical'], 'installed': False, 'version': ''}
            try:
                mod = __import__(pkg_info['check'])
                entry['installed'] = True
                entry['version'] = getattr(mod, '__version__', '')
            except ImportError:
                pass
            if 'note' in pkg_info:
                entry['note'] = pkg_info['note']
            required[pkg_id] = entry
        for pkg_id, pkg_info in self.OPTIONAL_PACKAGES.items():
            entry = {'name': pkg_info['label'], 'pip_name': pkg_info['pip'], 'critical': pkg_info['critical'], 'installed': False, 'version': ''}
            try:
                mod = __import__(pkg_info['check'])
                entry['installed'] = True
                entry['version'] = getattr(mod, '__version__', '')
            except ImportError:
                pass
            if 'note' in pkg_info:
                entry['note'] = pkg_info['note']
            optional[pkg_id] = entry
        return {'required': required, 'optional': optional}

    def _check_binary_files(self):
        checks = [
            ('ffmpeg.exe', 'FFmpeg (视频处理)', True),
            ('ffprobe.exe', 'FFprobe (视频信息)', True),
        ]
        results = []
        for name, label, critical in checks:
            found = False
            path = os.path.join(BIN_DIR, name)
            if os.path.isfile(path):
                found = True
                try:
                    size = os.path.getsize(path)
                except OSError:
                    size = 0
            results.append({
                'name': name, 'label': label, 'critical': critical,
                'found': found, 'path': path if found else '',
                'size_kb': round(size / 1024, 1) if found else 0
            })
        return results

    def _check_model_files(self):
        results = {}
        whisper_dir = os.path.join(self.base_path, 'mods', 'whisper_models')
        results['asr_models'] = {'found': False, 'engines': {}, 'path': whisper_dir}
        if os.path.isdir(whisper_dir):
            for entry in os.listdir(whisper_dir):
                full = os.path.join(whisper_dir, entry)
                if os.path.isdir(full):
                    has_model = any(
                        os.path.exists(os.path.join(full, f))
                        for f in ['model.bin', 'model.onnx', 'config.json', 'model.safetensors', 'pytorch_model.bin', 'tokenizer.json']
                    )
                    if has_model:
                        results['asr_models']['found'] = True
                        eng = entry.split('-')[0] if '-' in entry else entry
                        eng = eng.replace('openai', 'openai-whisper')
                        if eng not in results['asr_models']['engines']:
                            results['asr_models']['engines'][eng] = []
                        results['asr_models']['engines'][eng].append(entry)

        translate_dir = os.path.join(self.base_path, 'mods', 'translate_models')
        results['translate_models'] = {'found': False, 'models': [], 'path': translate_dir}
        if os.path.isdir(translate_dir):
            for entry in os.listdir(translate_dir):
                full = os.path.join(translate_dir, entry)
                if os.path.isdir(full):
                    has_config = os.path.exists(os.path.join(full, 'config.json'))
                    has_model = os.path.exists(os.path.join(full, 'pytorch_model.bin')) or \
                                os.path.exists(os.path.join(full, 'model.safetensors'))
                    if has_config and has_model:
                        results['translate_models']['models'].append(entry)
            if results['translate_models']['models']:
                results['translate_models']['found'] = True
        return results

    def _check_config_files(self):
        checks = [
            (SERVER_CONFIG_FILE, '服务器配置', True),
            (USER_JOIN_USERS_FILE, '用户数据', False),
            (SESSION_KEY_FILE, 'Session密钥', True),
        ]
        results = []
        for rel_path, label, critical in checks:
            full = os.path.join(self.base_path, rel_path)
            exists = os.path.isfile(full)
            size = 0
            if exists:
                try: size = os.path.getsize(full)
                except OSError:
                    size = 0
                    logger.warning("无法获取文件大小: %s", full)
            results.append({
                'name': rel_path, 'label': label, 'critical': critical,
                'found': exists, 'size': size
            })
        return results

    def _compute_overall(self, result):
        issues = []
        recommendations = []

        pkgs = result.get('python_packages', {})
        required = pkgs.get('required', {})
        optional = pkgs.get('optional', {})
        for pkg_id, info in required.items():
            if not info['installed']:
                if info['critical']:
                    issues.append(f"缺少核心依赖: {info['name']}")
                else:
                    recommendations.append(f"可选依赖缺失: {info['name']}")
        for pkg_id, info in optional.items():
            if not info['installed']:
                recommendations.append(f"可选依赖缺失: {info['name']}")

        binaries = result.get('binary_files', [])
        for b in binaries:
            if not b['found'] and b['critical']:
                issues.append(f"缺少可执行文件: {b['label']} ({b['name']})")

        gpu = result.get('gpu', {})
        if gpu.get('available'):
            if gpu.get('torch_cuda', False) is False:
                recommendations.append("检测到NVIDIA GPU但PyTorch未启用CUDA，安装CUDA版PyTorch可大幅提升字幕生成速度")
        else:
            recommendations.append("未检测到NVIDIA GPU，字幕生成将使用CPU（速度较慢）")

        models = result.get('model_files', {})
        if not models.get('asr_models', {}).get('found'):
            recommendations.append("未找到任何语音识别模型，字幕生成功能不可用")

        return {
            'health': 'good' if len(issues) == 0 else ('warning' if len(recommendations) > 0 else 'bad'),
            'critical_issues': len(issues),
            'recommendations': len(recommendations),
            'issues': issues,
            'recommendations': recommendations,
        }

    def install_package(self, package_name, mirror_url=None, callback=None):
        thread = threading.Thread(
            target=self._do_install,
            args=(package_name, mirror_url, callback),
            daemon=True
        )
        thread.start()
        return thread

    def _do_install(self, package_name, mirror_url, callback):
        with self._install_lock:
            self._install_progress[package_name] = {'status': 'installing', 'progress': 0, 'error': ''}
        if callback:
            callback(package_name, 'installing', 0)

        cmd = [sys.executable, '-m', 'pip', 'install', package_name, '-q']
        if mirror_url:
            cmd.extend(['-i', mirror_url])

        try:
            proc = subprocess.Popen(
                cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                cwd=self.base_path, creationflags=subprocess.CREATE_NO_WINDOW
            )
            _, stderr = proc.communicate(timeout=300)
            if proc.returncode == 0:
                with self._install_lock:
                    self._install_progress[package_name] = {'status': 'done', 'progress': 100, 'error': ''}
                if callback:
                    callback(package_name, 'done', 100)
            else:
                err = stderr.decode('utf-8', errors='replace')[:500]
                with self._install_lock:
                    self._install_progress[package_name] = {'status': 'error', 'progress': 0, 'error': err}
                if callback:
                    callback(package_name, 'error', 0)
        except subprocess.TimeoutExpired:
            with self._install_lock:
                self._install_progress[package_name] = {'status': 'error', 'progress': 0, 'error': '超时'}
            if callback:
                callback(package_name, 'error', 0)
        except Exception as e:
            with self._install_lock:
                self._install_progress[package_name] = {'status': 'error', 'progress': 0, 'error': str(e)}
            if callback:
                callback(package_name, 'error', 0)

        self.result_cache = None

    def get_install_progress(self, package_name):
        with self._install_lock:
            return self._install_progress.get(package_name, {'status': 'unknown'})

    def get_install_command(self, package_name, mirror_key='官方 (PyPI)'):
        mirror_url = self.MIRRORS['pypi'].get(mirror_key, 'https://pypi.org/simple')
        return f'pip install {package_name} -i {mirror_url}'

    def get_pytorch_install_cmd(self, cuda_key='CPU Only'):
        url = self.MIRRORS['pytorch'].get(cuda_key, 'https://download.pytorch.org/whl/cpu')
        return f'pip install torch torchvision torchaudio --index-url {url}'

    def install_pytorch(self, cuda_key='CPU Only', callback=None):
        url = self.MIRRORS['pytorch'].get(cuda_key, 'https://download.pytorch.org/whl/cpu')
        packages = 'torch torchvision torchaudio'
        thread = threading.Thread(
            target=self._do_install,
            args=(packages, url, callback),
            daemon=True
        )
        thread.start()
        return thread

    def check_ffmpeg_health(self):
        ffmpeg = os.path.join(BIN_DIR, 'ffmpeg.exe')
        if not os.path.isfile(ffmpeg):
            return {'ok': False, 'error': '文件不存在'}
        try:
            p = subprocess.run([ffmpeg, '-version'], capture_output=True, text=True, timeout=5)
            first = p.stdout.split('\n')[0] if p.stdout else ''
            return {'ok': p.returncode == 0, 'version': first, 'error': '' if p.returncode == 0 else p.stderr[:200]}
        except Exception as e:
            return {'ok': False, 'error': str(e)}

    def get_ffmpeg_download_url(self):
        return 'https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip'

    def get_python_install_url(self):
        return 'https://www.python.org/downloads/'

    def get_cuda_download_url(self):
        return 'https://developer.nvidia.com/cuda-downloads'
