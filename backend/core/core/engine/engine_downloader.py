"""
引擎下载器（向后兼容层）
封装 ModelManager，提供原有 API 接口
"""
import os
import sys
import subprocess
import time
import requests
import threading
import logging
from huggingface_hub import snapshot_download, hf_hub_download

from src.core.engine.model_manager import ModelManager

logger = logging.getLogger(__name__)


MIRROR_DICT = {
    "auto": "自动选择",
    "https://hf-mirror.com": "国内镜像 (hf-mirror.com)",
    "https://hf.xeduapi.com": "学术镜像 (hf.xeduapi.com)",
    "https://hf-api.mirror.ink": "镜像站 (hf-api.mirror.ink)",
    "https://hf.lixk.com": "个人镜像 (hf.lixk.com)",
    "https://huggingface-mirror.com": "备用镜像 (huggingface-mirror.com)",
    "https://huggingface.co": "官方源 (huggingface.co)"
}

MIRROR_CHOICES = list(MIRROR_DICT.keys())
MIRROR_DISPLAY = list(MIRROR_DICT.values())

ENGINE_MODELS = {
    "faster-whisper": {
        "display_name": "Faster-Whisper",
        "desc": "C++实现，比openai-whisper快4倍，内存占用低。支持CUDA GPU加速。\n推荐使用 small 或 medium 模型，速度与准确度平衡。",
        "models": {
            "tiny": {"size": "~75MB", "speed": "⚡⚡⚡⚡⚡", "accuracy": "⭐", "use_case": "极低资源设备、实时字幕"},
            "base": {"size": "~150MB", "speed": "⚡⚡⚡⚡", "accuracy": "⭐⭐", "use_case": "家用设备、日常使用"},
            "small": {"size": "~494MB", "speed": "⚡⚡⚡", "accuracy": "⭐⭐⭐", "use_case": "推荐，速度与准确度平衡"},
            "medium": {"size": "~1.5GB", "speed": "⚡⚡", "accuracy": "⭐⭐⭐⭐", "use_case": "需GPU，准确度显著提升"},
            "large-v3": {"size": "~3.1GB", "speed": "⚡", "accuracy": "⭐⭐⭐⭐⭐", "use_case": "专业级，需大量显存/内存"},
        },
        "repo_pattern": "Systran/faster-whisper-{size}",
    },
    "openai-whisper": {
        "display_name": "OpenAI Whisper",
        "desc": "OpenAI 官方版本，准确度高，支持多种模型。\n但速度较慢，显存占用大。推荐 medium 或 large-v3。",
        "models": {
            "tiny": {"size": "~75MB", "speed": "⚡⚡", "accuracy": "⭐", "use_case": "极低资源设备"},
            "base": {"size": "~150MB", "speed": "⚡⚡", "accuracy": "⭐⭐", "use_case": "家用设备"},
            "small": {"size": "~494MB", "speed": "⚡⚡", "accuracy": "⭐⭐⭐", "use_case": "日常使用"},
            "medium": {"size": "~1.5GB", "speed": "⚡", "accuracy": "⭐⭐⭐⭐", "use_case": "需GPU"},
            "large": {"size": "~2.9GB", "speed": "⚡", "accuracy": "⭐⭐⭐⭐⭐", "use_case": "专业级"},
            "large-v2": {"size": "~3.1GB", "speed": "⚡", "accuracy": "⭐⭐⭐⭐⭐", "use_case": "最高准确率"},
            "large-v3": {"size": "~3.1GB", "speed": "⚡", "accuracy": "⭐⭐⭐⭐⭐+", "use_case": "最新版最高准确率"},
        },
        "repo_pattern": "openai/whisper-{size}",
    },
    "SenseVoice": {
        "display_name": "SenseVoice（阿里）",
        "desc": "阿里开源语音大模型，专为中文设计。\n支持中文方言识别，准确度高。支持中文语气词识别。\n模型名: FunAudioLLM/SenseVoice",
        "models": {
            "SenseVoice": {"size": "~2.0GB", "speed": "⚡⚡", "accuracy": "⭐⭐⭐⭐⭐", "use_case": "中文语音识别最强"},
        },
        "repo_pattern": "FunAudioLLM/SenseVoice",
        "model_files": ["model.onnx", "model.onnxura"],
    },
    "Paraformer": {
        "display_name": "Paraformer（阿里）",
        "desc": "阿里 Paraformer-zh 模型，专为中文设计。\n推理速度快，适合中文直播/视频字幕生成。\n模型名: ASAPrivate/SenseVoice-ww",
        "models": {
            "paraformer-zh": {"size": "~1.2GB", "speed": "⚡⚡⚡", "accuracy": "⭐⭐⭐⭐", "use_case": "中文视频、直播"},
        },
        "repo_pattern": "ASAPrivate/SenseVoice-ww",
    },
    "Fun-ASR-Nano": {
        "display_name": "Fun-ASR-Nano（阿里）",
        "desc": "阿里达摩院最新旗舰LLM-ASR模型，340倍实时推理。\n支持31种语言，包括越南语、俄语等。\n模型名: FunAudioLLM/Fun-ASR-Nano-2512",
        "models": {
            "Fun-ASR-Nano-2512": {"size": "~1.6GB", "speed": "⚡⚡⚡⚡⚡", "accuracy": "⭐⭐⭐⭐⭐", "use_case": "多语言旗舰"},
        },
        "repo_pattern": "FunAudioLLM/Fun-ASR-Nano-2512",
    },
}


class EngineDownloader:
    def __init__(self, log_callback=None, token=None):
        self.log = log_callback or print
        self.token = token
        self.proxies = None
        self._downloading = {}
        self.model_root = 'mods/whisper_models'
        os.makedirs(self.model_root, exist_ok=True)

        self._manager = ModelManager(log_callback=self.log, hf_token=token)

    def set_token(self, token):
        self.token = token
        self._manager.set_token(token)

    def set_proxy(self, proxy_url):
        self.proxies = {'http': proxy_url, 'https': proxy_url} if proxy_url else None
        self._manager.set_proxy(proxy_url)

    def _pip_install(self, package):
        subprocess.check_call([sys.executable, "-m", "pip", "install", package])

    def _pip_uninstall(self, package):
        subprocess.check_call([sys.executable, "-m", "pip", "uninstall", "-y", package])

    def _run_in_thread(self, func, *args):
        threading.Thread(target=func, args=args, daemon=True).start()

    def install_faster_whisper(self):
        return self._manager.install_engine('faster-whisper')

    def install_openai_whisper(self):
        return self._manager.install_engine('openai-whisper')

    def install_sensevoice(self):
        return self._manager.install_engine('SenseVoice')

    def install_paraformer(self):
        return self._manager.install_engine('Paraformer')

    def install_engine(self, engine):
        return self._manager.install_engine(engine)

    def uninstall_faster_whisper(self):
        return self._manager.uninstall_engine('faster-whisper')

    def uninstall_openai_whisper(self):
        return self._manager.uninstall_engine('openai-whisper')

    def uninstall_sensevoice(self):
        return self._manager.uninstall_engine('SenseVoice')

    def uninstall_paraformer(self):
        return self._manager.uninstall_engine('Paraformer')

    def uninstall_engine(self, engine):
        return self._manager.uninstall_engine(engine)

    def get_installed_engine(self):
        installed = self._manager.get_installed_engines()
        return installed[0] if installed else None

    def is_engine_installed(self, engine):
        return self._manager.is_engine_installed(engine)

    def list_installed_engines(self):
        return self._manager.get_installed_engines()

    def list_local_models(self, engine, download_root='mods/whisper_models'):
        return self._manager.get_downloaded_models(engine)

    def _check_repo_exists(self, endpoint, repo_id):
        headers = {"Authorization": f"Bearer {self.token}"} if self.token else {}
        url = f"{endpoint}/api/models/{repo_id}"
        try:
            resp = requests.get(url, headers=headers, proxies=self.proxies, timeout=15)
            if resp.status_code == 200:
                data = resp.json()
                siblings = data.get("siblings", [])
                return [s["rfilename"] for s in siblings]
            return None
        except requests.RequestException:
            return None

    def _has_nvidia(self):
        try:
            result = subprocess.run(['nvidia-smi'], capture_output=True, timeout=5)
            return result.returncode == 0
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired, OSError):
            return False

    def download_model(self, engine, model_size, download_root=None, source='auto'):
        return self._manager.download_model(engine, model_size, source)

    def delete_model(self, engine, model_size, download_root=None):
        return self._manager.delete_model(engine, model_size)

    def list_all_local_models(self, download_root=None):
        result = {}
        status = self._manager.get_all_models_status()
        for engine_id, info in status.items():
            if info.get('downloaded_models'):
                result[engine_id] = info['downloaded_models']
        return result

    def get_model_dir(self, engine, model_size):
        info = self._manager.registry.get(engine)
        if not info:
            return os.path.join(self.model_root, f"{engine}-{model_size}")
        if info.type == 'asr':
            family = info.family or 'whisper'
            if family == 'funasr':
                return os.path.join('mods/funasr_models', engine)
            return os.path.join(self.model_root, f"{engine}-{model_size}")
        else:
            repo_name = info.repo_pattern.replace('{size}', model_size) if '{size}' in info.repo_pattern else info.repo_pattern
            safe_name = repo_name.replace('/', '_')
            return os.path.join('mods/translate_models', safe_name)

    def get_gpu_info(self):
        if self._has_nvidia():
            try:
                result = subprocess.run(
                    ['nvidia-smi', '--query-gpu=name,memory.total', '--format=csv,noheader'],
                    capture_output=True, text=True, timeout=5
                )
                if result.returncode == 0:
                    gpu_name = result.stdout.strip().split(',')[0].strip()
                    return f"✅ NVIDIA GPU: {gpu_name}"
            except (subprocess.CalledProcessError, subprocess.TimeoutExpired, OSError):
                logger.warning("获取GPU信息失败")
        return "❌ 未检测到 NVIDIA GPU（将使用 CPU）"