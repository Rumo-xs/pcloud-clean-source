"""SubtitleManager 字幕文件查找逻辑"""
import os
from urllib.parse import quote

from src.base.paths import JOIN_USER_DATA_DIR, sanitize_metadata_base


class _FinderMixin:
    """SubtitleManager 字幕文件查找混入类"""

    def find_local_subtitles(self, video_path):
        """查找视频对应的所有字幕文件，返回 [{label, filename, path}] 列表
        规范：优先从 huanchun/subtitles/{video_base}/ 子目录查找，兼容旧的根目录"""
        # 调试日志：确认接收到的视频路径
        try:
            self.log(f"[字幕查找] video_path={video_path!r} | exists={os.path.exists(video_path) if video_path else 'N/A'}")
        except Exception:
            pass

        # 防御性处理：如果传入的不是文件路径（可能是视频标题），尝试通过文件管理器解析
        if not video_path:
            return []
        # 如果 video_path 不含扩展名且不存在为文件，可能是视频名而非文件路径
        _, ext = os.path.splitext(video_path)
        if not ext and not os.path.isfile(video_path):
            # 传入的可能是视频名（标题），尝试在字幕目录直接按名字查找
            self.log(f"[字幕查找] 传入的可能是视频名而非文件路径: {video_path!r}")
        base = os.path.splitext(os.path.basename(video_path))[0]
        safe_base = sanitize_metadata_base(base)

        # 优先查找 video_Metadata 字幕目录（新路径）与用户级字幕库（subtitles/<safe_base>/）
        base_dirs = []
        if video_path and os.path.isfile(video_path):
            try:
                users = getattr(self.cfg, 'get_users', lambda: {})()
                for uname, uinfo in users.items():
                    allowed = uinfo.get('allowed_paths', []) if isinstance(uinfo, dict) else []
                    for bp in allowed:
                        if bp and os.path.isabs(bp) and video_path.lower().startswith(os.path.abspath(bp).lower()):
                            vm_sub = os.path.join(JOIN_USER_DATA_DIR, uname, 'video_Metadata', safe_base, 'subtitles')
                            if os.path.isdir(vm_sub):
                                base_dirs.append(vm_sub)
                            user_sub = os.path.join(JOIN_USER_DATA_DIR, uname, 'subtitles')
                            if os.path.isdir(user_sub):
                                base_dirs.append(user_sub)
                            break
            except Exception:
                pass
            # 未通过 allowed_paths 匹配到用户时，兜底扫描全部用户字幕库
            if not base_dirs:
                try:
                    for uname in os.listdir(JOIN_USER_DATA_DIR):
                        user_sub = os.path.join(JOIN_USER_DATA_DIR, uname, 'subtitles')
                        if os.path.isdir(user_sub):
                            base_dirs.append(user_sub)
                except OSError:
                    pass

        # 尝试多个可能的字幕目录
        base_dirs += [
            self.cfg.get_server_config().get('subtitle_output_dir', 'huanchun/subtitles'),
            'huanchun/subtitles',
            'subtitles',
        ]
        # 找到第一个存在的目录
        output_dir = None
        for d in base_dirs:
            if os.path.isdir(d):
                output_dir = d
                break
        if not output_dir:
            output_dir = base_dirs[0]  # 使用默认值作为输出路径

        # 规范子目录（优先查找）：同时兼容 sanitized 和未 sanitized 的目录名
        safe_sub_dir = os.path.join(output_dir, safe_base)
        sub_dir = os.path.join(output_dir, base)
        try:
            self.log(f"[字幕查找] base={base!r} | safe_base={safe_base!r} | output_dir={output_dir!r} | sub_dir={sub_dir!r} | safe_sub_dir={safe_sub_dir!r}")
        except Exception:
            pass

        # 同时支持 .srt 和 .vtt 两种格式，按配置优先级排序
        fmt = self.cfg.get_server_config().get('subtitle_format', 'vtt')
        exts = ['.' + fmt]
        if fmt == 'srt' and '.vtt' not in exts:
            exts.append('.vtt')
        elif fmt == 'vtt' and '.srt' not in exts:
            exts.append('.srt')
        else:
            for extra_ext in ['.srt', '.vtt']:
                if extra_ext not in exts:
                    exts.append(extra_ext)

        seen_labels = set()
        seen_filenames = set()
        results = []
        # 搜索路径：sanitized 子目录优先，兼容未 sanitized 子目录，最后根目录
        search_dirs = []
        if os.path.isdir(safe_sub_dir):
            search_dirs.append(safe_sub_dir)
        if os.path.isdir(sub_dir) and sub_dir not in search_dirs:
            search_dirs.append(sub_dir)
        search_dirs.append(output_dir)

        for search_dir in search_dirs:
            for ext in exts:
                candidates = [
                    ('双语字幕', os.path.join(search_dir, f"{base}.bilingual{ext}")),
                    ('中文翻译', os.path.join(search_dir, f"{base}.zh{ext}")),
                    ('中文翻译', os.path.join(search_dir, f"{base}.chs{ext}")),
                    ('原版字幕', os.path.join(search_dir, f"{base}{ext}")),
                    ('原版字幕', os.path.join(search_dir, f"{base}.orig{ext}")),
                ]
                for label, path in candidates:
                    if os.path.exists(path):
                        try:
                            if os.path.getsize(path) == 0:
                                continue
                        except OSError:
                            continue
                        filename = os.path.basename(path)
                        if filename not in seen_filenames:
                            seen_filenames.add(filename)
                            if label not in seen_labels:
                                seen_labels.add(label)
                                # URL 使用相对路径（子目录/文件名）
                                rel_path = os.path.relpath(path, output_dir)
                                url_filename = rel_path.replace('\\', '/')
                                results.append({
                                    'label': label,
                                    'filename': filename,
                                    'path': path,
                                    'url': f'/api/video/subtitle/file/{quote(url_filename)}',
                                })
        # 如果子目录中还有其他字幕文件（联网下载的），也加入列表
        # 同时扫描 sanitized 和未 sanitized 的子目录
        for scan_dir in [safe_sub_dir, sub_dir]:
            if not os.path.isdir(scan_dir):
                continue
            for fname in os.listdir(scan_dir):
                fpath = os.path.join(scan_dir, fname)
                if not os.path.isfile(fpath):
                    continue
                fext = os.path.splitext(fname)[1].lower()
                if fext not in ('.srt', '.vtt', '.ass', '.ssa', '.sub', '.smi'):
                    continue
                if fname in seen_filenames:
                    continue
                try:
                    if os.path.getsize(fpath) == 0:
                        continue
                except OSError:
                    continue
                seen_filenames.add(fname)
                # 根据文件名推断标签
                fname_lower = fname.lower()
                if 'bilingual' in fname_lower or '双语' in fname:
                    label = '双语字幕'
                elif '.zh' in fname_lower or '.chs' in fname_lower or '中文' in fname:
                    label = '中文翻译'
                elif '.ja' in fname_lower or '日语' in fname:
                    label = '日语字幕'
                elif '.en' in fname_lower or '英语' in fname:
                    label = '英语字幕'
                else:
                    label = '其他字幕'
                seen_labels.add(label)
                rel_path = os.path.relpath(fpath, output_dir)
                url_filename = rel_path.replace('\\', '/')
                results.append({
                    'label': label,
                    'filename': fname,
                    'path': fpath,
                    'url': f'/api/video/subtitle/file/{quote(url_filename)}',
                })
        return results

    def find_local_subtitle(self, video_path):
        """兼容旧接口：返回首个可用字幕文件路径"""
        subs = self.find_local_subtitles(video_path)
        return subs[0]['path'] if subs else None
