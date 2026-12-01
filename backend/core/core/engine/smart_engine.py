import os
import sys
import subprocess
import logging

"""
智能引擎调度系统
- GPU 自动检测（NVIDIA/AMD/Intel + 显存大小）
- 引擎注册表（能力矩阵：支持的语言、精度、速度、显存需求）
- 最优方案决策（根据已安装引擎+模型+硬件自动选择）
- 模型显存管理（加载/卸载/懒加载）
"""

SUPPORTED_LANGUAGES = {
    'zh': '中文', 'en': '英语', 'ja': '日语', 'ko': '韩语',
    'vi': '越南语', 'ru': '俄语', 'yue': '粤语', 'fr': '法语',
    'de': '德语', 'es': '西班牙语', 'pt': '葡萄牙语', 'th': '泰语',
    'ar': '阿拉伯语', 'hi': '印地语', 'it': '意大利语', 'tr': '土耳其语',
}

ENGINE_CAPABILITIES = {
    'faster-whisper': {
        'display': 'Faster-Whisper',
        'import_module': 'faster_whisper',
        'type': 'whisper',
        'languages': {'zh', 'en', 'ja', 'ko', 'vi', 'ru', 'yue', 'fr', 'de', 'es', 'pt', 'th', 'ar', 'hi', 'it', 'tr'},
        'models': {
            'tiny':     {'size_mb': 75,   'vram_gb': 0.3,  'cer_zh': 30, 'cer_ja': 25, 'speed': 5, 'label': '⚡⚡⚡⚡⚡ ⭐'},
            'base':     {'size_mb': 150,  'vram_gb': 0.5,  'cer_zh': 28, 'cer_ja': 22, 'speed': 4, 'label': '⚡⚡⚡⚡ ⭐⭐'},
            'small':    {'size_mb': 494,  'vram_gb': 1.2,  'cer_zh': 22, 'cer_ja': 16, 'speed': 3, 'label': '⚡⚡⚡ ⭐⭐⭐'},
            'medium':   {'size_mb': 1500, 'vram_gb': 3.0,  'cer_zh': 18, 'cer_ja': 14, 'speed': 2, 'label': '⚡⚡ ⭐⭐⭐⭐'},
            'large-v3': {'size_mb': 3100, 'vram_gb': 5.0,  'cer_zh': 20, 'cer_ja': 12, 'speed': 1, 'label': '⚡ ⭐⭐⭐⭐⭐'},
        },
        'lang_labels': {k: f'~{v}%' for k, v in {
            'zh': 22, 'en': 5, 'ja': 16, 'ko': 20, 'vi': 25, 'ru': 15, 'yue': 22, 'fr': 12, 'de': 10, 'es': 14, 'pt': 15, 'th': 25, 'ar': 24, 'hi': 28, 'it': 16, 'tr': 22
        }.items()},
    },
    'openai-whisper': {
        'display': 'OpenAI Whisper',
        'import_module': 'whisper',
        'type': 'whisper',
        'languages': {'zh', 'en', 'ja', 'ko', 'vi', 'ru', 'yue', 'fr', 'de', 'es', 'pt', 'th', 'ar', 'hi', 'it', 'tr'},
        'models': {
            'tiny':     {'size_mb': 75,   'vram_gb': 0.6,  'cer_zh': 30, 'cer_ja': 25, 'speed': 2, 'label': '⚡⚡ ⭐'},
            'base':     {'size_mb': 150,  'vram_gb': 0.8,  'cer_zh': 28, 'cer_ja': 22, 'speed': 2, 'label': '⚡⚡ ⭐⭐'},
            'small':    {'size_mb': 494,  'vram_gb': 1.8,  'cer_zh': 22, 'cer_ja': 16, 'speed': 2, 'label': '⚡⚡ ⭐⭐⭐'},
            'medium':   {'size_mb': 1500, 'vram_gb': 4.0,  'cer_zh': 18, 'cer_ja': 14, 'speed': 1, 'label': '⚡ ⭐⭐⭐⭐'},
            'large-v3': {'size_mb': 3100, 'vram_gb': 6.5,  'cer_zh': 20, 'cer_ja': 12, 'speed': 1, 'label': '⚡ ⭐⭐⭐⭐⭐'},
        },
        'lang_labels': {k: f'~{v}%' for k, v in {
            'zh': 22, 'en': 5, 'ja': 16, 'ko': 20, 'vi': 25, 'ru': 15, 'yue': 22, 'fr': 12, 'de': 10
        }.items()},
    },
    'SenseVoice': {
        'display': 'SenseVoice (阿里)',
        'import_module': 'funasr',
        'type': 'sensevoice',
        'languages': {'zh', 'en', 'ja', 'ko', 'yue'},
        'models': {
            'SenseVoiceSmall': {'size_mb': 234, 'vram_gb': 0.8, 'cer_zh': 7.8, 'cer_ja': 10, 'cer_ko': 12, 'speed': 170, 'label': '⚡⚡⚡⚡⚡ ⭐⭐⭐⭐⭐'},
        },
        'lang_labels': {'zh': '~7.8%', 'en': '~5%', 'ja': '~10%', 'ko': '~12%', 'yue': '~8%'},
    },
    'Fun-ASR-Nano': {
        'display': 'Fun-ASR-Nano (阿里)',
        'import_module': 'funasr',
        'type': 'funasr_nano',
        'languages': {'zh', 'en', 'ja', 'ko', 'vi', 'ru', 'yue', 'fr', 'de', 'es', 'pt', 'th', 'ar', 'hi', 'it', 'tr'},
        'models': {
            'Fun-ASR-Nano-2512': {'size_mb': 1600, 'vram_gb': 3.5, 'cer_zh': 8.2, 'cer_ja': 10, 'cer_ko': 12, 'speed': 340, 'label': '⚡⚡⚡⚡⚡ ⭐⭐⭐⭐⭐'},
        },
        'lang_labels': {'zh': '~8.2%', 'en': '~4%', 'ja': '~10%', 'ko': '~12%', 'vi': '~18%', 'ru': '~12%'},
    },
    'Paraformer': {
        'display': 'Paraformer (阿里)',
        'import_module': 'funasr',
        'type': 'paraformer',
        'languages': {'zh', 'en'},
        'models': {
            'paraformer-zh': {'size_mb': 1200, 'vram_gb': 2.5, 'cer_zh': 10.2, 'speed': 120, 'label': '⚡⚡⚡⚡ ⭐⭐⭐⭐'},
        },
        'lang_labels': {'zh': '~10.2%', 'en': '~8%'},
    },
}

TRANSLATION_MODELS = {
    'opus-mt-en-zh': {
        'display': 'OPUS-MT (英→中)',
        'repo': 'Helsinki-NLP/opus-mt-en-zh',
        'type': 'marian',
        'pairs': [('en', 'zh')],
        'size_mb': 300,
        'vram_gb': 0.8,
        'speed': 'fast',
        'quality': '⭐⭐⭐⭐',
    },
    'nllb-200-600M': {
        'display': 'NLLB-200 600M',
        'repo': 'facebook/nllb-200-distilled-600M',
        'type': 'nllb',
        'pairs': '*',
        'size_mb': 1200,
        'vram_gb': 2.5,
        'speed': 'medium',
        'quality': '⭐⭐⭐⭐',
    },
    'm2m100-418M': {
        'display': 'M2M100 418M',
        'repo': 'facebook/m2m100_418M',
        'type': 'm2m100',
        'pairs': '*',
        'size_mb': 1650,
        'vram_gb': 3.2,
        'speed': 'slow',
        'quality': '⭐⭐⭐',
    },
}


class HardwareInfo:
    """GPU 硬件信息自动检测"""

    @staticmethod
    def _detect_cuda(info):
        """通过 PyTorch CUDA 检测 NVIDIA GPU"""
        import torch
        if not torch.cuda.is_available():
            return None
        info['cuda_available'] = True
        info['gpu_type'] = 'nvidia'
        info['gpu_name'] = torch.cuda.get_device_name(0)
        info['cuda_version'] = torch.version.cuda or ''
        try:
            props = torch.cuda.get_device_properties(0)
            info['vram_total_gb'] = props.total_memory / (1024 ** 3)
        except Exception:
            try:
                info['vram_total_gb'] = torch.cuda.mem_get_info()[1] / (1024 ** 3)
            except Exception:
                pass
        try:
            free, total = torch.cuda.mem_get_info()
            info['vram_free_gb'] = free / (1024 ** 3)
            info['vram_total_gb'] = total / (1024 ** 3)
        except Exception:
            pass
        return info

    @staticmethod
    def _detect_directml(info):
        """通过 DirectML 检测 AMD/Intel GPU"""
        try:
            import torch_directml
            if torch_directml.is_available():
                info['gpu_type'] = 'amd_intel'
                info['directml_available'] = True
                info['gpu_name'] = 'AMD/Intel (DirectML)'
                return info
        except Exception:
            pass
        return None

    @staticmethod
    def _detect_nvidia_smi(info):
        """通过 nvidia-smi 命令回退检测 NVIDIA GPU"""
        try:
            result = subprocess.run(
                ['nvidia-smi', '--query-gpu=name,memory.total,memory.free',
                 '--format=csv,noheader,nounits'],
                capture_output=True, text=True, timeout=5)
            if result.returncode == 0:
                parts = result.stdout.strip().split(',')
                info['gpu_type'] = 'nvidia'
                info['gpu_name'] = parts[0].strip()
                info['vram_total_gb'] = float(parts[1].strip()) / 1024
                info['vram_free_gb'] = float(parts[2].strip()) / 1024
                return info
        except Exception:
            pass
        return None

    @staticmethod
    def detect():
        info = {
            'gpu_type': 'none',
            'gpu_name': '',
            'vram_total_gb': 0.0,
            'vram_free_gb': 0.0,
            'cuda_available': False,
            'cuda_version': '',
            'directml_available': False,
        }
        result = HardwareInfo._detect_cuda(info)
        if result:
            return result
        result = HardwareInfo._detect_directml(info)
        if result:
            return result
        result = HardwareInfo._detect_nvidia_smi(info)
        if result:
            return result
        return info


class SmartEngine:
    """
    智能引擎调度器
    
    决策层级：
    1. 硬件层: GPU类型/显存
    2. 安装层: 哪些引擎已安装 pip + 哪些模型已下载
    3. 语言层: 各引擎对当前语言的支持度/精度
    4. 策略层: 综合打分，输出最优方案
    """

    def __init__(self, log_callback=None, download_root='mods/whisper_models'):
        self.log = log_callback or print
        self.download_root = download_root
        self.hw = HardwareInfo.detect()
        self._asr_loaded = {}
        self._trans_loaded = {}

    def get_hardware_report(self):
        hw = self.hw
        lines = ['── 硬件检测 ──']
        if hw['gpu_type'] == 'nvidia':
            lines.append(f'  GPU: {hw["gpu_name"]}')
            lines.append(f'  显存: {hw["vram_total_gb"]:.1f}GB (空闲: {hw["vram_free_gb"]:.1f}GB)')
            lines.append(f'  CUDA: {hw["cuda_version"]}')
        elif hw['gpu_type'] == 'amd_intel':
            lines.append(f'  GPU: {hw["gpu_name"]}')
        else:
            lines.append('  GPU: 无 (仅CPU模式)')
        lines.append(f'  决策: {"GPU优先" if hw["gpu_type"] != "none" else "CPU模式"}')
        return '\n'.join(lines)

    def get_installed_engines(self):
        registered = []
        for eng_id, cap in ENGINE_CAPABILITIES.items():
            mod = cap.get('import_module', '')
            if not mod:
                continue
            try:
                __import__(mod)
                registered.append(eng_id)
                self.log(f"  ✅ {eng_id}: {cap.get('display', eng_id)}")
            except (ImportError, ValueError) as e:
                self.log(f"  ❌ {eng_id}: {cap.get('display', eng_id)} - 未安装 ({str(e)[:50]})")
        if not registered:
            self.log("  ⚠️ 未检测到任何语音识别引擎，请安装 faster-whisper 或 openai-whisper")
        return registered

    def get_downloaded_models(self, engine_id):
        models = []
        base = self.download_root
        if not os.path.isdir(base):
            return []

        for folder in os.listdir(base):
            full = os.path.join(base, folder)
            if not os.path.isdir(full):
                continue

            if engine_id == 'SenseVoice':
                if folder.startswith('SenseVoice') or folder.startswith('FunAudioLLM'):
                    if any(os.path.exists(os.path.join(full, f)) for f in ['model.onnx', 'config.json', 'model.pt', 'tokenizer.json']):
                        models.append('SenseVoiceSmall')
            elif engine_id == 'Fun-ASR-Nano':
                if 'Fun-ASR-Nano' in folder or 'FunAudioLLM/Fun-ASR' in folder:
                    if os.path.exists(os.path.join(full, 'config.json')):
                        models.append('Fun-ASR-Nano-2512')
            elif engine_id == 'Paraformer':
                if 'paraformer' in folder.lower() or 'speech_paraformer' in folder.lower():
                    if os.path.exists(os.path.join(full, 'config.json')):
                        models.append('paraformer-zh')
            else:
                prefix = engine_id + '-'
                if folder.startswith(prefix):
                    size = folder[len(prefix):]
                    if size in (ENGINE_CAPABILITIES.get(engine_id, {}).get('models', {})):
                        has_model = any(os.path.exists(os.path.join(full, f))
                                        for f in ['model.bin', 'config.json', 'model.pt', 'model.safetensors', 'pytorch_model.bin'])
                        if has_model:
                            models.append(size)
        return sorted(models)

    def _score_asr_engine(self, engine_id, lang, model_size, installed_engines, hw):
        """对某个引擎+模型的组合打分（越低越好=越适合）"""
        cap = ENGINE_CAPABILITIES.get(engine_id)
        if not cap:
            return 999
        if lang not in cap['languages']:
            return 999

        model_info = cap['models'].get(model_size, {})
        if not model_info:
            return 999

        score = 0

        cer = model_info.get(f'cer_{lang}', model_info.get('cer_zh', 25))
        score += cer * 10

        speed = model_info.get('speed', 1)
        score -= speed * 0.5

        if hw['gpu_type'] == 'none':
            is_sensevoice = engine_id == 'SenseVoice'
            is_paraformer = engine_id == 'Paraformer'
            is_cpu_efficient = is_sensevoice or is_paraformer
            if not is_cpu_efficient:
                score += 200

        vram = model_info.get('vram_gb', 10)
        if hw['gpu_type'] == 'none':
            if engine_id in ('SenseVoice', 'Paraformer'):
                score -= 50
            else:
                score += 100

        if hw['vram_total_gb'] > 0 and vram > hw['vram_free_gb'] * 0.8:
            score += 90

        if engine_id in ('SenseVoice', 'Fun-ASR-Nano'):
            score -= 80

        if lang == 'zh' and engine_id in ('SenseVoice', 'Fun-ASR-Nano'):
            score -= 100

        return score

    def _collect_available_models(self, installed):
        """收集已安装引擎的已下载模型列表"""
        available_models = {}
        for eng in installed:
            models = self.get_downloaded_models(eng)
            if models:
                available_models[eng] = models
        return available_models

    def _build_all_options(self, languages_hint, installed, available_models, hw):
        """为所有引擎/语言/模型组合打分排序"""
        all_options = []
        for lang in languages_hint:
            for eng in installed:
                for model_size in available_models.get(eng, []):
                    if lang in ENGINE_CAPABILITIES[eng]['languages']:
                        score = self._score_asr_engine(eng, lang, model_size, installed, hw)
                        all_options.append({
                            'engine': eng, 'model': model_size, 'lang': lang,
                            'score': score,
                            'cer': ENGINE_CAPABILITIES[eng]['models'][model_size].get(
                                f'cer_{lang}', ENGINE_CAPABILITIES[eng]['models'][model_size].get('cer_zh', 25)),
                            'vram_gb': ENGINE_CAPABILITIES[eng]['models'][model_size].get('vram_gb', 0),
                        })
        all_options.sort(key=lambda x: x['score'])
        return all_options

    def _build_decision_plan(self, all_options, available_models, device, compute_type):
        """从排序后的选项中选择最优方案"""
        plan = {'decision': None, 'alternatives': []}
        if not available_models:
            plan['decision'] = {
                'engine_id': None, 'model_size': None,
                'device': device, 'compute_type': compute_type,
                'reason': '⚠️ 没有检测到已下载的语音识别模型，请先在后台管理下载模型',
            }
            return plan
        if not all_options:
            plan['decision'] = {
                'engine_id': list(available_models.keys())[0],
                'model_size': list(available_models.values())[0][0],
                'device': device, 'compute_type': compute_type,
                'reason': '使用第一个可用模型',
            }
            return plan
        best = all_options[0]
        plan['decision'] = {
            'engine_id': best['engine'],
            'model_size': best['model'],
            'device': device,
            'compute_type': compute_type,
            'reason': f"{ENGINE_CAPABILITIES[best['engine']]['display']} {best['model']} — "
                      f"{ENGINE_CAPABILITIES[best['engine']]['lang_labels'].get(best['lang'], '?')} CER, "
                      f"{best['vram_gb']:.1f}GB 显存",
        }
        plan['alternatives'] = all_options[1:6] if len(all_options) > 1 else []
        return plan

    def plan(self, languages_hint=None, prefer_user_config=True):
        """
        生成最优执行计划
        返回: {
            'decision': {engine_id, model_size, device, compute_type, reason},
            'hardware': {...},
            'installed_engines': [...],
            'available_models': {engine: [models]},
            'all_options': [...]
        }
        """
        hw = self.hw
        installed = self.get_installed_engines()
        if not languages_hint:
            languages_hint = set(SUPPORTED_LANGUAGES.keys())

        available_models = self._collect_available_models(installed)
        device = 'cuda' if hw['cuda_available'] else ('directml' if hw['directml_available'] else 'cpu')
        compute_type = 'float16' if hw['cuda_available'] else 'int8'
        all_options = self._build_all_options(languages_hint, installed, available_models, hw)
        decision = self._build_decision_plan(all_options, available_models, device, compute_type)

        return {
            **decision,
            'hardware': hw,
            'installed_engines': installed,
            'available_models': available_models,
            'device': device,
            'compute_type': compute_type,
            'all_options': all_options[:10],
        }

    def get_translation_strategy(self, source_lang):
        """返回最优翻译模型选择"""
        inst_map = {
            'en': 'opus-mt-en-zh',
        }
        if source_lang in inst_map:
            return {'model': inst_map[source_lang], 'type': 'marian'}

        trans_dir = 'mods/translate_models'
        nllb_path = os.path.join(trans_dir, 'facebook_nllb-200-distilled-600M')
        if os.path.exists(os.path.join(nllb_path, 'config.json')):
            return {'model': 'nllb-200-600M', 'type': 'nllb'}

        m2m_path = os.path.join(trans_dir, 'facebook_m2m100_418M')
        if os.path.exists(os.path.join(m2m_path, 'config.json')):
            return {'model': 'm2m100-418M', 'type': 'm2m100'}

        return {'model': 'nllb-200-600M', 'type': 'nllb'}

    def get_status_report(self):
        """完整状态报告"""
        hw = self.hw
        installed = self.get_installed_engines()
        lines = [self.get_hardware_report(), '', '── 已安装引擎 ──']
        if installed:
            for eng in installed:
                cap = ENGINE_CAPABILITIES[eng]
                models = self.get_downloaded_models(eng)
                lines.append(f'  ✅ {cap["display"]}')
                if models:
                    for m in models:
                        info = cap['models'].get(m, {})
                        lines.append(f'     📦 {m} ({info.get("label", "?")})')
                else:
                    lines.append(f'     ⚠️ 无已下载模型')
        else:
            lines.append('  ❌ 无已安装引擎')
        return '\n'.join(lines)

    def unload_asr_model(self):
        """卸载 ASR 模型回收显存"""
        for key in list(self._asr_loaded.keys()):
            del self._asr_loaded[key]
        import gc
        gc.collect()
        try:
            import torch
            torch.cuda.empty_cache()
        except Exception:
            pass

    def unload_translation_model(self):
        """卸载翻译模型"""
        for key in list(self._trans_loaded.keys()):
            del self._trans_loaded[key]
        import gc
        gc.collect()
        try:
            import torch
            torch.cuda.empty_cache()
        except Exception:
            pass
