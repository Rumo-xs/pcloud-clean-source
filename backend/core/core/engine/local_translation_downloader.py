"""翻译模型下载与加载逻辑 - 路径管理、文件校验、模型下载、模型加载"""
import os
import sys
import subprocess
import logging
from huggingface_hub import snapshot_download, HfApi

logger = logging.getLogger(__name__)
from huggingface_hub.utils import RepositoryNotFoundError
from src.core.engine.engine_downloader import MIRROR_DICT, MIRROR_CHOICES


SPECIALIZED_MODEL_MAP = {
    "en": "Helsinki-NLP/opus-mt-en-zh",
}

MULTILINGUAL_MODEL = "facebook/m2m100_418M"
NLLB_MODEL = "facebook/nllb-200-distilled-600M"


class TranslatorDownloadMixin:
    """翻译模型下载与加载 Mixin

    提供模型路径管理、文件校验、模型下载、模型加载（NLLB / M2M100 / OPUS-MT）功能。
    依赖组合类提供:
    - self.log, self.download_root, self.research_mode
    - self._force_cpu, self._multilingual_local_path, self._nllb_local_path
    - self._device, self._last_error
    - self.specialized_models, self.multilingual_model, self.multilingual_tokenizer
    - self.nllb_model, self.nllb_tokenizer
    """

    def _get_model_name(self, source_lang):
        return SPECIALIZED_MODEL_MAP.get(source_lang)

    def _model_local_path(self, model_name):
        return os.path.join(self.download_root, model_name.replace('/', '_'))

    def _check_model_files(self, path):
        return os.path.exists(os.path.join(path, "config.json")) and \
               (os.path.exists(os.path.join(path, "pytorch_model.bin")) or
                os.path.exists(os.path.join(path, "model.safetensors")) or
                os.path.isfile(os.path.join(path, "pytorch_model.bin")))

    def _find_model_weights(self, path):
        for name in ['pytorch_model.bin', 'model.safetensors', 'model.bin', 'consolidated.pth']:
            if os.path.exists(os.path.join(path, name)):
                return True
        return False

    def is_model_downloaded(self, source_lang):
        if source_lang == 'ja':
            return self._check_model_files(self._multilingual_local_path)
        model_name = self._get_model_name(source_lang)
        if not model_name:
            return False
        path = self._model_local_path(model_name)
        return self._check_model_files(path)

    def _has_nllb(self):
        path = self._nllb_local_path
        if not os.path.exists(path):
            return False
        config_ok = os.path.exists(os.path.join(path, 'config.json'))
        weights = self._find_model_weights(path)
        return config_ok and weights

    def _has_multilingual(self):
        path = self._multilingual_local_path
        if not os.path.exists(path):
            return False
        config_ok = os.path.exists(os.path.join(path, 'config.json'))
        weights = self._find_model_weights(path)
        return config_ok and weights

    def download_model(self, source_lang, source='auto', token=None, proxy=None, model_key=None):
        if source_lang == 'ja':
            if model_key == 'nllb200':
                target_dir = self._nllb_local_path
                if self._check_model_files(target_dir):
                    self.log(f"NLLB-200 模型 {NLLB_MODEL} 已可用")
                    return True
                repo_id = NLLB_MODEL
            else:
                target_dir = self._multilingual_local_path
                if self._check_model_files(target_dir):
                    self.log(f"多语言模型 {MULTILINGUAL_MODEL} 已可用")
                    return True
                repo_id = MULTILINGUAL_MODEL
        else:
            model_name = self._get_model_name(source_lang)
            if not model_name:
                self.log(f"不支持的语言或模型不存在: {source_lang}")
                return False
            target_dir = self._model_local_path(model_name)
            if self._check_model_files(target_dir):
                self.log(f"翻译模型 {model_name} 已可用")
                return True
            repo_id = model_name

        mirrors = [
            "https://huggingface.co",
            "https://hf-mirror.com",
            "https://hf.xeduapi.com",
            "https://hf-api.mirror.ink",
            "https://hf.lixk.com",
            "https://huggingface-mirror.com"
        ]
        if source != 'auto':
            mirrors = [source]

        for mirror in mirrors:
            friendly = MIRROR_DICT.get(mirror, mirror)
            self.log(f"🔄 尝试镜像: {friendly}")
            try:
                snapshot_download(
                    repo_id,
                    local_dir=target_dir,
                    endpoint=mirror,
                    token=token if token else None,
                    local_files_only=False,
                    proxies=proxy,
                    etag_timeout=30
                )
                self.log(f"✅ 下载成功: {repo_id}")
                return True
            except RepositoryNotFoundError:
                self.log(f"❌ 模型 {repo_id} 在 {friendly} 上不存在（404），跳过")
                break
            except Exception as e:
                err_msg = str(e)
                if '401' in err_msg or 'Unauthorized' in err_msg:
                    self.log(f"❌ {friendly} 需要认证，尝试下一个镜像...")
                elif 'ConnectError' in err_msg or 'ConnectTimeout' in err_msg or 'getaddrinfo' in err_msg:
                    self.log(f"❌ {friendly} 网络不可达，尝试下一个镜像...")
                else:
                    self.log(f"❌ {friendly} 失败: {err_msg[:150]}")
                continue

        self.log(f"⚠️ 模型 {repo_id} 下载失败。")
        return False

    def _load_multilingual(self):
        if self.multilingual_model is not None:
            return True
        path = self._multilingual_local_path
        if not os.path.exists(path):
            self.log(f"多语言模型 {MULTILINGUAL_MODEL} 未下载")
            self._last_error = {
                'model': 'm2m100',
                'exception_type': 'FileNotFoundError',
                'exception_summary': f"模型路径不存在: {path}",
                'fallback_path': '无可用降级路径'
            }
            return False
        try:
            from transformers import M2M100ForConditionalGeneration, M2M100Tokenizer
            self.multilingual_tokenizer = M2M100Tokenizer.from_pretrained(path, local_files_only=True)
            if os.path.exists(os.path.join(path, "model.safetensors")):
                try:
                    self.multilingual_model = M2M100ForConditionalGeneration.from_pretrained(path, local_files_only=True, use_safetensors=True)
                except Exception:
                    logger.warning("使用 safetensors 加载多语言模型失败，尝试 bin 格式")
            if self.multilingual_model is None:
                self.multilingual_model = M2M100ForConditionalGeneration.from_pretrained(path, local_files_only=True)
            if self._device == 'cuda':
                self.multilingual_model = self.multilingual_model.cuda()
            self.log(f"多语言模型加载成功: {MULTILINGUAL_MODEL} (设备: {self._device})")
            self._last_error = None
            return True
        except (ImportError, OSError, RuntimeError) as e:
            err_summary = str(e)[:200]
            self.log(f"加载多语言模型失败（{type(e).__name__}），尝试设置环境变量后重试: {err_summary}")
            os.environ['CUDA_VISIBLE_DEVICES'] = ""
            os.environ['TRANSFORMERS_FORCE_CPU'] = "1"
            try:
                from transformers import M2M100ForConditionalGeneration, M2M100Tokenizer
                self.multilingual_tokenizer = M2M100Tokenizer.from_pretrained(path, local_files_only=True)
                self.multilingual_model = M2M100ForConditionalGeneration.from_pretrained(path, local_files_only=True)
                self.log(f"多语言模型加载成功（重试，强制 CPU）")
                self._last_error = None
                return True
            except (ImportError, OSError, RuntimeError) as e2:
                err_summary2 = str(e2)[:200]
                self.log(f"加载多语言模型失败 (异常类型={type(e2).__name__}): {err_summary2}")
                self._last_error = {
                    'model': 'm2m100',
                    'exception_type': type(e2).__name__,
                    'exception_summary': err_summary2,
                    'fallback_path': '无可用降级路径'
                }
                return False
        except Exception as e:
            err_summary = str(e)[:200]
            self.log(f"加载多语言模型失败 (异常类型={type(e).__name__}): {err_summary}")
            self._last_error = {
                'model': 'm2m100',
                'exception_type': type(e).__name__,
                'exception_summary': err_summary,
                'fallback_path': '无可用降级路径'
            }
            return False

    def _load_nllb(self):
        if self.nllb_model is not None:
            return True
        path = self._nllb_local_path
        if not os.path.exists(path):
            self._last_error = {
                'model': 'nllb-200',
                'exception_type': 'FileNotFoundError',
                'exception_summary': f"模型路径不存在: {path}",
                'fallback_path': 'NLLB-200 → M2M100'
            }
            return False
        try:
            from transformers import AutoModelForSeq2SeqLM, AutoTokenizer
            self.nllb_tokenizer = AutoTokenizer.from_pretrained(path, local_files_only=True)
            self.nllb_model = AutoModelForSeq2SeqLM.from_pretrained(path, local_files_only=True)
            if self._device == 'cuda':
                self.nllb_model = self.nllb_model.cuda()
            self.log(f"NLLB-200 模型加载成功 (设备: {self._device})")
            self._last_error = None
            return True
        except (ImportError, OSError, RuntimeError) as e:
            err_summary = str(e)[:200]
            self.log(f"加载 NLLB-200 失败（{type(e).__name__}），尝试设置环境变量后重试: {err_summary}")
            os.environ['CUDA_VISIBLE_DEVICES'] = ""
            os.environ['TRANSFORMERS_FORCE_CPU'] = "1"
            try:
                from transformers import AutoModelForSeq2SeqLM, AutoTokenizer
                self.nllb_tokenizer = AutoTokenizer.from_pretrained(path, local_files_only=True)
                self.nllb_model = AutoModelForSeq2SeqLM.from_pretrained(path, local_files_only=True)
                self.log(f"NLLB-200 模型加载成功（重试，强制 CPU）")
                self._last_error = None
                return True
            except (ImportError, OSError, RuntimeError) as e2:
                err_summary2 = str(e2)[:200]
                self.log(f"加载 NLLB-200 失败 (异常类型={type(e2).__name__}): {err_summary2}")
                self._last_error = {
                    'model': 'nllb-200',
                    'exception_type': type(e2).__name__,
                    'exception_summary': err_summary2,
                    'fallback_path': 'NLLB-200 → M2M100'
                }
                return False
        except Exception as e:
            err_summary = str(e)[:200]
            self.log(f"加载 NLLB-200 失败 (异常类型={type(e).__name__}): {err_summary}")
            self._last_error = {
                'model': 'nllb-200',
                'exception_type': type(e).__name__,
                'exception_summary': err_summary,
                'fallback_path': 'NLLB-200 → M2M100'
            }
            return False

    def _load_specialized(self, source_lang):
        model_name = self._get_model_name(source_lang)
        if not model_name:
            return None
        path = self._model_local_path(model_name)
        if not os.path.exists(path):
            self.log(f"翻译模型 {model_name} 未下载")
            self._last_error = {
                'model': model_name,
                'exception_type': 'FileNotFoundError',
                'exception_summary': f"模型路径不存在: {path}",
                'fallback_path': 'opus-mt → NLLB-200 / M2M100'
            }
            return None
        if source_lang not in self.specialized_models:
            try:
                from transformers import MarianMTModel, MarianTokenizer
                tokenizer = MarianTokenizer.from_pretrained(path, local_files_only=True)
                model = None
                if os.path.exists(os.path.join(path, "model.safetensors")):
                    try:
                        model = MarianMTModel.from_pretrained(path, local_files_only=True, use_safetensors=True)
                    except Exception:
                        logger.warning("使用 safetensors 加载专有模型失败，尝试 bin 格式")
                if model is None:
                    model = MarianMTModel.from_pretrained(path, local_files_only=True)
                if self._device == 'cuda':
                    model = model.cuda()
                self.specialized_models[source_lang] = (tokenizer, model)
                self.log(f"专有模型加载成功: {model_name} (设备: {self._device})")
                self._last_error = None
            except (ImportError, OSError, RuntimeError) as e:
                err_summary = str(e)[:200]
                self.log(f"opus-mt 加载失败（{type(e).__name__}），尝试设置环境变量后重试: {err_summary}")
                os.environ['CUDA_VISIBLE_DEVICES'] = ""
                os.environ['TRANSFORMERS_FORCE_CPU'] = "1"
                try:
                    from transformers import MarianMTModel, MarianTokenizer
                    tokenizer = MarianTokenizer.from_pretrained(path, local_files_only=True)
                    model = MarianMTModel.from_pretrained(path, local_files_only=True)
                    self.specialized_models[source_lang] = (tokenizer, model)
                    self.log(f"专有模型加载成功（重试，强制 CPU）: {model_name}")
                    self._last_error = None
                except (ImportError, OSError, RuntimeError) as e2:
                    err_summary2 = str(e2)[:200]
                    if self._has_nllb():
                        fallback_path = 'opus-mt → NLLB-200'
                    elif self._has_multilingual():
                        fallback_path = 'opus-mt → M2M100'
                    else:
                        fallback_path = 'opus-mt → 无可用降级模型'
                    self.log(f"opus-mt 加载失败（模型={model_name}, 异常类型={type(e2).__name__}, 降级路径={fallback_path}）: {err_summary2}")
                    self._last_error = {
                        'model': model_name,
                        'exception_type': type(e2).__name__,
                        'exception_summary': err_summary2,
                        'fallback_path': fallback_path
                    }
                    if self._has_nllb():
                        self.log(f"opus-mt 加载失败（{type(e2).__name__}），降级到 NLLB-200")
                        self._load_nllb()
                    elif self._has_multilingual():
                        self.log(f"opus-mt 加载失败（{type(e2).__name__}），降级到 M2M100")
                        self._load_multilingual()
                    else:
                        self.log(f"opus-mt 加载失败且无 NLLB-200 / M2M100 可用，翻译将回退到原文")
                    return None
            except Exception as e:
                err_summary = str(e)[:200]
                self.log(f"加载模型失败 (异常类型={type(e).__name__}): {err_summary}")
                self._last_error = {
                    'model': model_name,
                    'exception_type': type(e).__name__,
                    'exception_summary': err_summary,
                    'fallback_path': 'opus-mt → NLLB-200 / M2M100'
                }
                return None
        return self.specialized_models[source_lang]

    def install_dependencies(self):
        self.log("正在安装依赖 (transformers, sentencepiece, safetensors) ...")
        cmds = [
            [sys.executable, "-m", "pip", "install", "transformers", "sentencepiece", "safetensors", "-q"]
        ]
        for cmd in cmds:
            try:
                subprocess.check_call(cmd)
                self.log("依赖安装成功")
            except Exception as e:
                self.log(f"安装失败: {e}")
        self.log("依赖安装完成！")
