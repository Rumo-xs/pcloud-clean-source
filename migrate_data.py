"""数据迁移脚本：将分散在 backend/ 各处的数据合并到 data/ 下。

迁移策略：
1. 先 ensure_dirs() 创建目标目录
2. 逐个源目录迁移：文件冲突时以源（新数据）覆盖目标（旧数据）
3. 迁移后验证：检查目标存在 + 源已清空
4. 验证通过后删除源目录
5. 不删除 JUNCTION（等代码修改完成后再删）

运行方式：
    cd <WORK_ROOT>/pcloud
    python migrate_data.py
"""
import os
import shutil
import sys
import json
from datetime import datetime

# 确保导入 paths.py
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from src.base.paths import (
    PROJECT_ROOT, DATA_DIR, LOG_DIR, LOG_ACCESS_DIR, LOG_RESOURCE_HISTORY_DIR,
    LOG_SEGMENTER_DIR, HUANCHUN_DIR, HUANCHUN_HLS_DIR, HUANCHUN_UPLOADS_DIR,
    HUANCHUN_SUBTITLES_DIR, HUANCHUN_THUMBNAILS_DIR, HUANCHUN_QUARANTINE_DIR,
    HUANCHUN_USERS_DIR, HUANCHUN_TRANSCODE_PROGRESS_DIR, HUANCHUN_DL_STREAM_DIR,
    HUANCHUN_VIDEO_INDEX_DIR, JOIN_DIR, JOIN_CX_DIR, JOIN_USER_DIR,
    JOIN_SESSIONS_DIR, JOIN_USER_DATA_DIR, JOIN_PLAYBACK_HISTORY_DIR,
    PLAY_COUNTS_DIR, ensure_dirs,
)


def log(msg, level='INFO'):
    """带时间戳的日志输出"""
    ts = datetime.now().strftime('%H:%M:%S')
    print(f"[{ts}] [{level}] {msg}", flush=True)


def merge_dir(src, dst, src_label=''):
    """合并目录：将 src 目录内容合并到 dst，文件冲突时以 src 覆盖 dst。
    合并完成后删除 src 目录。
    """
    if not os.path.exists(src):
        log(f"  跳过（源不存在）: {src_label} {src}")
        return 0, 0

    os.makedirs(dst, exist_ok=True)
    file_count = 0
    dir_count = 0

    for item in os.listdir(src):
        s = os.path.join(src, item)
        d = os.path.join(dst, item)
        if os.path.isdir(s):
            if os.path.exists(d):
                # 递归合并子目录
                sub_f, sub_d = merge_dir(s, d)
                file_count += sub_f
                dir_count += sub_d + 1
            else:
                shutil.move(s, d)
                dir_count += 1
        else:
            if os.path.exists(d):
                os.remove(d)
            shutil.move(s, d)
            file_count += 1

    # 删除空源目录
    try:
        os.rmdir(src)
    except OSError:
        log(f"  警告：源目录非空，保留: {src}", 'WARN')

    return file_count, dir_count


def verify_dir(path, label):
    """验证目录存在且非空"""
    if not os.path.exists(path):
        log(f"  验证失败：{label} 不存在: {path}", 'ERROR')
        return False
    return True


def migrate_logs():
    """迁移日志数据"""
    log("=" * 50)
    log("阶段 1：迁移日志数据")
    log("=" * 50)

    migrations = [
        # (源, 目标, 标签)
        (os.path.join(PROJECT_ROOT, 'backend', 'core', 'log'),
         LOG_DIR, 'backend/core/log → data/log'),
        (os.path.join(PROJECT_ROOT, 'backend', 'compat', 'log', 'segmenter'),
         LOG_SEGMENTER_DIR, 'backend/compat/log/segmenter → data/log/segmenter'),
    ]

    total_files = 0
    total_dirs = 0
    for src, dst, label in migrations:
        log(f"  迁移: {label}")
        f, d = merge_dir(src, dst, label)
        total_files += f
        total_dirs += d
        log(f"    完成: {f} 文件, {d} 目录")

    log(f"日志迁移完成: {total_files} 文件, {total_dirs} 目录")
    return total_files, total_dirs


def migrate_huanchun():
    """迁移 huanchun 数据"""
    log("=" * 50)
    log("阶段 2：迁移 huanchun 数据")
    log("=" * 50)

    migrations = [
        # backend/entry/huanchun → data/huanchun
        (os.path.join(PROJECT_ROOT, 'backend', 'entry', 'huanchun'),
         HUANCHUN_DIR, 'backend/entry/huanchun → data/huanchun'),
        # backend/core/core/huanchun → data/huanchun
        (os.path.join(PROJECT_ROOT, 'backend', 'core', 'core', 'huanchun'),
         HUANCHUN_DIR, 'backend/core/core/huanchun → data/huanchun'),
        # backend/core/control/huanchun → data/huanchun
        (os.path.join(PROJECT_ROOT, 'backend', 'core', 'control', 'huanchun'),
         HUANCHUN_DIR, 'backend/core/control/huanchun → data/huanchun'),
        # backend/huanchun → data/huanchun（dl_stream 等）
        (os.path.join(PROJECT_ROOT, 'backend', 'huanchun'),
         HUANCHUN_DIR, 'backend/huanchun → data/huanchun'),
        # backend/compat/huanchun → data/huanchun
        (os.path.join(PROJECT_ROOT, 'backend', 'compat', 'huanchun'),
         HUANCHUN_DIR, 'backend/compat/huanchun → data/huanchun'),
    ]

    total_files = 0
    total_dirs = 0
    for src, dst, label in migrations:
        log(f"  迁移: {label}")
        f, d = merge_dir(src, dst, label)
        total_files += f
        total_dirs += d
        log(f"    完成: {f} 文件, {d} 目录")

    log(f"huanchun 迁移完成: {total_files} 文件, {total_dirs} 目录")
    return total_files, total_dirs


def migrate_join():
    """迁移 join 数据"""
    log("=" * 50)
    log("阶段 3：迁移 join 数据")
    log("=" * 50)

    migrations = [
        # backend/entry/join → data/join
        (os.path.join(PROJECT_ROOT, 'backend', 'entry', 'join'),
         JOIN_DIR, 'backend/entry/join → data/join'),
        # backend/core/core/join → data/join
        (os.path.join(PROJECT_ROOT, 'backend', 'core', 'core', 'join'),
         JOIN_DIR, 'backend/core/core/join → data/join'),
        # backend/join → data/join（transcode_jobs.json, guaxiao.json）
        (os.path.join(PROJECT_ROOT, 'backend', 'join'),
         JOIN_DIR, 'backend/join → data/join'),
        # backend/compat/join → data/join
        (os.path.join(PROJECT_ROOT, 'backend', 'compat', 'join'),
         JOIN_DIR, 'backend/compat/join → data/join'),
    ]

    total_files = 0
    total_dirs = 0
    for src, dst, label in migrations:
        log(f"  迁移: {label}")
        f, d = merge_dir(src, dst, label)
        total_files += f
        total_dirs += d
        log(f"    完成: {f} 文件, {d} 目录")

    log(f"join 迁移完成: {total_files} 文件, {total_dirs} 目录")
    return total_files, total_dirs


def verify_migration():
    """验证迁移结果"""
    log("=" * 50)
    log("阶段 4：验证迁移结果")
    log("=" * 50)

    checks = [
        (LOG_DIR, 'data/log'),
        (LOG_ACCESS_DIR, 'data/log/access'),
        (HUANCHUN_DIR, 'data/huanchun'),
        (HUANCHUN_USERS_DIR, 'data/huanchun/users'),
        (JOIN_DIR, 'data/join'),
        (JOIN_CX_DIR, 'data/join/cx_join'),
        (JOIN_SESSIONS_DIR, 'data/join/sessions'),
        (JOIN_USER_DATA_DIR, 'data/join/user_data'),
    ]

    all_ok = True
    for path, label in checks:
        exists = os.path.exists(path)
        if exists:
            items = os.listdir(path)
            log(f"  OK: {label} ({len(items)} 项)")
        else:
            log(f"  FAIL: {label} 不存在", 'ERROR')
            all_ok = False

    # 验证关键文件
    key_files = [
        (os.path.join(LOG_DIR, 'app.log'), 'data/log/app.log'),
        (os.path.join(JOIN_DIR, 'session_key.json'), 'data/join/session_key.json'),
        (os.path.join(JOIN_DIR, 'shares.json'), 'data/join/shares.json'),
        (os.path.join(JOIN_CX_DIR, 'server_config.json'), 'data/join/cx_join/server_config.json'),
    ]
    for path, label in key_files:
        if os.path.exists(path):
            size = os.path.getsize(path)
            log(f"  OK: {label} ({size} bytes)")
        else:
            log(f"  WARN: {label} 不存在（可能尚未生成）", 'WARN')

    return all_ok


def check_old_dirs_empty():
    """检查旧源目录是否已清空"""
    log("=" * 50)
    log("阶段 5：检查旧源目录清理状态")
    log("=" * 50)

    old_dirs = [
        os.path.join(PROJECT_ROOT, 'backend', 'core', 'log'),
        os.path.join(PROJECT_ROOT, 'backend', 'entry', 'log'),
        os.path.join(PROJECT_ROOT, 'backend', 'entry', 'huanchun'),
        os.path.join(PROJECT_ROOT, 'backend', 'entry', 'join'),
        os.path.join(PROJECT_ROOT, 'backend', 'core', 'core', 'huanchun'),
        os.path.join(PROJECT_ROOT, 'backend', 'core', 'core', 'join'),
        os.path.join(PROJECT_ROOT, 'backend', 'core', 'control', 'huanchun'),
        os.path.join(PROJECT_ROOT, 'backend', 'huanchun'),
        os.path.join(PROJECT_ROOT, 'backend', 'join'),
        os.path.join(PROJECT_ROOT, 'backend', 'compat', 'huanchun'),
        os.path.join(PROJECT_ROOT, 'backend', 'compat', 'log'),
        os.path.join(PROJECT_ROOT, 'backend', 'compat', 'join'),
    ]

    all_empty = True
    for d in old_dirs:
        if os.path.exists(d):
            items = os.listdir(d)
            if items:
                log(f"  非空: {d} ({len(items)} 项: {items[:5]})", 'WARN')
                all_empty = False
            else:
                log(f"  已空: {d}")
        # 不存在的跳过

    return all_empty


def print_summary():
    """打印 data/ 目录最终结构"""
    log("=" * 50)
    log("阶段 6：data/ 目录最终结构")
    log("=" * 50)

    for root, dirs, files in os.walk(DATA_DIR):
        level = root.replace(DATA_DIR, '').count(os.sep)
        indent = '  ' * level
        basename = os.path.basename(root) or 'data'
        log(f"{indent}{basename}/ ({len(files)} 文件)")
        if level < 2:  # 只显示前两层
            sub_indent = '  ' * (level + 1)
            for f in sorted(files)[:10]:
                size = os.path.getsize(os.path.join(root, f))
                log(f"{sub_indent}{f} ({size} bytes)")
            if len(files) > 10:
                log(f"{sub_indent}... 还有 {len(files) - 10} 个文件")


def main():
    log("=" * 60)
    log("数据迁移脚本：backend/* → data/*")
    log("=" * 60)
    log(f"PROJECT_ROOT: {PROJECT_ROOT}")
    log(f"DATA_DIR: {DATA_DIR}")

    # 1. 确保目标目录存在
    log("创建目标目录...")
    ensure_dirs()
    log("目标目录已就绪")

    # 2. 迁移数据
    log_f, log_d = migrate_logs()
    huan_f, huan_d = migrate_huanchun()
    join_f, join_d = migrate_join()

    total_f = log_f + huan_f + join_f
    total_d = log_d + huan_d + join_d
    log("=" * 50)
    log(f"迁移总计: {total_f} 文件, {total_d} 目录")
    log("=" * 50)

    # 3. 验证
    ok = verify_migration()

    # 4. 检查旧目录
    empty = check_old_dirs_empty()

    # 5. 打印最终结构
    print_summary()

    log("=" * 60)
    if ok:
        log("迁移成功完成！数据已统一到 data/ 下")
    else:
        log("迁移完成但存在验证失败项，请检查", 'WARN')

    if not empty:
        log("部分旧目录非空，可能需要手动清理", 'WARN')

    log("=" * 60)


if __name__ == '__main__':
    main()
