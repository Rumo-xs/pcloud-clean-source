"""AI 翻译 - 多 Provider 适配逻辑
定义支持的翻译服务商（PROVIDERS）与传统翻译 API（百度/火山/有道）的适配方法。
LLM 类 Provider 的通用翻译逻辑见 translator_llm.py。
"""
import time
import random
import hashlib

try:
    import requests
except ImportError:
    requests = None


# LLM 类 Provider：OpenAI 兼容 chat/completions，支持 JSON Output（response_format）
LLM_PROVIDERS = ('deepseek', 'qwen', 'zhipu', 'volcengine_ark', 'openai_compatible')


# 支持的翻译服务商定义
PROVIDERS = {
    'baidu': {
        'name': '百度翻译',
        'desc': '百度翻译开放平台，中文语境好，有免费额度',
        'endpoint': 'https://fanyi-api.baidu.com/api/trans/vip/translate',
        'auth_fields': [
            {'key': 'appid', 'label': 'APP ID', 'type': 'text', 'required': True},
            {'key': 'secret', 'label': '密钥', 'type': 'password', 'required': True},
        ],
        'lang_map': {
            'zh': 'zh', 'en': 'en', 'ja': 'jp', 'ko': 'kor',
            'ru': 'ru', 'fr': 'fra', 'de': 'de', 'es': 'spa',
            'pt': 'pt', 'th': 'th', 'vi': 'vie', 'ar': 'ara',
            'hi': 'hi', 'tr': 'tr',
        },
        'free_quota': '标准版每月5万字符',
    },
    'volcengine': {
        'name': '火山翻译',
        'desc': '字节跳动火山引擎，速度快，新用户免费额度高',
        'endpoint': 'https://translate.volcengineapi.com/',
        'auth_fields': [
            {'key': 'access_key', 'label': 'Access Key', 'type': 'text', 'required': True},
            {'key': 'secret_key', 'label': 'Secret Key', 'type': 'password', 'required': True},
        ],
        'lang_map': {
            'zh': 'zh', 'en': 'en', 'ja': 'ja', 'ko': 'ko',
            'ru': 'ru', 'fr': 'fr', 'de': 'de', 'es': 'es',
            'pt': 'pt', 'th': 'th', 'vi': 'vi', 'ar': 'ar',
            'hi': 'hi', 'tr': 'tr',
        },
        'free_quota': '新用户200万字符/月',
    },
    'youdao': {
        'name': '有道翻译',
        'desc': '网易有道，影视翻译场景优化',
        'endpoint': 'https://openapi.youdao.com/api',
        'auth_fields': [
            {'key': 'app_key', 'label': '应用ID', 'type': 'text', 'required': True},
            {'key': 'app_secret', 'label': '应用密钥', 'type': 'password', 'required': True},
        ],
        'lang_map': {
            'zh': 'zh-CHS', 'en': 'en', 'ja': 'ja', 'ko': 'ko',
            'ru': 'ru', 'fr': 'fr', 'de': 'de', 'es': 'es',
            'pt': 'pt', 'th': 'th', 'vi': 'vi', 'ar': 'ar',
        },
        'free_quota': '新用户100元体验金',
    },
    'deepseek': {
        'name': 'DeepSeek',
        'desc': 'DeepSeek-V3 大模型翻译，质量高，成本低',
        'endpoint': 'https://api.deepseek.com/v1/chat/completions',
        'auth_fields': [
            {'key': 'api_key', 'label': 'API Key', 'type': 'password', 'required': True},
            {'key': 'model', 'label': '模型', 'type': 'text', 'required': False, 'default': 'deepseek-chat'},
        ],
        'lang_map': {
            'zh': '中文', 'en': 'English', 'ja': '日本語', 'ko': '한국어',
            'ru': 'Русский', 'fr': 'Français', 'de': 'Deutsch', 'es': 'Español',
        },
        'free_quota': '新用户送500万tokens',
    },
    'qwen': {
        'name': '通义千问',
        'desc': '阿里通义千问，中日翻译强',
        'endpoint': 'https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions',
        'auth_fields': [
            {'key': 'api_key', 'label': 'API Key', 'type': 'password', 'required': True},
            {'key': 'model', 'label': '模型', 'type': 'text', 'required': False, 'default': 'qwen-plus'},
        ],
        'lang_map': {
            'zh': '中文', 'en': 'English', 'ja': '日本語', 'ko': '한국어',
            'ru': 'Русский', 'fr': 'Français', 'de': 'Deutsch', 'es': 'Español',
        },
        'free_quota': '新用户送100万tokens',
    },
    'zhipu': {
        'name': '智谱清言',
        'desc': '智谱AI GLM 系列，GLM-4-Flash 永久免费，推荐首选',
        'endpoint': 'https://open.bigmodel.cn/api/paas/v4/chat/completions',
        'auth_fields': [
            {'key': 'api_key', 'label': 'API Key', 'type': 'password', 'required': True},
            {'key': 'model', 'label': '模型', 'type': 'text', 'required': False, 'default': 'glm-4-flash'},
        ],
        'lang_map': {
            'zh': '中文', 'en': 'English', 'ja': '日本語', 'ko': '한국어',
            'ru': 'Русский', 'fr': 'Français', 'de': 'Deutsch', 'es': 'Español',
        },
        'free_quota': 'GLM-4-Flash 永久免费',
    },
    'volcengine_ark': {
        'name': '火山方舟(豆包)',
        'desc': '火山引擎方舟平台，豆包大模型，OpenAI兼容格式',
        'endpoint': 'https://ark.cn-beijing.volces.com/api/v3/chat/completions',
        'auth_fields': [
            {'key': 'api_key', 'label': 'API Key', 'type': 'password', 'required': True,
             'placeholder': '在方舟控制台「API Key管理」中创建，格式如 ark-xxxxxxxx-xxxx'},
            {'key': 'model', 'label': '接入点名称', 'type': 'text', 'required': True,
             'placeholder': '在「在线推理」创建接入点后获取，如 doubao-pro-32k',
             'default': 'doubao-pro-32k'},
        ],
        'lang_map': {
            'zh': '中文', 'en': 'English', 'ja': '日本語', 'ko': '한국어',
            'ru': 'Русский', 'fr': 'Français', 'de': 'Deutsch', 'es': 'Español',
        },
        'free_quota': '新用户送500万tokens',
    },
    'openai_compatible': {
        'name': 'OpenAI 兼容',
        'desc': '兼容 OpenAI 格式的任意 API（自定义端点）',
        'endpoint': '',
        'auth_fields': [
            {'key': 'endpoint', 'label': 'API 端点', 'type': 'text', 'required': True, 'placeholder': 'https://api.example.com/v1/chat/completions'},
            {'key': 'api_key', 'label': 'API Key', 'type': 'password', 'required': True},
            {'key': 'model', 'label': '模型名', 'type': 'text', 'required': True, 'default': 'gpt-4o-mini'},
        ],
        'lang_map': {
            'zh': '中文', 'en': 'English', 'ja': '日本語', 'ko': '한국어',
            'ru': 'Русский', 'fr': 'Français', 'de': 'Deutsch', 'es': 'Español',
        },
        'free_quota': '-',
    },
}


class TranslatorProviderMixin:
    """多 Provider 适配 Mixin，由 AITranslator 组合使用。

    提供配置校验、多 Key 轮询、语言映射，以及百度/火山/有道传统翻译 API 适配。
    LLM 类 Provider 翻译见 TranslatorLLMMixin。
    """

    def _is_config_valid(self, provider, config):
        p = PROVIDERS.get(provider)
        if not p:
            return False
        for field in p['auth_fields']:
            if field.get('required') and not config.get(field['key']):
                return False
        return True

    def _get_valid_configs(self, provider):
        cfg = self._get_config()
        configs = cfg['configs'].get(provider, [])
        return [c for c in configs if self._is_config_valid(provider, c)]

    def _next_config(self, provider):
        configs = self._get_valid_configs(provider)
        if not configs:
            return None
        with self._lock:
            idx = self._key_indices.get(provider, 0)
            config = configs[idx % len(configs)]
            self._key_indices[provider] = (idx + 1) % len(configs)
            return config

    def _map_lang(self, provider, lang):
        p = PROVIDERS.get(provider)
        if not p:
            return lang
        return p['lang_map'].get(lang, lang)

    # ===== 百度翻译 =====
    def _translate_baidu(self, config, texts, source_lang, target_lang):
        if not requests:
            raise RuntimeError("requests 库未安装")
        appid = config.get('appid', '')
        secret = config.get('secret', '')
        src = self._map_lang('baidu', source_lang)
        tgt = self._map_lang('baidu', target_lang)

        query = '\n'.join(texts)
        salt = str(random.randint(32768, 65536))
        sign_str = appid + query + salt + secret
        sign = hashlib.md5(sign_str.encode('utf-8')).hexdigest()

        params = {
            'q': query,
            'from': src,
            'to': tgt,
            'appid': appid,
            'salt': salt,
            'sign': sign,
        }

        max_retries = 3
        for attempt in range(max_retries):
            resp = requests.post(PROVIDERS['baidu']['endpoint'], data=params, timeout=30)
            data = resp.json()

            if data.get('error_code'):
                error_msg = data.get('error_msg', '')
                if 'Invalid Access Limit' in error_msg:
                    if attempt < max_retries - 1:
                        time.sleep(2 * (attempt + 1))
                        continue
                    raise RuntimeError(f"百度翻译错误: {error_msg}")
                raise RuntimeError(f"百度翻译错误: {error_msg}")

            trans_result = data.get('trans_result', [])
            return [item.get('dst', texts[i]) for i, item in enumerate(trans_result)]

        raise RuntimeError("百度翻译重试多次后仍失败")

    # ===== 火山翻译 =====
    def _translate_volcengine(self, config, texts, source_lang, target_lang):
        if not requests:
            raise RuntimeError("requests 库未安装")
        try:
            from volcengine.llm.TranslateService import TranslateService
        except ImportError:
            pass

        src = self._map_lang('volcengine', source_lang)
        tgt = self._map_lang('volcengine', target_lang)

        ak = config.get('access_key', '')
        sk = config.get('secret_key', '')

        endpoint = "translate.volcengineapi.com"
        region = "cn-north-1"
        service = "translate"
        api_version = "2020-06-01"

        body = {
            "SourceLanguage": src,
            "TargetLanguage": tgt,
            "TextList": texts,
        }

        url = f"https://{endpoint}/?Action=TranslateText&Version={api_version}"

        try:
            import hmac
            import hashlib
            import datetime
            import json

            def sign(key, msg):
                return hmac.new(key, msg.encode('utf-8'), hashlib.sha256).digest()

            t = datetime.datetime.utcnow()
            datestamp = t.strftime('%Y%m%d')
            amzdate = t.strftime('%Y%m%dT%H%M%SZ')

            payload = json.dumps(body, ensure_ascii=False)
            payload_hash = hashlib.sha256(payload.encode('utf-8')).hexdigest()

            canonical_uri = '/'
            canonical_querystring = f"Action=TranslateText&Version={api_version}"
            canonical_headers = f"content-type:application/json\nhost:{endpoint}\nx-date:{amzdate}\n"
            signed_headers = 'content-type;host;x-date'

            canonical_request = f"POST\n{canonical_uri}\n{canonical_querystring}\n{canonical_headers}\n{signed_headers}\n{payload_hash}"

            algorithm = 'HMAC-SHA256'
            credential_scope = f"{datestamp}/{region}/{service}/request"
            string_to_sign = f"{algorithm}\n{amzdate}\n{credential_scope}\n{hashlib.sha256(canonical_request.encode('utf-8')).hexdigest()}"

            k_date = sign(sk.encode('utf-8'), datestamp)
            k_region = sign(k_date, region)
            k_service = sign(k_region, service)
            k_signing = sign(k_service, 'request')

            signature = hmac.new(k_signing, string_to_sign.encode('utf-8'), hashlib.sha256).hexdigest()

            authorization_header = f"{algorithm} Credential={ak}/{credential_scope}, SignedHeaders={signed_headers}, Signature={signature}"

            headers = {
                'Content-Type': 'application/json',
                'X-Date': amzdate,
                'Authorization': authorization_header,
            }

            resp = requests.post(url, headers=headers, data=payload.encode('utf-8'), timeout=30)
            data = resp.json()

            if 'TranslationList' in data:
                return [item.get('Translation', texts[i]) for i, item in enumerate(data['TranslationList'])]
            elif 'ResponseMetadata' in data and data['ResponseMetadata'].get('Error'):
                raise RuntimeError(f"火山翻译错误: {data['ResponseMetadata']['Error'].get('Message')}")
            else:
                raise RuntimeError(f"火山翻译响应异常: {data}")
        except ImportError:
            raise RuntimeError("需要 hmac/hashlib 模块")

    # ===== 有道翻译 =====
    def _translate_youdao(self, config, texts, source_lang, target_lang):
        if not requests:
            raise RuntimeError("requests 库未安装")
        app_key = config.get('app_key', '')
        app_secret = config.get('app_secret', '')
        src = self._map_lang('youdao', source_lang)
        tgt = self._map_lang('youdao', target_lang)

        results = []
        for text in texts:
            if not text.strip():
                results.append(text)
                continue
            salt = str(random.randint(32768, 65536))
            curtime = str(int(time.time()))
            sign_str = app_key + self._truncate(text) + salt + curtime + app_secret
            sign = hashlib.sha256(sign_str.encode('utf-8')).hexdigest()

            data = {
                'q': text,
                'from': src,
                'to': tgt,
                'appKey': app_key,
                'salt': salt,
                'sign': sign,
                'signType': 'v3',
                'curtime': curtime,
            }
            resp = requests.post(PROVIDERS['youdao']['endpoint'], data=data, timeout=30)
            result = resp.json()

            if result.get('errorCode') != '0':
                raise RuntimeError(f"有道翻译错误: {result.get('errorCode')}")
            translation = result.get('translation', [])
            results.append(translation[0] if translation else text)
            time.sleep(0.1)

        return results

    def _truncate(self, q):
        if q is None:
            return None
        size = len(q)
        return q if size <= 20 else q[0:10] + str(size) + q[size - 10:size]

    # ===== 配置管理接口 =====
    def get_providers(self):
        return PROVIDERS

    def test_connection(self, provider, config):
        try:
            test_texts = ['Hello', 'World']
            if provider in ('deepseek', 'qwen', 'zhipu', 'volcengine_ark', 'openai_compatible'):
                result = self._translate_llm(provider, config, test_texts, 'en', 'zh')
            elif provider == 'baidu':
                result = self._translate_baidu(config, test_texts, 'en', 'zh')
            elif provider == 'volcengine':
                result = self._translate_volcengine(config, test_texts, 'en', 'zh')
            elif provider == 'youdao':
                result = self._translate_youdao(config, test_texts, 'en', 'zh')
            else:
                return False, '不支持的服务商'
            return True, f"连接成功，翻译结果: {result[0][:20]}..."
        except Exception as e:
            return False, str(e)
