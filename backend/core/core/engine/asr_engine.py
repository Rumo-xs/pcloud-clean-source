"""
云端 ASR (语音识别) 引擎
统一管理多种云端 ASR API，支持 OpenAI 兼容格式
支持: 通义千问 Qwen3-ASR-Flash、OpenAI Whisper API、火山引擎 ASR、自定义
"""
import os
import re
import logging
import threading
import tempfile
import subprocess

try:
    import requests
except ImportError:
    requests = None


# 支持的云端 ASR 服务商
ASR_PROVIDERS = {
    'qwen_asr': {
        'name': '通义千问 ASR',
        'desc': '阿里通义千问语音识别，Qwen3-ASR-Flash 等，中文识别强',
        'endpoint': 'https://dashscope.aliyuncs.com/compatible-mode/v1/audio/transcriptions',
        'auth_fields': [
            {'key': 'api_key', 'label': 'API Key', 'type': 'password', 'required': True,
             'placeholder': '阿里云 DashScope API Key'},
            {'key': 'model', 'label': '模型', 'type': 'text', 'required': False, 'default': 'qwen-audio-asr'},
        ],
        'free_quota': '新用户送100万tokens',
    },
    'openai_whisper_api': {
        'name': 'OpenAI Whisper API',
        'desc': 'OpenAI 官方 Whisper API，多语言识别，支持时间戳',
        'endpoint': 'https://api.openai.com/v1/audio/transcriptions',
        'auth_fields': [
            {'key': 'api_key', 'label': 'API Key', 'type': 'password', 'required': True},
            {'key': 'model', 'label': '模型', 'type': 'text', 'required': False, 'default': 'whisper-1'},
        ],
        'free_quota': '新用户$5试用额度',
    },
    'volcengine_asr': {
        'name': '火山引擎 ASR',
        'desc': '火山引擎方舟平台 ASR，豆包语音识别模型',
        'endpoint': 'https://ark.cn-beijing.volces.com/api/v3/audio/transcriptions',
        'auth_fields': [
            {'key': 'api_key', 'label': 'API Key', 'type': 'password', 'required': True,
             'placeholder': '格式如 ark-xxxxxxxx-xxxx'},
            {'key': 'model', 'label': '接入点/模型名', 'type': 'text', 'required': True, 'default': 'doubao-asr-large'},
        ],
        'free_quota': '新用户送500万tokens',
    },
    'custom_asr': {
        'name': '自定义 ASR API',
        'desc': '兼容 OpenAI Whisper API 格式的任意 ASR 服务',
        'endpoint': '',
        'auth_fields': [
            {'key': 'endpoint', 'label': 'API 端点', 'type': 'text', 'required': True,
             'placeholder': 'https://api.example.com/v1/audio/transcriptions'},
            {'key': 'api_key', 'label': 'API Key', 'type': 'password', 'required': True},
            {'key': 'model', 'label': '模型名', 'type': 'text', 'required': False, 'default': 'whisper-1'},
        ],
        'free_quota': '-',
    },
}


class _ASRInfoWrapper:
    """ASR 结果信息包装器，兼容 _InfoWrapper 接口"""
    def __init__(self, language, duration, language_probability=0.95):
        self.language = language
        self.duration = duration
        self.language_probability = language_probability


class ASRCloudEngine:
    """云端 ASR 引擎，统一管理多种云端语音识别 API"""

    MAX_FILE_SIZE_MB = 24  # OpenAI API 限制 25MB，留 1MB 余量

    def __init__(self, config_manager=None, research_mode=False, log_callback=None):
        self.cfg_mgr = config_manager
        self.research_mode = research_mode
        self.log = log_callback or logging.getLogger('ASRCloudEngine').info
        self._lock = threading.Lock()
        self._key_idx = 0

    def _get_config(self):
        if self.cfg_mgr:
            cfg = self.cfg_mgr.get_server_config()
            return {
                'enabled': cfg.get('asr_cloud_enabled', False),
                'provider': cfg.get('asr_cloud_provider', 'qwen_asr'),
                'configs': cfg.get('asr_cloud_configs', {}),
            }
        return {'enabled': False, 'provider': 'qwen_asr', 'configs': {}}

    def is_available(self):
        cfg = self._get_config()
        if not cfg['enabled']:
            return False
        config = self._get_provider_config(cfg['provider'])
        return config is not None

    def _get_provider_config(self, provider):
        cfg = self._get_config()
        configs = cfg['configs'].get(provider, [])
        p = ASR_PROVIDERS.get(provider)
        if not p:
            return None
        with self._lock:
            valid = []
            for c in configs:
                ok = True
                for f in p['auth_fields']:
                    if f.get('required') and not c.get(f['key']):
                        ok = False
                        break
                if ok:
                    valid.append(c)
            if not valid:
                return None
            config = valid[self._key_idx % len(valid)]
            self._key_idx = (self._key_idx + 1) % len(valid)
            return config

    def transcribe(self, audio_path, language=None, progress_callback=None):
        """
        转录音频文件
        返回: (segments, info)
            segments: [{'start': float, 'end': float, 'text': str}, ...]
            info: _ASRInfoWrapper
        """
        import time

        cfg = self._get_config()
        provider = cfg['provider']
        config = self._get_provider_config(provider)
        if not config:
            raise RuntimeError(f"云端 ASR 配置无效: {provider}")

        provider_name = ASR_PROVIDERS[provider]['name']
        self.log(f"☁️ 使用云端 ASR 识别: {provider_name}")
        t0 = time.time()

        audio_duration = self._get_audio_duration(audio_path)
        file_size_mb = os.path.getsize(audio_path) / (1024 * 1024)

        if file_size_mb > self.MAX_FILE_SIZE_MB:
            self.log(f"音频文件较大 ({file_size_mb:.1f}MB)，切片上传...")
            segments = self._transcribe_chunked(provider, config, audio_path, language, progress_callback)
        else:
            segments = self._transcribe_single(provider, config, audio_path, language, progress_callback, audio_duration)

        t1 = time.time()
        self.log(f"☁️ 云端识别完成: {len(segments)} 条字幕, 耗时 {t1-t0:.1f}s")

        detected_lang = language or self._detect_language_from_text(segments)
        info = _ASRInfoWrapper(
            language=detected_lang,
            duration=audio_duration,
        )
        return segments, info

    def _transcribe_single(self, provider, config, audio_path, language, progress_callback, audio_duration):
        """单文件转录"""
        result = self._call_api(provider, config, audio_path, language)
        segments = self._parse_api_result(result, audio_duration)
        if progress_callback and audio_duration > 0:
            progress_callback(1.0)
        return segments

    def _transcribe_chunked(self, provider, config, audio_path, language, progress_callback):
        """切片转录大音频"""
        chunk_duration = 600  # 每段 10 分钟
        chunks = self._split_audio(audio_path, chunk_duration)

        all_segments = []
        total = len(chunks)
        for i, (chunk_path, offset) in enumerate(chunks):
            self.log(f"  转录切片 {i+1}/{total} (偏移 {offset:.0f}s)...")
            try:
                result = self._call_api(provider, config, chunk_path, language)
                chunk_dur = self._get_audio_duration(chunk_path)
                segs = self._parse_api_result(result, chunk_dur)
                for s in segs:
                    s['start'] += offset
                    s['end'] += offset
                all_segments.extend(segs)
            except Exception as e:
                self.log(f"  ⚠️ 切片 {i+1} 失败: {e}")
            finally:
                try:
                    os.unlink(chunk_path)
                except Exception:
                    pass
            if progress_callback:
                progress_callback((i + 1) / total)

        try:
            os.rmdir(os.path.dirname(chunks[0][0]) if chunks else '')
        except Exception:
            pass
        return all_segments

    def _call_api(self, provider, config, audio_path, language):
        """调用 ASR API（OpenAI 兼容格式）"""
        if requests is None:
            raise RuntimeError("requests 库未安装")

        p = ASR_PROVIDERS[provider]
        endpoint = config.get('endpoint') or p['endpoint']
        api_key = config.get('api_key', '')
        # 获取模型默认值
        model = config.get('model', '')
        if not model:
            for f in p['auth_fields']:
                if f['key'] == 'model':
                    model = f.get('default', 'whisper-1')
                    break
        if not model:
            model = 'whisper-1'

        with open(audio_path, 'rb') as f:
            files = {'file': (os.path.basename(audio_path), f, 'audio/mpeg')}
            data = {
                'model': model,
                'response_format': 'verbose_json',
            }
            if language:
                data['language'] = language
            if self.research_mode:
                data['temperature'] = '0.0'

            headers = {'Authorization': f'Bearer {api_key}'}

            try:
                resp = requests.post(endpoint, headers=headers, files=files, data=data, timeout=600)
                resp.raise_for_status()
                return resp.json()
            except requests.exceptions.HTTPError as e:
                err_msg = ''
                try:
                    err_msg = resp.text[:500]
                except Exception:
                    pass
                raise RuntimeError(f"ASR API 请求失败: {e} | {err_msg}")

    def _parse_api_result(self, result, audio_duration):
        """解析 API 返回结果为 segments 列表"""
        segments = []

        if 'segments' in result and isinstance(result['segments'], list):
            for seg in result['segments']:
                text = seg.get('text', '').strip()
                if text:
                    segments.append({
                        'start': float(seg.get('start', 0)),
                        'end': float(seg.get('end', 0)),
                        'text': text,
                    })
        elif 'text' in result:
            text = result['text'].strip()
            if text and audio_duration > 0:
                parts = re.split(r'[。.!！?？\n]+', text)
                parts = [p.strip() for p in parts if p.strip()]
                if not parts:
                    parts = [text]
                seg_dur = audio_duration / len(parts)
                for i, p in enumerate(parts):
                    segments.append({
                        'start': i * seg_dur,
                        'end': (i + 1) * seg_dur,
                        'text': p,
                    })

        return segments

    def _get_audio_duration(self, audio_path):
        """获取音频时长（秒）"""
        try:
            result = subprocess.run(
                ['ffprobe', '-v', 'quiet', '-show_entries', 'format=duration',
                 '-of', 'default=noprint_wrappers=1:nokey=1', audio_path],
                capture_output=True, text=True, timeout=30
            )
            if result.returncode == 0:
                return float(result.stdout.strip())
        except Exception:
            pass
        return 0

    def _split_audio(self, audio_path, chunk_duration):
        """使用 ffmpeg 切分音频为低码率 mp3 片段"""
        chunks = []
        total_duration = self._get_audio_duration(audio_path)
        if total_duration <= 0:
            total_duration = 3600

        temp_dir = tempfile.mkdtemp(prefix='asr_chunk_')

        for start in range(0, int(total_duration), chunk_duration):
            chunk_path = os.path.join(temp_dir, f'chunk_{start:06d}.mp3')
            try:
                subprocess.run(
                    ['ffmpeg', '-y', '-i', audio_path,
                     '-ss', str(start), '-t', str(chunk_duration),
                     '-acodec', 'libmp3lame', '-ar', '16000', '-ac', '1', '-b:a', '32k',
                     chunk_path],
                    capture_output=True, timeout=300
                )
                if os.path.exists(chunk_path):
                    chunks.append((chunk_path, float(start)))
            except Exception as e:
                self.log(f"  切片失败 (start={start}): {e}")

        return chunks

    def _detect_language_from_text(self, segments):
        """从文本特征检测语言"""
        text = ' '.join(s.get('text', '') for s in segments[:20])
        if not text:
            return 'en'

        kana = sum(1 for c in text if '\u3040' <= c <= '\u30FF')
        hanzi = sum(1 for c in text if '\u4E00' <= c <= '\u9FFF')
        hangul = sum(1 for c in text if '\uAC00' <= c <= '\uD7AF')
        cyrillic = sum(1 for c in text if '\u0400' <= c <= '\u04FF')

        total = max(len(text), 1)
        if kana / total > 0.05:
            return 'ja'
        if hangul / total > 0.1:
            return 'ko'
        if cyrillic / total > 0.1:
            return 'ru'
        if hanzi / total > 0.1:
            return 'zh'
        return 'en'

    def test_connection(self, provider, config):
        """测试 ASR API 连接"""
        try:
            if requests is None:
                return False, 'requests 库未安装'

            p = ASR_PROVIDERS.get(provider)
            if not p:
                return False, '不支持的服务商'

            endpoint = config.get('endpoint') or p['endpoint']
            api_key = config.get('api_key', '')
            model = config.get('model', '')
            if not model:
                for f in p['auth_fields']:
                    if f['key'] == 'model':
                        model = f.get('default', 'whisper-1')
                        break
            if not model:
                model = 'whisper-1'

            if not api_key:
                return False, 'API Key 未填写'

            # 生成 1 秒静音测试音频
            temp_dir = tempfile.mkdtemp(prefix='asr_test_')
            test_audio = os.path.join(temp_dir, 'test.mp3')
            try:
                subprocess.run(
                    ['ffmpeg', '-y', '-f', 'lavfi', '-i', 'anullsrc=r=16000:cl=mono',
                     '-t', '1', '-acodec', 'libmp3lame', test_audio],
                    capture_output=True, timeout=10
                )
            except Exception:
                return False, '生成测试音频失败，请检查 ffmpeg 是否安装'

            if not os.path.exists(test_audio):
                return False, '生成测试音频失败'

            with open(test_audio, 'rb') as f:
                files = {'file': ('test.mp3', f, 'audio/mpeg')}
                data = {'model': model, 'response_format': 'json'}
                headers = {'Authorization': f'Bearer {api_key}'}
                resp = requests.post(endpoint, headers=headers, files=files, data=data, timeout=30)
                resp.raise_for_status()

            try:
                os.unlink(test_audio)
                os.rmdir(temp_dir)
            except Exception:
                pass

            return True, f'连接成功，模型: {model}'
        except requests.exceptions.HTTPError as e:
            err_msg = ''
            try:
                err_msg = resp.text[:300]
            except Exception:
                pass
            return False, f'API 返回错误: {e} | {err_msg}'
        except Exception as e:
            return False, str(e)
