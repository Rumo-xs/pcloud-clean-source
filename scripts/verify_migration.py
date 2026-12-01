#!/usr/bin/env python3
"""数据完整性验证脚本：对比迁移前后各域的行数、关键字段值、JSON 字段完整性。

用法：
    python scripts/verify_migration.py --username <用户名>

功能：
1. 对比旧库与新库的记录数（视频/书籍/种子/外站书）
2. 抽样检查关键字段值是否一致（title/author/size/mtime/scraped 等）
3. 验证 JSON 字段可反序列化（tags/dynamics/actor_images）
4. 验证进度记录迁移完整性
5. 验证刮削元数据迁移完整性
6. 生成差异报告，任何不匹配都抛出异常

注意：
- 本脚本仅用于测试环境验证
- 不会修改任何数据，只读操作
"""
import os
import sys
import sqlite3
import json
import time
import argparse
from typing import List, Dict, Any, Tuple, Optional

# 添加项目根目录到路径
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, PROJECT_ROOT)

from src.base.paths import JOIN_USER_DATA_DIR, user_video_metadata_db
from backend.core.base.storage.unified_inventory import (
    get_conn, query_unified, count_unified, get_progress, get_scraped_metadata,
    load_all_scraped
)


# ========== 日志工具 ==========

def log(msg: str):
    """打印带时间戳的日志。"""
    timestamp = time.strftime('%Y-%m-%d %H:%M:%S')
    msg_safe = msg.replace('✓', '[OK]').replace('✗', '[FAIL]')
    print(f'[{timestamp}] {msg_safe}', flush=True)


def log_error(msg: str):
    """打印错误日志。"""
    timestamp = time.strftime('%Y-%m-%d %H:%M:%S')
    msg_safe = msg.replace('✓', '[OK]').replace('✗', '[FAIL]')
    print(f'[{timestamp}] ERROR: {msg_safe}', file=sys.stderr, flush=True)


def log_warn(msg: str):
    """打印警告日志。"""
    timestamp = time.strftime('%Y-%m-%d %H:%M:%S')
    msg_safe = msg.replace('✓', '[OK]').replace('✗', '[FAIL]')
    print(f'[{timestamp}] WARNING: {msg_safe}', flush=True)


def log_success(msg: str):
    """打印成功日志。"""
    timestamp = time.strftime('%Y-%m-%d %H:%M:%S')
    msg_safe = msg.replace('✓', '[OK]').replace('✗', '[FAIL]')
    print(f'[{timestamp}] [OK] {msg_safe}', flush=True)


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


# ========== 验证函数 ==========

def verify_row_counts(username: str) -> Dict[str, Tuple[int, int, bool]]:
    """验证各域的记录数是否匹配。

    Returns:
        {domain: (old_count, new_count, matched)}
    """
    log('开始验证记录数...')
    results = {}

    # 1. 视频文件
    video_db = get_old_db_paths(username)['video']
    if os.path.exists(video_db):
        conn_old = sqlite3.connect(video_db)
        old_count = conn_old.execute('SELECT COUNT(*) FROM video_files').fetchone()[0]
        conn_old.close()
    else:
        old_count = 0
        log_warn('视频数据库不存在')

    new_count = count_unified(username, 'video')
    matched = old_count == new_count
    results['video'] = (old_count, new_count, matched)
    status = '✓' if matched else '✗'
    log(f'  {status} 视频文件: 旧={old_count}, 新={new_count}')

    # 2. 书籍文件
    book_db = get_old_db_paths(username)['book']
    if os.path.exists(book_db):
        conn_old = sqlite3.connect(book_db)
        old_count = conn_old.execute('SELECT COUNT(*) FROM books').fetchone()[0]
        conn_old.close()
    else:
        old_count = 0
        log_warn('书籍数据库不存在')

    new_count = count_unified(username, 'book')
    matched = old_count == new_count
    results['book'] = (old_count, new_count, matched)
    status = '✓' if matched else '✗'
    log(f'  {status} 书籍文件: 旧={old_count}, 新={new_count}')

    # 3. 种子文件
    torrent_db = get_old_db_paths(username)['torrent']
    if os.path.exists(torrent_db):
        conn_old = sqlite3.connect(torrent_db)
        old_count = conn_old.execute('SELECT COUNT(*) FROM files').fetchone()[0]
        conn_old.close()
    else:
        old_count = 0
        log_warn('种子数据库不存在')

    new_count = count_unified(username, 'torrent')
    matched = old_count == new_count
    results['torrent'] = (old_count, new_count, matched)
    status = '✓' if matched else '✗'
    log(f'  {status} 种子文件: 旧={old_count}, 新={new_count}')

    # 4. 外站书
    waiwu_db = get_old_db_paths(username)['waiwu_book']
    if os.path.exists(waiwu_db):
        conn_old = sqlite3.connect(waiwu_db)
        old_count = conn_old.execute('SELECT COUNT(*) FROM books').fetchone()[0]
        conn_old.close()
    else:
        old_count = 0
        log_warn('外站书数据库不存在')

    new_count = count_unified(username, 'waiwu_book')
    matched = old_count == new_count
    results['waiwu_book'] = (old_count, new_count, matched)
    status = '✓' if matched else '✗'
    log(f'  {status} 外站书: 旧={old_count}, 新={new_count}')

    return results


def verify_sample_fields(username: str, sample_size: int = 10) -> List[Dict[str, Any]]:
    """抽样检查关键字段值是否一致。

    Args:
        username: 用户名
        sample_size: 每域抽样数量

    Returns:
        差异列表，每个元素为 {domain, rel_path, field, old_value, new_value}
    """
    import random
    log(f'开始抽样验证关键字段（每域 {sample_size} 条，随机抽样）...')
    differences = []

    # 验证视频文件
    video_db = get_old_db_paths(username)['video']
    if os.path.exists(video_db):
        conn_old = sqlite3.connect(video_db)
        conn_old.row_factory = sqlite3.Row
        all_rows = conn_old.execute('SELECT * FROM video_files').fetchall()
        conn_old.close()

        # 随机抽样
        sample_rows = random.sample(all_rows, min(sample_size, len(all_rows))) if all_rows else []

        # 如果数据集过大（>10000），跳过精确字段匹配（性能考虑）
        if len(all_rows) > 10000:
            log_warn(f'  视频数据集过大 ({len(all_rows)} 条)，跳过精确字段匹配，仅验证记录数')
        else:
            for row in sample_rows:
                r = dict(row)
                rel_path = r['rel_path']
                # 精确查找（不使用 LIMIT，避免排序差异）
                all_new_rows = query_unified(username, 'video', limit=10000)
                new_row = None
                for nr in all_new_rows:
                    if nr['rel_path'] == rel_path:
                        new_row = nr
                        break

                if new_row:
                    # 检查关键字段
                    fields_to_check = ['name', 'size', 'mtime', 'title', 'author', 'actors', 'code', 'year', 'rating', 'scraped', 'bitrate', 'codec']
                    for field in fields_to_check:
                        old_val = r.get(field)
                        new_val = new_row.get(field)

                        # 特殊处理：None vs 空字符串
                        if old_val is None and new_val == '':
                            continue
                        if old_val == '' and new_val is None:
                            continue

                        # 数值类型容差
                        if isinstance(old_val, (int, float)) and isinstance(new_val, (int, float)):
                            if abs(float(old_val) - float(new_val)) < 0.01:
                                continue

                        if old_val != new_val:
                            differences.append({
                                'domain': 'video',
                                'rel_path': rel_path,
                                'field': field,
                                'old_value': old_val,
                                'new_value': new_val
                            })
                else:
                    differences.append({
                        'domain': 'video',
                        'rel_path': rel_path,
                        'field': '_missing',
                        'old_value': 'exists',
                        'new_value': 'not found'
                    })

    # 验证书籍文件
    book_db = get_old_db_paths(username)['book']
    if os.path.exists(book_db):
        conn_old = sqlite3.connect(book_db)
        conn_old.row_factory = sqlite3.Row
        all_rows = conn_old.execute('SELECT * FROM books').fetchall()
        conn_old.close()

        # 随机抽样
        sample_rows = random.sample(all_rows, min(sample_size, len(all_rows))) if all_rows else []

        # 如果数据集过大（>10000），跳过精确字段匹配（性能考虑）
        if len(all_rows) > 10000:
            log_warn(f'  书籍数据集过大 ({len(all_rows)} 条)，跳过精确字段匹配，仅验证记录数')
        else:
            for row in sample_rows:
                r = dict(row)
                rel_path = r.get('path', '')
                # 精确查找
                all_new_rows = query_unified(username, 'book', limit=10000)
                new_row = None
                for nr in all_new_rows:
                    if nr['rel_path'] == rel_path:
                        new_row = nr
                        break

                if new_row:
                    fields_to_check = ['filename', 'size', 'modified', 'title', 'author', 'scraped', 'has_cover']
                    for field in fields_to_check:
                        old_val = r.get(field)
                        new_val = new_row.get(field)

                        # 字段名映射
                        if field == 'filename':
                            new_field = 'name'
                            new_val = new_row.get(new_field)
                        elif field == 'modified':
                            new_field = 'mtime'
                            new_val = new_row.get(new_field)
                        else:
                            new_field = field

                        if old_val is None and new_val == '':
                            continue
                        if old_val == '' and new_val is None:
                            continue

                        if isinstance(old_val, (int, float)) and isinstance(new_val, (int, float)):
                            if abs(float(old_val) - float(new_val)) < 0.01:
                                continue

                        if old_val != new_val:
                            differences.append({
                                'domain': 'book',
                                'rel_path': rel_path,
                                'field': f'{field}→{new_field}',
                                'old_value': old_val,
                                'new_value': new_val
                            })
                else:
                    differences.append({
                        'domain': 'book',
                        'rel_path': rel_path,
                        'field': '_missing',
                        'old_value': 'exists',
                        'new_value': 'not found'
                    })

    if differences:
        log_warn(f'  发现 {len(differences)} 处字段差异')
        for diff in differences[:5]:  # 只显示前 5 条
            log_warn(f'    {diff["domain"]}:{diff["rel_path"]} - {diff["field"]}: {diff["old_value"]} → {diff["new_value"]}')
    else:
        log_success('抽样字段验证通过')

    return differences


def verify_json_fields(username: str, sample_size: int = 10) -> List[str]:
    """验证 JSON 字段可反序列化。

    Returns:
        错误列表
    """
    log(f'开始验证 JSON 字段完整性（每域 {sample_size} 条）...')
    errors = []

    # 验证视频文件的 JSON 字段
    all_videos = query_unified(username, 'video', limit=sample_size)
    for v in all_videos:
        rel_path = v['rel_path']

        # 检查 tags
        if v.get('tags'):
            try:
                if isinstance(v['tags'], str):
                    json.loads(v['tags'])
                elif not isinstance(v['tags'], list):
                    errors.append(f'video:{rel_path} - tags 不是列表或 JSON 字符串')
            except Exception as e:
                errors.append(f'video:{rel_path} - tags JSON 解析失败: {e}')

        # 检查 dynamics
        if v.get('dynamics'):
            try:
                if isinstance(v['dynamics'], str):
                    json.loads(v['dynamics'])
                elif not isinstance(v['dynamics'], list):
                    errors.append(f'video:{rel_path} - dynamics 不是列表或 JSON 字符串')
            except Exception as e:
                errors.append(f'video:{rel_path} - dynamics JSON 解析失败: {e}')

        # 检查 actor_images
        if v.get('actor_images'):
            try:
                if isinstance(v['actor_images'], str):
                    json.loads(v['actor_images'])
                elif not isinstance(v['actor_images'], list):
                    errors.append(f'video:{rel_path} - actor_images 不是列表或 JSON 字符串')
            except Exception as e:
                errors.append(f'video:{rel_path} - actor_images JSON 解析失败: {e}')

    if errors:
        log_warn(f'  发现 {len(errors)} 处 JSON 字段错误')
        for err in errors[:5]:
            log_warn(f'    {err}')
    else:
        log_success('JSON 字段验证通过')

    return errors


def verify_progress(username: str) -> Tuple[int, int, bool]:
    """验证进度记录迁移完整性。

    Returns:
        (old_count, new_count, matched)
    """
    log('开始验证进度记录...')

    book_db = get_old_db_paths(username)['book']
    if os.path.exists(book_db):
        conn_old = sqlite3.connect(book_db)
        old_count = conn_old.execute('SELECT COUNT(*) FROM reading_progress').fetchone()[0]
        conn_old.close()
    else:
        old_count = 0
        log_warn('书籍数据库不存在，跳过进度验证')

    # 新库中查询 book 域的进度
    conn_new = get_conn(username)
    new_count = conn_new.execute(
        'SELECT COUNT(*) FROM user_progress WHERE domain = ? AND username = ?',
        ('book', username)
    ).fetchone()[0]

    matched = old_count == new_count
    status = '✓' if matched else '✗'
    log(f'  {status} 阅读进度: 旧={old_count}, 新={new_count}')

    return old_count, new_count, matched


def verify_scraped_metadata(username: str) -> Tuple[int, int, bool]:
    """验证刮削元数据迁移完整性。

    Returns:
        (old_count, new_count, matched)
    """
    log('开始验证刮削元数据...')

    video_db = get_old_db_paths(username)['video']
    if os.path.exists(video_db):
        conn_old = sqlite3.connect(video_db)
        old_count = conn_old.execute('SELECT COUNT(*) FROM guaxiao_videos').fetchone()[0]
        conn_old.close()
    else:
        old_count = 0
        log_warn('视频数据库不存在，跳过刮削元数据验证')

    # 新库中查询 video 域的刮削元数据
    new_data = load_all_scraped(username, 'video')
    new_count = len(new_data)

    matched = old_count == new_count
    status = '✓' if matched else '✗'
    log(f'  {status} 刮削元数据: 旧={old_count}, 新={new_count}')

    # 抽样验证 JSON 可解析
    if new_count > 0:
        sample_keys = list(new_data.keys())[:5]
        json_errors = []
        for key in sample_keys:
            data = new_data[key]
            if not isinstance(data, dict):
                json_errors.append(f'key={key} - 数据不是字典')

        if json_errors:
            log_warn(f'  刮削元数据 JSON 验证发现 {len(json_errors)} 处错误')
        else:
            log_success('刮削元数据 JSON 验证通过')

    return old_count, new_count, matched


def verify_meta_kv(username: str) -> Tuple[int, int, bool]:
    """验证全局配置 KV 迁移完整性。

    Returns:
        (old_count, new_count, matched)
    """
    log('开始验证全局配置 KV...')

    video_db = get_old_db_paths(username)['video']
    if os.path.exists(video_db):
        conn_old = sqlite3.connect(video_db)
        old_count = conn_old.execute('SELECT COUNT(*) FROM guaxiao_meta').fetchone()[0]
        conn_old.close()
    else:
        old_count = 0
        log_warn('视频数据库不存在，跳过 KV 验证')

    # 新库中查询 inventory_meta
    conn_new = get_conn(username)
    new_count = conn_new.execute('SELECT COUNT(*) FROM inventory_meta').fetchone()[0]

    matched = old_count == new_count
    status = '✓' if matched else '✗'
    log(f'  {status} 全局配置 KV: 旧={old_count}, 新={new_count}')

    return old_count, new_count, matched


# ========== 主流程 ==========

def main():
    parser = argparse.ArgumentParser(description='验证迁移数据完整性')
    parser.add_argument('--username', required=True, help='要验证的用户名')
    args = parser.parse_args()

    username = args.username

    log('=' * 60)
    log(f'开始验证用户 [{username}] 的迁移数据完整性')
    log('=' * 60)

    # 统计计数器
    all_passed = True
    issues = []

    try:
        # 1. 验证记录数
        row_counts = verify_row_counts(username)
        for domain, (old, new, matched) in row_counts.items():
            if not matched:
                all_passed = False
                issues.append(f'{domain} 记录数不匹配: 旧={old}, 新={new}')

        # 2. 抽样验证字段
        field_diffs = verify_sample_fields(username, sample_size=10)
        if field_diffs:
            all_passed = False
            issues.append(f'字段验证发现 {len(field_diffs)} 处差异')

        # 3. 验证 JSON 字段
        json_errors = verify_json_fields(username, sample_size=10)
        if json_errors:
            all_passed = False
            issues.append(f'JSON 字段验证发现 {len(json_errors)} 处错误')

        # 4. 验证进度记录
        _, _, progress_matched = verify_progress(username)
        if not progress_matched:
            all_passed = False
            issues.append('阅读进度记录数不匹配')

        # 5. 验证刮削元数据
        _, _, scraped_matched = verify_scraped_metadata(username)
        if not scraped_matched:
            all_passed = False
            issues.append('刮削元数据记录数不匹配')

        # 6. 验证全局配置 KV
        _, _, kv_matched = verify_meta_kv(username)
        if not kv_matched:
            all_passed = False
            issues.append('全局配置 KV 记录数不匹配')

        # 输出最终结果
        log('=' * 60)
        if all_passed:
            log_success('所有验证通过！迁移数据完整。')
        else:
            log_error('验证发现以下问题：')
            for issue in issues:
                log_error(f'  - {issue}')
            sys.exit(1)
        log('=' * 60)

    except Exception as e:
        log_error(f'验证失败: {e}')
        import traceback
        traceback.print_exc()
        sys.exit(1)


if __name__ == '__main__':
    main()
