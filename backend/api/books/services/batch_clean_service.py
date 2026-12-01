"""批量清洗编排服务：路径前缀解析 + 预览生成 + 结果应用。

单一职责：把「目录 → 候选书籍 → 清洗结果」串起来，不含 Flask、不直接写 SQL。
- 路径解析交给 FileManager
- 规则解析交给 name_cleaner
- 数据读写交给 clean_repo
"""
import os
import re

from src.core.file.file_manager import FileManager

from backend.api.books.services.name_cleaner import prepare_rule, clean_name, basename_of
from backend.api.books.services import clean_repo


def resolve_dir_prefix(user, target_dir):
    """把用户选择的目录换算成 books.path 的前缀（@n/rel/）。

    返回 (prefix, label, error)。target_dir 为空表示全部目录（prefix='')。
    """
    target_dir = (target_dir or '').strip()
    if not target_dir:
        return '', '全部目录', ''

    abs_path = FileManager.resolve_path(user, target_dir)
    if not abs_path or not os.path.isdir(abs_path):
        return '', '', f'目录不存在或无权限: {target_dir}'

    bases = FileManager._get_allowed_paths(user)
    abs_norm = os.path.abspath(abs_path)
    for idx, base in enumerate(bases):
        abs_base = os.path.abspath(base)
        try:
            if abs_norm == abs_base:
                prefix = f'@{idx}/'
            elif abs_norm.startswith(abs_base + os.sep):
                rel = os.path.relpath(abs_norm, abs_base).replace('\\', '/')
                prefix = f'@{idx}/{rel}/'
            else:
                continue
        except ValueError:
            continue
        label = os.path.basename(abs_norm.rstrip(os.sep)) or abs_norm
        return prefix, label, ''

    return '', '', '目录不在允许的路径内'


def _to_preview_row(book, rule):
    """单条候选 → 预览行（保留旧值便于对比）。"""
    name = book.get('filename') or basename_of(book.get('path') or '')
    parsed = clean_name(name, book.get('size'), rule)
    protected = bool(book.get('scraped')) and not bool(book.get('manual'))
    return {
        'id': book.get('id'),
        'path': book.get('path'),
        'filename': book.get('filename'),
        'size': book.get('size'),
        'format': book.get('format') or parsed['format'],
        'protected': protected,
        'old_title': book.get('title') or '',
        'old_author': book.get('author') or '',
        'old_tags': book.get('tags') or [],
        'title': parsed['title'],
        'author': parsed['author'],
        'genres': parsed['genres'],
        'size_tag': parsed['size_tag'],
        'tags': parsed['tags'],
        'selected': not protected,
    }


def _split_dir_tag(dir_tag):
    """把「目录默认标签」拆成去重标签列表；支持逗号 / 顿号 / 空格分隔。"""
    if not dir_tag:
        return []
    parts = re.split(r'[,，、\s]+', dir_tag)
    out, seen = [], set()
    for p in parts:
        p = (p or '').strip()
        if p and p not in seen:
            seen.add(p)
            out.append(p)
    return out


def build_preview(username, user, target_dir, rule, include_protected=True, limit=None, offset=0, dir_tag=None):
    """生成批量清洗预览。

    返回 {prefix, label, items, total, protected, shown, truncated, error}
    dir_tag：为该目录每本书统一追加的默认标签（可为空）。
    """
    prefix, label, error = resolve_dir_prefix(user, target_dir)
    if error:
        return {'error': error}

    limit = max(1, int(limit or clean_repo.DEFAULT_PAGE_SIZE))

    stats = clean_repo.count_books_under_prefix(username, prefix)
    books = clean_repo.list_books_under_prefix(
        username, prefix, include_protected=include_protected, limit=limit, offset=offset
    )

    prepared = prepare_rule(rule)
    extra_tags = _split_dir_tag(dir_tag)
    items = []
    for book in books:
        row = _to_preview_row(book, prepared)
        if extra_tags:
            merged = list(row.get('tags') or [])
            for t in extra_tags:
                if t not in merged:
                    merged.append(t)
            row['tags'] = merged
        items.append(row)

    scope_total = stats['total'] if include_protected else max(0, stats['total'] - stats['protected'])
    return {
        'prefix': prefix,
        'label': label,
        'items': items,
        'total': stats['total'],
        'protected': stats['protected'],
        'scope_total': scope_total,
        'shown': len(items),
        'offset': offset,
        'truncated': scope_total > offset + len(items),
        'error': '',
    }


def apply_results(username, results, overwrite=False):
    """应用前端确认后的清洗结果。"""
    cleaned = []
    for item in (results or []):
        if not isinstance(item, dict):
            continue
        if item.get('selected') is False:
            continue
        cleaned.append({
            'id': item.get('id'),
            'title': item.get('title'),
            'author': item.get('author'),
            'tags': item.get('tags'),
        })
    return clean_repo.apply_clean_results(username, cleaned, overwrite=overwrite)


def preview_sample(rule, samples):
    """规则页试算：对若干示例文件名跑一遍清洗，返回结果列表。"""
    prepared = prepare_rule(rule)
    rows = []
    for sample in (samples or [])[:20]:
        if isinstance(sample, dict):
            name = sample.get('name') or ''
            size = sample.get('size')
        else:
            name = str(sample or '')
            size = None
        if not name:
            continue
        parsed = clean_name(name, size, prepared)
        parsed['input'] = name
        rows.append(parsed)
    return rows
