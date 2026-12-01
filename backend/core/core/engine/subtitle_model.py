"""SubtitleEngine 模型加载与初始化逻辑"""
import os
import logging

logger = logging.getLogger(__name__)

from .platform_utils import (
    detect_platform, detect_cpu_count, detect_memory_gb, is_wsl,
    get_optimal_batch_size, get_optimal_beam_size, get_optimal_max_length,
    get_platform_info
)

try:
    from faster_whisper import WhisperModel
    FASTER_WHISPER_AVAILABLE = True
except ImportError:
    WhisperModel = None
    FASTER_WHISPER_AVAILABLE = False

try:
    import torch
    TORCH_AVAILABLE = True
except ImportError:
    torch = None
    TORCH_AVAILABLE = False

try:
    import funasr
    FUNASR_AVAILABLE = True
except ImportError:
    funasr = None
    FUNASR_AVAILABLE = False

from .speaker_diarizer import SpeakerDiarizer


class _ModelMixin:
    """SubtitleEngine 模型加载与初始化混入类"""

    def __init__(self, model_size='medium', device='auto', compute_type='auto', download_root='mods/whisper_models',
                 engine='faster-whisper', research_mode=False, hf_token='', diarization_enabled=False):
        self.model_size = model_size
        self.download_root = download_root
        self.engine = engine
        self._platform_info = get_platform_info()
        self.device = self._resolve_device(device)
        self.compute_type = compute_type if compute_type != 'auto' else self._default_compute_type()
        self.model = None
        self.research_mode = research_mode
        self.log = logging.getLogger('SubtitleEngine')
        self._optimal_beam_size = get_optimal_beam_size(self.device)
        self._optimal_vad_filter = self._platform_info['memory_gb'] >= 8
        self._diarization_enabled = diarization_enabled
        self._diarizer = SpeakerDiarizer(hf_token=hf_token, device=self.device, logger=self.log)
        if self.research_mode:
            self.log.info("🔬 科研模式已启用：解除内容限制，完整识别所有语音内容")
        self.log.info(f"平台信息: {self._platform_info['platform']}, CPU={self._platform_info['cpu_count']}, 内存={self._platform_info['memory_gb']}GB, WSL={self._platform_info['is_wsl']}")
        self.log.info(f"最优配置: beam_size={self._optimal_beam_size}, vad_filter={self._optimal_vad_filter}, device={self.device}, compute_type={self.compute_type}")

    def _resolve_device(self, device):
        if device == 'auto':
            if TORCH_AVAILABLE:
                try:
                    if torch.cuda.is_available():
                        if self._platform_info['is_wsl']:
                            try:
                                torch.zeros(1).cuda()
                                return 'cuda'
                            except Exception:
                                self.log.warning("WSL 环境下 CUDA 不可用，尝试其他设备")
                        else:
                            try:
                                torch.zeros(1).cuda()
                                return 'cuda'
                            except Exception:
                                pass
                except Exception:
                    pass
                if self._platform_info['platform'] == 'macos':
                    try:
                        if torch.backends.mps.is_available():
                            return 'mps'
                    except Exception:
                        pass
                elif self.engine in ('SenseVoice', 'Fun-ASR-Nano', 'Paraformer'):
                    try:
                        if torch.backends.mps.is_available():
                            return 'mps'
                    except Exception:
                        pass
            if self.engine == 'openai-whisper':
                try:
                    import torch_directml
                    if torch_directml.is_available():
                        return 'directml'
                except ImportError:
                    pass
            return 'cpu'
        return device

    def _default_compute_type(self):
        if self.engine in ('SenseVoice', 'Fun-ASR-Nano', 'Paraformer'):
            if self.device == 'cuda':
                return 'float16'
            elif self.device == 'mps':
                return 'float16'
            return 'float32'
        if self.device == 'cuda':
            return 'float16'
        elif self.device == 'mps':
            return 'float16'
        elif self.device == 'directml':
            return 'float16'
        return 'int8'

    def _model_path(self):
        """
        返回正确的模型目录路径，支持两种结构：
        1. 直接结构：download_root/faster-whisper-small/model.bin
        2. HuggingFace Hub 结构：download_root/faster-whisper-small/snapshots/<hash>/model.bin
        FunASR 系列（SenseVoice/Fun-ASR-Nano/Paraformer）模型位于 mods/funasr_models/<engine>，
        统一由 ModelManager 解析，不走 whisper_models 前缀。
        """
        if self.engine in ('SenseVoice', 'Fun-ASR-Nano', 'Paraformer'):
            # FunASR 模型目录固定为 mods/funasr_models/<engine>，与逻辑尺寸无关
            try:
                from src.core.engine.model_registry import ModelManager
                d = ModelManager()._get_model_dir(self.engine, self.model_size)
                if os.path.isdir(d):
                    return d
            except Exception:
                pass
            return os.path.join('mods/funasr_models', self.engine)

        if self.engine == 'faster-whisper':
            prefix = 'faster-whisper-'
        else:
            prefix = 'openai-whisper-'

        base_path = os.path.abspath(os.path.join(self.download_root, prefix + self.model_size))

        # 检查是否存在直接结构（model.bin 就在当前目录）
        if os.path.isdir(base_path):
            # 先检查是否有直接的模型文件
            if os.path.exists(os.path.join(base_path, 'model.bin')) or \
               os.path.exists(os.path.join(base_path, 'config.json')):
                return base_path

            # 检查是否有 snapshots 目录（HF Hub 标准结构）
            snapshots_dir = os.path.join(base_path, 'snapshots')
            if os.path.isdir(snapshots_dir):
                # 遍历所有快照版本
                for snapshot_name in os.listdir(snapshots_dir):
                    snapshot_path = os.path.join(snapshots_dir, snapshot_name)
                    if os.path.isdir(snapshot_path):
                        # 检查是否有模型文件
                        if os.path.exists(os.path.join(snapshot_path, 'model.bin')) or \
                           os.path.exists(os.path.join(snapshot_path, 'config.json')) or \
                           os.path.exists(os.path.join(snapshot_path, 'model.onnx')):
                            return snapshot_path

        # 默认返回基础路径（让调用方处理不存在的情况）
        return base_path

    def load_model(self):
        if self.model is not None:
            return self.model

        model_path = self._model_path()
        if not os.path.isdir(model_path):
            # 尝试查找其他可能的路径结构
            alt_paths = self._find_alternative_model_paths()
            if alt_paths:
                model_path = alt_paths[0]
            else:
                raise FileNotFoundError(f"模型目录不存在: {model_path}")

        # 检查关键文件（不同引擎的文件结构不同）
        if self.engine in ('SenseVoice', 'Fun-ASR-Nano', 'Paraformer'):
            # FunASR 系列：本地目录结构为 model.pt + config.yaml（+ LLM 子目录如 Qwen3-0.6B），
            # 没有 whisper 体系的 model.bin / config.json
            has_model = os.path.exists(os.path.join(model_path, 'model.pt'))
            has_config = os.path.exists(os.path.join(model_path, 'config.yaml')) or \
                         os.path.exists(os.path.join(model_path, 'configuration.json'))
        else:
            # whisper 系列：model.bin / model.onnx / config.json
            has_model = os.path.exists(os.path.join(model_path, 'model.bin')) or \
                        os.path.exists(os.path.join(model_path, 'model.onnx'))
            has_config = os.path.exists(os.path.join(model_path, 'config.json'))

        if not has_model and not has_config:
            raise FileNotFoundError(f"模型文件缺失: 引擎 {self.engine} 需要模型文件在 {model_path}")

        if self.engine == 'faster-whisper':
            return self._load_faster_whisper(model_path)
        elif self.engine in ('SenseVoice', 'Fun-ASR-Nano', 'Paraformer'):
            return self._load_funasr(model_path)
        else:
            return self._load_openai_whisper(model_path)

    def _find_alternative_model_paths(self):
        """查找其他可能的模型路径（用于兼容不同的目录结构）"""
        if self.engine == 'faster-whisper':
            prefix = 'faster-whisper-'
        elif self.engine in ('SenseVoice', 'Fun-ASR-Nano', 'Paraformer'):
            prefix = 'funasr-'
        else:
            prefix = 'openai-whisper-'

        candidates = []

        # 1. 检查 download_root 下是否有直接以 model_size 命名的目录
        direct_path = os.path.join(self.download_root, self.model_size)
        if os.path.isdir(direct_path):
            if os.path.exists(os.path.join(direct_path, 'model.bin')) or \
               os.path.exists(os.path.join(direct_path, 'config.json')):
                candidates.append(direct_path)

        # 2. 检查 download_root 下是否有 models-- 开头的目录（HF Hub 缓存结构）
        for entry in os.listdir(self.download_root):
            entry_path = os.path.join(self.download_root, entry)
            if os.path.isdir(entry_path) and entry.startswith('models--'):
                # 查找 snapshots 目录
                snapshots_dir = os.path.join(entry_path, 'snapshots')
                if os.path.isdir(snapshots_dir):
                    for snapshot_name in os.listdir(snapshots_dir):
                        snapshot_path = os.path.join(snapshots_dir, snapshot_name)
                        if os.path.isdir(snapshot_path):
                            if os.path.exists(os.path.join(snapshot_path, 'model.bin')) or \
                               os.path.exists(os.path.join(snapshot_path, 'config.json')):
                                candidates.append(snapshot_path)

        return sorted(candidates)

    def _load_faster_whisper(self, model_path):
        if not FASTER_WHISPER_AVAILABLE:
            raise ImportError("faster-whisper 未安装，请运行: pip install faster-whisper")
        try:
            self.model = WhisperModel(
                model_path,
                device=self.device,
                compute_type=self.compute_type,
                local_files_only=True
            )
        except (RuntimeError, OSError) as e:
            error_msg = str(e).lower()
            if any(x in error_msg for x in ['cublas', 'cuda', 'gpu', 'out of memory', 'cudnn']):
                self.log.warning(f"GPU 加载失败 ({e})，回退到 CPU")
                self.device = 'cpu'
                self.compute_type = 'int8'
                self.model = WhisperModel(
                    model_path,
                    device='cpu',
                    compute_type='int8',
                    local_files_only=True
                )
            else:
                raise e
        return self.model

    def _load_funasr(self, model_path):
        if not FUNASR_AVAILABLE:
            raise ImportError("funasr 未安装，请运行: pip install funasr")
        try:
            if self.engine == 'Fun-ASR-Nano':
                # funasr 1.3.14：FunASRNano 是 LLM 类模型（SenseVoiceEncoder + Qwen3-0.6B），
                # 其推理只实现了 vLLM 路径（funasr/models/fun_asr_nano/inference_vllm*），
                # 标准 AutoModel 注册表中没有该类，必须先装 vLLM 再走 AutoModelVLLM。
                try:
                    import vllm  # noqa: F401
                except ImportError:
                    raise ImportError(
                        "Fun-ASR-Nano-2512 是 LLM 类模型，funasr 1.3.14 中推理需要 vLLM（当前未安装）。\n"
                        "请选择其一：① pip install vllm（Windows 建议 WSL/官方 wheel，较重）；"
                        "② 字幕引擎改回 faster-whisper（零依赖、立即可用）或 SenseVoice/Paraformer（无需 vLLM）。"
                    )
                from funasr.auto.auto_model_vllm import AutoModelVLLM
                device = 'cuda:0' if self.device == 'cuda' else self.device
                self.model = AutoModelVLLM(model=model_path, device=device)
            else:
                # 非 LLM 的 FunASR 模型（SenseVoice/Paraformer 等）：标准 AutoModel 构造函数
                from funasr import AutoModel
                self.model = AutoModel(
                    model=model_path,
                    device=self.device,
                    disable_update=True,
                )
        except (ImportError, OSError) as e:
            self.log.error(f"FunASR 模型加载失败: {e}")
            raise e
        return self.model

    def _load_openai_whisper(self, model_path):
        if not TORCH_AVAILABLE:
            raise ImportError("torch 未安装，请运行: pip install torch")
        try:
            import whisper
        except ImportError:
            raise ImportError("openai-whisper 未安装，请运行: pip install openai-whisper")
        try:
            # 如果是 directml 设备，需要设置 torch 设备为 directml
            if self.device == 'directml':
                import torch_directml
                dml = torch_directml.device()
                self.model = whisper.load_model(model_path, device='cpu')
                self.model.to(dml)
            else:
                self.model = whisper.load_model(model_path, device=self.device)
        except RuntimeError as e:
            error_msg = str(e).lower()
            if any(x in error_msg for x in ['cuda', 'gpu', 'out of memory', 'cudnn', 'torch']):
                self.log.warning(f"GPU 加载失败 ({e})，回退到 CPU")
                self.device = 'cpu'
                self.model = whisper.load_model(model_path, device='cpu')
            else:
                raise e
        return self.model
