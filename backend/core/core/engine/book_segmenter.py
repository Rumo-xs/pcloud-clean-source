import os
import logging
import re
from collections import Counter

logger = logging.getLogger('book_segmenter')

# 停用词表路径
STOPWORDS_PATH = os.path.join(os.path.dirname(__file__), 'stopwords.txt')

# 内置基础停用词（文件不存在时使用）
_DEFAULT_STOPWORDS = set([
    '的', '了', '在', '是', '我', '有', '和', '就', '不', '人', '都', '一', '一个',
    '上', '也', '很', '到', '说', '要', '去', '你', '会', '着', '没有', '看', '好',
    '自己', '这', '那', '他', '她', '它', '们', '这个', '那个', '什么', '怎么',
    '可以', '但是', '因为', '所以', '如果', '虽然', '已', '又', '还', '再',
    '把', '被', '让', '使', '给', '为', '对', '跟', '和', '与', '或', '及',
    '而', '且', '并', '或者', '以及', '但是', '不过', '只是', '只有', '只要',
    '一', '二', '三', '四', '五', '六', '七', '八', '九', '十', '百', '千', '万',
    '个', '些', '种', '样', '次', '回', '场', '件', '条', '块', '本', '页',
    '啊', '呢', '吧', '嘛', '哦', '嗯', '呀', '哇', '哈', '嘿',
    '一下', '一些', '一种', '一样', '一直', '一定', '一般', '一起', '一下',
])

_stopwords_cache = None
_tokenizer_cache = {}  # {backend: tokenizer_instance}


def _load_stopwords():
    """加载停用词表，优先从文件加载，失败则用内置表"""
    global _stopwords_cache
    if _stopwords_cache is not None:
        return _stopwords_cache

    stopwords = set(_DEFAULT_STOPWORDS)
    try:
        if os.path.isfile(STOPWORDS_PATH):
            with open(STOPWORDS_PATH, 'r', encoding='utf-8') as f:
                for line in f:
                    word = line.strip()
                    if word and not word.startswith('#'):
                        stopwords.add(word)
    except Exception as e:
        logger.warning(f'加载停用词文件失败，使用内置表: {e}')

    _stopwords_cache = stopwords
    return stopwords


def is_backend_available(backend='jieba'):
    """检测分词后端是否已安装可用

    Args:
        backend: 'jieba' 或 'hanlp'
    Returns:
        bool: 是否可用
    """
    try:
        if backend == 'jieba':
            import jieba
            return True
        elif backend == 'hanlp':
            import hanlp
            return True
        return False
    except ImportError:
        return False
    except Exception as e:
        logger.warning(f'检测分词后端 {backend} 失败: {e}')
        return False


def segment_jieba(text):
    """使用 jieba 分词

    Args:
        text: 待分词文本
    Returns:
        list[str]: 分词结果（含停用词过滤前的全部词）
    """
    import jieba
    # 精确模式
    return list(jieba.cut(text, cut_all=False))


def segment_hanlp(text):
    """使用 hanlp 2.x 分词（需要 tensorflow 或兼容的 torch 环境）

    Args:
        text: 待分词文本
    Returns:
        list[str]: 分词结果
    Raises:
        RuntimeError: HanLP 模型加载失败
    """
    import hanlp
    try:
        # HanLP 2.x: tok 模块（非 tokens）
        # 优先使用轻量模型，失败则抛出异常由调用方降级到 jieba
        tokenizer = hanlp.load(hanlp.pretrained.tok.COARSE_ELECTRA_SMALL_ZH)
        results = tokenizer(text)
        if isinstance(results, list) and results and isinstance(results[0], str):
            return results
        flat = []
        for item in results:
            if isinstance(item, list):
                flat.extend(item)
            else:
                flat.append(str(item))
        return flat
    except Exception as e:
        raise RuntimeError(f'HanLP 分词失败（请安装 hanlp[full] 或使用 jieba）: {e}')


def _split_sentences(text):
    """中文句子切分（按。！？；…等切分）"""
    # 保留分隔符
    parts = re.split(r'([。！？；…\!\?\.;])', text)
    sentences = []
    current = ''
    for part in parts:
        if part:
            current += part
            if part in '。！？；…!?.;':
                s = current.strip()
                if s:
                    sentences.append(s)
                current = ''
    if current.strip():
        sentences.append(current.strip())
    return sentences


def extract_top_words(text, top_n=50, backend='jieba'):
    """提取前 N 个高频词及所在句子

    Args:
        text: 待分析文本
        top_n: 返回的高频词数量，默认 50
        backend: 分词后端 'jieba' 或 'hanlp'（hanlp 失败自动降级到 jieba）
    Returns:
        list[dict]: [{word, count, sentences: [str, ...]}]，每个词最多 3 个例句
    """
    if not text or not text.strip():
        return []

    used_backend = backend
    words = None

    if backend == 'hanlp' and is_backend_available('hanlp'):
        try:
            words = segment_hanlp(text)
        except Exception as e:
            logger.warning(f'HanLP 分词失败，降级到 jieba: {e}')
            used_backend = 'jieba'
            words = None

    if words is None:
        if not is_backend_available('jieba'):
            raise RuntimeError('jieba 分词后端不可用，请先安装')
        words = segment_jieba(text)
        used_backend = 'jieba'

    # 加载停用词
    stopwords = _load_stopwords()

    # 过滤：去空白、去停用词、去纯数字/标点、过滤无效字符
    filtered = []
    for w in words:
        w = w.strip()
        if not w:
            continue
        if w in stopwords:
            continue
        # 纯数字跳过
        if w.isdigit():
            continue
        # 检查是否包含有效中文字符
        has_chinese = any('\u4e00' <= c <= '\u9fff' for c in w)
        if not has_chinese:
            # 非中文词（英文等）要求长度>=3且不含特殊符号
            if len(w) < 3 or not w.replace('-', '').replace('_', '').isalnum():
                continue
        else:
            # 中文词要求长度>=2（单汉字通常无意义）
            if len(w) < 2:
                continue
        # 过滤纯标点和特殊字符
        if re.match(r'^[\W_]+$', w):
            continue
        filtered.append(w)

    # 统计高频词
    counter = Counter(filtered)
    top_words = counter.most_common(top_n)

    if not top_words:
        return []

    # 为每个高频词查找例句（最多 3 句）
    sentences = _split_sentences(text)
    result = []
    for word, count in top_words:
        word_sentences = []
        for s in sentences:
            if word in s:
                # 截断过长句子
                if len(s) > 200:
                    # 找到词的位置，截取上下文
                    idx = s.find(word)
                    start = max(0, idx - 50)
                    end = min(len(s), idx + len(word) + 50)
                    s = '...' + s[start:end] + '...'
                word_sentences.append(s)
                if len(word_sentences) >= 3:
                    break
        result.append({
            'word': word,
            'count': count,
            'sentences': word_sentences
        })

    return result
