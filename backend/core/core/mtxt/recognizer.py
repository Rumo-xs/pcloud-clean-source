"""语音识别器抽象模块。

单一职责：音频文件 -> 带时间戳的句子列表。
不做切分（长音频由调用方先 VAD 切分），不做格式打包。

引擎优先级：本地 FunASR -> 本地 faster-whisper -> 云 API（回退）。
模型懒加载：仅在首次 recognize() 时加载，避免启动卡顿。
时间戳单位统一为毫秒。

v2 新增：recognize() 支持 language 参数，用于指定识别语言。
- FunASR: 主要支持中文，language 参数忽略（仅记录）
- Whisper: language 直接传入 transcribe()，支持 zh/ja/en/ko 等
- 'auto' 语言让 Whisper 自动检测

v3 新增：recognize() 支持 hotword 参数，用于注入 FunASR 热词。
- FunASR: hotword 传入 generate()，提升指定词的识别权重
- Whisper/CloudApi: hotword 参数忽略（不支持）
"""
from __future__ import annotations

import os
import logging
import subprocess
import tempfile
import threading
from dataclasses import dataclass

from src.base.paths import MODS_DIR, BIN_DIR

_log = logging.getLogger('mtxt_recognizer')


@dataclass
class RecognizedSentence:
    """识别出的句子。时间戳单位为毫秒。"""
    text: str
    start_ms: int
    end_ms: int


# === 模型目录常量 ===
FUNASR_MODEL_DIR = os.path.join(MODS_DIR, 'funasr_models', 'Fun-ASR-Nano')
WHISPER_MODEL_ROOT = os.path.join(MODS_DIR, 'whisper_models')
# 按质量从高到低尝试，auto 模式下选首个可用
WHISPER_MODEL_SIZES = ('medium', 'small', 'tiny')


def _whisper_model_dir(model_size: str) -> str:
    return os.path.join(WHISPER_MODEL_ROOT, f'faster-whisper-{model_size}')


def _funasr_available() -> bool:
    return os.path.isdir(FUNASR_MODEL_DIR)


def _whisper_available_size() -> str | None:
    """返回首个可用的 whisper 模型规格，按质量从高到低。"""
    for size in WHISPER_MODEL_SIZES:
        if os.path.isdir(_whisper_model_dir(size)):
            return size
    return None


class BaseRecognizer:
    """识别器基类。子类实现 recognize()。"""
    name: str = 'base'

    def recognize(self, audio_path: str, language: str = 'auto',
                  hotword: str = '') -> list[RecognizedSentence]:
        raise NotImplementedError


class FunasrRecognizer(BaseRecognizer):
    """本地 FunASR 识别器（优先）。

    用 funasr.AutoModel 加载 Fun-ASR-Nano 模型。
    模型路径：mods/funasr_models/Fun-ASR-Nano
    主要支持中文识别，language 参数忽略。
    """
    name = 'funasr'

    def __init__(self, config: dict | None = None):
        self._config = config or {}
        self._model = None
        self._lock = threading.Lock()

    def _load_model(self):
        from funasr import AutoModel
        device = self._config.get('device', 'cpu')
        # FunASR 1.x：AutoModel 为普通类，直接构造，model 参数指向本地路径或 hub alias
        kwargs: dict = {
            'model': FUNASR_MODEL_DIR,
            'device': device,
        }
        # 可选：长音频自动 VAD 切分（避免外部 VAD 重复）
        # 本模块调用方已做 VAD 切分，这里不启用 vad_model，保持职责单一
        # model_revision 仅在显式指定时传入（hub 模型才需要）
        model_revision = self._config.get('model_revision')
        if model_revision:
            kwargs['model_revision'] = model_revision
        # disable_update：避免每次加载都尝试联网检查更新，加速启动
        kwargs['disable_update'] = self._config.get('disable_update', True)
        # hub_kwargs：本地路径不走 hub 下载
        try:
            self._model = AutoModel(**kwargs)
        except TypeError:
            # 兼容极旧版本：disable_update 不被接受时回退
            kwargs.pop('disable_update', None)
            self._model = AutoModel(**kwargs)

    def _ensure_wav(self, audio_path: str) -> str:
        """把音频转为 16kHz 单声道 wav 临时文件，供 FunASR 加载。

        FunASR 内部加载链：torchaudio.load -> soundfile.read -> 系统 ffmpeg。
        - torchaudio/soundfile 不支持 m4a/mp3 容器
        - 系统 PATH 的精简版 ffmpeg 不支持 s16le 管道输出，导致加载失败
        - 项目自带的 ffmpeg（external/bin/ffmpeg.exe）编译时启用了完整 muxer
        若输入已是 wav 则直接返回原路径，避免无谓转码。
        """
        ext = os.path.splitext(audio_path)[1].lower()
        if ext == '.wav':
            return audio_path

        ffmpeg = os.path.join(BIN_DIR, 'ffmpeg.exe')
        if not os.path.isfile(ffmpeg):
            raise RuntimeError(f'项目 ffmpeg 未找到: {ffmpeg}')

        fd, wav_path = tempfile.mkstemp(suffix='.wav', prefix='funasr_in_')
        os.close(fd)
        try:
            subprocess.run(
                [ffmpeg, '-y', '-i', audio_path,
                 '-ac', '1', '-ar', '16000',
                 '-acodec', 'pcm_s16le',
                 '-f', 'wav', wav_path],
                capture_output=True, timeout=120,
            )
            if not os.path.isfile(wav_path) or os.path.getsize(wav_path) == 0:
                raise RuntimeError(f'ffmpeg 转 wav 失败: {audio_path}')
            return wav_path
        except Exception:
            try:
                os.remove(wav_path)
            except OSError:
                pass
            raise

    def recognize(self, audio_path: str, language: str = 'auto',
                  hotword: str = '') -> list[RecognizedSentence]:
        if not os.path.isfile(audio_path):
            raise FileNotFoundError(f'音频文件不存在: {audio_path}')

        # 双重检查 + 锁，避免并发重复加载模型
        if self._model is None:
            with self._lock:
                if self._model is None:
                    self._load_model()

        # FunASR 内部 torchaudio/soundfile 不支持 m4a/mp3 容器，
        # 其回退路径调用系统 PATH 的 ffmpeg，但精简版 ffmpeg 不支持 s16le 管道输出
        # 这里用项目自带的完整 ffmpeg 预转为 wav（16kHz 单声道）再喂入
        wav_path = self._ensure_wav(audio_path)

        # FunASR 主要支持中文，language 参数忽略（记录日志即可）
        # batch_size_s: 单批最大音频时长(秒)；长片段应由调用方先 VAD 切分
        # hotword: 空格分隔的热词字符串，提升指定词的识别权重
        generate_kwargs: dict = {'input': wav_path, 'batch_size_s': 300}
        if hotword:
            generate_kwargs['hotword'] = hotword
            _log.debug('FunASR 注入热词: %d 个, 文件=%s',
                       len(hotword.split()), os.path.basename(audio_path))
        try:
            result = self._model.generate(**generate_kwargs)
        except RuntimeError as e:
            msg = str(e)
            # FunASR 1.3.14 bug：加载失败时 data_src 未定义会抛 UnboundLocalError
            if 'data_src' in msg:
                _log.error('FunASR 加载音频失败（%s），原始错误: %s', audio_path, msg)
                raise RuntimeError(
                    f'FunASR 无法加载音频文件，可能为格式不支持或片段过长。'
                    f'文件: {os.path.basename(audio_path)}'
                ) from e
            # CPU OOM（自注意力矩阵随序列长度平方增长）
            if 'not enough memory' in msg.lower():
                _log.error('FunASR 内存不足（%s），片段过长。原始错误: %s', audio_path, msg)
                raise RuntimeError(
                    f'FunASR 识别失败：音频片段过长导致内存不足。'
                    f'请减小 VAD 切分时长。文件: {os.path.basename(audio_path)}'
                ) from e
            raise
        finally:
            # 清理临时 wav（仅清理本方法创建的）
            if wav_path != audio_path:
                try:
                    os.remove(wav_path)
                except OSError:
                    pass

        sentences: list[RecognizedSentence] = []
        if not result:
            return sentences

        # FunASR 返回结构（Fun-ASR-Nano v1.3.14）：
        # result[0] = {
        #   'text': '整段文本',
        #   'timestamps': [{'token': '字', 'start_time': 秒, 'end_time': 秒}, ...],
        #   'ctc_text': ..., 'ctc_timestamps': ...
        # }
        # 旧版 Paraformer 返回 {'value': [{text, start, end}, ...]}，需兼容
        first = result[0]
        if not isinstance(first, dict):
            return sentences

        # 路径 A：旧版 value 字段（句级片段列表）
        items = first.get('value')
        if items and isinstance(items, list):
            for item in items:
                text = (item.get('text') or '').strip()
                if not text:
                    continue
                sentences.append(RecognizedSentence(
                    text=text,
                    start_ms=int(item.get('start', 0)),
                    end_ms=int(item.get('end', 0)),
                ))
            return sentences

        # 路径 B：新版 Fun-ASR-Nano（整段 text + 字级 timestamps）
        full_text = (first.get('text') or '').strip()
        timestamps = first.get('timestamps') or []
        if not full_text or not timestamps:
            # 兜底：仅整段文本，无时间戳
            if full_text:
                sentences.append(RecognizedSentence(text=full_text, start_ms=0, end_ms=0))
            return sentences

        # 按标点切句：。！？!?
        import re
        # 把字级时间戳合并为文本，按标点断句
        # 每个 timestamp 是一个字（token），start_time/end_time 单位为秒
        cur_text = ''
        cur_start_s = None
        for ts in timestamps:
            tok = ts.get('token', '')
            t_start = float(ts.get('start_time', 0))
            t_end = float(ts.get('end_time', t_start))
            if cur_start_s is None:
                cur_start_s = t_start
            cur_text += tok
            # 句末标点断句
            if tok and re.match(r'[。！？!?…\n]', tok):
                cur_text = cur_text.strip()
                if cur_text:
                    sentences.append(RecognizedSentence(
                        text=cur_text,
                        start_ms=int(round(cur_start_s * 1000)),
                        end_ms=int(round(t_end * 1000)),
                    ))
                cur_text = ''
                cur_start_s = None
        # 收尾：剩余未断句的文本
        if cur_text.strip():
            end_s = float(timestamps[-1].get('end_time', 0)) if timestamps else 0
            start_s = cur_start_s if cur_start_s is not None else 0
            sentences.append(RecognizedSentence(
                text=cur_text.strip(),
                start_ms=int(round(start_s * 1000)),
                end_ms=int(round(end_s * 1000)),
            ))
        return sentences


class WhisperRecognizer(BaseRecognizer):
    """本地 faster-whisper 识别器（回退）。

    模型路径：mods/whisper_models/faster-whisper-{tiny,small,medium}
    默认按质量从高到低选择首个可用模型，可通过 config['model_size'] 指定。
    支持多语言：recognize() 的 language 参数传入 transcribe()。
    """
    name = 'whisper'

    def __init__(self, config: dict | None = None):
        self._config = config or {}
        self._model = None
        self._lock = threading.Lock()

    def _resolve_model_path(self) -> str:
        size = self._config.get('model_size')
        if size:
            path = _whisper_model_dir(size)
            if not os.path.isdir(path):
                raise FileNotFoundError(f'指定的 whisper 模型不存在: {path}')
            return path
        available = _whisper_available_size()
        if not available:
            raise FileNotFoundError(
                f'未找到 whisper 模型，请在 {WHISPER_MODEL_ROOT} 下放置 '
                f"faster-whisper-{{{'|'.join(WHISPER_MODEL_SIZES)}}}"
            )
        return _whisper_model_dir(available)

    def _load_model(self):
        from faster_whisper import WhisperModel
        model_path = self._resolve_model_path()
        device = self._config.get('device', 'auto')
        compute_type = self._config.get('compute_type', 'auto')
        try:
            self._model = WhisperModel(
                model_path,
                device=device,
                compute_type=compute_type,
                local_files_only=True,
            )
        except (RuntimeError, OSError) as e:
            # GPU 环境不可用时回退 CPU，避免因驱动/CUDA 缺失直接失败
            msg = str(e).lower()
            if any(x in msg for x in ('cuda', 'gpu', 'cublas', 'cudnn', 'out of memory')):
                self._model = WhisperModel(
                    model_path,
                    device='cpu',
                    compute_type='int8',
                    local_files_only=True,
                )
            else:
                raise

    def recognize(self, audio_path: str, language: str = 'auto',
                  hotword: str = '') -> list[RecognizedSentence]:
        if not os.path.isfile(audio_path):
            raise FileNotFoundError(f'音频文件不存在: {audio_path}')

        if self._model is None:
            with self._lock:
                if self._model is None:
                    self._load_model()

        # language: 'auto' 让 Whisper 自动检测；否则按指定语言识别
        # config 中的 language 作为默认值，参数 language 优先级更高
        # hotword: Whisper 不支持热词参数，忽略
        lang = language or self._config.get('language') or None
        # faster-whisper 接受 None 表示自动检测
        if lang == 'auto':
            lang = None
        segments, _info = self._model.transcribe(audio_path, language=lang)

        sentences: list[RecognizedSentence] = []
        # faster-whisper 的 start/end 为浮点秒，统一转为毫秒
        for seg in segments:
            text = (seg.text or '').strip()
            if not text:
                continue
            sentences.append(RecognizedSentence(
                text=text,
                start_ms=int(round(seg.start * 1000)),
                end_ms=int(round(seg.end * 1000)),
            ))
        return sentences


class VivoArsRecognizer(BaseRecognizer):
    """vivo 语音转写插件识别器（外部应用，见 external/Plugin/vivo_ars）。

    能力（插件 v0.2 三引擎，路由由 vivo_langs.resolve 统一决定）：
    - zh/en/auto     → 文件引擎（免账号，服务端自动识别）；
    - ja/ko（已登录）→ phone 实时引擎（长音频先切片再合并）；
    - ja/ko（未登录）→ translate 翻译机同传（免账号）；
    - ru/fr/de/es/th → translate 翻译机同传（免账号，插件内置分片）。
    每次 recognize() 都是对 exe 的一次独立调用（跑完即退）。
    hotword：vivo 引擎不支持热词，忽略。
    """
    name = ''                  # 引擎名（= 插件 id），实例化时赋值
    whole_file = True           # 能力标志：整文件转写，自带分段与时间戳（跳过宿主的 VAD 切分）

    def __init__(self, engine_id: str = '', config: dict | None = None):
        self.name = engine_id          # 引擎名 = 插件 id（宿主按能力发现）
        self._config = config or {}
        self._plugin = None

    def _ensure_plugin(self):
        if self._plugin is not None:
            return self._plugin
        try:
            from backend.api.plugin.adapters import load_asr_part
            api = load_asr_part('api')
        except Exception:      # 插件后端不可导入（被裁剪/异常）时视为无插件
            api = None
        if api is None:
            raise RuntimeError('未检测到可用的语音转写插件，请在「插件管理」中确认后重启软件')
        plugin = api.get_client()
        if plugin is None:
            raise RuntimeError(
                '未检测到可用的语音转写插件，请在「插件管理」中确认后重启软件'
            )
        self._plugin = plugin
        return plugin

    def recognize(self, audio_path: str, language: str = 'auto',
                  hotword: str = '') -> list[RecognizedSentence]:
        if not os.path.isfile(audio_path):
            raise FileNotFoundError(f'音频文件不存在: {audio_path}')
        plugin = self._ensure_plugin()

        from backend.api.plugin.adapters import load_asr_part
        vl = load_asr_part('langs')
        if vl is None:
            raise RuntimeError('语音转写插件的语种能力不可用')
        code = vl.normalize(language)
        try:
            engine, lang_arg = vl.resolve(
                code, phone_available=plugin.phone_ready(), prefer_phone=True)
        except ValueError as e:
            raise RuntimeError(str(e)) from e
        use_phone = engine == 'phone'

        # 整文件（可能较长）估算超时：先探测时长
        duration_sec = 0.0
        try:
            from backend.core.core.mtxt.audio_processor import probe_audio
            duration_sec = float(probe_audio(audio_path).get('duration_ms', 0)) / 1000.0
        except Exception:
            duration_sec = 0.0
        if duration_sec > 0:
            if use_phone:
                timeout = duration_sec + 300.0
            elif engine == 'translate':
                # 翻译机同传默认 4 倍速推流，实测 25 分钟音频约 7 分钟跑完
                timeout = max(900.0, duration_sec / 2.0 + 360.0)
            else:
                # 文件引擎（中/英）为云端上传+异步轮询，给宽裕上限
                timeout = max(1800.0, duration_sec * 1.5 + 900.0)
        else:
            timeout = 3600.0

        try:
            # 宿主只认「ASR 插件」这个能力：工作区 / 切片器都由插件侧提供，
            # 具体模块名来自插件 head.json 的 asr 段（见 adapters.load_asr_part）。
            from backend.api.plugin.adapters import load_asr_part
            _media_mod = load_asr_part('media')
            _slicer_mod = load_asr_part('slicer')
            if _media_mod is None or _slicer_mod is None:
                raise RuntimeError('未安装可用的语音转写插件')
            Workspace = _media_mod.Workspace
            PHONE_CHUNK_SEC = _slicer_mod.PHONE_CHUNK_SEC
            transcribe_phone_sliced = _slicer_mod.transcribe_phone_sliced
            # 工作区隔离：插件会把 <源名>.transcript.txt / .norm.16k.wav 写在输入
            # 所在目录，先把音频抽到独立工作区再喂插件，避免污染用户目录。
            with Workspace(prefix='vivo_mtxt_') as ws:
                source = ws.prepare_input(audio_path)

                def _one(media_file, language=None, timeout=1800.0,
                         progress_cb=None, cancelled_check=None):
                    return plugin.transcribe(
                        media_file, engine=engine, language=language,
                        timeout=timeout, progress_cb=progress_cb,
                        cancelled_check=cancelled_check, out_dir=ws.dir)

                # phone 引擎对超长单次推流不稳 → 日/韩长音频先切片再合并；
                # translate 引擎自带 --chunk 分片与时间轴拼回，无需在此切片。
                if use_phone and duration_sec > PHONE_CHUNK_SEC * 1.5:
                    data = transcribe_phone_sliced(
                        _one, source, lang_arg or code)
                else:
                    data = _one(source, language=(lang_arg or code or None),
                                timeout=timeout)
        except Exception as e:
            raise RuntimeError(f'vivo 转写失败: {e}') from e

        sentences: list[RecognizedSentence] = []
        raw_segments = data.get('segments') or []
        for seg in raw_segments:
            text = (seg.get('onebest') or seg.get('text') or '').strip()
            # 纯标点片段（实测 phone 引擎会单吐一条 "。"）不进正文
            if not vl.has_content(text):
                continue
            sentences.append(RecognizedSentence(
                text=text,
                start_ms=int(seg.get('bg', 0) or 0),
                end_ms=int(seg.get('ed', 0) or 0),
            ))

        if not sentences:
            full = (data.get('transcript_text') or '').strip()
            if full:
                sentences.append(RecognizedSentence(text=full, start_ms=0, end_ms=0))
            else:
                raise RuntimeError('vivo 转写未返回识别结果')
        return sentences


class CloudAsrRecognizer(BaseRecognizer):
    """共享云端 ASR 识别器（桥接字幕系统的 asr_cloud 配置）。

    与字幕生成共用同一套云端 ASR 服务商与密钥（server_config.asr_cloud_*），
    管理员在「设置-识别与模型-云端ASR」配置后，本引擎才出现在可选列表。
    取代旧的无实现桩 cloud_api（避免同名不同义的误导）。
    """
    name = 'cloud_asr'

    def __init__(self, config: dict | None = None):
        self._config = config or {}

    def _require_engine(self):
        try:
            from src.core.engine.asr_engine import ASRCloudEngine
            engine = ASRCloudEngine()
        except Exception as e:
            raise RuntimeError(f'云端 ASR 模块不可用: {e}') from e
        if not engine.is_available():
            raise RuntimeError(
                '云端ASR（共享）未配置：请由管理员在「设置-识别与模型-云端ASR」'
                '配置服务商与密钥后使用'
            )
        return engine

    def recognize(self, audio_path: str, language: str = 'auto',
                  hotword: str = '') -> list[RecognizedSentence]:
        if not os.path.isfile(audio_path):
            raise FileNotFoundError(f'音频文件不存在: {audio_path}')
        engine = self._require_engine()
        lang_param = None
        lang = (language or 'auto').strip().lower() or 'auto'
        if lang and lang != 'auto':
            lang_param = lang
        segments, _info = engine.transcribe(audio_path, language=lang_param)
        sentences: list[RecognizedSentence] = []
        for seg in segments or []:
            text = (seg.get('text') or '').strip()
            if not text:
                continue
            sentences.append(RecognizedSentence(
                text=text,
                start_ms=int(round(float(seg.get('start', 0)) * 1000)),
                end_ms=int(round(float(seg.get('end', 0)) * 1000)),
            ))
        if not sentences:
            raise RuntimeError('云端ASR未返回识别结果')
        return sentences


class CloudApiRecognizer(BaseRecognizer):
    """云 API 识别器（用户配置后可用）。

    从配置读取 provider/api_key/endpoint。
    暂不实现具体厂商调用，仅留接口桩，待后续按需扩展。
    """
    name = 'cloud_api'

    def __init__(self, config: dict | None = None):
        self._config = config or {}

    def recognize(self, audio_path: str, language: str = 'auto',
                  hotword: str = '') -> list[RecognizedSentence]:
        provider = self._config.get('provider')
        raise NotImplementedError(
            f'云 API 识别器尚未实现 provider={provider!r}。'
            f'请在子类中实现具体厂商（如 baidu/aliyun）调用，'
            f'或使用本地引擎 funasr/whisper。'
        )


# === 引擎选择 ===
# auto 模式下的尝试顺序：本地优先，云端共享 ASR 兜底
_AUTO_ORDER = ('funasr', 'whisper', 'cloud_asr')


def _cloud_asr_available() -> bool:
    """共享云端 ASR 是否已配置可用（读字幕系统同一 asr_cloud 配置）。"""
    try:
        from src.core.engine.asr_engine import ASRCloudEngine
        return ASRCloudEngine().is_available()
    except Exception:
        return False


def list_available_engines() -> list[str]:
    """列出当前可用的引擎。

    本地引擎通过检查模型文件是否存在判定；共享云端 ASR（cloud_asr）仅在
    字幕系统云端ASR已配置时列出（取代旧的无实现 cloud_api 桩）；
    外部语音转写插件（kind=asr**）按插件清单动态列出，引擎名 = 插件 id ——
    字幕/有声小说入口据此决定是否显示对应引擎选项。
    """
    engines: list[str] = []
    if _funasr_available():
        engines.append('funasr')
    if _whisper_available_size() is not None:
        engines.append('whisper')
    if _cloud_asr_available():
        engines.append('cloud_asr')
    # 外部语音转写插件（可选，按能力发现）：检测不到也不影响其它引擎
    try:
        from backend.api.plugin.registry import discover_plugins
        for p in discover_plugins():
            if p.kind == 'asr' and p.available and p.id not in engines:
                engines.append(p.id)
    except Exception:
        pass
    return engines


def get_recognizer(engine: str = 'auto', config: dict | None = None,
                   language: str = 'auto') -> BaseRecognizer:
    """获取识别器。

    engine='auto': 本地优先 funasr -> whisper -> 云端共享ASR(cloud_asr)
    engine='funasr'/'whisper'/'cloud_asr'/外部插件 id: 指定引擎（'cloud_api' 兼容旧名）
    language: 识别语言，写入各引擎 config 供 recognize() 默认使用
    失败抛 RuntimeError。
    """
    config = dict(config or {})
    # 把 language 注入各引擎 config，recognize() 调用时可被参数覆盖
    funasr_cfg = dict(config.get('funasr', {}))
    whisper_cfg = dict(config.get('whisper', {}))
    cloud_cfg = dict(config.get('cloud_asr', {}) or config.get('cloud_api', {}))
    whisper_cfg['language'] = language

    if engine == 'auto':
        for eng in _AUTO_ORDER:
            if eng == 'funasr' and _funasr_available():
                return FunasrRecognizer(funasr_cfg)
            if eng == 'whisper' and _whisper_available_size() is not None:
                return WhisperRecognizer(whisper_cfg)
            if eng == 'cloud_asr' and _cloud_asr_available():
                return CloudAsrRecognizer(cloud_cfg)
        # 本地均不可用且云端共享ASR未配置
        raise RuntimeError(
            '无可用的识别引擎：请先在「模型管理」安装本地引擎/模型，'
            '或由管理员配置云端ASR，或安装 vivo 语音转写插件'
        )

    if engine == 'funasr':
        if not _funasr_available():
            raise RuntimeError(f'FunASR 模型不存在: {FUNASR_MODEL_DIR}')
        return FunasrRecognizer(funasr_cfg)

    if engine == 'whisper':
        if _whisper_available_size() is None:
            raise RuntimeError(f'未找到 whisper 模型，请放置于 {WHISPER_MODEL_ROOT}')
        return WhisperRecognizer(whisper_cfg)

    if engine in ('cloud_asr', 'cloud_api'):
        # 共享云端ASR：cloud_api 为旧名，一律走 cloud_asr 语义（需已配置）
        if not _cloud_asr_available():
            raise RuntimeError(
                '云端ASR（共享）未配置：请由管理员在「设置-识别与模型-云端ASR」'
                '配置服务商与密钥'
            )
        return CloudAsrRecognizer(cloud_cfg)

    # 外部语音转写插件：引擎名 = 插件 id，按能力发现（不写死任何插件）
    try:
        from backend.api.plugin.registry import discover_plugins as _dp
        _external = {p.id for p in _dp() if p.kind == 'asr' and p.available}
    except Exception:
        _external = set()
    if engine in _external:
        return VivoArsRecognizer(engine, dict(config.get(engine, {})))

    raise RuntimeError(
        f'未知的识别引擎: {engine!r}，可选: ' + '/'.join(
            ['auto', 'funasr', 'whisper', 'cloud_asr'] + sorted(_external))
    )
