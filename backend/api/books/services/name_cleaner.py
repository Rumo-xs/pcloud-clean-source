"""书籍文件名清洗算法（纯函数，无 Flask / 无 sqlite3 / 无文件写入）。

单一职责：给定「文件名 + 文件大小 + 一套清洗规则」，解析出题材 / 作者 / 书名 / 体积标签。

解析顺序（与规则语义强相关，不可随意调换）：
1. 去扩展名，得到 base
2. 按 strip_fields（字面量）与 strip_regex（正则）剔除无用字段
3. 仅在 **开头** 出现的 【xx】/[xx]/（xx）等括号 → 题材/标签（可连续多组）
4. 分隔符（默认 - _ 等）之后的短片段 → 作者
5. 关键词映射兜底：命中预设字符则映射为题材
6. 剩余内容 → 书名
7. 题材/作者仍为空 → 填 default_genre / default_author（默认「未知」）
8. 按文件体积追加 短篇/中篇/长篇 标签（与题材共存，tags 不唯一）
"""
import os
import re

# ============ 规则 Schema 与默认值 ============

DEFAULT_BRACKETS = ['【】', '[]', '（）', '()', '《》', '〖〗', '「」']
DEFAULT_AUTHOR_SEPS = ['-', '－', '—', '_', ' by ', '@', '作者']
DEFAULT_SIZE_RULES = [
    {'max_kb': 50, 'tag': '短篇'},
    {'max_kb': 500, 'tag': '中篇'},
    {'max_kb': 0, 'tag': '长篇'},  # max_kb <= 0 表示「无上限」，必须放最后
]
DEFAULT_TRIM_CHARS = ' 　-_.·—–~、,，'

# 题材内部再拆分的分隔符（【玄幻/都市】→ 玄幻, 都市）
_GENRE_SPLIT = re.compile(r'[/／、,，|｜]+')

DEFAULT_RULE = {
    'name': '默认规则',
    'strip_fields': ['精校版', '完结', '全本', '未删减', 'txt下载', '免费阅读'],
    'strip_regex': [],
    'genre_brackets': list(DEFAULT_BRACKETS),
    'genre_bracket_anywhere': False,
    'author_seps': list(DEFAULT_AUTHOR_SEPS),
    'author_max_len': 20,
    'keyword_genres': [],
    'keyword_mode': 'fallback',  # fallback = 仅无题材时生效；always = 总是追加
    'size_tag_enabled': True,
    'size_rules': [dict(r) for r in DEFAULT_SIZE_RULES],
    'default_genre': '未知',
    'default_author': '未知',
    'title_trim_chars': DEFAULT_TRIM_CHARS,
}


def _as_str_list(value, fallback):
    """把任意输入规整为去空的字符串列表，非法时返回 fallback 的拷贝。"""
    if not isinstance(value, list):
        return list(fallback)
    out = []
    for item in value:
        if item is None:
            continue
        text = str(item).strip()
        if text and text not in out:
            out.append(text)
    return out


def normalize_rule(rule):
    """补全缺失字段，保证下游算法拿到的规则形状稳定。"""
    rule = rule if isinstance(rule, dict) else {}
    out = dict(DEFAULT_RULE)
    out['name'] = str(rule.get('name') or DEFAULT_RULE['name']).strip() or DEFAULT_RULE['name']
    out['strip_fields'] = _as_str_list(rule.get('strip_fields'), [])
    out['strip_regex'] = _as_str_list(rule.get('strip_regex'), [])
    out['genre_brackets'] = [b for b in _as_str_list(rule.get('genre_brackets'), DEFAULT_BRACKETS) if len(b) == 2]
    out['genre_bracket_anywhere'] = bool(rule.get('genre_bracket_anywhere'))
    out['author_seps'] = _as_str_list(rule.get('author_seps'), DEFAULT_AUTHOR_SEPS)
    try:
        out['author_max_len'] = max(1, int(rule.get('author_max_len') or 20))
    except (TypeError, ValueError):
        out['author_max_len'] = 20

    mappings = []
    for item in (rule.get('keyword_genres') or []):
        if not isinstance(item, dict):
            continue
        kw = str(item.get('keyword') or '').strip()
        genre = str(item.get('genre') or '').strip()
        if kw and genre:
            mappings.append({'keyword': kw, 'genre': genre})
    out['keyword_genres'] = mappings
    out['keyword_mode'] = 'always' if rule.get('keyword_mode') == 'always' else 'fallback'

    out['size_tag_enabled'] = rule.get('size_tag_enabled', True) is not False
    size_rules = []
    for item in (rule.get('size_rules') or []):
        if not isinstance(item, dict):
            continue
        tag = str(item.get('tag') or '').strip()
        if not tag:
            continue
        try:
            max_kb = float(item.get('max_kb') or 0)
        except (TypeError, ValueError):
            max_kb = 0
        size_rules.append({'max_kb': max_kb, 'tag': tag})
    out['size_rules'] = size_rules or [dict(r) for r in DEFAULT_SIZE_RULES]

    out['default_genre'] = str(rule.get('default_genre') or '未知').strip() or '未知'
    out['default_author'] = str(rule.get('default_author') or '未知').strip() or '未知'
    trim = rule.get('title_trim_chars')
    out['title_trim_chars'] = trim if isinstance(trim, str) and trim else DEFAULT_TRIM_CHARS
    return out


# ============ 分步算法 ============

def strip_fields(text, rule):
    """步骤 2：剔除固定字段与正则片段。"""
    for field in rule['strip_fields']:
        text = re.sub(re.escape(field), '', text, flags=re.IGNORECASE)
    for pattern in rule['strip_regex']:
        try:
            text = re.sub(pattern, '', text, flags=re.IGNORECASE)
        except re.error:
            continue
    return text


def _split_genre(inner):
    return [seg.strip() for seg in _GENRE_SPLIT.split(inner) if seg.strip()]


def extract_genres(text, rule):
    """步骤 3：抽取题材，返回 (剩余文本, 题材列表)。

    默认只认「开头」的括号；genre_bracket_anywhere=True 时全文扫描。
    """
    genres = []
    brackets = rule['genre_brackets']

    while True:
        stripped = text.lstrip()
        hit = False
        for pair in brackets:
            open_ch, close_ch = pair[0], pair[1]
            if not stripped.startswith(open_ch):
                continue
            end = stripped.find(close_ch, 1)
            if end <= 0:
                continue
            genres.extend(_split_genre(stripped[1:end]))
            text = stripped[end + 1:]
            hit = True
            break
        if not hit:
            break

    if rule['genre_bracket_anywhere']:
        for pair in brackets:
            open_ch, close_ch = pair[0], pair[1]
            pattern = re.escape(open_ch) + r'([^' + re.escape(open_ch + close_ch) + r']{1,20})' + re.escape(close_ch)
            for match in re.finditer(pattern, text):
                genres.extend(_split_genre(match.group(1)))
            text = re.sub(pattern, '', text)

    deduped = []
    for genre in genres:
        if genre and genre not in deduped:
            deduped.append(genre)
    return text, deduped


def extract_author(text, rule):
    """步骤 4：取最靠后的分隔符，其后的短片段视为作者。返回 (剩余文本, 作者)。"""
    best_pos, best_sep = -1, ''
    for sep in rule['author_seps']:
        pos = text.rfind(sep)
        if pos > 0 and pos > best_pos:
            best_pos, best_sep = pos, sep
    if best_pos < 0:
        return text, ''

    candidate = text[best_pos + len(best_sep):].strip(rule['title_trim_chars']).strip()
    if not candidate or len(candidate) > rule['author_max_len']:
        return text, ''
    return text[:best_pos], candidate


def map_keyword_genres(source_text, genres, rule):
    """步骤 5：关键词兜底映射。source_text 用未裁剪的原始名，命中率更高。"""
    if rule['keyword_mode'] == 'fallback' and genres:
        return genres
    merged = list(genres)
    for item in rule['keyword_genres']:
        if item['keyword'] in source_text and item['genre'] not in merged:
            merged.append(item['genre'])
    return merged


def pick_size_tag(size_bytes, rule):
    """步骤 8：按体积挑选 短篇/中篇/长篇。"""
    if not rule['size_tag_enabled'] or size_bytes is None:
        return ''
    try:
        kb = float(size_bytes) / 1024.0
    except (TypeError, ValueError):
        return ''
    fallback = ''
    for item in rule['size_rules']:
        if item['max_kb'] <= 0:
            fallback = item['tag']
            continue
        if kb < item['max_kb']:
            return item['tag']
    return fallback or (rule['size_rules'][-1]['tag'] if rule['size_rules'] else '')


def basename_of(path):
    """从完整路径取文件名。注意：clean_name 不会自动做这一步，
    因为题材里合法出现的 '/'（如「（科幻/悬疑）」）会被路径切分误伤，
    所以取 basename 的责任交给调用方。"""
    text = str(path or '').replace('\\', '/')
    return text.rsplit('/', 1)[-1]


def clean_name(filename, size_bytes=None, rule=None):
    """主入口：返回 {title, author, genres, size_tag, tags, format, raw}。

    filename 应当已是文件名（不含目录）。若手上是完整路径，先调用 basename_of()。
    """
    rule = rule if isinstance(rule, dict) and rule.get('_normalized') else normalize_rule(rule or {})
    raw_name = str(filename or '').strip()
    base, ext = os.path.splitext(raw_name)
    fmt = ext[1:].lower() if ext else ''

    text = strip_fields(base, rule)
    text, genres = extract_genres(text, rule)
    text, author = extract_author(text, rule)
    genres = map_keyword_genres(base, genres, rule)

    title = text.strip(rule['title_trim_chars']).strip()
    if not title:
        title = base.strip(rule['title_trim_chars']).strip() or base

    if not genres:
        genres = [rule['default_genre']]
    if not author:
        author = rule['default_author']

    size_tag = pick_size_tag(size_bytes, rule)
    tags = list(genres)
    if size_tag and size_tag not in tags:
        tags.append(size_tag)

    return {
        'raw': raw_name,
        'title': title,
        'author': author,
        'genres': genres,
        'size_tag': size_tag,
        'tags': tags,
        'format': fmt,
    }


def prepare_rule(rule):
    """把规则规整一次并打标，供批量场景复用（避免每条记录重复 normalize）。"""
    normalized = normalize_rule(rule or {})
    normalized['_normalized'] = True
    return normalized
