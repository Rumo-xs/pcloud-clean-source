# -*- coding: utf-8 -*-
"""把误留在源码树中的用户数据安全迁移到 data/ 归档区。

背景
----
`backend/entry/{join,huanchun,log,mods,web,.trash}` 与
`backend/core/control/huanchun` 是目录结构迁移前的历史落点：当年数据目录
是按 `dirname(__file__)` 相对上溯算出来的，于是落在了源码目录里。
`src/base/paths.py` 早已改为 `PROJECT_ROOT/data`，这些残留**已无任何代码引用**
（2026-10-24 全库 grep：`entry/join`、`entry/huanchun`、`entry/log`、
`control/huanchun` 命中 0），但留在源码树里会被构建脚本当作源码打包，
其中 `entry/join/cx_join/` 含管理员凭据与用户 session —— 这是必须清掉的隐患。

策略
----
不合并进在线数据目录（在线 `data/join` 有 310 个 session，这份只有 12 个，
属陈旧副本；合并会污染在线状态）。统一移到
`data/_migrated_legacy/<date>/`，逐文件 sha256 校验后写 MANIFEST.json，
再自底向上删除空目录。

Windows 长路径
--------------
`core_control_huanchun/transcode_progress/` 下有 200+ 字符的文件名，
迁移后完整路径必然超过 260，因此所有文件系统调用都经 `_p()` 加 `\\\\?\\` 前缀。
（2026-10-24 首次运行即因未加前缀报 WinError 3。）

用法
----
    python scripts/migrate_source_tree_data.py            # 预演，只报告
    python scripts/migrate_source_tree_data.py --apply    # 实际迁移
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import sys
from datetime import datetime

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.path.join(PROJECT_ROOT, 'data')
STAMP = datetime.now().strftime('%Y-%m-%d')
VAULT = os.path.join(DATA_DIR, '_migrated_legacy', STAMP)

_IS_WIN = os.name == 'nt'
_LONG_PREFIX = '\\\\?\\'


def _p(path: str) -> str:
    """Windows 长路径前缀（其余平台原样返回）。"""
    if not _IS_WIN:
        return path
    p = os.path.abspath(path)
    if p.startswith(_LONG_PREFIX):
        return p
    if p.startswith('\\\\'):
        return '\\\\?\\UNC\\' + p[2:]
    return _LONG_PREFIX + p


def sha256(path: str, buf: int = 1 << 20) -> str:
    h = hashlib.sha256()
    with open(_p(path), 'rb') as f:
        while True:
            chunk = f.read(buf)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def list_files(root: str):
    """返回 [(可直接用于 syscall 的绝对路径, 相对 root 的 posix 相对路径)]。"""
    root_p = _p(root)
    out = []
    for base, _dirs, names in os.walk(root_p):
        for name in names:
            full = os.path.join(base, name)
            rel = os.path.relpath(full, root_p).replace('\\', '/')
            out.append((full, rel))
    return out


# (源相对路径, 归档子目录名, 说明)
MOVES = [
    ('backend/entry/join', 'entry_join',
     '旧用户数据：cx_join 凭据、sessions、user_data 书架；在线版在 data/join'),
    ('backend/entry/.trash', 'entry_trash',
     '回收站元数据（曾被 git 跟踪）；在线回收站在 <root>/.trash'),
    ('backend/core/control/huanchun', 'core_control_huanchun',
     '旧转码进度快照（HLS 已停用）；在线版在 data/huanchun/transcode_progress'),
]

EMPTY_DIRS = [
    'backend/entry/huanchun',
    'backend/entry/log',
    'backend/entry/mods',
    'backend/entry/web',
    'backend/entry/_test_dir_baseline',
]


def plan():
    items = []
    for rel_src, sub, note in MOVES:
        src = os.path.join(PROJECT_ROOT, rel_src)
        if not os.path.isdir(_p(src)):
            items.append({'src': rel_src, 'state': 'missing', 'note': note})
            continue
        files = list_files(src)
        total = sum(os.path.getsize(p) for p, _r in files)
        items.append({
            'src': rel_src, 'dst': os.path.join(VAULT, sub), 'state': 'ok',
            'files': len(files), 'bytes': total, 'note': note,
        })
    return items


def print_plan(items):
    print('迁移目标归档区: %s' % VAULT)
    print('-' * 74)
    for it in items:
        if it['state'] == 'missing':
            print('[跳过] %-38s 不存在' % it['src'])
            continue
        print('[待迁] %-38s %3d 文件 %8.1f KB' %
              (it['src'], it['files'], it['bytes'] / 1024.0))
        print('       -> %s' % it['dst'])
    print('-' * 74)
    for rel in EMPTY_DIRS:
        full = os.path.join(PROJECT_ROOT, rel)
        if not os.path.isdir(_p(full)):
            print('[不存在] %s' % rel)
            continue
        n = len(list_files(full))
        print('[%s] %s (文件数=%d)' % ('空目录待删' if n == 0 else '非空，保留', rel, n))


def _move(src: str, dst: str):
    os.makedirs(_p(os.path.dirname(dst)), exist_ok=True)
    try:
        os.rename(_p(src), _p(dst))          # 同卷：原子改名，最快
    except OSError:
        shutil.move(_p(src), _p(dst))        # 跨卷兜底


def apply_migration(items):
    os.makedirs(_p(VAULT), exist_ok=True)
    manifest = {
        'created_at': datetime.now().isoformat(timespec='seconds'),
        'reason': '源码树用户数据清理：构建不得把凭据/用户数据打进发布包',
        'vault': VAULT,
        'moved': [], 'removed_empty_dirs': [], 'failed': [],
    }

    for it in items:
        if it['state'] != 'ok':
            continue
        src = os.path.join(PROJECT_ROOT, it['src'])
        dst = it['dst']
        records = [{'rel': rel, 'size': os.path.getsize(full), 'sha256': sha256(full)}
                   for full, rel in list_files(src)]
        try:
            _move(src, dst)
        except Exception as e:
            manifest['failed'].append({'src': it['src'], 'error': str(e)})
            print('[失败] %s -> %s : %s' % (it['src'], dst, e))
            continue

        # 迁移后逐文件校验：存在 + 大小 + sha256
        bad = []
        for rec in records:
            target = os.path.join(dst, rec['rel'].replace('/', os.sep))
            if not os.path.isfile(_p(target)):
                bad.append(rec['rel'])
                continue
            if (os.path.getsize(_p(target)) != rec['size']
                    or sha256(target) != rec['sha256']):
                bad.append(rec['rel'])
        if bad:
            manifest['failed'].append({'src': it['src'], 'dst': dst,
                                       'mismatch_count': len(bad),
                                       'mismatch': bad[:20]})
            print('[校验失败] %s 有 %d 个文件不一致（归档已保留）' % (it['src'], len(bad)))
            continue

        manifest['moved'].append({'src': it['src'], 'dst': dst,
                                  'files': records, 'note': it['note']})
        print('[已迁移] %s -> %s (%d 文件, sha256 校验通过)'
              % (it['src'], dst, len(records)))

    # 自底向上删空目录（os.rmdir：非空必抛错，绝不递归删除）
    for rel in EMPTY_DIRS:
        full = os.path.join(PROJECT_ROOT, rel)
        if not os.path.isdir(_p(full)):
            continue
        if list_files(full):
            print('[保留] %s 非空' % rel)
            continue
        removed = []
        for base, dirs, _names in os.walk(_p(full), topdown=False):
            for d in dirs:
                p = os.path.join(base, d)
                try:
                    os.rmdir(p)
                    removed.append(os.path.relpath(p, _p(PROJECT_ROOT)).replace('\\', '/'))
                except OSError:
                    pass
        try:
            os.rmdir(_p(full))
            removed.append(rel)
        except OSError:
            pass
        if removed:
            manifest['removed_empty_dirs'].extend(removed)
            print('[已清理空目录] %s (%d 层)' % (rel, len(removed)))

    mpath = os.path.join(VAULT, 'MANIFEST.json')
    with open(_p(mpath), 'w', encoding='utf-8') as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2)
    print('-' * 74)
    print('MANIFEST: %s' % mpath)
    print('迁移 %d 项 / 失败 %d 项 / 清理空目录 %d 个'
          % (len(manifest['moved']), len(manifest['failed']),
             len(manifest['removed_empty_dirs'])))
    return 0 if not manifest['failed'] else 1


def main(argv):
    items = plan()
    print_plan(items)
    if '--apply' not in argv:
        print('\n预演模式（未改动任何文件）。确认无误后加 --apply 执行。')
        return 0
    return apply_migration(items)


if __name__ == '__main__':
    raise SystemExit(main(sys.argv[1:]))
