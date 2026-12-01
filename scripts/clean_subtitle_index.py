"""一次性清洗：去掉存量字幕里的 [数字] 编号污染（vivo 云端引擎历史产物）。

背景：vivo 引擎曾把声纹聚类编号当 speaker 透出，字幕格式化器渲染成 "[1] xxx"
前缀，污染观感。生成端已在 2026-09 修复（见 subtitle_format._speaker_prefix），
本脚本清理既有文件。

用法：
    python tools/clean_subtitle_index.py --dry-run     # 只出报告，不改文件
    python tools/clean_subtitle_index.py               # 备份(.bak)后就地清洗
    python tools/clean_subtitle_index.py --root <dir>  # 指定扫描根

安全：原地清洗前对每个文件生成同名 .bak 备份；已存在 .bak 则不覆盖（幂等）。
"""
import argparse
import os
import re
import shutil
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from backend.core.core.task.subtitle_format import _FormatMixin  # noqa: E402

DEFAULT_ROOT = os.path.join('data', 'join', 'user_data')
_IDX_RE = re.compile(r'\[\s*\d+\s*\]')


class _Cleaner(_FormatMixin):
    log = staticmethod(lambda *a, **k: None)


def iter_subtitle_files(root):
    for dirpath, _dirnames, filenames in os.walk(root):
        if os.sep + 'subtitles' not in dirpath + os.sep:
            continue
        for name in filenames:
            if name.lower().endswith(('.vtt', '.srt')) and not name.endswith('.bak'):
                yield os.path.join(dirpath, name)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--root', default=DEFAULT_ROOT)
    ap.add_argument('--dry-run', action='store_true')
    args = ap.parse_args()

    cleaner = _Cleaner()
    if not os.path.isdir(args.root):
        print(f'根目录不存在: {args.root}')
        return 1

    total_files = hit_files = total_hits = 0
    for path in iter_subtitle_files(args.root):
        total_files += 1
        try:
            with open(path, 'r', encoding='utf-8', errors='replace') as f:
                content = f.read()
        except OSError as e:
            print(f'  读取失败 {path}: {e}')
            continue

        hits = len(_IDX_RE.findall(content))
        if hits == 0:
            continue
        hit_files += 1
        total_hits += hits

        before = hits
        cleaned = cleaner._clean_vtt_content(content)
        after = len(_IDX_RE.findall(cleaned))

        rel = os.path.relpath(path, args.root)
        if args.dry_run:
            print(f'[dry-run] {rel}: {before} -> {after} 处编号')
            continue

        bak = path + '.bak'
        if not os.path.exists(bak):
            shutil.copy2(path, bak)
        with open(path, 'w', encoding='utf-8') as f:
            f.write(cleaned)
        print(f'[已清洗] {rel}: {before} -> {after} 处编号 (备份 {os.path.basename(bak)})')

    print(f'\n扫描 {total_files} 个字幕文件；命中 {hit_files} 个；共 {total_hits} 处编号')
    if args.dry_run:
        print('（dry-run 模式，未修改任何文件）')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
