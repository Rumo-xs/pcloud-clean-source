# -*- coding: utf-8 -*-
"""Smedia 命令行入口的解析与自检展示。

单独成文件的原因：`server.py` 的 main() 已经承载了全部后台服务启动逻辑
（原 web_main.py 的 `__main__` 块），把参数解析/doctor/URL 打印挪出来，
两个文件都能守住 300 行上限。
"""
from __future__ import annotations

import os
import json
import re
import socket
import subprocess
import sys

USAGE = """Smedia 1.0.0 —— 私有云多媒体管理

用法:
  smedia.exe                 启动服务并打开桌面窗口
  smedia.exe --headless      只启动服务（NAS / 开机自启 / 远程机）
  smedia.exe --no-window     启动服务，不打开窗口
  smedia.exe --port 5099     指定端口（默认读 server_config.json，5000）
  smedia.exe --host 0.0.0.0  指定监听地址（默认 0.0.0.0，允许局域网访问）
  smedia.exe --doctor        打印各层路径 / 版本 / 可写性，不启动服务
  smedia.exe --version       打印版本
"""


def parse_args(argv):
    """极简解析：只用 `--key value` 与布尔开关，避免引入 argparse 的 help 输出格式。"""
    opts = {
        'host': '', 'port': 0, 'doctor': False, 'version': False,
        'headless': False, 'ui': True, 'no_window': False, 'help': False,
    }
    i = 0
    while i < len(argv):
        a = argv[i]
        if a in ('-h', '--help'):
            opts['help'] = True
        elif a == '--doctor':
            opts['doctor'] = True
        elif a == '--version':
            opts['version'] = True
        elif a == '--headless':
            opts['headless'] = True
            opts['ui'] = False
        elif a == '--no-window':
            opts['ui'] = False
            opts['no_window'] = True
        elif a == '--ui':
            opts['ui'] = True
        elif a == '--host' and i + 1 < len(argv):
            i += 1
            opts['host'] = argv[i]
        elif a == '--port' and i + 1 < len(argv):
            i += 1
            try:
                opts['port'] = int(argv[i])
            except ValueError:
                opts['port'] = 0
        i += 1
    return opts


def _version():
    """读 app 根下的 VERSION（JSON），只回 "Smedia 1.0.0"。"""
    try:
        from backend.core.base import runtime
        p = os.path.join(runtime.app_root(), 'VERSION')
        if os.path.isfile(p):
            with open(p, 'r', encoding='utf-8') as f:
                data = json.load(f)
            if isinstance(data, dict):
                return '%s %s' % (data.get('product', 'Smedia'),
                                  data.get('version', '1.0.0'))
            return str(data).strip().splitlines()[0]
    except Exception:
        pass
    return 'Smedia 1.0.0'


def doctor():
    """打印六层路径与可写性。任一层缺失不报错，只标注状态。"""
    from backend.core.base import runtime
    from backend.core.base.paths import MODS_DIR, DATA_DIR, WEB_DIR, BIN_DIR

    info = runtime.describe()
    packs_dir = os.path.join(runtime.app_root(), 'runtime', 'packs')
    print('=== Smedia 运行时自检 ===')
    print('版本          : %s' % _version().replace('\n', ' '))
    print('代码根        : %s' % info['code_root'])
    print('数据根        : %s' % info['app_root'])
    print('解释器        : %s' % info['python_exe'])
    print('冻结标记      : %s' % info['frozen'])
    print('SMEDIA_HOME   : %s' % (info['smedia_home_env'] or '(未设置，回落代码根)'))
    print('能力包        : %s' % (info['runtime_packs']))
    print('--- 各层 ---')
    for label, path in (('L1 前端', WEB_DIR), ('L2 能力包', packs_dir),
                        ('L3 插件', os.path.join(info['app_root'], 'external', 'Plugin')),
                        ('L4 模型', MODS_DIR), ('L5 数据', DATA_DIR),
                        ('二进制', BIN_DIR)):
        state = '存在' if os.path.isdir(path) else '缺失'
        writable = ''
        if os.path.isdir(path):
            writable = '可写' if os.access(path, os.W_OK) else '只读'
        print('%-10s %-6s %-4s %s' % (label, state, writable, path))
    return 0


def print_urls(host, port, log):
    """打印本机可用的访问地址（含热点/虚拟网卡）。"""
    local_ips = []
    try:
        for info in socket.getaddrinfo(socket.gethostname(), port, socket.AF_INET, socket.SOCK_STREAM):
            ip = info[4][0]
            if ip != '127.0.0.1' and ip not in local_ips:
                local_ips.append(ip)
    except Exception:
        pass
    try:
        out = subprocess.check_output('ipconfig', shell=True, text=True,
                                      encoding='utf-8', errors='replace')
        for m in re.finditer(r'IPv4[^\n]*?:\s*(\d+\.\d+\.\d+\.\d+)', out):
            ip = m.group(1)
            if ip and not ip.startswith('127.') and not ip.startswith('169.254') \
                    and ip not in local_ips:
                local_ips.append(ip)
        for m in re.finditer(r'IP Address[^\n]*?:\s*(\d+\.\d+\.\d+\.\d+)', out):
            ip = m.group(1)
            if ip and not ip.startswith('127.') and not ip.startswith('169.254') \
                    and ip not in local_ips:
                local_ips.append(ip)
    except Exception:
        pass

    log.info('Web 服务启动于 %s:%s', host, port)
    log.info('访问地址:')
    log.info('  http://127.0.0.1:%s (本机)', port)
    for ip in local_ips:
        log.info('  http://%s:%s (局域网/热点)', ip, port)
    return local_ips


__all__ = ['USAGE', 'parse_args', 'doctor', 'print_urls']
