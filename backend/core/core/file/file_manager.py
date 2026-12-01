import os
import re
import logging

from src.base.paths import HUANCHUN_USERS_DIR

_log = logging.getLogger('file_manager')


class FileManager:
    INVALID_FILENAME_PATTERN = re.compile(r'[\/\\:*?"<>|]')

    @staticmethod
    def _get_user_base_dir(username):
        return os.path.join(HUANCHUN_USERS_DIR, username)

    @staticmethod
    def _sanitize_filename(filename):
        filename = filename.replace('/', '_').replace('\\', '_')
        filename = FileManager.INVALID_FILENAME_PATTERN.sub('_', filename)
        filename = filename.strip('. ')
        if len(filename) > 200:
            name, ext = os.path.splitext(filename)
            filename = name[:200-len(ext)] + ext
        return filename or 'unnamed_file'

    @staticmethod
    def _get_allowed_paths(user_info):
        username = user_info.get('username', '')
        allowed = user_info.get('allowed_paths', [])
        result = []
        for p in allowed:
            # 去掉首尾多余的引号和空白，避免 UI 复制/粘贴带来的格式问题
            if isinstance(p, str):
                p = p.strip().strip('"\'')
            if os.path.isabs(p):
                ap = os.path.abspath(p)
            else:
                ap = os.path.abspath(p)
            if os.path.exists(ap):
                result.append(ap)
            else:
                try:
                    os.makedirs(ap, exist_ok=True)
                    _log.info("已创建用户目录: %s (用户: %s)", ap, username)
                    result.append(ap)
                except OSError as e:
                    _log.warning("无法创建配置目录 %s: %s，使用回退目录 (用户: %s)", ap, e, username)
                    user_dir = FileManager._get_user_base_dir(username)
                    os.makedirs(user_dir, exist_ok=True)
                    _log.info("使用回退目录: %s (用户: %s)", user_dir, username)
                    result.append(user_dir)
        if not result:
            user_dir = FileManager._get_user_base_dir(username)
            os.makedirs(user_dir, exist_ok=True)
            _log.info("用户无配置路径，使用默认目录: %s (用户: %s)", user_dir, username)
            result.append(user_dir)
        return result

    @staticmethod
    def root_accessible(user_info, rel_path):
        """判断 rel_path 所属的「用户配置根目录」当前是否真实存在（不创建、不回落）。

        用作「物理文件缺失 → 清理元数据」的安全阀：配置的存储根整体离线
        （NAS 未挂载 / 盘符缺失）时所有文件都会被判为"不存在"，此时必须拒绝
        清理，避免误删元数据。返回 True 表示该根可用（下标越界等异常按不可用处理）。
        """
        allowed = user_info.get('allowed_paths', []) or []
        if not allowed:
            return True  # 无显式配置根（走用户默认目录），不阻断
        idx = 0
        if rel_path and rel_path.startswith('@'):
            first_seg = rel_path.replace('\\', '/').split('/', 1)[0]
            try:
                idx = int(first_seg[1:])
            except ValueError:
                idx = 0
        if idx < 0 or idx >= len(allowed):
            return False
        raw = allowed[idx]
        if not isinstance(raw, str) or not raw.strip().strip('"\''):
            return False
        return os.path.isdir(os.path.abspath(raw.strip().strip('"\'')))

    @staticmethod
    def list_files(user_info, subdir=''):
        allowed = FileManager._get_allowed_paths(user_info)
        if not allowed:
            return []

        # 解析 @<index> 前缀（例如 @0/folder 表示允许目录第0项下的 folder 子目录）
        selected_base = allowed[0]
        real_subdir = subdir or ''
        prefix = ''  # 用于在 path 前保留 @<index>/ 前缀，供后续操作路由到正确的允许目录
        if subdir and subdir.startswith('@'):
            parts = subdir.split('/', 1)
            try:
                idx = int(parts[0][1:])
                if 0 <= idx < len(allowed):
                    selected_base = allowed[idx]
                    prefix = f'@{idx}/'
                real_subdir = parts[1] if len(parts) > 1 else ''
            except ValueError:
                real_subdir = subdir

        # 如果没有指定子目录且有多个允许目录，先返回允许目录列表（虚拟目录）
        if not real_subdir and len(allowed) > 1 and not prefix:
            items = []
            for i, base in enumerate(allowed):
                exists = os.path.isdir(base)
                items.append({
                    'name': os.path.basename(base.rstrip(os.sep)) or base,
                    'type': 'dir',
                    'size': 0,
                    'modified': os.path.getmtime(base) if exists else 0,
                    'path': f'@{i}'
                })
            return items

        # 正常列出 selected_base 下的 real_subdir
        full_path = os.path.join(selected_base, real_subdir) if real_subdir else selected_base
        if not os.path.isdir(full_path):
            _log.debug("list_files: 目录不存在 %s", full_path)
            return []
        files = []
        try:
            for item in os.listdir(full_path):
                item_path = os.path.join(full_path, item)
                rel_path = prefix + (os.path.join(real_subdir, item).replace('\\', '/') if real_subdir else item)
                try:
                    mtime = os.path.getmtime(item_path)
                except OSError:
                    mtime = 0
                try:
                    size = os.path.getsize(item_path) if os.path.isfile(item_path) else 0
                except OSError:
                    size = 0
                files.append({
                    'name': item,
                    'type': 'dir' if os.path.isdir(item_path) else 'file',
                    'size': size,
                    'modified': mtime,
                    'path': rel_path
                })
        except PermissionError:
            return []
        return files

    @staticmethod
    def upload_file(user_info, subdir, file_obj):
        allowed = FileManager._get_allowed_paths(user_info)
        if not allowed:
            raise PermissionError("无上传权限目录")

        # 解析 subdir 前缀（如 @0/folder）
        selected_base = allowed[0]
        real_subdir = subdir or ''
        if subdir and subdir.startswith('@'):
            parts = subdir.split('/', 1)
            try:
                idx = int(parts[0][1:])
                if 0 <= idx < len(allowed):
                    selected_base = allowed[idx]
                real_subdir = parts[1] if len(parts) > 1 else ''
            except ValueError:
                real_subdir = subdir

        # 安全校验：使用 normpath 规范化路径
        real_subdir = os.path.normpath(real_subdir).lstrip(os.sep).lstrip('/')
        if real_subdir.startswith('..') or '..' + os.sep in real_subdir or '/' + '..' in real_subdir:
            raise PermissionError("非法路径")
        dest_dir = os.path.join(selected_base, real_subdir) if real_subdir else selected_base
        os.makedirs(dest_dir, exist_ok=True)
        safe_filename = FileManager._sanitize_filename(file_obj.filename)
        save_path = os.path.join(dest_dir, safe_filename)
        real_dest = os.path.abspath(dest_dir)
        real_path = os.path.abspath(save_path)
        if not (real_path.startswith(real_dest + os.sep) or real_path == real_dest):
            raise PermissionError("非法文件路径")
        file_obj.save(save_path)
        return save_path

    @staticmethod
    def resolve_path(user_info, rel_path):
        """将前端传来的相对路径（可能含 @<i>/ 前缀）解析为绝对路径"""
        allowed = FileManager._get_allowed_paths(user_info)
        if not allowed:
            return None
        if not rel_path:
            return allowed[0] if len(allowed) > 0 else None

        # 先解析 @<index>/ 前缀（在 normpath 之前，避免 Windows 下 / 被转为 \ 导致 split 失败）
        selected_base = None
        sub_path = rel_path
        if rel_path.startswith('@'):
            # 归一化分隔符后取首段：既支持 '@1/sub'，也支持**单独的 '@1'**（根目录本身）。
            # 旧实现遍历 '/' 和 '\\' 找分隔符，@1 没有分隔符就整段落到"无前缀"分支，
            # 结果被当成相对路径去拼 base/@1 ⇒ 永远不存在（移动到根 / 上传到根全部失败）。
            norm = rel_path.replace('\\', '/')
            first_seg, _sep, rest = norm.partition('/')
            try:
                idx = int(first_seg[1:])
            except ValueError:
                idx = -1
            if 0 <= idx < len(allowed):
                selected_base = allowed[idx]
                sub_path = rest.strip('/')

        if selected_base is not None:
            # 有 @<idx>/ 前缀，直接在指定目录下查找
            clean_sub = os.path.normpath(sub_path).lstrip(os.sep).lstrip('/')
            candidate = os.path.normpath(os.path.join(selected_base, clean_sub)) if clean_sub else selected_base
            if os.path.exists(candidate):
                abs_base = os.path.abspath(selected_base)
                abs_cand = os.path.abspath(candidate)
                if abs_cand == abs_base or abs_cand.startswith(abs_base + os.sep):
                    return candidate
            return None

        # 无 @<idx>/ 前缀，在所有允许目录中查找
        clean = os.path.normpath(rel_path).lstrip(os.sep).lstrip('/')
        if not clean:
            return allowed[0] if len(allowed) > 0 else None
        for base in allowed:
            candidate = os.path.normpath(os.path.join(base, clean))
            if os.path.exists(candidate):
                abs_base = os.path.abspath(base)
                abs_cand = os.path.abspath(candidate)
                if abs_cand == abs_base or abs_cand.startswith(abs_base + os.sep):
                    return candidate
        return None
