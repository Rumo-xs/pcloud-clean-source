"""SubtitleManager 引擎初始化与模型管理逻辑"""
import os
import threading
import logging
from src.core.engine.subtitle_engine import SubtitleEngine
from src.core.engine.engine_downloader import EngineDownloader, MIRROR_DICT
from src.core.engine.local_translator import LocalTranslator, SPECIALIZED_MODEL_MAP
from src.base.config.config_manager import ConfigManager
from src.core.task.auto_subtitle import AutoSubtitleMonitor
from src.core.engine.smart_engine import SmartEngine


class _EngineFactoryMixin:
    """SubtitleManager 引擎初始化与模型管理混入类"""

    def __init__(self, log_callback=None, hf_token=None, proxy=None):
        self.cfg = ConfigManager()
        self.log = log_callback or logging.getLogger('subtitle').info
        self.engine = None
        self.downloader = EngineDownloader(self.log, token=hf_token)
        if proxy:
            self.downloader.set_proxy(proxy)
        config = self.cfg.get_server_config()
        self.research_mode = config.get('research_mode', False)
        self.translator = LocalTranslator(
            log_callback=self.log,
            download_root='mods/translate_models',
            research_mode=self.research_mode
        )
        ja_model = config.get('translate_ja_model', 'nllb200')
        self.translator.set_ja_model(ja_model)
        self.smart = SmartEngine(log_callback=self.log)
        self.tasks = {}
        self.queue = []
        self.lock = threading.Lock()
        self.worker = threading.Thread(target=self._process_queue, daemon=True)
        self.worker.start()
        self._last_init_error = None  # 记录最后一次初始化失败原因
        self._model_mgr = None  # 懒加载的 ModelManager（统一解析引擎/模型目录）
        self._init_engine()

        self.auto_monitor = AutoSubtitleMonitor(self, log_callback=self.log)
        if config.get('auto_subtitle_enabled', False):
            watch_dir = config.get('auto_subtitle_dir', '')
            if watch_dir and os.path.isdir(watch_dir):
                self.auto_monitor.start(watch_dir, config.get('auto_subtitle_recursive', True))

    def _get_available_model(self, engine_name):
        """根据引擎名查找本地可用模型（兼容 config.json / model.bin / model.pt / *.safetensors / *.onnx 等多种文件结构）"""
        local_models = self.downloader.list_local_models(engine_name)
        if not local_models:
            # 兼容旧版目录结构：查找 mods/whisper_models 下任意包含模型文件的目录
            try:
                base_dir = 'mods/whisper_models'
                if os.path.isdir(base_dir):
                    extra = []
                    for folder in os.listdir(base_dir):
                        full = os.path.join(base_dir, folder)
                        if not os.path.isdir(full):
                            continue
                        # 常见模型文件
                        has_model = any(
                            os.path.exists(os.path.join(full, f))
                            for f in ['config.json', 'model.bin', 'model.pt', 'model.safetensors',
                                      'pytorch_model.bin', 'model.onnx', 'vocabulary.json']
                        )
                        if has_model:
                            extra.append(folder)
                    if extra:
                        # 从目录名推断模型尺寸（例如 small、medium、large-v3 等）
                        sizes = []
                        for d in extra:
                            low = d.lower().replace(engine_name + '-', '')
                            sizes.append(low)
                        if sizes:
                            # 用户配置中的模型名优先
                            config_model = self.cfg.get_server_config().get('subtitle_model', 'small')
                            if config_model in sizes:
                                # 额外检查：确保这个模型确实有 model.bin（避免配置了但没下载完）
                                model_dir = os.path.join(base_dir, f"{engine_name}-{config_model}")
                                has_bin = os.path.exists(os.path.join(model_dir, 'model.bin')) or \
                                          os.path.exists(os.path.join(model_dir, 'model.onnx'))
                                if has_bin:
                                    return config_model
                                # 配置的模型没有 model.bin，记录警告并尝试其他模型
                                self.log(f"警告：配置的模型 {config_model} 缺少 model.bin，尝试其他可用模型")
                            return sizes[0]
            except Exception:
                pass
            return None
        config_model = self.cfg.get_server_config().get('subtitle_model', 'small')
        if config_model in local_models:
            # 额外验证：确保模型文件完整
            model_dir = os.path.join('mods/whisper_models', f"{engine_name}-{config_model}")
            has_bin = os.path.exists(os.path.join(model_dir, 'model.bin')) or \
                      os.path.exists(os.path.join(model_dir, 'model.onnx'))
            if has_bin:
                return config_model
            # 配置的模型没有 model.bin，尝试找其他可用的
            self.log(f"警告：配置的模型 {config_model} 缺少 model.bin，尝试其他可用模型")
        # 返回第一个可用的完整模型
        for model_size in local_models:
            model_dir = os.path.join('mods/whisper_models', f"{engine_name}-{model_size}")
            has_bin = os.path.exists(os.path.join(model_dir, 'model.bin')) or \
                      os.path.exists(os.path.join(model_dir, 'model.onnx'))
            if has_bin:
                self.log(f"自动使用可用模型: {model_size}")
                return model_size
        return None

    def _init_engine(self, force=False):
        """智能初始化字幕引擎（支持本地引擎和云端API）

        Args:
            force: 强制初始化，忽略 subtitle_enabled 配置（用于手动请求字幕时）
        """
        self._last_init_error = None
        config = self.cfg.get_server_config()
        if not force and not config.get('subtitle_enabled', True):
            self.engine = None
            self._last_init_error = {
                'reason': '字幕功能已在配置中关闭',
                'suggestion': '请在管理后台的「字幕设置」中开启「字幕功能」开关，或直接请求生成字幕时会自动初始化引擎'
            }
            return

        asr_mode = config.get('asr_mode', 'local')

        if asr_mode == 'cloud':
            try:
                from src.core.engine.asr_engine import ASRCloudEngine
                self.engine = ASRCloudEngine(
                    config_manager=self.cfg,
                    research_mode=self.research_mode,
                    log_callback=self.log
                )
                if self.engine.is_available():
                    self.log("☁️ 云端ASR引擎初始化完成")
                    return
                else:
                    self.log("⚠️ 云端ASR配置不完整，回退到本地引擎")
                    self.engine = None
            except Exception as e:
                self.log(f"云端ASR初始化失败: {e}")
                self.engine = None

        hw = self.smart.hw
        self.log(f"🖥️ 硬件检测 | GPU: {hw.get('gpu_name', '无')} | 显存: {hw.get('vram_total_gb', 0):.1f}GB | 空闲: {hw.get('vram_free_gb', 0):.1f}GB")

        installed = self.smart.get_installed_engines()
        if not installed:
            msg = "未检测到任何已安装的语音识别引擎"
            suggestion = "请安装以下至少一个引擎：\n- pip install faster-whisper\n- pip install openai-whisper\n- pip install funasr"
            self.log(f"❌ {msg}")
            self.log(f"   {suggestion}")
            self._last_init_error = {'reason': msg, 'suggestion': suggestion}
            self.engine = None
            return

        plan = self.smart.plan()
        decision = plan.get('decision', {})
        eng_id = decision.get('engine_id')
        model_size = decision.get('model_size')

        # 若用户在配置中显式指定了引擎且对应模型已下载，优先采用，确保"配置即运行"，
        # 消除「配置写 A、实际跑 B」的错配（FunASR/whisper 目录与模型名映射统一由 ModelManager 处理）。
        cfg_engine = config.get('subtitle_engine') or ''
        cfg_model = config.get('subtitle_model', 'small') or 'small'
        if cfg_engine:
            try:
                mm = self._model_manager()
                if mm.is_engine_installed(cfg_engine) and mm.is_model_downloaded(cfg_engine, cfg_model):
                    eng_id = cfg_engine
                    model_size = mm.map_size(cfg_engine, cfg_model)
                    self.log(f"✅ 采用配置指定引擎: {eng_id} {model_size}")
            except Exception:
                pass

        if not eng_id or not model_size:
            msg = decision.get('reason', '无法确定引擎方案')
            suggestion = "请在管理后台的「模型管理」页面下载语音识别模型"
            self.log(f"❌ {msg}")
            self.log(f"   {suggestion}")
            self._last_init_error = {'reason': msg, 'suggestion': suggestion}
            self.engine = None
            return

        self.log(f"✅ 智能决策: {decision.get('reason')}")
        for idx, alt in enumerate(plan.get('alternatives', [])[:2]):
            self.log(f"   备选{idx+1}: {alt['engine']} {alt['model']} (CER: {alt['cer']:.1f}%)")

        try:
            device = plan.get('device', 'auto')
            self.engine = SubtitleEngine(
                model_size=model_size,
                device=device,
                compute_type=plan.get('compute_type', 'auto'),
                download_root=self.downloader.model_root if hasattr(self.downloader, 'model_root') else 'mods/whisper_models',
                engine=eng_id,
                research_mode=self.research_mode,
                hf_token=self.cfg.get_server_config().get('hf_token', ''),
                diarization_enabled=self.cfg.get_server_config().get('diarization_enabled', False),
            )
            self.log(f"引擎初始化完成 ({eng_id}, {model_size}, {device})")
        except Exception as e:
            msg = f"引擎初始化失败: {e}"
            suggestion = "请检查：\n1. Python依赖是否完整（faster-whisper/openai-whisper/funasr）\n2. 模型文件是否损坏或不完整\n3. GPU驱动是否正确安装（如使用CUDA）\n4. 显存是否充足"
            self.log(f"❌ {msg}")
            self._last_init_error = {'reason': msg, 'suggestion': suggestion}
            self.engine = None

    def _model_manager(self):
        """懒加载并缓存 ModelManager（统一负责引擎/模型目录解析与下载判定）"""
        if self._model_mgr is None:
            from src.core.engine.model_registry import ModelManager
            self._model_mgr = ModelManager()
        return self._model_mgr

    def model_exists(self, engine=None, size=None):
        """检查指定引擎/尺寸的模型是否已下载。

        统一委托 ModelManager：它已正确区分 whisper（mods/whisper_models/<engine>-<size>）
        与 funasr（mods/funasr_models/<engine>）目录结构，并能把逻辑尺寸映射为真实模型名
        （如 Fun-ASR-Nano 的 medium → Fun-ASR-Nano-2512）。
        """
        config = self.cfg.get_server_config()
        if engine is None:
            engine = config.get('subtitle_engine', 'faster-whisper') or 'faster-whisper'
        if size is None:
            size = config.get('subtitle_model', 'small') or 'small'
        # 主路径：ModelManager 的权威判定（覆盖 whisper + funasr）
        try:
            if self._model_manager().is_model_downloaded(engine, size):
                return True
        except Exception:
            pass
        # 兜底：原有 whisper 目录逻辑（兼容旧结构）
        _model_files = ['config.json', 'model.bin', 'model.pt', 'model.safetensors',
                        'pytorch_model.bin', 'model.onnx', 'vocabulary.json']
        target_dir = os.path.join('mods/whisper_models', f"{engine}-{size}")
        if os.path.isdir(target_dir) and any(
            os.path.exists(os.path.join(target_dir, f)) for f in _model_files
        ):
            return True
        fallback_dir = os.path.join('mods/whisper_models', size)
        if os.path.isdir(fallback_dir) and any(
            os.path.exists(os.path.join(fallback_dir, f)) for f in _model_files
        ):
            return True
        try:
            if size in self.downloader.list_local_models(engine):
                return True
        except Exception:
            pass
        return False

    def list_local_models(self, engine=None):
        if engine is None:
            engine = self.cfg.get_server_config().get('subtitle_engine', 'faster-whisper') or 'faster-whisper'
        return self.downloader.list_local_models(engine)

    def install_engine(self, engine_name):
        if engine_name == 'faster-whisper':
            self.downloader.install_faster_whisper()
        elif engine_name == 'openai-whisper':
            self.downloader.install_openai_whisper()
        self._init_engine()

    def uninstall_engine(self, engine_name):
        if engine_name == 'faster-whisper':
            self.downloader.uninstall_faster_whisper()
        elif engine_name == 'openai-whisper':
            self.downloader.uninstall_openai_whisper()
        self.engine = None

    def download_specific_model(self, engine, size, source):
        self.downloader.download_model(engine, size, 'mods/whisper_models', source)
        self._init_engine()

    def update_auto_monitor(self):
        self.auto_monitor.stop()
        config = self.cfg.get_server_config()
        if config.get('auto_subtitle_enabled', False):
            watch_dir = config.get('auto_subtitle_dir', '')
            if watch_dir and os.path.isdir(watch_dir):
                self.auto_monitor.start(watch_dir, config.get('auto_subtitle_recursive', True))
