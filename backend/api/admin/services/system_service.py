"""系统监控服务：访问日志记录 + 系统资源/磁盘/硬件查询工具。

FR-8 合规：services 层 0 Flask 导入（不使用 current_app/request/session）。
访问日志为模块级共享状态，所有 routes 与 web_main.py 共用同一实例。
"""
import os
import time
import csv
import io
import logging

from src.control.monitor.system_monitor import SystemMonitor

logger = logging.getLogger('admin')

# ===== 访问日志（模块级共享状态，所有 routes 与 web_main.py 共用同一实例）=====
access_log = []


def log_access(username, action, ip):
    """追加一条访问记录。

    IO 优化（2026-08-30）：同步写入持久化审计日志改为走 access_logger 异步队列，
    请求线程不再阻塞 open/write；内存列表保留用于现有查询接口兼容。
    """
    access_log.append({
        'username': username,
        'action': action,
        'ip': ip,
        'time': time.strftime('%Y-%m-%d %H:%M:%S'),
    })
    try:
        from src.base.logger.access_logger import access_logger
        access_logger.record(username=username, action=action, ip=ip)
    except Exception as e:
        logger.warning("访问日志落盘失败: %s", e)


def get_access_log():
    """返回访问日志列表引用（供需要完整读取/切片的调用方使用）。"""
    return access_log


def clear_access_log():
    """清空访问日志。"""
    access_log.clear()


def build_access_log_csv():
    """把访问日志导出为 CSV 字符串（含 BOM 头，便于 Excel 直接打开）。"""
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(['用户名', '操作', 'IP地址', '时间'])
    for entry in access_log:
        writer.writerow([
            entry.get('username', ''),
            entry.get('action', ''),
            entry.get('ip', ''),
            entry.get('time', ''),
        ])
    csv_data = output.getvalue()
    output.close()
    return '\ufeff' + csv_data


# ===== 系统资源监控 =====

def get_system_info():
    """获取系统资源信息（CPU/内存/磁盘等）。"""
    return SystemMonitor.get_system_info()


def get_disk_usage():
    """获取各业务目录的磁盘占用。"""
    paths = ['hls', 'subtitles', 'uploads', 'trash']
    base_dir = 'huanchun'
    full_paths = {}
    for p in paths:
        full_paths[p] = f'{base_dir}/{p}' if p != 'trash' else '.trash'
    sizes = SystemMonitor.get_directory_sizes(list(full_paths.values()))
    return {
        'directories': {
            name: {'path': path, 'size': sizes.get(path, 0)}
            for name, path in full_paths.items()
        }
    }


def get_hardware_info():
    """获取硬件静态信息与动态负载。"""
    from dataclasses import asdict
    from src.control.hardware.hardware_info import hw_detector
    static = hw_detector.get_static_info()
    dynamic = hw_detector.get_dynamic_load()
    return {'static': asdict(static), 'dynamic': asdict(dynamic)}
