"""SubtitleManager 翻译与繁简转换逻辑"""
import logging

logger = logging.getLogger(__name__)


# 常用繁体-简体对照表
# 按长度降序排列，确保长词优先匹配
TRADITIONAL_TO_SIMPLIFIED_MAP = {
    '為': '为', '與': '与', '過': '过', '來': '来', '說': '说',
    '時': '时', '們': '们', '個': '个', '學': '学', '會': '会',
    '開': '开', '見': '见', '現': '现', '長': '长', '業': '业',
    '發': '发', '國': '国', '這': '这', '麼': '么', '種': '种',
    '經': '经', '義': '义', '樣': '样', '電': '电', '網': '网',
    '資': '资', '産': '产', '場': '场', '車': '车', '間': '间',
    '題': '题', '應': '应', '當': '当', '無': '无', '從': '从',
    '還': '还', '動': '动', '變': '变', '體': '体', '選': '选',
    '鄉': '乡', '億': '亿', '備': '备', '運': '运', '極': '极',
    '達': '达', '據': '据', '術': '术', '組': '组', '總': '总',
    '線': '线', '員': '员', '傳': '传', '號': '号', '環': '环',
    '結': '结', '單': '单', '價': '价', '點': '点', '決': '决',
    '幾': '几', '機': '机', '關': '关', '雖': '虽', '離': '离',
    '顯': '显', '類': '类', '護': '护', '臨': '临', '導': '导',
    '龍': '龙', '雜': '杂', '樓': '楼', '確': '确', '積': '积',
    '習': '习', '滿': '满', '營': '营', '質': '质', '標': '标',
    # 补充 faster-whisper 常见繁体输出对应的简体
    '東': '东', '話': '话', '書': '书', '門': '门', '著': '着',
    '氣': '气', '產': '产', '邊': '边', '麗': '丽', '龜': '龟',
    '腦': '脑', '專': '专', '議': '议', '驗': '验', '響': '响',
    '觀': '观', '測': '测', '協': '协', '認': '认', '則': '则',
    '親': '亲', '廣': '广', '聽': '听', '眾': '众', '爭': '争',
    '歐': '欧', '畢': '毕', '華': '华', '設': '设', '貝': '贝',
    '買': '买', '貴': '贵', '軟': '软', '連': '连', '進': '进',
    '蘇': '苏', '復': '复', '萬': '万', '愛': '爱', '對': '对',
    '強': '强', '處': '处', '隊': '队', '戰': '战', '軍': '军',
    '區': '区', '團': '团', '黨': '党', '風': '风', '飛': '飞',
    '頭': '头', '問': '问', '將': '将', '後': '后', '兩': '两',
    '沒': '没', '給': '给', '讓': '让', '被': '被', '最': '最',
    '新': '新', '已': '已', '於': '于', '其': '其', '或': '或',
    '也': '也', '但': '但', '而': '而', '且': '且', '並': '并',
    '等': '等', '及': '及', '和': '和', '以': '以', '是': '是',
    '的': '的', '了': '了', '在': '在', '有': '有', '我': '我',
    '你': '你', '他': '他', '她': '她', '它': '它', '那': '那',
    '哪': '哪', '什': '什', '怎': '怎', '不': '不', '就': '就',
    '都': '都', '要': '要', '能': '能', '可': '可', '去': '去',
    '看': '看', '想': '想', '覺': '觉', '得': '得', '知': '知',
    '道': '道', '什麼': '什么', '準備': '准备', '這樣': '这样',
    '為什麼': '为什么', '這個': '这个', '應該': '应该',
    '認為': '认为', '過來': '过来', '起來': '起来',
    '關係': '关系', '比較': '比较', '確實': '确实',
    '繼續': '继续', '特別': '特别', '影響': '影响',
    '問題': '问题', '通過': '通过', '開發': '开发',
    '技術': '技术', '產品': '产品', '服務': '服务',
    '實現': '实现', '過程': '过程', '情況': '情况',
    '功能': '功能', '系統': '系统', '資料': '资料',
    '時間': '时间', '內容': '内容', '方式': '方式',
    '結果': '结果', '雖然': '虽然', '但是': '但是',
    '而且': '而且', '或者': '或者', '因為': '因为',
    '所以': '所以', '如果': '如果', '就是': '就是',
    '可以': '可以', '已經': '已经', '這樣': '这样',
    '沒有': '没有', '不會': '不会', '這種': '这种',
    '一種': '一种', '一個': '一个', '兩個': '两个',
    '還有': '还有', '這些': '这些', '那些': '那些',
    '這裡': '这里', '那裡': '那里', '時候': '时候',
    '相關': '相关', '專業': '专业', '研究': '研究',
    '提供': '提供', '可能': '可能', '知道': '知道',
    '需要': '需要', '使用': '使用', '表示': '表示',
    '如何': '如何', '現在': '现在', '今天': '今天',
    '昨天': '昨天', '明天': '明天', '剛才': '刚才',
    '發現': '发现', '真的': '真的', '假的': '假的',
    '錯的': '错的', '好的': '好的', '壞的': '坏的',
    '年輕': '年轻', '簡單': '简单', '複雜': '复杂',
    '重要': '重要', '主要': '主要', '關鍵': '关键',
    '核心': '核心', '基本': '基本', '基礎': '基础',
    '根本': '根本', '徹底': '彻底', '完全': '完全',
    '全部': '全部', '所有': '所有', '整個': '整个',
    '部分': '部分', '一些': '一些', '許多': '许多',
    '很多': '很多',
}

# 按长度降序排序的映射项，长的先替换
_SORTED_TRAD_SIMP_ITEMS = sorted(
    TRADITIONAL_TO_SIMPLIFIED_MAP.items(), key=lambda x: -len(x[0])
)


class _TranslateMixin:
    """SubtitleManager 翻译与繁简转换混入类"""

    _PYPI_MIRRORS = [
        'https://pypi.tuna.tsinghua.edu.cn/simple',
        'https://mirrors.aliyun.com/pypi/simple/',
        'https://pypi.mirrors.ustc.edu.cn/simple/',
        'https://pypi.org/simple',
    ]

    def _pip_install_pkg(self, pkg_name, extra_args=None):
        """通过 pip 安装 Python 包，依次尝试多个镜像源"""
        import subprocess, sys
        mirrors = self._PYPI_MIRRORS
        for mirror in mirrors:
            host = mirror.split('/')[2]
            cmd = [sys.executable, '-m', 'pip', 'install', pkg_name, '-q',
                   '-i', mirror, '--trusted-host', host]
            if extra_args:
                cmd.extend(extra_args)
            self.log(f"  安装 {pkg_name} (镜像: {host}) ...")
            try:
                r = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
                if r.returncode == 0:
                    self.log(f"    {pkg_name} 安装成功")
                    return True
                self.log(f"    {host} 失败，尝试下一个")
            except subprocess.TimeoutExpired:
                self.log(f"    {host} 超时，尝试下一个")
        return False

    def _install_dependencies(self):
        """安装翻译所需的 Python 依赖包（transformers、sentencepiece、torch）"""
        install_any = False
        for pkg_name, pip_name, extra in [
            ('transformers', 'transformers', None),
            ('sentencepiece', 'sentencepiece', None),
        ]:
            try:
                __import__(pkg_name)
            except ImportError:
                self.log(f"  缺少 {pkg_name}，尝试自动安装...")
                if not self._pip_install_pkg(pip_name, extra_args=extra):
                    return False
                install_any = True

        if install_any:
            import importlib
            for pkg_name in ['transformers', 'sentencepiece']:
                importlib.invalidate_caches()
                __import__(pkg_name)

        try:
            import torch
            self.log(f"  torch: {torch.__version__}")
        except ImportError:
            self.log(f"  缺少 torch，尝试自动安装 (CPU版)...")
            ok = self._pip_install_pkg('torch', extra_args=['--index-url', 'https://download.pytorch.org/whl/cpu'])
            if not ok:
                self.log("  torch 安装失败，翻译将不可用")
                return False
            import importlib
            importlib.invalidate_caches()
            import torch

        return True

    def _ensure_models_downloaded(self, src_lang):
        """确保翻译模型已下载，根据源语言确定需要哪些模型"""
        from src.core.engine.local_translator import MULTILINGUAL_MODEL

        needs_models = []
        if src_lang == 'ja':
            needs_models.append(('ja', MULTILINGUAL_MODEL))
            needs_models.append(('en', None))
        elif src_lang in ['en']:
            needs_models.append(('en', None))
        else:
            needs_models.append(('any', MULTILINGUAL_MODEL))

        for lang, forced_name in needs_models:
            if forced_name == MULTILINGUAL_MODEL:
                if not self.translator.is_model_downloaded('ja'):
                    self.log(f"  多语言模型 {MULTILINGUAL_MODEL} 未下载，自动下载中...")
                    source = self.cfg.get_server_config().get('download_source', 'auto')
                    success = self.translator.download_model('ja', source=source)
                    if not success:
                        self.log(f"  多语言模型 {MULTILINGUAL_MODEL} 下载失败")
                        return False
                else:
                    self.log(f"  多语言模型 {MULTILINGUAL_MODEL} 已就绪")
            else:
                display_name = self.translator._get_model_name(lang)
                if not display_name:
                    self.log(f"  不支持的语言 {lang}")
                    return False
                if not self.translator.is_model_downloaded(lang):
                    self.log(f"  翻译模型 {display_name} 未下载，自动下载中...")
                    source = self.cfg.get_server_config().get('download_source', 'auto')
                    success = self.translator.download_model(lang, source=source)
                    if not success:
                        self.log(f"  翻译模型 {display_name} 下载失败")
                        return False
                else:
                    self.log(f"  翻译模型 {display_name} 已就绪")
        return True

    def _ensure_translation_deps(self, src_lang):
        """检查翻译依赖（Python 包 + 模型文件），确保翻译可执行"""
        self.log(f"检查翻译依赖 (源语言: {src_lang}) ...")
        if not self._install_dependencies():
            return False
        if not self._ensure_models_downloaded(src_lang):
            return False
        return True

    def _ensure_simplified_chinese(self, content):
        """将文本中的繁体字转换为简体字"""
        try:
            result = content
            for old, new in _SORTED_TRAD_SIMP_ITEMS:
                result = result.replace(old, new)
            return result
        except Exception as e:
            logger.warning("繁简转换失败: %s", e)
            return content

    def _translate_vtt(self, src, dst, src_lang):
        if not self._ensure_translation_deps(src_lang):
            self.log("翻译前置条件不满足，复制原字幕")
            import shutil
            shutil.copy2(src, dst)
            return

        entries = self._parse_vtt_captions(src)
        if not entries:
            self.log("翻译失败：无法解析 VTT 文件")
            import shutil
            shutil.copy2(src, dst)
            return

        total = len(entries)
        texts = [e[2] for e in entries]
        self.log(f"批量翻译 {total} 条字幕 (源语言: {src_lang} -> 中文) ...")
        try:
            translated = self.translator.translate_batch(
                texts, source_lang=src_lang, target_lang='zh', batch_size=32
            )
        except Exception as e:
            # 翻译过程抛出异常，记录结构化错误信息后重新抛出，由上层捕获并写入 task.error
            last_err = self.translator.get_last_error() if hasattr(self.translator, 'get_last_error') else None
            if last_err:
                err_msg = f"翻译失败：{last_err.get('model', '未知模型')} 加载失败 - {last_err.get('exception_summary', str(e)[:200])}"
            else:
                err_msg = f"翻译失败：{type(e).__name__} - {str(e)[:200]}"
            self.log(err_msg)
            raise RuntimeError(err_msg) from e

        translated = [self._ensure_simplified_chinese(t) for t in translated]

        translated_count = sum(1 for o, t in zip(texts, translated) if o.strip() and t.strip() and t != o)
        with open(dst, 'w', encoding='utf-8') as f:
            f.write('WEBVTT\n\n')
            for i, (start, end, _) in enumerate(entries):
                trans_text = translated[i] if i < len(translated) else texts[i]
                f.write(f'{start} --> {end}\n{trans_text}\n\n')

        if translated_count == 0:
            self.log("警告：所有字幕均未被翻译，可能模型加载失败")
        else:
            self.log(f"翻译完成: {translated_count}/{total} 条已翻译，保存至 {dst}")
