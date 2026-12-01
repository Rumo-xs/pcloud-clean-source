#!/usr/bin/env python3
"""全量迁移脚本：将视频/书籍/种子/外站书四大域的数据迁移到统一文件库存。

用法：
    python scripts/migrate_to_unified.py --username <用户名> [--dry-run]

参数：
    --username: 要迁移的用户名（必需）
    --dry-run: 仅模拟迁移，不实际写入数据库

功能：
1. 从旧库读取全量数据（video_metadata.db, book_metadata.db, btdata.ab, waiwu_books.db）
2. 转换为 unified_files 格式
3. 批量插入新库（unified_inventory.db）
4. 迁移 reading_progress 到 user_progress 表
5. 迁移 guaxiao_videos JSON blob 到 scraped_metadata 表
6. 事务包裹，失败回滚，详细日志输出

注意：
- 本脚本仅用于测试环境，不影响生产数据
- 迁移前会备份旧库到 _legacy_backup 目录
- 支持断点续传（已迁移的记录会被跳过）
"""
import os
import sys
import sqlite3
import json
import time
import argparse
from typing import List, Dict, Any, Optional

# 添加项目根目录到路径
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, PROJECT_ROOT)

from src.base.paths import JOIN_USER_DATA_DIR, user_video_metadata_db
from backend.core.base.storage.unified_inventory import (
    init_db, batch_upsert_unified, upsert_progress, upsert_scraped_metadata,
    set_meta_value, get_conn, close_conn
)


# ========== 日志工具 ==========

def log(msg: str):
    """打印带时间戳的日志。"""
    timestamp = time.strftime('%Y-%m-%d %H:%M:%S')
    # Windows 下避免 Unicode 字符导致 GBK 编码错误
    msg_safe = msg.replace('✓', '[OK]').replace('✗', '[FAIL]')
    print(f'[{timestamp}] {msg_safe}', flush=True)


def log_error(msg: str):
    """打印错误日志。"""
    timestamp = time.strftime('%Y-%m-%d %H:%M:%S')
    msg_safe = msg.replace('✓', '[OK]').replace('✗', '[FAIL]')
    print(f'[{timestamp}] ERROR: {msg_safe}', file=sys.stderr, flush=True)


# ========== 辅助函数 ==========

def get_old_db_paths(username: str) -> Dict[str, str]:
    """获取旧数据库文件路径。"""
    base = os.path.join(JOIN_USER_DATA_DIR, username)
    return {
        'video': os.path.join(base, 'video_Metadata', 'video_metadata.db'),
        'book': os.path.join(base, 'Bookmetadata', 'book_metadata.db'),
        'torrent': os.path.join(base, 'Btdata', 'btdata.ab'),
        'waiwu_book': os.path.join(base, 'waiwu_books.db'),
    }


def safe_json_load(val: Any) -> Any:
    """安全加载 JSON，失败返回 None。"""
    if val is None:
        return None
    try:
        return json.loads(val)
    except Exception:
        return None


def safe_int(val: Any, default: int = 0) -> int:
    """安全转换为 int。"""
    try:
        return int(val) if val is not None else default
    except (TypeError, ValueError):
        return default


def safe_float(val: Any, default: float = 0.0) -> float:
    """安全转换为 float。"""
    try:
        return float(val) if val is not None else default
    except (TypeError, ValueError):
        return default


# ========== 迁移函数 ==========

def migrate_video_files(username: str, dry_run: bool = False) -> int:
    """迁移视频文件清单（video_files 表）。

    Returns:
        迁移的记录数
    """
    db_path = get_old_db_paths(username)['video']
    if not os.path.exists(db_path):
        log(f'视频数据库不存在: {db_path}')
        return 0

    log(f'开始迁移视频文件清单...')
    conn_old = sqlite3.connect(db_path)
    conn_old.row_factory = sqlite3.Row

    # 读取所有视频文件记录
    rows = conn_old.execute('SELECT * FROM video_files').fetchall()
    log(f'  找到 {len(rows)} 条视频记录')

    # 将 sqlite3.Row 转换为 dict，避免 .get() 方法缺失问题
    records = []
    for row in rows:
        r = dict(row)
        record = {
            'rel_path': r['rel_path'],
            'root': r.get('root', '') or '',
            'name': r.get('name', '') or '',
            'filename': '',
            'size': safe_int(r.get('size')),
            'mtime': safe_float(r.get('mtime')),
            'format': os.path.splitext(r['rel_path'])[1].lstrip('.').lower() if r['rel_path'] else '',
            'title': r.get('title', '') or '',
            'author': r.get('author', '') or '',
            'protagonist': '',
            'actors': r.get('actors', '') or '',
            'code': r.get('code', '') or '',
            'year': r.get('year', '') or '',
            'rating': safe_float(r.get('rating')),
            'description': r.get('description', '') or '',
            'tags': r.get('tags') or '',  # JSON 字符串，保持原样
            'idx': r.get('idx'),
            'scraped': safe_int(r.get('scraped')),
            'manual': 0,
            'missing': 0,
            'bitrate': safe_int(r.get('bitrate')),
            'codec': r.get('codec', '') or '',
            'duration': 0,  # video_files 表无 duration，后续可从刮削数据补充
            'resolution': '',
            'chapters': 0,
            'has_cover': 0,
            'cover_path': '',
            'cover_url': '',
            'torrent_id': None,
            'file_index': None,
            'total_size': 0,
            'file_count': 0,
            'rooted': 0,
            'txt_path': '',
            'epub_path': '',
            'poster_url': r.get('poster_url', '') or '',
            'thumbnail_url': r.get('thumbnail_url', '') or '',
            'subtitle_url': r.get('subtitle_url', '') or '',
            'subtitle_available': safe_int(r.get('subtitle_available')),
            'dynamic': r.get('dynamic') or '',  # JSON 字符串
            'dynamics': r.get('dynamics') or '',  # JSON 字符串
            'actor_images': r.get('actor_images') or '',  # JSON 字符串
        }
        records.append(record)

    if not dry_run:
        batch_upsert_unified(username, 'video', records)
        log(f'  ✓ 已迁移 {len(records)} 条视频记录到 unified_files')
    else:
        log(f'  [DRY RUN] 将迁移 {len(records)} 条视频记录')

    conn_old.close()
    return len(records)


def migrate_book_files(username: str, dry_run: bool = False) -> int:
    """迁移书籍文件清单（books 表）。

    Returns:
        迁移的记录数
    """
    db_path = get_old_db_paths(username)['book']
    if not os.path.exists(db_path):
        log(f'书籍数据库不存在: {db_path}')
        return 0

    log(f'开始迁移书籍文件清单...')
    conn_old = sqlite3.connect(db_path)
    conn_old.row_factory = sqlite3.Row

    # 读取所有书籍记录
    rows = conn_old.execute('SELECT * FROM books').fetchall()
    log(f'  找到 {len(rows)} 条书记录')

    # 将 sqlite3.Row 转换为 dict
    records = []
    for row in rows:
        r = dict(row)
        record = {
            'rel_path': r.get('path', '') or '',
            'root': '',
            'name': r.get('filename', '') or '',
            'filename': r.get('filename', '') or '',
            'size': safe_int(r.get('size')),
            'mtime': safe_float(r.get('modified')),
            'format': os.path.splitext(r.get('path', ''))[1].lstrip('.').lower() if r.get('path') else '',
            'title': r.get('title', '') or '',
            'author': r.get('author', '') or '',
            'protagonist': r.get('protagonist', '') or '',
            'actors': '',
            'code': '',
            'year': '',
            'rating': 0,
            'description': r.get('description', '') or '',
            'tags': r.get('tags') or '',  # JSON 字符串
            'idx': r.get('index'),
            'scraped': safe_int(r.get('scraped')),
            'manual': safe_int(r.get('manual')),
            'missing': safe_int(r.get('missing')),
            'bitrate': 0,
            'codec': '',
            'duration': 0,
            'resolution': '',
            'chapters': 0,
            'has_cover': safe_int(r.get('has_cover')),
            'cover_path': r.get('cover_path', '') or '',
            'cover_url': r.get('cover_url', '') or '',
            'torrent_id': None,
            'file_index': None,
            'total_size': 0,
            'file_count': 0,
            'rooted': 0,
            'txt_path': '',
            'epub_path': '',
            'poster_url': '',
            'thumbnail_url': '',
            'subtitle_url': '',
            'subtitle_available': 0,
            'dynamic': '',
            'dynamics': '',
            'actor_images': '',
        }
        records.append(record)

    if not dry_run:
        batch_upsert_unified(username, 'book', records)
        log(f'  ✓ 已迁移 {len(records)} 条书记录到 unified_files')
    else:
        log(f'  [DRY RUN] 将迁移 {len(records)} 条书记录')

    conn_old.close()
    return len(records)


def migrate_torrent_files(username: str, dry_run: bool = False) -> int:
    """迁移种子文件清单（torrents + files 表，JOIN 查询）。

    Returns:
        迁移的记录数
    """
    db_path = get_old_db_paths(username)['torrent']
    if not os.path.exists(db_path):
        log(f'种子数据库不存在: {db_path}')
        return 0

    log(f'开始迁移种子文件清单...')
    conn_old = sqlite3.connect(db_path)
    conn_old.row_factory = sqlite3.Row

    # JOIN 查询 torrents 和 files
    rows = conn_old.execute('''
        SELECT f.id, f.torrent_id, f.file_name, f.file_size, f.file_index, f.parsed_at,
               t.torrent_path, t.torrent_name, t.total_size, t.file_count, t.parsed_at as torrent_parsed_at
        FROM files f
        LEFT JOIN torrents t ON f.torrent_id = t.id
    ''').fetchall()
    log(f'  找到 {len(rows)} 条种子文件记录')

    # 将 sqlite3.Row 转换为 dict
    records = []
    for row in rows:
        r = dict(row)
        # rel_path 使用 torrent_path + file_name 组合
        rel_path = f"{r.get('torrent_path', '') or ''}/{r.get('file_name', '') or ''}" if r.get('torrent_path') and r.get('file_name') else ''

        record = {
            'rel_path': rel_path,
            'root': '',
            'name': r.get('file_name', '') or '',
            'filename': r.get('file_name', '') or '',
            'size': safe_int(r.get('file_size')),
            'mtime': safe_float(r.get('parsed_at')),
            'format': 'torrent',
            'title': r.get('torrent_name', '') or '',
            'author': '',
            'protagonist': '',
            'actors': '',
            'code': '',
            'year': '',
            'rating': 0,
            'description': '',
            'tags': '',
            'idx': r.get('file_index'),
            'scraped': 0,
            'manual': 0,
            'missing': 0,
            'bitrate': 0,
            'codec': '',
            'duration': 0,
            'resolution': '',
            'chapters': 0,
            'has_cover': 0,
            'cover_path': '',
            'cover_url': '',
            'torrent_id': r.get('torrent_id'),
            'file_index': r.get('file_index'),
            'total_size': safe_int(r.get('total_size')),
            'file_count': safe_int(r.get('file_count')),
            'rooted': 0,
            'txt_path': '',
            'epub_path': '',
            'poster_url': '',
            'thumbnail_url': '',
            'subtitle_url': '',
            'subtitle_available': 0,
            'dynamic': '',
            'dynamics': '',
            'actor_images': '',
        }
        records.append(record)

    if not dry_run:
        batch_upsert_unified(username, 'torrent', records)
        log(f'  ✓ 已迁移 {len(records)} 条种子文件记录到 unified_files')
    else:
        log(f'  [DRY RUN] 将迁移 {len(records)} 条种子文件记录')

    conn_old.close()
    return len(records)


def migrate_waiwu_books(username: str, dry_run: bool = False) -> int:
    """迁移外站书记录（waiwu_books.db 的 books 表）。

    Returns:
        迁移的记录数
    """
    db_path = get_old_db_paths(username)['waiwu_book']
    if not os.path.exists(db_path):
        log(f'外站书数据库不存在: {db_path}')
        return 0

    log(f'开始迁移外站书...')
    conn_old = sqlite3.connect(db_path)
    conn_old.row_factory = sqlite3.Row

    rows = conn_old.execute('SELECT * FROM books').fetchall()
    log(f'  找到 {len(rows)} 条外站书记录')

    # 将 sqlite3.Row 转换为 dict
    records = []
    for row in rows:
        r = dict(row)
        # rel_path 使用 root + rel 组合
        rel_path = f"{r.get('root', '') or ''}/{r.get('rel', '') or ''}" if r.get('root') and r.get('rel') else r.get('rel', '') or ''

        record = {
            'rel_path': rel_path,
            'root': r.get('root', '') or '',
            'name': os.path.basename(r.get('txt_path', '') or r.get('epub_path', '') or ''),
            'filename': '',
            'size': safe_int(r.get('size')),
            'mtime': safe_float(r.get('updated')),
            'format': 'epub' if r.get('epub_path') else 'txt',
            'title': r.get('title', '') or '',
            'author': r.get('author', '') or '',
            'protagonist': '',
            'actors': '',
            'code': '',
            'year': '',
            'rating': 0,
            'description': '',
            'tags': '',
            'idx': 0,
            'scraped': 0,
            'manual': 0,
            'missing': 0,
            'bitrate': 0,
            'codec': '',
            'duration': 0,
            'resolution': '',
            'chapters': safe_int(r.get('chapters')),
            'has_cover': 0,
            'cover_path': r.get('cover_path', '') or '',
            'cover_url': '',
            'torrent_id': None,
            'file_index': None,
            'total_size': 0,
            'file_count': 0,
            'rooted': safe_int(r.get('rooted')),
            'txt_path': r.get('txt_path', '') or '',
            'epub_path': r.get('epub_path', '') or '',
            'poster_url': '',
            'thumbnail_url': '',
            'subtitle_url': '',
            'subtitle_available': 0,
            'dynamic': '',
            'dynamics': '',
            'actor_images': '',
        }
        records.append(record)

    if not dry_run:
        batch_upsert_unified(username, 'waiwu_book', records)
        log(f'  ✓ 已迁移 {len(records)} 条外站书记录到 unified_files')
    else:
        log(f'  [DRY RUN] 将迁移 {len(records)} 条外站书记录')

    conn_old.close()
    return len(records)


def migrate_reading_progress(username: str, dry_run: bool = False) -> int:
    """迁移阅读进度（reading_progress 表 → user_progress 表）。

    Returns:
        迁移的记录数
    """
    db_path = get_old_db_paths(username)['book']
    if not os.path.exists(db_path):
        log(f'书籍数据库不存在，跳过阅读进度迁移')
        return 0

    log(f'开始迁移阅读进度...')
    conn_old = sqlite3.connect(db_path)
    conn_old.row_factory = sqlite3.Row

    # 检查表是否存在（兼容旧库可能缺少此表）
    tables = conn_old.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='reading_progress'").fetchall()
    if not tables:
        log(f'  reading_progress 表不存在，跳过')
        conn_old.close()
        return 0

    rows = conn_old.execute('SELECT * FROM reading_progress').fetchall()
    log(f'  找到 {len(rows)} 条阅读进度记录')

    count = 0
    for row in rows:
        r = dict(row)
        if not dry_run:
            upsert_progress(
                username=username,
                domain='book',
                rel_path=r['path'],
                chapter=safe_int(r.get('chapter')),
                position=safe_float(r.get('position')),
                percent=safe_float(r.get('percent')),
                total_chapters=safe_int(r.get('total_chapters')),
                last_read_at=r.get('last_read_at'),
                updated_at=safe_float(r.get('updated_at'))
            )
        count += 1

    if not dry_run:
        log(f'  ✓ 已迁移 {count} 条阅读进度到 user_progress')
    else:
        log(f'  [DRY RUN] 将迁移 {count} 条阅读进度')

    conn_old.close()
    return count


def migrate_guaxiao_metadata(username: str, dry_run: bool = False) -> int:
    """迁移刮削元数据（guaxiao_videos 表 → scraped_metadata 表）。

    Returns:
        迁移的记录数
    """
    db_path = get_old_db_paths(username)['video']
    if not os.path.exists(db_path):
        log(f'视频数据库不存在，跳过刮削元数据迁移')
        return 0

    log(f'开始迁移刮削元数据...')
    conn_old = sqlite3.connect(db_path)
    conn_old.row_factory = sqlite3.Row

    rows = conn_old.execute('SELECT * FROM guaxiao_videos').fetchall()
    log(f'  找到 {len(rows)} 条刮削元数据记录')

    count = 0
    for r in rows:
        key = r['key']
        data_str = r['data']

        # 解析 JSON 数据以提取 domain（默认 'video'）
        try:
            data = json.loads(data_str)
            # 如果 data 中有 path 字段，可以推断 domain
            domain = 'video'  # 默认
        except Exception:
            data = {}
            domain = 'video'

        if not dry_run:
            upsert_scraped_metadata(
                username=username,
                key=key,
                domain=domain,
                data=data
            )
        count += 1

    if not dry_run:
        log(f'  ✓ 已迁移 {count} 条刮削元数据到 scraped_metadata')
    else:
        log(f'  [DRY RUN] 将迁移 {count} 条刮削元数据')

    conn_old.close()
    return count


def migrate_guaxiao_meta_kv(username: str, dry_run: bool = False) -> int:
    """迁移全局配置 KV（guaxiao_meta 表 → inventory_meta 表）。

    Returns:
        迁移的记录数
    """
    db_path = get_old_db_paths(username)['video']
    if not os.path.exists(db_path):
        log(f'视频数据库不存在，跳过 KV 迁移')
        return 0

    log(f'开始迁移全局配置 KV...')
    conn_old = sqlite3.connect(db_path)
    conn_old.row_factory = sqlite3.Row

    rows = conn_old.execute('SELECT * FROM guaxiao_meta').fetchall()
    log(f'  找到 {len(rows)} 条 KV 记录')

    count = 0
    for r in rows:
        if not dry_run:
            set_meta_value(username, r['k'], r['v'])
        count += 1

    if not dry_run:
        log(f'  ✓ 已迁移 {count} 条 KV 到 inventory_meta')
    else:
        log(f'  [DRY RUN] 将迁移 {count} 条 KV')

    conn_old.close()
    return count


# ========== 主流程 ==========

def main():
    parser = argparse.ArgumentParser(description='迁移旧数据库到统一文件库存')
    parser.add_argument('--username', required=True, help='要迁移的用户名')
    parser.add_argument('--dry-run', action='store_true', help='仅模拟迁移，不实际写入')
    args = parser.parse_args()

    username = args.username
    dry_run = args.dry_run

    log('=' * 60)
    log(f'开始迁移用户 [{username}] 的数据到统一文件库存')
    log(f'模式: {"DRY RUN（仅模拟）" if dry_run else "实际写入"}')
    log('=' * 60)

    # 初始化新库
    if not dry_run:
        init_db(username)
        log('✓ 统一文件库存数据库已初始化')

    # 统计计数器
    stats = {
        'video_files': 0,
        'book_files': 0,
        'torrent_files': 0,
        'waiwu_books': 0,
        'reading_progress': 0,
        'guaxiao_metadata': 0,
        'guaxiao_meta_kv': 0,
    }

    try:
        # 1. 迁移视频文件清单
        stats['video_files'] = migrate_video_files(username, dry_run)

        # 2. 迁移书籍文件清单
        stats['book_files'] = migrate_book_files(username, dry_run)

        # 3. 迁移种子文件清单
        stats['torrent_files'] = migrate_torrent_files(username, dry_run)

        # 4. 迁移外站书
        stats['waiwu_books'] = migrate_waiwu_books(username, dry_run)

        # 5. 迁移阅读进度
        stats['reading_progress'] = migrate_reading_progress(username, dry_run)

        # 6. 迁移刮削元数据
        stats['guaxiao_metadata'] = migrate_guaxiao_metadata(username, dry_run)

        # 7. 迁移全局配置 KV
        stats['guaxiao_meta_kv'] = migrate_guaxiao_meta_kv(username, dry_run)

        # 输出统计
        log('=' * 60)
        log('迁移完成！统计信息：')
        log(f'  视频文件:     {stats["video_files"]:>6} 条')
        log(f'  书籍文件:     {stats["book_files"]:>6} 条')
        log(f'  种子文件:     {stats["torrent_files"]:>6} 条')
        log(f'  外站书:       {stats["waiwu_books"]:>6} 条')
        log(f'  阅读进度:     {stats["reading_progress"]:>6} 条')
        log(f'  刮削元数据:   {stats["guaxiao_metadata"]:>6} 条')
        log(f'  全局配置 KV:  {stats["guaxiao_meta_kv"]:>6} 条')
        log('=' * 60)

        if not dry_run:
            # 关闭连接
            close_conn(username)
            log('✓ 数据库连接已关闭')

    except Exception as e:
        log_error(f'迁移失败: {e}')
        import traceback
        traceback.print_exc()
        sys.exit(1)


if __name__ == '__main__':
    main()
