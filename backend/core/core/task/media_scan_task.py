"""媒体文件统一库存扫描任务：定期扫描图片/漫画/音频等域并写入 unified_inventory.db。

设计目标：
1. 利用 universal_scanner 一次性识别所有支持的文件类型
2. 批量写入 unified_files 表，避免逐条 INSERT 的性能问题
3. 支持增量扫描（基于 mtime）和全量扫描
4. 可在后台线程执行，不阻塞主服务

使用示例：
    from backend.core.core.task.media_scan_task import scan_and_sync_unified
    
    # 全量扫描
    scan_and_sync_unified(username, allowed_paths)
    
    # 增量扫描（只扫描上次扫描后修改的文件）
    scan_and_sync_unified(username, allowed_paths, last_scan_time=1234567890.0)
"""
import os
import time
import logging
from typing import List

_log = logging.getLogger('media_scan_task')


def scan_and_sync_unified(
    username: str,
    allowed_paths: List[str],
    last_scan_time: float = 0.0,
    domains: List[str] = None
) -> dict:
    """扫描用户允许路径中的所有媒体文件并同步到统一库存。
    
    Args:
        username: 用户名
        allowed_paths: 允许扫描的根目录列表
        last_scan_time: 上次扫描时间戳（0 表示全量扫描）
        domains: 要扫描的域列表（None 表示所有支持的域）
    
    Returns:
        dict 包含 {scanned, inserted, updated, skipped, errors}
    """
    from backend.core.core.file.universal_scanner import scan_universal
    from backend.core.base.storage import unified_inventory as ui
    
    stats = {
        'scanned': 0,
        'inserted': 0,
        'updated': 0,
        'skipped': 0,
        'errors': 0,
        'start_time': time.time(),
    }
    
    try:
        # 1. 使用 universal_scanner 扫描所有文件
        _log.info(f"开始扫描用户 {username} 的媒体文件 (last_scan_time={last_scan_time})")
        
        if last_scan_time > 0:
            # 增量扫描
            from backend.core.core.file.universal_scanner import scan_directory_incremental
            records = scan_directory_incremental(username, allowed_paths, last_scan_time)
        else:
            # 全量扫描
            records = scan_universal(username, allowed_paths)
        
        stats['scanned'] = len(records)
        _log.info(f"扫描完成，发现 {len(records)} 个文件")
        
        if not records:
            return stats
        
        # 2. 按域过滤
        if domains:
            records = [r for r in records if r.get('domain') in domains]
            _log.info(f"过滤后剩余 {len(records)} 个文件 (domains={domains})")
        
        # 3. 批量写入统一库存
        # 按域分组批量插入
        domain_groups = {}
        for r in records:
            domain = r.get('domain', 'unknown')
            domain_groups.setdefault(domain, []).append(r)
        
        for domain, domain_records in domain_groups.items():
            try:
                # 把 type_specific_meta（含 duration/bitrate/codec/resolution）提升到
                # unified_files 的对应扁平列。扫描器早就用 ffprobe 探到了这些值，
                # 但只塞进 type_specific_meta JSON，扁平列始终为空 ——
                # 导致长/短视频筛选、码率排序、编码筛选全部拿不到数据。
                for r in domain_records:
                    tsm = r.get('type_specific_meta')
                    if not isinstance(tsm, dict):
                        continue
                    dur = tsm.get('duration')
                    if dur and not r.get('duration'):
                        try:
                            r['duration'] = int(float(dur))
                        except (TypeError, ValueError):
                            pass
                    if tsm.get('bitrate') and not r.get('bitrate'):
                        try:
                            r['bitrate'] = int(float(tsm['bitrate']))
                        except (TypeError, ValueError):
                            pass
                    if tsm.get('resolution') and not r.get('resolution'):
                        r['resolution'] = tsm['resolution']
                    # 视频编码：扫描器字段名是 vcodec，扁平列名为 codec
                    if tsm.get('vcodec') and not r.get('codec'):
                        r['codec'] = tsm['vcodec']
                    if not r.get('format'):
                        r['format'] = os.path.splitext(r.get('rel_path', ''))[1].lstrip('.').lower()

                ui.batch_upsert_unified(username, domain, domain_records)
                stats['inserted'] += len(domain_records)
                _log.info(f"已写入 {domain} 域 {len(domain_records)} 条记录")
            except Exception as e:
                _log.error(f"写入 {domain} 域失败: {e}", exc_info=True)
                stats['errors'] += len(domain_records)
        
        stats['end_time'] = time.time()
        elapsed = stats['end_time'] - stats['start_time']
        _log.info(f"扫描同步完成: 耗时 {elapsed:.1f}s, 扫描={stats['scanned']}, "
                  f"写入={stats['inserted']}, 错误={stats['errors']}")
    
    except Exception as e:
        _log.error(f"扫描任务异常: {e}", exc_info=True)
        stats['errors'] += 1
    
    return stats


def schedule_periodic_scan(
    interval_seconds: int = 3600,
    domains: List[str] = None
):
    """启动周期性扫描任务（后台线程）。
    
    Args:
        interval_seconds: 扫描间隔（秒），默认 1 小时
        domains: 要扫描的域列表
    """
    import threading
    from src.base.paths import PROJECT_ROOT
    import json
    
    def _scan_loop():
        while True:
            try:
                # 读取所有用户的配置
                config_path = os.path.join(PROJECT_ROOT, 'data', 'users.json')
                if not os.path.exists(config_path):
                    time.sleep(interval_seconds)
                    continue
                
                with open(config_path, 'r', encoding='utf-8') as f:
                    users_config = json.load(f)
                
                for username, user_cfg in users_config.items():
                    allowed_paths = user_cfg.get('allowed_paths', [])
                    if not allowed_paths:
                        continue
                    
                    _log.info(f"周期性扫描: 用户 {username}")
                    result = scan_and_sync_unified(username, allowed_paths, domains=domains)
                    _log.info(f"扫描结果: {result}")
            
            except Exception as e:
                _log.error(f"周期性扫描异常: {e}", exc_info=True)
            
            time.sleep(interval_seconds)
    
    t = threading.Thread(target=_scan_loop, name='periodic-media-scan', daemon=True)
    t.start()
    _log.info(f"周期性扫描任务已启动 (interval={interval_seconds}s)")
