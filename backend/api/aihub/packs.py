# -*- coding: utf-8 -*-
"""能力包（capability pack）：把 torch / funasr 这类重依赖装到 runtime/packs/<id>/。

为什么不用 pip 直接装进 runtime/Lib/site-packages：
- 基础包要能独立升级/替换，重依赖混进去会让"换个 torch 版本"变成"重装整个程序"；
- 卸载不可逆（pip uninstall 会连带删共享依赖）；
- 用户不需要本地模型时，这 4~5 GB 不该是安装成本。

约定
----
- 安装：`pip install --target <packs>/<id>/Lib/site-packages`，先写 `.staging-<id>` 再改名（原子提交）；
- 挂载：`runtime/boot.py` 在任何业务 import 之前 `site.addsitedir()`（见 boot 模板）；
- 卸载：删目录即可，不碰基础 runtime；
- 降级：pack 缺失时业务侧 `import torch` 失败 → 引擎从能力矩阵消失，云 ASR/插件引擎仍可用。
"""
from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
import sys
import threading
import time

_log = logging.getLogger('aihub_packs')

# 目录内只允许存在一个 onnxruntime 变体：CPU 包的 dll 会覆盖 GPU 包，
# 表现为 get_available_providers() 静默只剩 CPU（本机已踩过）。
_TORCH_INDEX = os.environ.get('SMEDIA_TORCH_INDEX', 'https://download.pytorch.org/whl/cu126')
_PYPI_INDEX = os.environ.get('SMEDIA_PIP_INDEX', 'https://pypi.tuna.tsinghua.edu.cn/simple')

CATALOG = [
    {
        'id': 'asr-local',
        'name': '本地语音识别（ASR）',
        'desc': '字幕生成 / 有声书转写所需的本地引擎：FunASR、faster-whisper 及其运行时。'
                '未安装时这些入口会隐藏，云 ASR 与插件引擎不受影响。',
        'size': '≈ 4.6 GB',
        'tags': ['torch', 'cuda', 'funasr', 'whisper'],
        'groups': [
            {'index': _TORCH_INDEX, 'packages': ['torch', 'torchaudio']},
            {'index': _PYPI_INDEX, 'packages': [
                'funasr', 'faster-whisper', 'transformers', 'sentencepiece',
                'onnxruntime-gpu', 'av', 'ctranslate2', 'librosa',
            ]},
        ],
        'warning': 'onnxruntime 与 onnxruntime-gpu 不能同目录共存，安装前会清掉备用包。',
    },
    {
        'id': 'superres',
        'name': '超分辨率（ESPCN）',
        'desc': 'PC 端超分推流所需依赖。已装 asr-local 时会复用其中的 torch。',
        'size': '≈ 0.3 GB（复用 torch 时）',
        'tags': ['torch', 'opencv'],
        'groups': [
            {'index': _PYPI_INDEX, 'packages': ['opencv-python', 'onnxruntime']},
        ],
    },
]

_JOB_LOCK = threading.Lock()
_job = {'id': None, 'state': 'idle', 'started': 0.0, 'lines': []}
_restart_required = False


def _app_root() -> str:
    from backend.core.base import runtime
    return runtime.app_root()


def packs_root() -> str:
    return os.path.join(_app_root(), 'runtime', 'packs')


def _pack_dir(pack_id: str) -> str:
    return os.path.join(packs_root(), pack_id)


def _site_dir(base: str) -> str:
    return os.path.join(base, 'Lib', 'site-packages')


def _read_meta(pack_id: str) -> dict:
    p = os.path.join(_pack_dir(pack_id), 'pack.json')
    try:
        with open(p, 'r', encoding='utf-8') as f:
            return json.load(f) or {}
    except Exception:
        return {}


def _dir_size(path: str) -> int:
    total = 0
    for cur, _d, names in os.walk(path):
        for n in names:
            try:
                total += os.path.getsize(os.path.join(cur, n))
            except OSError:
                pass
    return total


def _spec(pack_id: str):
    for item in CATALOG:
        if item['id'] == pack_id:
            return item
    return None


def list_packs() -> dict:
    """目录 + 安装状态 + 当前任务，供设置页渲染。"""
    out = []
    for item in CATALOG:
        meta = _read_meta(item['id'])
        installed = bool(meta) and os.path.isdir(_site_dir(_pack_dir(item['id'])))
        size = _dir_size(_pack_dir(item['id'])) if installed else 0
        out.append({
            'id': item['id'],
            'name': item['name'],
            'desc': item['desc'],
            'size': item['size'],
            'tags': item.get('tags', []),
            'warning': item.get('warning', ''),
            'installed': installed,
            'enabled': bool(meta.get('enabled', True)) if installed else False,
            'installed_at': meta.get('installed_at', ''),
            'actual_bytes': size,
        })
    with _JOB_LOCK:
        job = dict(_job)
        job['lines'] = job['lines'][-30:]
    return {'packs': out, 'job': job, 'restart_required': _restart_required,
            'packs_root': packs_root()}


def _pip(args, index, cwd, job_lines):
    cmd = [sys.executable, '-m', 'pip', 'install', '--disable-pip-version-check',
           '--no-input', '--prefer-binary', '--no-warn-script-location',
           '--upgrade', '--target', args[0]] + args[1:]
    if index:
        cmd += ['-i', index]
    job_lines.append('$ ' + ' '.join(cmd[3:]))
    proc = subprocess.Popen(cmd, cwd=cwd, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, text=True,
                            encoding='utf-8', errors='replace', bufsize=1)
    for line in proc.stdout:
        line = line.rstrip()
        if line:
            job_lines.append(line)
            del job_lines[:-200]
    return proc.wait()


def _do_install(pack_id: str, spec: dict):
    root = packs_root()
    staging = os.path.join(root, '.staging-' + pack_id)
    final = _pack_dir(pack_id)
    lines = _job['lines']
    try:
        if os.path.isdir(staging):
            shutil.rmtree(staging, ignore_errors=True)
        site = _site_dir(staging)
        os.makedirs(site, exist_ok=True)
        for group in spec.get('groups', []):
            rc = _pip([site] + list(group['packages']), group.get('index'), staging, lines)
            if rc != 0:
                raise RuntimeError('pip 退出码 %s（包组: %s）' % (rc, ','.join(group['packages'])))
        if os.path.isdir(final):
            shutil.rmtree(final, ignore_errors=True)
        meta = {'id': pack_id, 'version': 1, 'enabled': True,
                'installed_at': time.strftime('%Y-%m-%d %H:%M:%S'),
                'groups': [{'index': g.get('index', ''), 'packages': g['packages']}
                           for g in spec.get('groups', [])]}
        with open(os.path.join(staging, 'pack.json'), 'w', encoding='utf-8') as f:
            json.dump(meta, f, ensure_ascii=False, indent=2)
        os.replace(staging, final)          # 同卷目录改名：原子提交，失败不留半成品
        _job.update(state='done', finished=time.time())
        lines.append('[OK] 安装完成，重启 Smedia 生效')
        global _restart_required
        _restart_required = True
    except Exception as e:
        _log.warning('能力包安装失败 %s: %s', pack_id, e)
        _job.update(state='failed', error=str(e), finished=time.time())
        lines.append('[FAIL] %s' % e)
    finally:
        _job['id'] = None


def install(pack_id: str, spec: dict = None) -> dict:
    """异步安装。返回 {ok, error?}。"""
    spec = spec or _spec(pack_id)
    if not spec:
        return {'ok': False, 'error': '未知能力包: %s' % pack_id}
    if not os.path.isdir(os.path.join(_app_root(), 'runtime')):
        return {'ok': False, 'error': '当前不是打包运行环境，拒绝写入 runtime/packs'}
    with _JOB_LOCK:
        if _job['state'] == 'running':
            return {'ok': False, 'error': '已有安装任务在进行: %s' % _job['id']}
        _job.update(id=pack_id, state='running', started=time.time(),
                    lines=['开始安装 %s' % pack_id], error='')
    t = threading.Thread(target=_do_install, args=(pack_id, spec), daemon=True,
                         name='pack-install-%s' % pack_id)
    t.start()
    return {'ok': True}


def uninstall(pack_id: str) -> dict:
    if _job['state'] == 'running':
        return {'ok': False, 'error': '安装任务进行中，稍后再试'}
    d = _pack_dir(pack_id)
    if not os.path.isdir(d):
        return {'ok': False, 'error': '未安装'}
    # 先禁用再删：rmtree 在 Windows 上是逐个删，遇到被加载的 .pyd 会半途失败
    # （可能已经把 pack.json 删掉）。先落 disabled，保证无论删成什么样，下次启动都不会挂载它。
    set_enabled(pack_id, False)
    try:
        shutil.rmtree(d, ignore_errors=False)
    except Exception as e:
        return {
            'ok': False,
            'error': '文件被占用（当前进程已加载该包）：已停止挂载，重启 Smedia 后再卸载即可。',
            'disabled': True,
            'detail': str(e)[:200],
        }
    global _restart_required
    _restart_required = True
    return {'ok': True}


def set_enabled(pack_id: str, enabled: bool) -> dict:
    """只改挂载开关，不删文件。boot.py 按 enabled 决定是否 addsitedir。"""
    d = _pack_dir(pack_id)
    meta_path = os.path.join(d, 'pack.json')
    if not os.path.isfile(meta_path):
        return {'ok': False, 'error': '未安装'}
    try:
        with open(meta_path, 'r', encoding='utf-8') as f:
            meta = json.load(f)
        meta['enabled'] = bool(enabled)
        with open(meta_path, 'w', encoding='utf-8') as f:
            json.dump(meta, f, ensure_ascii=False, indent=2)
    except Exception as e:
        return {'ok': False, 'error': '写入失败: %s' % e}
    global _restart_required
    _restart_required = True
    return {'ok': True}


__all__ = ['CATALOG', 'list_packs', 'install', 'uninstall', 'set_enabled', 'packs_root']
