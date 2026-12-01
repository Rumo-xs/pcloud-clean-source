"""模型注册/验证/列表 - ModelInfo, EngineInfo, ModelRegistry, ModelManager 核心类"""
import os
import sys
import json
import shutil
import subprocess
import threading
import logging
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Callable

from .model_downloader import (
    MIRROR_DICT,
    MIRROR_CHOICES,
    HAS_HF,
    ModelDownloaderMixin,
)


SIZE_MAPPING = {
    'faster-whisper': {
        'tiny': 'tiny',
        'base': 'base',
        'small': 'small',
        'medium': 'medium',
        'large': 'large-v3',
        'large-v3': 'large-v3',
    },
    'openai-whisper': {
        'tiny': 'tiny',
        'base': 'base',
        'small': 'small',
        'medium': 'medium',
        'large': 'large-v3',
        'large-v3': 'large-v3',
    },
    'SenseVoice': {
        'tiny': 'SenseVoiceSmall',
        'base': 'SenseVoiceSmall',
        'small': 'SenseVoiceSmall',
        'medium': 'SenseVoiceSmall',
        'large': 'SenseVoiceSmall',
    },
    'Fun-ASR-Nano': {
        'tiny': 'Fun-ASR-Nano-2512',
        'base': 'Fun-ASR-Nano-2512',
        'small': 'Fun-ASR-Nano-2512',
        'medium': 'Fun-ASR-Nano-2512',
        'large': 'Fun-ASR-Nano-2512',
    },
    'Paraformer': {
        'tiny': 'paraformer-zh',
        'base': 'paraformer-zh',
        'small': 'paraformer-zh',
        'medium': 'paraformer-zh',
        'large': 'paraformer-zh',
    },
    'opus-mt-en-zh': {
        'default': 'default',
    },
    'nllb-200-600M': {
        'default': 'default',
    },
    'm2m100-418M': {
        'default': 'default',
    },
}


@dataclass
class ModelInfo:
    """单个模型的信息"""
    size: str
    size_mb: int
    speed: str
    accuracy: str
    use_case: str
    vram_gb: float = 0.0
    cer_zh: float = 0.0


@dataclass
class EngineInfo:
    """引擎/模型组的信息"""
    id: str
    display_name: str
    desc: str
    type: str
    install_package: str
    repo_pattern: str
    import_module: str
    family: str = ''
    models: Dict[str, ModelInfo] = field(default_factory=dict)
    supported_languages: List[str] = field(default_factory=list)


class ModelRegistry:
    """模型注册表"""

    def __init__(self):
        self._engines: Dict[str, EngineInfo] = {}

    def register(self, info: EngineInfo):
        self._engines[info.id] = info

    def unregister(self, engine_id: str):
        self._engines.pop(engine_id, None)

    def get(self, engine_id: str) -> Optional[EngineInfo]:
        return self._engines.get(engine_id)

    def list_all(self) -> List[EngineInfo]:
        return list(self._engines.values())

    def list_by_type(self, type_name: str) -> List[EngineInfo]:
        return [e for e in self._engines.values() if e.type == type_name]

    def keys(self):
        return self._engines.keys()


class ModelManager(ModelDownloaderMixin):
    """统一模型管理器

    组合 ModelDownloaderMixin 提供完整的模型管理功能（注册/验证/列表/下载/删除）。
    """

    def __init__(self, log_callback: Callable = None, hf_token: str = "", proxy_url: str = ""):
        self.log = log_callback or logging.getLogger('ModelManager').info
        self.hf_token = hf_token
        self.proxy_url = proxy_url
        self.proxies = {'http': proxy_url, 'https': proxy_url} if proxy_url else None

        self.asr_root_map = {
            'whisper': 'mods/whisper_models',
            'funasr': 'mods/funasr_models',
        }
        self.asr_root = self.asr_root_map['whisper']
        self.funasr_root = self.asr_root_map['funasr']
        self.trans_root = 'mods/translate_models'
        os.makedirs(self.asr_root, exist_ok=True)
        os.makedirs(self.funasr_root, exist_ok=True)
        os.makedirs(self.trans_root, exist_ok=True)

        self.registry = ModelRegistry()
        self._init_default_registry()

        self._downloading_lock = threading.Lock()
        self._downloading: Dict[str, bool] = {}

    def _init_default_registry(self):
        """初始化默认注册的模型"""

        self.registry.register(EngineInfo(
            id='faster-whisper',
            display_name='Faster-Whisper',
            desc='C++实现，比openai-whisper快4倍，内存占用低。支持CUDA GPU加速。',
            type='asr',
            install_package='faster-whisper',
            repo_pattern='Systran/faster-whisper-{size}',
            import_module='faster_whisper',
            supported_languages=['zh', 'en', 'ja', 'ko', 'vi', 'ru', 'yue', 'fr', 'de', 'es', 'pt', 'th', 'ar', 'hi', 'it', 'tr'],
            models={
                'tiny': ModelInfo(size='~75MB', size_mb=75, speed='⚡⚡⚡⚡⚡', accuracy='⭐', use_case='极低资源设备', vram_gb=0.3, cer_zh=30),
                'base': ModelInfo(size='~150MB', size_mb=150, speed='⚡⚡⚡⚡', accuracy='⭐⭐', use_case='家用设备', vram_gb=0.5, cer_zh=28),
                'small': ModelInfo(size='~494MB', size_mb=494, speed='⚡⚡⚡', accuracy='⭐⭐⭐', use_case='推荐，平衡', vram_gb=1.2, cer_zh=22),
                'medium': ModelInfo(size='~1.5GB', size_mb=1500, speed='⚡⚡', accuracy='⭐⭐⭐⭐', use_case='需GPU', vram_gb=3.0, cer_zh=18),
                'large-v3': ModelInfo(size='~3.1GB', size_mb=3100, speed='⚡', accuracy='⭐⭐⭐⭐⭐', use_case='专业级', vram_gb=5.0, cer_zh=20),
            },
        ))

        self.registry.register(EngineInfo(
            id='openai-whisper',
            display_name='OpenAI Whisper',
            desc='OpenAI 官方版本，准确度高，支持多种模型。速度较慢，显存占用大。',
            type='asr',
            install_package='openai-whisper',
            repo_pattern='openai/whisper-{size}',
            import_module='whisper',
            supported_languages=['zh', 'en', 'ja', 'ko', 'vi', 'ru', 'yue', 'fr', 'de', 'es', 'pt', 'th', 'ar', 'hi', 'it', 'tr'],
            models={
                'tiny': ModelInfo(size='~75MB', size_mb=75, speed='⚡⚡', accuracy='⭐', use_case='极低资源设备', vram_gb=0.6, cer_zh=30),
                'base': ModelInfo(size='~150MB', size_mb=150, speed='⚡⚡', accuracy='⭐⭐', use_case='家用设备', vram_gb=0.8, cer_zh=28),
                'small': ModelInfo(size='~494MB', size_mb=494, speed='⚡⚡', accuracy='⭐⭐⭐', use_case='日常使用', vram_gb=1.8, cer_zh=22),
                'medium': ModelInfo(size='~1.5GB', size_mb=1500, speed='⚡', accuracy='⭐⭐⭐⭐', use_case='需GPU', vram_gb=4.0, cer_zh=18),
                'large-v3': ModelInfo(size='~3.1GB', size_mb=3100, speed='⚡', accuracy='⭐⭐⭐⭐⭐', use_case='专业级', vram_gb=6.5, cer_zh=20),
            },
        ))

        self.registry.register(EngineInfo(
            id='SenseVoice',
            display_name='SenseVoice (阿里)',
            desc='阿里开源语音大模型，专为中文设计。支持中文方言、语气词识别。',
            type='asr',
            install_package='funasr',
            repo_pattern='FunAudioLLM/SenseVoice',
            import_module='funasr',
            family='funasr',
            supported_languages=['zh', 'en', 'ja', 'ko', 'yue'],
            models={
                'SenseVoiceSmall': ModelInfo(size='~234MB', size_mb=234, speed='⚡⚡⚡⚡⚡', accuracy='⭐⭐⭐⭐⭐', use_case='中文最强', vram_gb=0.8, cer_zh=7.8),
            },
        ))

        self.registry.register(EngineInfo(
            id='Fun-ASR-Nano',
            display_name='Fun-ASR-Nano (阿里)',
            desc='阿里达摩院旗舰LLM-ASR模型，340倍实时推理。支持31种语言。',
            type='asr',
            install_package='funasr',
            repo_pattern='FunAudioLLM/Fun-ASR-Nano-2512',
            import_module='funasr',
            family='funasr',
            supported_languages=['zh', 'en', 'ja', 'ko', 'vi', 'ru', 'yue', 'fr', 'de', 'es', 'pt', 'th', 'ar', 'hi', 'it', 'tr'],
            models={
                'Fun-ASR-Nano-2512': ModelInfo(size='~1.6GB', size_mb=1600, speed='⚡⚡⚡⚡⚡', accuracy='⭐⭐⭐⭐⭐', use_case='多语言旗舰', vram_gb=3.5, cer_zh=8.2),
            },
        ))

        self.registry.register(EngineInfo(
            id='Paraformer',
            display_name='Paraformer (阿里)',
            desc='阿里 Paraformer-zh 模型，专为中文设计。推理速度快。',
            type='asr',
            install_package='funasr',
            repo_pattern='ASAPrivate/SenseVoice-ww',
            import_module='funasr',
            family='funasr',
            supported_languages=['zh', 'en'],
            models={
                'paraformer-zh': ModelInfo(size='~1.2GB', size_mb=1200, speed='⚡⚡⚡⚡', accuracy='⭐⭐⭐⭐', use_case='中文视频', vram_gb=2.5, cer_zh=10.2),
            },
        ))

        self.registry.register(EngineInfo(
            id='opus-mt-en-zh',
            display_name='OPUS-MT (英→中)',
            desc='Helsinki-NLP 英中翻译模型，速度快，适合字幕翻译。',
            type='translation',
            install_package='transformers sentencepiece',
            repo_pattern='Helsinki-NLP/opus-mt-en-zh',
            import_module='transformers',
            supported_languages=['en'],
            models={
                'default': ModelInfo(size='~300MB', size_mb=300, speed='⚡⚡⚡⚡⚡', accuracy='⭐⭐⭐⭐', use_case='英中翻译', vram_gb=0.8),
            },
        ))

        self.registry.register(EngineInfo(
            id='nllb-200-600M',
            display_name='NLLB-200 600M',
            desc='Facebook NLLB-200 模型，支持200+语言互译。学术研究专用。',
            type='translation',
            install_package='transformers sentencepiece',
            repo_pattern='facebook/nllb-200-distilled-600M',
            import_module='transformers',
            supported_languages=['zh', 'en', 'ja', 'ko', 'vi', 'ru', 'fr', 'de', 'es', 'pt', 'th', 'ar', 'hi'],
            models={
                'default': ModelInfo(size='~1.2GB', size_mb=1200, speed='⚡⚡⚡', accuracy='⭐⭐⭐⭐', use_case='多语言互译', vram_gb=2.5),
            },
        ))

        self.registry.register(EngineInfo(
            id='m2m100-418M',
            display_name='M2M100 418M',
            desc='Facebook M2M100 模型，支持100+语言互译。',
            type='translation',
            install_package='transformers sentencepiece',
            repo_pattern='facebook/m2m100_418M',
            import_module='transformers',
            supported_languages=['zh', 'en', 'ja', 'ko', 'vi', 'ru', 'fr', 'de', 'es'],
            models={
                'default': ModelInfo(size='~1.65GB', size_mb=1650, speed='⚡⚡', accuracy='⭐⭐⭐', use_case='备选翻译', vram_gb=3.2),
            },
        ))

    def set_token(self, token: str):
        self.hf_token = token

    def set_proxy(self, proxy_url: str):
        self.proxy_url = proxy_url
        self.proxies = {'http': proxy_url, 'https': proxy_url} if proxy_url else None

    def _pip_install(self, package: str):
        subprocess.check_call([sys.executable, "-m", "pip", "install", package])

    def _pip_uninstall(self, package: str):
        subprocess.check_call([sys.executable, "-m", "pip", "uninstall", "-y", package])

    def is_engine_installed(self, engine_id: str) -> bool:
        info = self.registry.get(engine_id)
        if not info:
            return False
        try:
            __import__(info.import_module)
            return True
        except (ImportError, ValueError):
            return False

    def map_size(self, engine_id: str, size_name: str) -> str:
        mapping = SIZE_MAPPING.get(engine_id, {})
        return mapping.get(size_name, size_name)

    def install_engine(self, engine_id: str) -> bool:
        info = self.registry.get(engine_id)
        if not info:
            self.log(f"❌ 不支持的引擎: {engine_id}")
            return False

        self.log(f"正在安装 {info.display_name} ...")
        try:
            for pkg in info.install_package.split():
                self._pip_install(pkg)
            self.log(f"✅ {info.display_name} 安装完成")
            return True
        except Exception as e:
            self.log(f"❌ {info.display_name} 安装失败: {e}")
            return False

    def uninstall_engine(self, engine_id: str) -> bool:
        info = self.registry.get(engine_id)
        if not info:
            self.log(f"❌ 不支持的引擎: {engine_id}")
            return False

        self.log(f"正在卸载 {info.display_name} ...")
        try:
            for pkg in info.install_package.split():
                try:
                    self._pip_uninstall(pkg)
                except Exception:
                    pass
            self.log(f"✅ {info.display_name} 卸载完成")
            return True
        except Exception as e:
            self.log(f"❌ {info.display_name} 卸载失败: {e}")
            return False

    def get_installed_engines(self) -> List[str]:
        return [e.id for e in self.registry.list_all() if self.is_engine_installed(e.id)]

    def _get_model_dir(self, engine_id: str, model_size: str) -> str:
        info = self.registry.get(engine_id)
        if not info:
            root = self.trans_root
            return os.path.join(root, engine_id)

        if info.type == 'asr':
            family = info.family or 'whisper'
            root = self.asr_root_map.get(family, self.asr_root)
            if family == 'funasr':
                return os.path.join(root, engine_id)
            return os.path.join(root, f"{engine_id}-{model_size}")

        repo_name = info.repo_pattern.replace('{size}', model_size) if '{size}' in info.repo_pattern else info.repo_pattern
        safe_name = repo_name.replace('/', '_')
        return os.path.join(self.trans_root, safe_name)

    def is_model_downloaded(self, engine_id: str, model_size: str) -> bool:
        mapped_size = self.map_size(engine_id, model_size)
        model_dir = self._get_model_dir(engine_id, mapped_size)
        if not os.path.isdir(model_dir):
            return False
        for f in ['config.json', 'model.bin', 'model.pt', 'model.safetensors', 'pytorch_model.bin', 'model.onnx']:
            if os.path.exists(os.path.join(model_dir, f)):
                return True
        return False

    def get_downloaded_models(self, engine_id: str) -> List[str]:
        info = self.registry.get(engine_id)
        if not info:
            return []
        return [m for m in info.models.keys() if self.is_model_downloaded(engine_id, m)]

    def get_all_models_status(self) -> Dict:
        """获取所有引擎和模型的状态"""
        result = {}
        for engine_id in self.registry.keys():
            info = self.registry.get(engine_id)
            installed = self.is_engine_installed(engine_id)
            downloaded = self.get_downloaded_models(engine_id)
            result[engine_id] = {
                'display_name': info.display_name,
                'desc': info.desc,
                'type': info.type,
                'installed': installed,
                'downloaded_models': downloaded,
                'all_models': {m: {
                    'size': info.models[m].size,
                    'speed': info.models[m].speed,
                    'accuracy': info.models[m].accuracy,
                    'use_case': info.models[m].use_case,
                } for m in info.models},
            }
        return result

    def get_mirrors(self) -> List[Dict]:
        return [{'key': k, 'name': v} for k, v in MIRROR_DICT.items()]

    def get_engine_info(self, engine_id: str) -> Optional[Dict]:
        info = self.registry.get(engine_id)
        if not info:
            return None
        return {
            'id': info.id,
            'display_name': info.display_name,
            'desc': info.desc,
            'type': info.type,
            'installed': self.is_engine_installed(engine_id),
            'downloaded_models': self.get_downloaded_models(engine_id),
            'models': {m: {
                'size': info.models[m].size,
                'size_mb': info.models[m].size_mb,
                'speed': info.models[m].speed,
                'accuracy': info.models[m].accuracy,
                'use_case': info.models[m].use_case,
                'vram_gb': info.models[m].vram_gb,
                'cer_zh': info.models[m].cer_zh,
            } for m in info.models},
            'supported_languages': info.supported_languages,
        }

    def register_custom_engine(self, engine_info: Dict):
        """注册自定义引擎"""
        models = {}
        for m_name, m_info in engine_info.get('models', {}).items():
            models[m_name] = ModelInfo(
                size=m_info.get('size', '?'),
                size_mb=m_info.get('size_mb', 0),
                speed=m_info.get('speed', '?'),
                accuracy=m_info.get('accuracy', '?'),
                use_case=m_info.get('use_case', '?'),
                vram_gb=m_info.get('vram_gb', 0),
                cer_zh=m_info.get('cer_zh', 0),
            )

        self.registry.register(EngineInfo(
            id=engine_info['id'],
            display_name=engine_info['display_name'],
            desc=engine_info.get('desc', ''),
            type=engine_info.get('type', 'asr'),
            install_package=engine_info.get('install_package', ''),
            repo_pattern=engine_info.get('repo_pattern', ''),
            import_module=engine_info.get('import_module', ''),
            family=engine_info.get('family', ''),
            supported_languages=engine_info.get('supported_languages', []),
            models=models,
        ))
