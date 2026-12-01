"""视频元数据探测与刮削元数据更新

从 transcode_manager.py 拆分而来，提供：
- TranscodeMetadataMixin：ffprobe 视频信息探测、相对路径转换、按视频归属用户更新 SQLite 刮削元数据（混入 TranscodeManager）
"""
import os
import json
import time
import shutil
import subprocess
import threading
import logging

from .transcode_settings import APP_DIR
from .transcode_job import TranscodeJob
from src.base.paths import META_DIR
from backend.core.core.guaxiao import store as guaxiao_store

_log = logging.getLogger('transcode')

# 元数据更新专用锁：防止多任务并发完成时读-改-写竞态导致数据丢失
_metadata_lock = threading.Lock()


class TranscodeMetadataMixin:
    """视频元数据相关方法（混入 TranscodeManager）"""

    def _get_video_info_probed(self, video_path: str) -> dict:
        """用 ffprobe 获取视频的分辨率、码率、时长等信息"""
        ffprobe = self._get_ffprobe_path()
        if not ffprobe:
            return {}
        try:
            result = subprocess.run(
                [ffprobe, '-v', 'error', '-select_streams', 'v:0',
                 '-show_entries', 'stream=width,height,bit_rate,r_frame_rate,codec_name',
                 '-show_entries', 'format=duration,bit_rate',
                 '-of', 'json', video_path],
                capture_output=True, text=True, timeout=15,
                encoding='utf-8', errors='replace'
            )
            import json as _json
            data = _json.loads(result.stdout or '{}')
            streams = data.get('streams', [])
            fmt = data.get('format', {})

            info = {}
            if streams:
                s = streams[0]
                w = s.get('width', 0)
                h = s.get('height', 0)
                if w and h:
                    info['resolution'] = f'{w}x{h}'
                br = s.get('bit_rate') or fmt.get('bit_rate')
                if br:
                    br_int = int(br)
                    if br_int >= 1000000:
                        info['bitrate'] = f'{br_int / 1000000:.2f} Mbps'
                    else:
                        info['bitrate'] = f'{br_int / 1000:.0f} kbps'
                fps_str = s.get('r_frame_rate', '')
                if '/' in fps_str:
                    num, den = fps_str.split('/')
                    try:
                        fps = int(num) / int(den) if int(den) != 0 else 0
                        info['fps'] = f'{fps:.2f}'
                    except Exception:
                        pass
                # 提取视频编码（vcodec）
                raw_codec = s.get('codec_name', '') or ''
                if raw_codec:
                    codec_lower = raw_codec.lower().strip()
                    _codec_map = {
                        'h264': 'h264(avc)', 'avc': 'h264(avc)',
                        'h265': 'h265(hevc)', 'hevc': 'h265(hevc)',
                        'vp9': 'vp9', 'av1': 'av1',
                        'mpeg4': 'mpeg4', 'mpeg2video': 'mpeg2', 'vc1': 'vc1',
                    }
                    info['vcodec'] = _codec_map.get(codec_lower, codec_lower)

            dur = fmt.get('duration', '')
            if dur:
                try:
                    secs = float(dur)
                    h_val = int(secs // 3600)
                    m_val = int((secs % 3600) // 60)
                    s_val = int(secs % 60)
                    if h_val > 0:
                        info['duration'] = f'{h_val}:{m_val:02d}:{s_val:02d}'
                    else:
                        info['duration'] = f'{m_val:02d}:{s_val:02d}'
                except Exception:
                    pass

            # 文件大小
            try:
                size = os.path.getsize(video_path)
                if size >= 1073741824:
                    info['size'] = f'{size / 1073741824:.2f} GB'
                elif size >= 1048576:
                    info['size'] = f'{size / 1048576:.1f} MB'
                else:
                    info['size'] = f'{size / 1024:.0f} KB'
            except Exception:
                pass

            # 格式
            ext = os.path.splitext(video_path)[1].lstrip('.').upper()
            if ext:
                info['format'] = ext

            return info
        except Exception as e:
            _log.warning(f"获取视频信息失败: {e}")
            return {}

    def _get_relative_path(self, abs_path: str) -> str:
        """将绝对路径转换为用户可访问的相对路径（vid_id）。

        返回相对路径（不含 @idx/ 前缀），用于在归属用户刮削库中查找视频条目。
        实际 key 可能带 @<idx>/ 前缀（多用户场景），由 _find_video_key 做前缀兼容匹配。
        """
        try:
            from src.base.config.config_manager import ConfigManager
            cfg = ConfigManager()
            users = cfg.get_users()
            for u in users.values():
                allowed = u.get('allowed_paths', [])
                for base in allowed:
                    if not base or not os.path.isabs(base):
                        continue
                    base_abs = os.path.abspath(base)
                    if abs_path.lower().startswith(base_abs.lower()):
                        rel = os.path.relpath(abs_path, base_abs).replace('\\', '/')
                        return rel
        except Exception:
            pass
        # 回退：返回文件名
        return os.path.basename(abs_path)

    @staticmethod
    def _strip_path_prefix(vid_id: str) -> str:
        """去除 vid_id 的 @<idx>/ 前缀（多用户场景）。

        例：'@0/sub/xxx.mp4' -> 'sub/xxx.mp4'；'xxx.mp4' -> 'xxx.mp4'。
        """
        if not vid_id:
            return ''
        if vid_id.startswith('@'):
            slash = vid_id.find('/')
            if slash > 0:
                return vid_id[slash + 1:]
        return vid_id

    def _find_video_key(self, videos: dict, target_rel: str) -> str:
        """在归属用户刮削库的 videos dict 中查找与 target_rel 匹配的 key。

        兼容三种 key 格式：
        - 纯相对路径：'sub/xxx.mp4' == target_rel
        - 带 @idx 前缀：'@0/sub/xxx.mp4' 去前缀后 == target_rel
        - 纯文件名：'xxx.mp4' == target_rel（回退场景）
        """
        if not target_rel:
            return ''
        # 1. 精确匹配
        if target_rel in videos:
            return target_rel
        # 2. 去 @idx/ 前缀匹配
        target_lower = target_rel.lower()
        for key in videos.keys():
            stripped = self._strip_path_prefix(key)
            if stripped.lower() == target_lower:
                return key
        return ''

    def _owner_users_for(self, abs_path: str) -> list:
        """返回授权目录包含 abs_path 的所有用户名（视频/元数据按用户隔离）。

        引用安全：abs_path 必须落在用户 allowed 根目录内（大小写不敏感包含判断），
        否则视为无权归属，防止越权把元数据挂到其他用户/任意路径下。
        """
        owners = []
        try:
            from src.base.config.config_manager import ConfigManager
            cfg = ConfigManager()
            users = cfg.get_users() or {}
            path_norm = os.path.normcase(os.path.abspath(abs_path))
            for username, u in users.items():
                for base in (u.get('allowed_paths') or []):
                    if not base or not os.path.isabs(base):
                        continue
                    base_abs = os.path.normcase(os.path.abspath(base))
                    if path_norm.startswith(base_abs + os.sep) or path_norm == base_abs:
                        owners.append(username)
                        break
        except Exception:
            pass
        return owners

    def _update_guaxiao_metadata(self, job: TranscodeJob):
        """转码完成后更新视频归属用户的 SQLite（唯一事实源）记录 + data/meta 独立元数据。

        修改内容（仅影响该视频的归属用户库）：
        - 该用户 SQLite 记录：删旧 key、加新 key，技术字段更新
          （name/format/size/resolution/bitrate/duration/fps/vcodec/updated_at）
        - video_files 派生投影行同步刷新（refresh_inventory_record）
        - data/meta/<old_basename>.json 重命名迁移（扩展元数据兼容，含 id/name 同步）
        其余字段（标题/海报/主演/标签/简介/dynamic 等）保持不变 → 即"继承"。

        引用安全：只在视频实际归属用户（allowed 包含视频与输出路径）的库上操作；
        输出路径不在任何 allowed 内时跳过 DB 更新并告警，避免产生不可达的元数据记录。
        """
        # 归属用户判定：输入与输出都必须落在同一用户的授权目录内
        owners_old = set(self._owner_users_for(job.video_path))
        owners_new = set(self._owner_users_for(job.output_path))
        owners = sorted(owners_old & owners_new)
        if not owners:
            _log.warning(
                f"转码路径无归属用户，跳过刮削元数据更新: old={job.video_path} new={job.output_path}")
            return

        # 计算新旧 vid_id（相对路径，供在用户库中按 key 匹配）
        old_rel = self._get_relative_path(job.video_path)
        new_rel = self._get_relative_path(job.output_path)
        if not old_rel or not new_rel:
            _log.warning(f"无法计算相对路径: old={job.video_path} new={job.output_path}")
            return

        # 整个读-改-写流程加锁，避免多任务并发完成时的写竞态
        with _metadata_lock:
            for owner in owners:
                try:
                    guaxiao = guaxiao_store.load_all(owner)
                except Exception as e:
                    _log.warning(f"读取用户 {owner} 刮削库失败: {e}")
                    continue
                videos = guaxiao.get('videos', {})
                old_key = self._find_video_key(videos, old_rel)
                if not old_key:
                    _log.info(f"用户 {owner} 库中未找到 {old_rel}，跳过 guaxiao 更新")
                    continue

                prefix = ''
                if old_key.startswith('@'):
                    slash = old_key.find('/')
                    if slash > 0:
                        prefix = old_key[:slash + 1]
                new_key = prefix + new_rel

                # ========== 优先从 unified_inventory 读取源视频元数据（继承增强）==========
                old_data = None
                try:
                    from backend.core.base.storage import unified_inventory as ui
                    
                    # 查询 unified_files 表获取源视频完整元数据
                    records = ui.query_unified(
                        owner, 'video',
                        filters={'rel_path': old_rel},
                        limit=1
                    )
                    if records:
                        rec = records[0]
                        # 转换为 guaxiao 格式（保持向后兼容）
                        old_data = {
                            'id': old_key,
                            'name': rec.get('name', ''),
                            'title': rec.get('title', ''),
                            'author': rec.get('author', ''),
                            'actors': rec.get('actors', ''),
                            'code': rec.get('code', ''),
                            'year': str(rec.get('year', '') or ''),
                            'rating': float(rec.get('rating', 0) or 0),
                            'description': rec.get('description', ''),
                            'tags': rec.get('tags', []),
                            'dynamic': rec.get('dynamic', ''),
                            'dynamics': rec.get('dynamics', []),
                            'actor_images': rec.get('actor_images', []),
                            'poster': rec.get('poster_url', ''),
                            'resolution': '',
                            'bitrate': '',
                            'duration': '',
                            'fps': '',
                            'vcodec': '',
                            'format': rec.get('format', ''),
                            'size': rec.get('size', 0),
                            'scraped': bool(rec.get('scraped', 0)),
                            'updated_at': rec.get('updated_at', time.time()),
                        }
                        
                        # 合并 type_specific_meta（如果有）
                        tsm = rec.get('type_specific_meta')
                        if isinstance(tsm, dict):
                            if tsm.get('resolution'):
                                old_data['resolution'] = tsm['resolution']
                            if tsm.get('bitrate'):
                                br = tsm['bitrate']
                                if isinstance(br, (int, float)):
                                    if br >= 1000000:
                                        old_data['bitrate'] = f'{br / 1000000:.2f} Mbps'
                                    else:
                                        old_data['bitrate'] = f'{br / 1000:.0f} kbps'
                                else:
                                    old_data['bitrate'] = str(br)
                            if tsm.get('duration'):
                                dur = float(tsm['duration'])
                                h_val = int(dur // 3600)
                                m_val = int((dur % 3600) // 60)
                                s_val = int(dur % 60)
                                if h_val > 0:
                                    old_data['duration'] = f'{h_val}:{m_val:02d}:{s_val:02d}'
                                else:
                                    old_data['duration'] = f'{m_val:02d}:{s_val:02d}'
                            if tsm.get('fps'):
                                old_data['fps'] = f"{tsm['fps']:.2f}"
                            if tsm.get('vcodec'):
                                old_data['vcodec'] = tsm['vcodec']
                        
                        _log.info(f"从 unified_inventory 读取源视频元数据: {old_rel}")
                except Exception as e:
                    _log.debug(f"从 unified_inventory 读取失败，回退到 guaxiao_store: {e}")
                
                # 回退：如果 unified_inventory 读取失败，使用旧库
                if old_data is None:
                    old_data = videos.get(old_key, {})
                
                # 深拷贝并继承元数据
                new_data = dict(old_data)
                new_name = os.path.basename(job.output_path)
                new_data['name'] = new_name
                new_data['id'] = new_key
                new_data['updated_at'] = time.time()

                probed = self._get_video_info_probed(job.output_path)
                if probed:
                    for k_field, fmt in (('format', str), ('size', str),
                                         ('resolution', str), ('bitrate', str),
                                         ('duration', str), ('fps', lambda v: v + ' fps'),
                                         ('vcodec', str)):
                        if probed.get(k_field):
                            new_data[k_field] = fmt(probed[k_field])

                del videos[old_key]
                videos[new_key] = new_data
                guaxiao['videos'] = videos

                try:
                    guaxiao_store.save_all(guaxiao, owner)
                    # 派生投影行刷新（旧行清空 + 新行回填）
                    guaxiao_store.refresh_inventory_record(owner, old_key, None)
                    guaxiao_store.refresh_inventory_record(owner, new_key, new_data)
                    _log.info(f"用户 {owner} 刮削索引已更新: {old_key} -> {new_key}")
                    
                    # ========== 双写到 unified_inventory（转码完成后同步新视频）==========
                    try:
                        unified_record = {
                            'rel_path': new_rel,
                            'root': '',
                            'name': new_name,
                            'filename': new_name,
                            'size': int(new_data.get('size', 0) or 0),
                            'mtime': time.time(),
                            'format': os.path.splitext(new_name)[1].lstrip('.').lower(),
                            'title': new_data.get('title', ''),
                            'author': new_data.get('author', ''),
                            'actors': new_data.get('actors', ''),
                            'code': new_data.get('code', ''),
                            'year': str(new_data.get('year', '') or ''),
                            'rating': float(new_data.get('rating', 0) or 0),
                            'tags': json.dumps(new_data.get('tags', []), ensure_ascii=False) if isinstance(new_data.get('tags'), list) else new_data.get('tags', '[]'),
                            'idx': None,
                            'scraped': int(new_data.get('scraped', 0) or 0),
                            'bitrate': int(probed.get('bitrate', 0) or 0) if isinstance(probed.get('bitrate'), (int, float)) else 0,
                            'duration': int(float(probed.get('duration') or 0)) if isinstance(probed.get('duration'), (int, float)) else 0,
                            'codec': probed.get('vcodec', new_data.get('vcodec', '')),
                            'poster_url': new_data.get('poster', ''),
                            'thumbnail_url': '',
                            'subtitle_url': '',
                            'subtitle_available': 0,
                            'dynamic': new_data.get('dynamic', ''),
                            'dynamics': json.dumps(new_data.get('dynamics', []), ensure_ascii=False) if isinstance(new_data.get('dynamics'), list) else new_data.get('dynamics', '[]'),
                            'actor_images': json.dumps(new_data.get('actor_images', []), ensure_ascii=False) if isinstance(new_data.get('actor_images'), list) else new_data.get('actor_images', '[]'),
                            'type_specific_meta': json.dumps({
                                'fps': probed.get('fps'),
                                'vcodec': probed.get('vcodec'),
                                'acodec': probed.get('acodec'),
                                'duration': probed.get('duration'),
                                'resolution': probed.get('resolution'),
                                'bitrate': probed.get('bitrate'),
                            }, ensure_ascii=False) if probed else None,
                        }
                        ui.batch_upsert_unified(owner, 'video', [unified_record])
                        _log.info(f"转码后新视频已双写到 unified_inventory: {new_rel}")
                    except Exception as e:
                        _log.warning(f"转码后双写 unified_inventory 失败: {e}")
                    # ========== 双写结束 ==========
                    
                except Exception as e:
                    _log.error(f"保存用户 {owner} 刮削索引失败: {e}")

            # === 兼容层：迁移 data/meta/<basename>.json 独立元数据文件 ===
            # 刮削/动态预览扩展元数据仍写 data/meta/<basename(vid_id)>.json；
            # 转码后文件名/格式改变，需把旧 meta json 迁移到新名字并更新内部 id/name。
            # 仅对第一个归属用户执行一次（data/meta 为跨用户兼容遗留，basename 已脱敏）。
            try:
                old_meta_name = os.path.basename(old_rel)
                new_meta_name = os.path.basename(new_rel)
                old_meta_path = os.path.join(META_DIR, f'{old_meta_name}.json')
                new_meta_path = os.path.join(META_DIR, f'{new_meta_name}.json')

                if os.path.exists(old_meta_path):
                    with open(old_meta_path, 'r', encoding='utf-8') as f:
                        meta_data = json.load(f)
                    meta_data['id'] = (prefix or '') + new_rel
                    meta_data['name'] = new_meta_name
                    probed = self._get_video_info_probed(job.output_path)
                    if probed:
                        for k_field in ['format', 'size', 'resolution', 'bitrate', 'duration', 'vcodec']:
                            if probed.get(k_field):
                                meta_data[k_field] = probed[k_field]
                        if probed.get('fps'):
                            meta_data['fps'] = probed['fps'] + ' fps'
                    meta_data['updated_at'] = time.time()

                    if os.path.exists(new_meta_path) and os.path.abspath(old_meta_path) != os.path.abspath(new_meta_path):
                        try:
                            os.remove(new_meta_path)
                        except Exception:
                            pass
                    with open(new_meta_path, 'w', encoding='utf-8') as f:
                        json.dump(meta_data, f, ensure_ascii=False, indent=2)
                    if os.path.abspath(old_meta_path) != os.path.abspath(new_meta_path):
                        try:
                            os.remove(old_meta_path)
                        except Exception:
                            pass
                    _log.info(f"meta.json 已迁移: {old_meta_name}.json -> {new_meta_name}.json")
                else:
                    _log.info(f"无 meta.json 需迁移: {old_meta_path} 不存在")
            except Exception as e:
                _log.warning(f"迁移 data/meta/<basename>.json 失败: {e}")
