"""隔离区管理 - 文件移动、放行、删除、列表、清理、过期检测"""
import os
import time
import shutil
import logging

from src.core.file.tree_search import search_tree

logger = logging.getLogger('file_security')


class SecurityQuarantineMixin:
    """隔离区管理 Mixin

    提供文件隔离、放行、删除、列表查询、过期清理功能。
    依赖组合类提供 self.db (FileSecurityDB) 和 self.quarantine_dir。
    """

    def quarantine_file(self, file_path, task_id='', source='download', username='', user_allowed_paths=None):
        """
        将文件移入隔离区（用户维度）
        - 优先隔离到 user_allowed_paths[0]/.quarantine/{task_id}/
        - 无 allowed_paths 时回退到默认 quarantine_dir/{username}/{task_id}/
        返回隔离后的路径
        """
        if not os.path.exists(file_path):
            return None

        if not username:
            raise ValueError("用户名不能为空")

        # 构建用户隔离区路径
        if user_allowed_paths:
            base_dir = user_allowed_paths[0]
            quarantine_subdir = os.path.join(base_dir, '.quarantine', task_id or 'unknown')
        else:
            quarantine_subdir = os.path.join(self.quarantine_dir, username, task_id or 'unknown')

        os.makedirs(quarantine_subdir, exist_ok=True)

        rel_name = os.path.basename(file_path)
        quarantine_path = os.path.join(quarantine_subdir, rel_name)

        # 如果目标已存在，添加时间戳
        if os.path.exists(quarantine_path):
            base, ext = os.path.splitext(rel_name)
            quarantine_path = os.path.join(
                quarantine_subdir,
                f"{base}_{int(time.time())}{ext}"
            )

        try:
            shutil.move(file_path, quarantine_path)
            logger.info(f'文件已隔离: {file_path} -> {quarantine_path}')

            # 记录到数据库（包含 username 字段）
            self.db.set(quarantine_path, {
                'status': 'pending',
                'source': source,
                'task_id': task_id,
                'username': username,
                'original_path': file_path,
                'quarantined_at': time.strftime('%Y-%m-%d %H:%M:%S'),
            })

            return quarantine_path
        except Exception as e:
            logger.error(f'隔离文件失败: {e}')
            return None

    def approve_file(self, file_path, dest_dir, approved_by='', username='', user_allowed_paths=None):
        """
        手动放行文件到目标目录
        - 校验文件状态必须为 safe
        - 校验放行目录在用户 allowed_paths 内（若提供 user_allowed_paths）
        返回 (success: bool, error: str)
        """
        if not os.path.exists(file_path):
            logger.warning(f'放行文件不存在: {file_path}')
            return False, '文件不存在'

        # 1. 校验文件状态必须为 safe
        record = self.db.get(file_path) or {}
        if record.get('status') != 'safe':
            logger.warning(f'文件未通过安全扫描，无法放行: {file_path} (status={record.get("status")})')
            return False, f'文件未通过安全扫描（当前状态: {record.get("status", "unknown")}），无法放行'

        # 2. 校验放行目录在用户 allowed_paths 内
        if user_allowed_paths is not None:
            abs_dest = os.path.abspath(dest_dir)
            allowed = False
            for ap in user_allowed_paths:
                abs_ap = os.path.abspath(ap)
                if abs_dest.startswith(abs_ap + os.sep) or abs_dest == abs_ap:
                    allowed = True
                    break
            if not allowed:
                logger.warning(f'放行目录超出用户根目录: {dest_dir}')
                return False, '放行目录超出用户根目录'

        os.makedirs(dest_dir, exist_ok=True)
        dest_path = os.path.join(dest_dir, os.path.basename(file_path))

        # 处理文件名冲突
        if os.path.exists(dest_path):
            base, ext = os.path.splitext(os.path.basename(file_path))
            dest_path = os.path.join(dest_dir, f"{base}_{int(time.time())}{ext}")

        try:
            shutil.move(file_path, dest_path)
            logger.info(f'文件已放行: {file_path} -> {dest_path}')

            # 更新数据库
            self.db.set(dest_path, {
                'status': 'approved',
                'approved_by': approved_by,
                'username': username or record.get('username', ''),
                'approved_at': time.strftime('%Y-%m-%d %H:%M:%S'),
                'original_quarantine_path': file_path,
            })

            # 删除旧的隔离记录
            self.db.remove(file_path)

            # 清理空目录
            quarantine_subdir = os.path.dirname(file_path)
            if os.path.isdir(quarantine_subdir) and not os.listdir(quarantine_subdir):
                try:
                    os.rmdir(quarantine_subdir)
                except Exception:
                    pass

            return True, ''
        except Exception as e:
            logger.error(f'放行文件失败: {e}')
            return False, str(e)

    def delete_quarantine_file(self, file_path):
        """删除隔离区文件"""
        if not os.path.exists(file_path):
            self.db.remove(file_path)
            return True

        try:
            if os.path.isfile(file_path):
                os.remove(file_path)
            elif os.path.isdir(file_path):
                shutil.rmtree(file_path)

            self.db.remove(file_path)

            # 清理空目录
            quarantine_subdir = os.path.dirname(file_path)
            if os.path.isdir(quarantine_subdir) and not os.listdir(quarantine_subdir):
                try:
                    os.rmdir(quarantine_subdir)
                except Exception:
                    pass

            logger.info(f'隔离文件已删除: {file_path}')
            return True
        except Exception as e:
            logger.error(f'删除隔离文件失败: {e}')
            return False

    def get_quarantine_list(self, username=None):
        """获取隔离区文件列表，支持按用户过滤"""
        items = []
        if not os.path.exists(self.quarantine_dir):
            return items

        # 收集所有可能的隔离区根目录：
        # 1. 默认 quarantine_dir/
        # 2. 各用户 allowed_paths 下的 .quarantine/（通过数据库记录反向定位）
        search_roots = [self.quarantine_dir]

        # 扫描默认隔离区（遍历统一委托 tree_search）
        for it in search_tree([(self.quarantine_dir, '')], '', timeout=30.0, max_results=10 ** 9):
            full_path = os.path.join(self.quarantine_dir, it['path'].replace('/', os.sep))
            rel_path = it['path'].replace('/', os.sep)
            name = it['name']
            record = self.db.get(full_path) or {}
            # 按 username 过滤
            if username and record.get('username') != username:
                continue
            items.append({
                'path': full_path,
                'rel_path': rel_path,
                'name': name,
                'size': it.get('size', 0),
                'status': record.get('status', 'pending'),
                'threat_name': record.get('threat_name', ''),
                'scanned_at': record.get('scanned_at', ''),
                'quarantined_at': record.get('quarantined_at', ''),
                'task_id': record.get('task_id', ''),
                'source': record.get('source', 'download'),
                'username': record.get('username', ''),
            })

        # 扫描用户 allowed_paths 下的 .quarantine（通过数据库记录发现）
        if username:
            # 仅扫描该用户相关的 .quarantine 目录
            db_all = self.db.list_all()
            scanned_paths = set(it.path for it in items)
            for key, record in db_all.items():
                if record.get('username') != username:
                    continue
                file_path = key.replace('/', os.sep)
                if file_path in scanned_paths:
                    continue
                if not os.path.exists(file_path):
                    continue
                # 跳过已放行/删除的记录
                if record.get('status') in ('approved',):
                    continue
                if os.path.isfile(file_path):
                    name = os.path.basename(file_path)
                    rel_path = os.path.relpath(file_path, self.quarantine_dir)
                    try:
                        size = os.path.getsize(file_path)
                    except Exception:
                        size = 0
                    items.append({
                        'path': file_path,
                        'rel_path': rel_path,
                        'name': name,
                        'size': size,
                        'status': record.get('status', 'pending'),
                        'threat_name': record.get('threat_name', ''),
                        'scanned_at': record.get('scanned_at', ''),
                        'quarantined_at': record.get('quarantined_at', ''),
                        'task_id': record.get('task_id', ''),
                        'source': record.get('source', 'download'),
                        'username': record.get('username', ''),
                    })
        return items

    def cleanup_expired(self, retention_days=30):
        """清理超期隔离文件"""
        if not os.path.exists(self.quarantine_dir):
            return 0

        cutoff = time.time() - retention_days * 86400
        removed = 0

        # 遍历统一委托 tree_search（条目已携带 mtime）
        for it in search_tree([(self.quarantine_dir, '')], '', timeout=30.0, max_results=10 ** 9):
            full_path = os.path.join(self.quarantine_dir, it['path'].replace('/', os.sep))
            try:
                if it.get('modified', 0) < cutoff:
                    self.delete_quarantine_file(full_path)
                    removed += 1
            except Exception:
                pass

        if removed > 0:
            logger.info(f'已清理 {removed} 个超期隔离文件')
        return removed
