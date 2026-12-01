"""归档压缩逻辑 - create 操作（7z / zip / tar）"""
import os
import time
import zipfile
import tarfile
import subprocess
import logging
from typing import List, Dict

from src.core.file.tree_search import search_tree

logger = logging.getLogger('archive_manager')


class ArchiveCreateMixin:
    """归档压缩 Mixin

    提供创建压缩包功能（7z / zip / tar）。
    依赖组合类提供 self.has_7z() 和 self._7z_path。
    """

    def _do_create(self, task):
        sources = task.options.get('sources', [])
        target = task.target
        password = task.password
        format_type = task.options.get('format', 'zip')
        compression_level = task.options.get('compression_level', 5)
        encrypt_filenames = task.options.get('encrypt_filenames', False)

        if not sources:
            task.status = 'error'
            task.error = '没有指定要压缩的文件'
            return

        target_dir = os.path.dirname(target)
        if target_dir:
            os.makedirs(target_dir, exist_ok=True)

        task.message = '正在准备压缩...'
        task.progress = 1.0

        use_7z = self.has_7z()

        if use_7z:
            self._create_7z(task, sources, target, password, format_type, compression_level, encrypt_filenames)
        else:
            if format_type == 'zip':
                self._create_zip(task, sources, target, password, compression_level)
            elif format_type in ('tar', 'tar.gz', 'tar.bz2', 'tar.xz'):
                self._create_tar(task, sources, target, format_type)
            else:
                task.status = 'error'
                task.error = f'不支持的格式（需要安装7-Zip）: {format_type}'
                return

    def _create_7z(self, task, sources: List[str], target: str,
                   password: str, format_type: str, compression_level: int,
                   encrypt_filenames: bool):
        try:
            task.message = '正在压缩...'

            cmd = [self._7z_path, 'a', '-y', f'-mx={compression_level}']

            if password:
                cmd.append(f'-p{password}')
                if encrypt_filenames and format_type == '7z':
                    cmd.append('-mhe=on')

            if format_type == '7z':
                cmd.extend(['-t7z', target])
            elif format_type == 'zip':
                cmd.extend(['-tzip', target])
            elif format_type in ('tar', 'tar.gz', 'tar.bz2', 'tar.xz'):
                cmd.extend([f'-t{format_type.replace(".", "")}', target])
            else:
                cmd.extend(['-t7z', target])

            for src in sources:
                cmd.append(src)

            process = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding='utf-8',
                errors='replace',
                cwd=os.path.dirname(sources[0]) if sources and os.path.dirname(sources[0]) else None
            )

            for line in process.stdout:
                if task._stop_flag.is_set():
                    process.terminate()
                    task.status = 'stopped'
                    return

                line = line.strip()
                if '%' in line:
                    import re
                    match = re.search(r'(\d+)%', line)
                    if match:
                        try:
                            pct = float(match.group(1))
                            task.progress = max(task.progress, min(pct, 99.0))
                        except ValueError:
                            pass
                if line:
                    task.message = line[-100:]

            process.wait()

            if process.returncode == 0:
                task.progress = 100.0
                task.message = '压缩完成'
                task.status = 'completed'
            else:
                task.status = 'error'
                task.error = f'压缩失败，退出码: {process.returncode}'

        except Exception as e:
            task.status = 'error'
            task.error = f'压缩失败: {str(e)}'
            logger.exception('7z压缩失败')

    def _create_zip(self, task, sources: List[str], target: str,
                    password: str, compression_level: int):
        if password:
            task.status = 'error'
            task.error = '标准库ZIP不支持密码加密，请安装7-Zip'
            return

        try:
            compression = zipfile.ZIP_DEFLATED if compression_level > 0 else zipfile.ZIP_STORED
            with zipfile.ZipFile(target, 'w', compression) as zf:
                total_files = 0
                file_list = []
                for src in sources:
                    if os.path.isdir(src):
                        # 遍历统一委托 tree_search；arcname 保持相对 src 父目录（含 src 名前缀）
                        items = search_tree([(src, '')], '', timeout=3600.0, max_results=10 ** 9)
                        for it in items:
                            full = os.path.join(src, it['path'].replace('/', os.sep))
                            arcname = os.path.join(os.path.basename(src.rstrip(os.sep)), it['path'].replace('/', os.sep))
                            file_list.append((full, arcname))
                    else:
                        file_list.append((src, os.path.basename(src)))

                total = len(file_list)
                for i, (full, arcname) in enumerate(file_list):
                    if task._stop_flag.is_set():
                        task.status = 'stopped'
                        return
                    zf.write(full, arcname)
                    task.progress = 1.0 + (i + 1) / total * 98.0
                    task.message = f'正在压缩: {arcname.split("/")[-1]}'

            task.message = '压缩完成'
        except Exception as e:
            task.status = 'error'
            task.error = f'压缩失败: {str(e)}'

    def _create_tar(self, task, sources: List[str], target: str, format_type: str):
        try:
            if format_type == 'tar':
                mode = 'w'
            elif format_type == 'tar.gz':
                mode = 'w:gz'
            elif format_type == 'tar.bz2':
                mode = 'w:bz2'
            elif format_type == 'tar.xz':
                mode = 'w:xz'
            else:
                mode = 'w'

            with tarfile.open(target, mode) as tf:
                total_files = 0
                file_list = []
                for src in sources:
                    if os.path.isdir(src):
                        # 遍历统一委托 tree_search；arcname 保持相对 src 父目录（含 src 名前缀）
                        items = search_tree([(src, '')], '', timeout=3600.0, max_results=10 ** 9)
                        for it in items:
                            full = os.path.join(src, it['path'].replace('/', os.sep))
                            arcname = os.path.join(os.path.basename(src.rstrip(os.sep)), it['path'].replace('/', os.sep))
                            file_list.append((full, arcname))
                    else:
                        file_list.append((src, os.path.basename(src)))

                total = len(file_list)
                for i, (full, arcname) in enumerate(file_list):
                    if task._stop_flag.is_set():
                        task.status = 'stopped'
                        return
                    tf.add(full, arcname)
                    task.progress = 1.0 + (i + 1) / total * 98.0
                    task.message = f'正在压缩: {arcname.split("/")[-1]}'

            task.message = '压缩完成'
        except Exception as e:
            task.status = 'error'
            task.error = f'压缩失败: {str(e)}'
