"""翻译引擎核心 - 设备检测、批量翻译、单文本翻译"""
import os
import logging

logger = logging.getLogger(__name__)

from .local_translation_downloader import (
    SPECIALIZED_MODEL_MAP,
    MULTILINGUAL_MODEL,
    NLLB_MODEL,
    TranslatorDownloadMixin,
)
from .platform_utils import (
    detect_platform, detect_cpu_count, detect_memory_gb, is_wsl,
    get_optimal_batch_size, get_optimal_beam_size, get_optimal_max_length,
    get_platform_info
)


class TranslatorEngineMixin:
    """翻译引擎 Mixin

    提供设备检测、批量翻译（NLLB / M2M100 / OPUS-MT）、单文本翻译功能。
    依赖组合类提供 TranslatorDownloadMixin 的模型加载方法及以下属性:
    - self.log, self.download_root, self.research_mode, self._force_cpu
    - self._multilingual_local_path, self._nllb_local_path
    - self._platform_info, self._device
    - self._optimal_batch_size, self._optimal_beam_size, self._optimal_max_length
    - self.ja_model, self._last_error
    - self.multilingual_model, self.multilingual_tokenizer
    - self.nllb_model, self.nllb_tokenizer, self.specialized_models
    """

    def _detect_device(self):
        if self._force_cpu:
            self.log("🖥️ 翻译使用 CPU（强制模式）")
            return 'cpu'
        try:
            import torch
            if torch.cuda.is_available():
                if self._platform_info['is_wsl']:
                    try:
                        torch.zeros(1).cuda()
                        name = torch.cuda.get_device_name(0)
                        vram = torch.cuda.get_device_properties(0).total_memory / 1024**3
                        self.log(f"🖥️ 翻译使用 GPU (WSL): {name} ({vram:.1f} GB)")
                        return 'cuda'
                    except Exception:
                        self.log("WSL 环境下 CUDA 不可用，尝试 MPS 或 CPU")
                else:
                    name = torch.cuda.get_device_name(0)
                    vram = torch.cuda.get_device_properties(0).total_memory / 1024**3
                    self.log(f"🖥️ 翻译使用 GPU: {name} ({vram:.1f} GB)")
                    return 'cuda'
            if self._platform_info['platform'] == 'macos':
                try:
                    if torch.backends.mps.is_available():
                        self.log("🖥️ 翻译使用 MPS (Apple Silicon)")
                        return 'mps'
                except Exception:
                    pass
        except (ImportError, OSError):
            self.log("torch 不可用，使用 CPU")
            os.environ['CUDA_VISIBLE_DEVICES'] = ""
        except Exception:
            logger.warning("设备检测异常，回退到 CPU")
            os.environ['CUDA_VISIBLE_DEVICES'] = ""
        self.log("🖥️ 翻译使用 CPU")
        return 'cpu'

    def _retry_import(self, module_name, force_cpu=False):
        if force_cpu:
            os.environ['CUDA_VISIBLE_DEVICES'] = ""
            os.environ['TRANSFORMERS_FORCE_CPU'] = "1"
        try:
            import importlib
            module = importlib.import_module(module_name)
            return module
        except (ImportError, OSError) as e:
            self.log(f"  重新导入 {module_name} 失败: {e}")
            return None

    def _import_torch_with_retry(self, model_name="翻译"):
        """尝试导入 PyTorch，失败时设置环境变量后重试

        Returns:
            tuple: (torch_module, was_retried) 导入成功时返回 (torch, False) 或 (torch, True)；
                  导入彻底失败时返回 (None, False)
        """
        try:
            import torch
            return torch, False
        except (ImportError, OSError) as e:
            self.log(f"  torch 导入失败，尝试设置环境变量后重试: {e}")
            os.environ['CUDA_VISIBLE_DEVICES'] = ""
            os.environ['TRANSFORMERS_FORCE_CPU'] = "1"
            try:
                import torch
                self.log(f"  重试成功，使用最小参数")
                return torch, True
            except (ImportError, OSError) as e2:
                self.log(f"  torch 导入失败，{model_name} 翻译回退: {e2}")
                return None, False

    def set_ja_model(self, model_key):
        """设置日语翻译模型偏好: 'nllb200' 或 'm2m100'"""
        if model_key == 'nllb200' and self._has_nllb():
            self.ja_model = 'nllb200'
            self.log("日语翻译已切换至 NLLB-200-distilled-600M")
            return True
        elif model_key == 'm2m100' and self._has_multilingual():
            self.ja_model = 'm2m100'
            self.log("日语翻译已切换至 M2M100-418M")
            return True
        else:
            self.log(f"⚠️ 模型 {model_key} 未安装，无法切换")
            return False

    def translate_batch(self, texts, source_lang, target_lang='zh', batch_size=None):
        if batch_size is None:
            batch_size = self._optimal_batch_size
        text_count = len(texts) if texts else 0
        self.log(f"批量翻译入口: source_lang={source_lang}, target_lang={target_lang}, 文本数={text_count}")
        if source_lang == 'ja':
            if self.ja_model == 'nllb200' and self._has_nllb():
                self.log("日语翻译使用模型: NLLB-200")
                result = self._batch_translate_nllb(texts, 'jpn_Jpan', 'zho_Hans', batch_size)
                if result is not texts:
                    return result
                self.log("NLLB-200 翻译失败，降级到 M2M100")
            if self._has_multilingual():
                self.log("日语翻译使用模型: M2M100")
                return self._batch_translate_multilingual(texts, 'ja', target_lang, batch_size)
            return texts
        elif source_lang in SPECIALIZED_MODEL_MAP:
            self.log(f"专有模型翻译入口: source_lang={source_lang}（首选 opus-mt，加载失败时降级到 NLLB-200 / M2M100）")
            return self._batch_translate_specialized(texts, source_lang, batch_size)
        else:
            result = None
            if self._has_nllb():
                src_code = self._nllb_lang_code(source_lang)
                result = self._batch_translate_nllb(texts, src_code, 'zho_Hans', batch_size)
            if result is not None and result is not texts:
                return result
            if self._has_multilingual():
                self.log(f"NLLB-200 不可用，降级到 M2M100")
                return self._batch_translate_multilingual(texts, source_lang, target_lang, batch_size)
            return texts

    def _nllb_lang_code(self, lang):
        codes = {'ja': 'jpn_Jpan', 'ko': 'kor_Hang', 'vi': 'vie_Latn', 'ru': 'rus_Cyrl',
                 'zh': 'zho_Hans', 'en': 'eng_Latn', 'fr': 'fra_Latn', 'de': 'deu_Latn',
                 'es': 'spa_Latn', 'pt': 'por_Latn', 'th': 'tha_Thai', 'ar': 'ara_Arab',
                 'hi': 'hin_Deva', 'tr': 'tur_Latn', 'yue': 'yue_Hant'}
        return codes.get(lang, 'eng_Latn')

    def _setup_nllb_language_codes(self, tokenizer, src_lang_code, tgt_lang_code):
        """设置 NLLB 模型的源语言和目标语言代码

        Args:
            tokenizer: NLLB tokenizer 实例
            src_lang_code: 源语言代码（如 'jpn_Jpan'）
            tgt_lang_code: 目标语言代码（如 'zho_Hans'）

        Returns:
            int 或 None: 目标语言的 forced_bos_token_id，失败时返回 None
        """
        try:
            tokenizer.src_lang = src_lang_code
            forced_id = tokenizer.convert_tokens_to_ids(tgt_lang_code)
            if forced_id is None or forced_id < 2:
                self.log(f"  NLLB 无法获取目标语言 ID: {tgt_lang_code}")
                forced_id = tokenizer.pad_token_id
            return forced_id
        except Exception as e:
            self.log(f"  NLLB 语言代码设置失败: {e} (src={src_lang_code}, tgt={tgt_lang_code})")
            return None

    def _get_generate_kwargs(self, base_kwargs=None):
        kwargs = base_kwargs or {}
        if 'num_beams' not in kwargs:
            kwargs['num_beams'] = self._optimal_beam_size
        if 'max_length' not in kwargs:
            kwargs['max_length'] = self._optimal_max_length
        if self.research_mode:
            kwargs['num_beams'] = max(kwargs.get('num_beams', 2), 3)
            kwargs['repetition_penalty'] = 1.0
            kwargs['no_repeat_ngram_size'] = 0
            kwargs['temperature'] = 1.0
            kwargs['top_k'] = 50
            kwargs['top_p'] = 1.0
        return kwargs

    def _batch_translate_nllb(self, texts, src_lang_code, tgt_lang_code, batch_size=32):
        if not self._load_nllb():
            return texts
        torch, was_retried = self._import_torch_with_retry("NLLB")
        if torch is None:
            return texts

        results = []
        model = self.nllb_model
        tokenizer = self.nllb_tokenizer
        forced_id = self._setup_nllb_language_codes(tokenizer, src_lang_code, tgt_lang_code)
        if forced_id is None:
            return texts

        if was_retried:
            batch_size = 1
            current_beams = 1
        else:
            current_beams = 1 if batch_size == 1 else 2
            if self._device == 'cuda' and batch_size > 4:
                batch_size = 4
        max_input_len = 128

        i = 0
        while i < len(texts):
            batch = texts[i:i+batch_size]
            batch = [t if t.strip() else '.' for t in batch]
            try:
                inputs = tokenizer(batch, return_tensors="pt", padding=True, truncation=True, max_length=max_input_len)
                if self._device == 'cuda':
                    inputs = {k: v.cuda() for k, v in inputs.items()}
                with torch.no_grad():
                    generated = model.generate(
                        **inputs,
                        forced_bos_token_id=forced_id,
                        max_length=256,
                        num_beams=current_beams,
                        repetition_penalty=1.0,
                        no_repeat_ngram_size=0,
                        temperature=1.0,
                        top_k=50,
                        top_p=1.0,
                        do_sample=False,
                    )
                decoded = tokenizer.batch_decode(generated, skip_special_tokens=True)
                results.extend(decoded)
                i += batch_size
            except torch.cuda.OutOfMemoryError:
                torch.cuda.empty_cache()
                if batch_size > 1:
                    batch_size = batch_size // 2
                    self.log(f"  NLLB OOM，缩小 batch_size={batch_size}")
                elif current_beams > 1:
                    current_beams = 1
                    self.log(f"  NLLB OOM，降级 num_beams={current_beams}")
                elif max_input_len > 64:
                    max_input_len = 64
                    self.log(f"  NLLB OOM，缩短输入长度={max_input_len}")
                else:
                    self.log(f"  NLLB OOM，已是最低参数，跳过剩余批次")
                    results.extend(batch)
                    i += batch_size
            except (ImportError, OSError) as e:
                self.log(f"  NLLB 翻译运行时依赖错误: {e}")
                results.extend(batch)
                i += batch_size
            except Exception as e:
                self.log(f"  NLLB 批次翻译错误: {e}")
                results.extend(batch)
                i += batch_size
        return results

    def _batch_translate_multilingual(self, texts, source_lang, target_lang='zh', batch_size=32):
        if not self._load_multilingual():
            return texts
        torch, was_retried = self._import_torch_with_retry("M2M100")
        if torch is None:
            return texts
        if was_retried:
            batch_size = 1
        results = []
        model = self.multilingual_model
        tokenizer = self.multilingual_tokenizer
        tokenizer.src_lang = source_lang
        forced_id = tokenizer.get_lang_id(target_lang)

        if self._device == 'cuda' and batch_size > 16:
            batch_size = 16
        current_beams = 2
        max_input_len = 128

        i = 0
        while i < len(texts):
            batch = texts[i:i+batch_size]
            batch = [t if t.strip() else '.' for t in batch]
            try:
                inputs = tokenizer(batch, return_tensors="pt", padding=True, truncation=True, max_length=max_input_len)
                if self._device == 'cuda':
                    inputs = {k: v.cuda() for k, v in inputs.items()}
                with torch.no_grad():
                    gen_kwargs = self._get_generate_kwargs({
                        'forced_bos_token_id': forced_id,
                        'max_length': 256,
                        'num_beams': current_beams,
                    })
                    generated = model.generate(**inputs, **gen_kwargs)
                decoded = tokenizer.batch_decode(generated, skip_special_tokens=True)
                results.extend(decoded)
                i += batch_size
            except torch.cuda.OutOfMemoryError:
                torch.cuda.empty_cache()
                if batch_size > 2:
                    batch_size = batch_size // 2
                    self.log(f"  M2M100 OOM，缩小 batch_size={batch_size}")
                elif current_beams > 1:
                    current_beams = 1
                    self.log(f"  M2M100 OOM，降级 num_beams={current_beams}")
                elif max_input_len > 64:
                    max_input_len = 64
                    self.log(f"  M2M100 OOM，缩短输入长度={max_input_len}")
                else:
                    self.log(f"  M2M100 OOM，已是最低参数，跳过剩余批次")
                    results.extend(batch)
                    i += batch_size
            except (ImportError, OSError) as e:
                self.log(f"  M2M100 翻译运行时依赖错误: {e}")
                results.extend(batch)
                i += batch_size
            except Exception as e:
                self.log(f"  批次翻译错误: {e}")
                results.extend(batch)
                i += batch_size
        return results

    def _batch_translate_specialized(self, texts, source_lang, batch_size=32):
        loaded = self._load_specialized(source_lang)
        if not loaded:
            if self._has_nllb():
                src_code = self._nllb_lang_code(source_lang)
                self.log(f"opus-mt 不可用，使用 NLLB-200 翻译（{src_code} -> zho_Hans）")
                return self._batch_translate_nllb(texts, src_code, 'zho_Hans', batch_size)
            if self._has_multilingual():
                self.log(f"opus-mt 不可用，使用 M2M100 翻译（{source_lang} -> zh）")
                return self._batch_translate_multilingual(texts, source_lang, 'zh', batch_size)
            self.log(f"opus-mt 与降级模型（NLLB-200 / M2M100）均不可用，返回原文")
            return texts
        torch, was_retried = self._import_torch_with_retry("OPUS-MT")
        if torch is None:
            return texts
        if was_retried:
            batch_size = 1
        tokenizer, model = loaded
        results = []

        current_beams = 1 if batch_size == 1 else 2
        if self._device == 'cuda' and batch_size > 32:
            batch_size = 32
        max_input_len = 128

        i = 0
        while i < len(texts):
            batch = texts[i:i+batch_size]
            batch = [t if t.strip() else '.' for t in batch]
            try:
                inputs = tokenizer(batch, return_tensors="pt", padding=True, truncation=True, max_length=max_input_len)
                if self._device == 'cuda':
                    inputs = {k: v.cuda() for k, v in inputs.items()}
                with torch.no_grad():
                    gen_kwargs = self._get_generate_kwargs({
                        'max_length': 256,
                        'num_beams': current_beams,
                    })
                    generated = model.generate(**inputs, **gen_kwargs)
                decoded = tokenizer.batch_decode(generated, skip_special_tokens=True)
                results.extend(decoded)
                i += batch_size
            except torch.cuda.OutOfMemoryError:
                torch.cuda.empty_cache()
                if batch_size > 4:
                    batch_size = batch_size // 2
                    self.log(f"  OPUS-MT OOM，缩小 batch_size={batch_size}")
                elif current_beams > 1:
                    current_beams = 1
                    self.log(f"  OPUS-MT OOM，降级 num_beams={current_beams}")
                elif max_input_len > 64:
                    max_input_len = 64
                    self.log(f"  OPUS-MT OOM，缩短输入长度={max_input_len}")
                else:
                    self.log(f"  OPUS-MT OOM，跳过剩余批次")
                    results.extend(batch)
                    i += batch_size
            except (ImportError, OSError) as e:
                self.log(f"  OPUS-MT 翻译运行时依赖错误: {e}")
                results.extend(batch)
                i += batch_size
            except Exception as e:
                self.log(f"  批次翻译错误: {e}")
                results.extend(batch)
                i += batch_size
        return results

    def get_last_error(self):
        """返回最后一次模型加载失败的结构化错误信息，无错误时返回 None

        返回的 dict 包含字段：model, exception_type, exception_summary, fallback_path
        """
        return self._last_error

    def translate_text(self, text, source_lang, target_lang='zh'):
        if not text.strip():
            return text

        if source_lang == 'ja':
            result = self._translate_with_multilingual(text, 'ja', 'zh')
            if result is not None:
                return result
            self.log(f"M2M100 翻译失败，回退到两级翻译 (ja->en->zh)")
            en_text = self._translate_with_specialized(text, 'ja')
            if en_text is None:
                return text
            zh_text = self._translate_with_specialized(en_text, 'en')
            return zh_text if zh_text else text

        if source_lang in SPECIALIZED_MODEL_MAP:
            result = self._translate_with_specialized(text, source_lang)
            if result is not None:
                return result

        result = self._translate_with_multilingual(text, source_lang, target_lang)
        if result is not None:
            return result

        return text


class LocalTranslator(TranslatorDownloadMixin, TranslatorEngineMixin):
    """本地翻译器

    组合 TranslatorDownloadMixin（模型下载/加载）和 TranslatorEngineMixin（翻译引擎）
    提供完整的本地翻译功能。
    """

    def __init__(self, log_callback=None, download_root='mods/translate_models', research_mode=False):
        self.log = log_callback or print
        self.download_root = download_root
        self.specialized_models = {}
        self.multilingual_model = None
        self.multilingual_tokenizer = None
        self.nllb_model = None
        self.nllb_tokenizer = None
        self.research_mode = research_mode
        self._force_cpu = os.environ.get('TRANSFORMERS_FORCE_CPU', '').lower() in ('1', 'true', 'yes')
        self._multilingual_local_path = self._model_local_path(MULTILINGUAL_MODEL)
        self._nllb_local_path = self._model_local_path(NLLB_MODEL)
        self._platform_info = get_platform_info()
        self._device = self._detect_device()
        self._optimal_batch_size = get_optimal_batch_size(self._device)
        self._optimal_beam_size = get_optimal_beam_size(self._device)
        self._optimal_max_length = get_optimal_max_length(self._device)
        self.ja_model = 'nllb200' if self._has_nllb() else 'm2m100'
        self._last_error = None
        os.makedirs(download_root, exist_ok=True)
        if self.research_mode:
            self.log("🔬 翻译科研模式已启用：完整翻译所有内容，无内容限制")
        if self._force_cpu:
            self.log("TRANSFORMERS_FORCE_CPU 环境变量已设置，强制使用 CPU 模式")
        self.log(f"平台信息: {self._platform_info['platform']}, CPU={self._platform_info['cpu_count']}, 内存={self._platform_info['memory_gb']}GB, WSL={self._platform_info['is_wsl']}")
        self.log(f"最优配置: batch_size={self._optimal_batch_size}, beam_size={self._optimal_beam_size}, max_length={self._optimal_max_length}, device={self._device}")
