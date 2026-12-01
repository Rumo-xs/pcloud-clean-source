# -*- coding: utf-8 -*-
"""构建前置门禁：源码树里不允许出现用户数据 / 凭据 / 大块二进制。

为什么需要
----------
2026-10-24 实测：`backend/entry/join/cx_join/` 里躺着 `admin_account.json`、
`users.json`，`backend/entry/sessions/` 里躺着 12 个登录 session。
它们来自"数据目录按 `dirname(__file__)` 相对上溯"的年代，`paths.py` 改到
`PROJECT_ROOT/data` 之后就成了无引用的僵尸副本。

危害不是"占空间"，而是**打包**：任何"复制 backend/ 到 app/"的构建脚本
都会把管理员凭据和用户书架一起发出去。所以这条检查要进构建流水线的第一步，
而不是靠人记得。

判定口径
--------
扫描 `backend/`、`src/`，命中以下任一即失败：
  - 扩展名：.db / .sqlite / .sqlite3 / .db-wal / .db-shm / .jsonl / .log / .session
  - 目录名：sessions / user_data / user_join / cx_join / huanchun / mods / .trash
  - 文件名：users.json / admin_account.json / server_config.json /
            session_key.json / trash_meta.json / file_security.json

豁免：`ALLOW_PATHS`（随源码发布的资源，如 stopwords.txt）——只放真正需要的。

用法
----
    python scripts/check_source_tree_data.py          # 0=通过 1=发现残留
"""
from __future__ import annotations

import os
import sys

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

SCAN_ROOTS = ['backend', 'src']

BAD_EXTS = {'.db', '.sqlite', '.sqlite3', '.db-wal', '.db-shm',
            '.jsonl', '.log', '.session'}

BAD_DIRS = {'sessions', 'user_data', 'user_join', 'cx_join',
            'huanchun', 'mods', '.trash', 'playback_history'}

BAD_FILES = {'users.json', 'admin_account.json', 'server_config.json',
             'session_key.json', 'trash_meta.json', 'file_security.json',
             'guaxiao.json', 'shares.json'}

# 随源码发布的静态资源（不是用户数据）
ALLOW_PATHS = {
    'backend/core/core/engine/stopwords.txt',
    'backend/core/core/go2rtc.yaml',
    'backend/superres_stream/phone.html',
    'backend/core/base/logger/INTEGRATION.md',
}


def scan():
    hits = []

    def walk_error(err):
        hits.append(('WALK-ERROR', os.path.relpath(err.filename, PROJECT_ROOT), str(err)))

    for root in SCAN_ROOTS:
        base = os.path.join(PROJECT_ROOT, root)
        if not os.path.isdir(base):
            continue
        for cur, dirs, names in os.walk(base, onerror=walk_error):
            dirs[:] = [d for d in dirs if d != '__pycache__']
            rel_cur = os.path.relpath(cur, PROJECT_ROOT).replace('\\', '/')

            for d in list(dirs):
                if d in BAD_DIRS:
                    hits.append(('DIR', rel_cur + '/' + d, '用户数据目录'))
                    dirs.remove(d)          # 命中即止，不展开

            for n in names:
                rel = rel_cur + '/' + n
                if rel in ALLOW_PATHS:
                    continue
                ext = os.path.splitext(n)[1].lower()
                if ext in BAD_EXTS:
                    hits.append(('FILE', rel, '数据文件 %s' % ext))
                elif n in BAD_FILES:
                    hits.append(('FILE', rel, '凭据/配置'))
    return hits


def main():
    hits = scan()
    if not hits:
        print('[OK] 源码树无用户数据残留（扫描 %s）' % '、'.join(SCAN_ROOTS))
        return 0
    print('[FAIL] 源码树发现 %d 处用户数据/凭据，构建会把它打进发布包：' % len(hits))
    for kind, rel, why in hits:
        print('  - [%s] %s  (%s)' % (kind, rel, why))
    print('\n处理：确认无代码引用后迁到 data/（参考 scripts/migrate_source_tree_data.py），')
    print('      需要随源码发布的资源请加入 ALLOW_PATHS 并在这里写清理由。')
    return 1


if __name__ == '__main__':
    raise SystemExit(main())
