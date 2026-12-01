"""保存/删除路由：保存视频信息/删除/重置/从元数据恢复/检查存在/批量删除。

FR-8 合规：routes 层禁 subprocess/ffmpeg/ffprobe/sqlite3。
strm 文件写入属于业务元数据同步（非二进制资产生成），保留在 routes 层。
"""
from src.base.paths import JOIN_USER_DATA_DIR, sanitize_metadata_base
from src.core.file.tree_search import search_tree
import os
import time
import shutil
import logging
from urllib.parse import quote

from flask import request, session, jsonify, current_app

from src.control.security.decorators import require_login
from src.control.security.csrf import validate_csrf
from src.core.file.poster_searcher import (
    PosterSearcher, _to_simplified, FaacdSearcher, BingImageSearcher,
)
from src.core.file.file_manager import FileManager

from backend.api.guaxiao.routes.status import guaxiao_bp
from backend.api.guaxiao.services.config import _get_guaxiao_config, _save_guaxiao_config
from backend.core.core.guaxiao import store as _gstore
from backend.api.guaxiao.services import deleter as _deleter
from backend.api.guaxiao.services.scanner import _get_video_info_extractor
from backend.api.guaxiao.services.poster import DEFAULT_POSTER_SITES, _download_image
from backend.api.guaxiao.services.translator import _detect_lang
from backend.api.guaxiao.services.metadata import _write_text_file
from backend.api.guaxiao.routes._helpers import (
    _find_video_path, _get_translator,
)

logger = logging.getLogger('guaxiao')


@guaxiao_bp.route('/api/guaxiao/save', methods=['POST'])
@validate_csrf
@require_login
def save_video_info():
    data = request.get_json() or {}
    vid_id = data.get('id', '')
    if not vid_id:
        return jsonify({'success': False, 'error': '视频ID不能为空'})

    guaxiao = _get_guaxiao_config()
    videos = guaxiao.get('videos', {})

    current_index = data.get('index', '')
    if not current_index:
        max_index = 0
        for v in videos.values():
            try:
                idx = int(v.get('index', 0) or 0)
                if idx > max_index:
                    max_index = idx
            except (ValueError, TypeError):
                continue
        current_index = str(max_index + 1)

    # 主演图片：支持两种格式
    # 新格式：[{name, images: [url1, url2, ...], selected: 0}]
    # 旧格式：[{name, image}]
    actor_images = data.get('actor_images', [])
    if not isinstance(actor_images, list):
        actor_images = []
    cleaned_actor_images = []
    for item in actor_images:
        if not isinstance(item, dict):
            continue
        name = (item.get('name') or '').strip()
        if not name:
            continue

        images = item.get('images', [])
        selected = item.get('selected', 0)

        if isinstance(images, list) and images:
            if 0 <= selected < len(images):
                image = images[selected]
            else:
                image = images[0]
        else:
            image = (item.get('image') or '').strip()

        cleaned_actor_images.append({'name': name, 'image': image})

    # 标签：字符串数组
    tags = data.get('tags', [])
    if isinstance(tags, str):
        tags = [t.strip() for t in tags.replace('，', ',').split(',') if t.strip()]
    elif not isinstance(tags, list):
        tags = []
    else:
        tags = [str(t).strip() for t in tags if str(t).strip()]

    title = data.get('title', '').strip() or '未知'
    description = data.get('description', '').strip() or '未知'
    tags_str = ', '.join(tags)

    # 繁转简处理：在翻译之前先将繁体中文转换为简体中文
    title = _to_simplified(title)
    description = _to_simplified(description)
    tags_str = _to_simplified(tags_str)

    # 处理翻译标记：自动检测源语言，翻译为中文
    translate_flags = data.get('translate_flags', {})
    prompt_names = data.get('prompt_names', {}) or {}
    translator = _get_translator()
    translate_skipped = False
    translate_reason = ''
    logger.info(f'save_video_info: translate_flags={translate_flags}, '
                f'prompt_names={prompt_names}, is_available={translator.is_available()}')

    has_translate_request = any(translate_flags.get(k) for k in ('title', 'description', 'tags'))

    if has_translate_request and not translator.is_available():
        translate_skipped = True
        translate_reason = '翻译API未启用，请到后台管理中开启翻译服务'
        logger.info(f'save_video_info: translator not available, skipping translation')
    elif translator.is_available():
        def _kw(field):
            pn = (prompt_names.get(field) or '').strip()
            return {'prompt_name': pn} if pn else {}

        if translate_flags.get('title') and title != '未知':
            src_lang = _detect_lang(title)
            logger.info(f'save_video_info: translating title (lang={src_lang}): {title[:50]}...')
            try:
                translated = translator.translate_text(title, src_lang, 'zh',
                                                       category='scrape_title', **_kw('title'))
                if translated and translated != title:
                    title = translated
                    logger.info(f'save_video_info: title translated to: {title[:50]}...')
            except Exception as e:
                logger.error(f'save_video_info: title translation failed: {e}')

        if translate_flags.get('description') and description != '未知':
            src_lang = _detect_lang(description)
            logger.info(f'save_video_info: translating description (lang={src_lang}): {description[:50]}...')
            try:
                translated = translator.translate_text(description, src_lang, 'zh',
                                                       category='scrape_description', **_kw('description'))
                if translated and translated != description:
                    description = translated
                    logger.info(f'save_video_info: description translated to: {description[:50]}...')
            except Exception as e:
                logger.error(f'save_video_info: description translation failed: {e}')

        if translate_flags.get('tags') and tags_str:
            src_lang = _detect_lang(tags_str)
            logger.info(f'save_video_info: translating tags (lang={src_lang}): {tags_str[:50]}...')
            try:
                translated = translator.translate_text(tags_str, src_lang, 'zh',
                                                       category='scrape_tags', **_kw('tags'))
                if translated:
                    tags = [t.strip() for t in translated.replace('，', ',').split(',') if t.strip()]
                    logger.info(f'save_video_info: tags translated to: {tags}')
            except Exception as e:
                logger.error(f'save_video_info: tags translation failed: {e}')

    # 爬取主演图片（从 njavtv 和 Bing图片搜索）
    guaxiao = _get_guaxiao_config()
    enabled_sites = guaxiao.get('poster_sites', DEFAULT_POSTER_SITES)

    faacd_enabled = 'faacd' in enabled_sites
    bing_enabled = 'bing_image' in enabled_sites

    faacd_searcher = FaacdSearcher() if faacd_enabled else None
    baidu_searcher = BingImageSearcher() if bing_enabled else None

    for i, ai in enumerate(cleaned_actor_images):
        ai_name = ai.get('name', '').strip()
        ai_image = ai.get('image', '').strip()
        if ai_name and not ai_image:
            logger.info(f'save_video_info: searching actor image for {ai_name}')
            try:
                all_images = []

                if faacd_searcher:
                    faacd_images = faacd_searcher.search_actor_images(ai_name)
                    all_images.extend(faacd_images)

                if baidu_searcher:
                    baidu_images = baidu_searcher.search_actor_images(ai_name)
                    all_images.extend(baidu_images)

                all_images = list(set(all_images))

                if all_images:
                    cleaned_actor_images[i]['image'] = all_images[0]
                    logger.info(f'save_video_info: found actor image for {ai_name}: {all_images[0][:50]}...')
            except Exception as e:
                logger.error(f'save_video_info: failed to search actor image for {ai_name}: {e}')

    # 构建视频数据
    video_data = {
        'id': vid_id,
        'code': data.get('code', '').strip() or '未知',
        'name': data.get('name', '').strip() or '未知',
        'title': title,
        'poster': data.get('poster', ''),
        'author': data.get('author', '').strip() or '未知',
        'actors': data.get('actors', '').strip() or '未知',
        'actor_images': cleaned_actor_images,
        'tags': tags,
        'description': description,
        'duration': data.get('duration', ''),
        'size': data.get('size', ''),
        'fps': data.get('fps', ''),
        'format': data.get('format', ''),
        'resolution': data.get('resolution', ''),
        'bitrate': data.get('bitrate', ''),
        # 年份/时间（YYYY.M.D）：工作台可直接编辑。
        # 自动识别不在这里兜底 —— 打开工作台时后端已把识别结果显示在输入框里
        # （见 video.py 的 _refresh_technical_fields），用户清空即代表"确实未知"，
        # 此处再把空写回识别值会覆盖用户的显式意图。
        'year': (data.get('year') or '').strip() or '未知',
        'index': str(current_index),
        'scraped': True,
        'updated_at': time.time()
    }

    # 键归一化：历史遗留的裸键（单根目录时期写入）与当前带 @<idx>/ 前缀的清单不一致，
    # 统一按清单规范键写入，避免再次出现"刮削保存了但视频页对不上"的键形态分裂。
    try:
        canonical_id = _gstore.canonical_video_key(session.get('username', ''), vid_id)
    except Exception:
        canonical_id = vid_id
    if canonical_id != vid_id and vid_id in videos:
        del videos[vid_id]
    videos[canonical_id] = video_data
    guaxiao['videos'] = videos

    # 生成 strm 文件和下载图片
    video_filename = video_data['name']
    video_base_name = os.path.splitext(video_filename)[0]
    username = session.get('username', 'user')
    safe_base = sanitize_metadata_base(video_base_name)
    metadata_dir = os.path.join(JOIN_USER_DATA_DIR, username, 'video_Metadata', safe_base)
    try:
        os.makedirs(metadata_dir, exist_ok=True)
    except OSError as e:
        logger.error(f'save_video_info: 创建元数据目录失败 {metadata_dir}: {e}')
        if _save_guaxiao_config(guaxiao):
            return jsonify({'success': True,
                            'message': '保存成功（元数据目录创建失败，图片未下载）',
                            'index': current_index})
        return jsonify({'success': False, 'error': f'保存失败：无法创建元数据目录 {e}'})

    # 生成 strm 文件
    video_path = _find_video_path(vid_id)
    if video_path:
        try:
            strm_path = os.path.join(metadata_dir, f'{safe_base}.strm')
            _write_text_file(strm_path, f'pycloud://play?url={quote(vid_id)}')
        except OSError as e:
            logger.error(f'save_video_info: 写入strm文件失败: {e}')

    # 下载海报并更新为本地路径
    poster_url = video_data.get('poster', '')
    if poster_url and poster_url.startswith('http'):
        poster_ext = os.path.splitext(poster_url)[1] or '.jpg'
        poster_save_path = os.path.join(metadata_dir, f'{safe_base}_poster{poster_ext}')
        if _download_image(poster_url, poster_save_path):
            video_data['poster'] = f'/api/guaxiao/poster/{quote(vid_id)}'
            logger.info(f'save_video_info: poster saved locally, url updated to {video_data["poster"]}')
    else:
        # 处理本地截帧海报：从缓存目录复制到 video_Metadata
        try:
            extractor = _get_video_info_extractor()
            cache_poster_path = extractor.get_poster_path(video_path)
            metadata_poster_path = os.path.join(metadata_dir, f'{safe_base}_poster.jpg')
            if os.path.exists(cache_poster_path) and not os.path.exists(metadata_poster_path):
                shutil.copy2(cache_poster_path, metadata_poster_path)
                logger.info(f'save_video_info: copied cache poster to metadata_dir={metadata_poster_path}')
                video_data['poster'] = f'/api/guaxiao/poster/{quote(vid_id)}'
        except Exception as e:
            logger.error(f'save_video_info: failed to copy cache poster: {e}')

    # 下载主演图片并更新为本地路径
    for i, ai in enumerate(cleaned_actor_images):
        ai_url = ai.get('image', '')
        if ai_url and ai_url.startswith('http'):
            ai_ext = os.path.splitext(ai_url)[1] or '.jpg'
            ai_name = sanitize_metadata_base(ai.get('name', str(i)))
            ai_save_path = os.path.join(metadata_dir, f'{safe_base}_Starring_{ai_name}{ai_ext}')
            if _download_image(ai_url, ai_save_path):
                cleaned_actor_images[i]['image'] = f'/api/guaxiao/actor_image/{quote(vid_id)}/{quote(ai_name)}'
                logger.info(f'save_video_info: actor image saved locally for {ai_name}')

    if _save_guaxiao_config(guaxiao):
        # SQLite 唯一事实源：不再自动导出 *_metadata.json（备份改为用户显式导出）。
        # 按行刷新 video_files 投影字段，保证视频页即时显示最新元数据（无需全量重扫）。
        try:
            _gstore.refresh_inventory_record(session.get('username', ''), vid_id, video_data)
        except Exception as e:
            logger.warning(f'刷新视频索引元数据失败: {e}')
        result = {'success': True, 'message': '保存成功', 'index': current_index}
        if translate_skipped:
            result['translate_skipped'] = True
            result['translate_reason'] = translate_reason
        return jsonify(result)
    return jsonify({'success': False, 'error': '保存失败'})


@guaxiao_bp.route('/api/guaxiao/delete/<path:vid_id>', methods=['POST'])
@validate_csrf
@require_login
def delete_video_info(vid_id):
    from urllib.parse import unquote
    vid_id = unquote(vid_id)
    try:
        _gstore.delete_video_record(session.get('username', ''), vid_id)
    except Exception as e:
        logger.warning(f'删除视频刮削记录失败: {e}')
    return jsonify({'success': True})


@guaxiao_bp.route('/api/guaxiao/rescrape_all', methods=['POST'])
@validate_csrf
@require_login
def rescrape_all_videos():
    """清空所有已刮削视频数据，使其重新变为未刮削状态"""
    guaxiao = _get_guaxiao_config()
    count = len(guaxiao.get('videos', {}))
    guaxiao['videos'] = {}
    if _save_guaxiao_config(guaxiao):
        # 整库重置：同步清空全部 video_files 行的刮削投影，避免列表残留旧标题
        try:
            _gstore.reset_inventory_scraped(session.get('username', ''))
        except Exception as e:
            logger.warning(f'重置后清理视频索引投影失败: {e}')
        return jsonify({'success': True, 'message': f'已重置 {count} 条刮削数据'})
    return jsonify({'success': False, 'error': '重置失败'})


@guaxiao_bp.route('/api/guaxiao/recover_from_metadata', methods=['POST'])
@validate_csrf
@require_login
def recover_from_metadata():
    """从 video_Metadata 目录下的 *_metadata.json 备份恢复刮削记录（写入该用户 SQLite）"""
    import json
    username = session.get('username', 'user')
    metadata_root = os.path.join(JOIN_USER_DATA_DIR, username, 'video_Metadata')
    if not os.path.isdir(metadata_root):
        return jsonify({'success': False, 'error': 'video_Metadata 目录不存在'})

    guaxiao = _get_guaxiao_config()
    videos = guaxiao.setdefault('videos', {})

    existing_count = len(videos)
    restored_count = 0
    updated_count = 0
    skipped_count = 0
    failed_count = 0

    # 遍历统一委托 tree_search（收集 *_metadata.json 再逐文件恢复）
    items = search_tree([(metadata_root, '')], '', timeout=60.0, max_results=10 ** 9)
    for it in items:
        fname = it['name']
        if not fname.endswith('_metadata.json'):
            continue
        meta_path = os.path.join(metadata_root, it['path'].replace('/', os.sep))
        try:
            with open(meta_path, 'r', encoding='utf-8') as f:
                meta = json.load(f)
        except Exception as e:
            logger.warning(f'recover_from_metadata: 读取失败 {meta_path}: {e}')
            failed_count += 1
            continue

        if not isinstance(meta, dict):
            skipped_count += 1
            continue

        vid_id = meta.get('id')
        name = meta.get('name', '')
        if not vid_id or not name:
            skipped_count += 1
            continue
        # 恢复通道同样按键规范形态写入，避免把历史裸键带回来
        try:
            vid_id = _gstore.canonical_video_key(session.get('username', ''), vid_id)
        except Exception:
            pass

        if vid_id in videos:
            existing = videos[vid_id]
            existing_updated = existing.get('updated_at') or 0
            meta_updated = meta.get('updated_at') or 0
            if meta_updated > existing_updated:
                videos[vid_id] = meta
                updated_count += 1
            else:
                skipped_count += 1
        else:
            videos[vid_id] = meta
            restored_count += 1

    # 重新计算 next_index
    max_idx = 0
    for v in videos.values():
        try:
            idx = int(v.get('index', 0) or 0)
            if idx > max_idx:
                max_idx = idx
        except (ValueError, TypeError):
            continue
    guaxiao['next_index'] = max_idx + 1

    if _save_guaxiao_config(guaxiao):
        return jsonify({
            'success': True,
            'message': f'恢复完成：原有 {existing_count} 条，新增 {restored_count} 条，'
                       f'更新 {updated_count} 条，跳过 {skipped_count} 条',
            'existing': existing_count,
            'restored': restored_count,
            'updated': updated_count,
            'skipped': skipped_count,
            'failed': failed_count,
            'total': len(videos)
        })
    return jsonify({'success': False, 'error': '保存失败'})


@guaxiao_bp.route('/api/guaxiao/check_exist', methods=['POST'])
@validate_csrf
@require_login
def check_videos_exist():
    """检查已刮削视频列表中的视频文件是否真实存在，返回不存在的视频列表"""
    guaxiao = _get_guaxiao_config()
    videos = guaxiao.get('videos', {})
    if not videos:
        return jsonify({'success': True, 'missing': [], 'count': 0})

    missing = []
    for vid_id, info in videos.items():
        real_path = _find_video_path(vid_id)
        if not real_path or not os.path.isfile(real_path):
            missing.append({
                'id': vid_id,
                'name': info.get('name', ''),
                'title': info.get('title', ''),
            })

    return jsonify({
        'success': True,
        'missing': missing,
        'count': len(missing),
        'total': len(videos),
    })


def _resolve_deletable_entries(vid_ids):
    """把 vid_id 解析成可删除条目（含经校验的物理路径）。

    三重校验后才给出 real_path：
    1. FileManager.resolve_path 落在用户授权根内；
    2. UserManager.check_path_allowed 二次确认；
    3. 存储根在线（离线时不给 real_path，避免误判为"文件不存在"）。

    name 取「真实文件名」：优先刮削记录的 name，其次物理文件 basename，
    最后才退回 vid_id。元数据目录名由「原名」派生，若这里退化成 rel_path 的
    stem（可能只是短名或带目录段），历史长名目录就探测不到、删不干净。
    """
    um = current_app.config.get('USER_MANAGER')
    username = session.get('username', 'user')
    user = um.get_user_info(username) if um else None
    guaxiao = _get_guaxiao_config()
    videos = guaxiao.get('videos', {}) or {}
    # 兜底真名表：统一库存（视频页数据源）里每个 rel_path 的 name 即真实文件名。
    # 刮削记录已删/未刮削时 guaxiao 里没有 name，若退化成 rel_path 的 stem
    # （可能只是短名或目录段），历史长名元数据目录就探测不到。
    inv_names = {}
    try:
        inv = _gstore.load_all_unified(username) or {}
        for k, v in (inv.get('videos') or {}).items():
            nm = (v or {}).get('name')
            if nm:
                inv_names[k] = nm
                inv_names[_gstore.canonical_video_key(username, k)] = nm
    except Exception as e:
        logger.warning(f'读取统一库存真名失败（将退回 vid_id）: {e}')
    entries, unresolved = [], []
    for vid_id in vid_ids:
        info = (videos.get(vid_id)
                or videos.get(_gstore.canonical_video_key(username, vid_id))
                or {})
        real_path = None
        if user is not None and FileManager.root_accessible(user, vid_id):
            cand = _find_video_path(vid_id)
            if cand and os.path.isfile(cand):
                try:
                    if um is None or um.check_path_allowed(username, cand):
                        real_path = cand
                except Exception as e:
                    logger.warning(f'路径授权校验失败 {vid_id}: {e}')
        name = (info.get('name')
                or (os.path.basename(real_path) if real_path else '')
                or inv_names.get(vid_id)
                or inv_names.get(_gstore.canonical_video_key(username, vid_id))
                or os.path.basename(str(vid_id).replace('\\', '/')))
        if real_path is None:
            unresolved.append(vid_id)
        entries.append({'vid_id': vid_id, 'rel_path': vid_id,
                        'name': name, 'real_path': real_path})
    return entries, unresolved


@guaxiao_bp.route('/api/guaxiao/delete_preview', methods=['POST'])
@validate_csrf
@require_login
def preview_delete_videos():
    """删除前预览：列出将删除的原视频文件 + 元数据目录 + 释放空间（只读）。

    供前端二次确认弹窗展示明细，避免用户「看不见就删」。
    """
    data = request.get_json(silent=True) or {}
    vid_ids = data.get('vid_ids') or []
    if not vid_ids:
        return jsonify({'success': False, 'error': '未指定要删除的视频'})
    username = session.get('username', 'user')
    entries, unresolved = _resolve_deletable_entries(vid_ids)
    items, total_bytes, file_count, dir_count = [], 0, 0, 0
    for ent in entries:
        pv = _deleter.preview_delete(
            username, ent['rel_path'], ent['name'], ent['real_path'])
        items.append({
            'vid_id': ent['vid_id'], 'name': ent['name'],
            'file': pv['file'], 'dirs': pv['dirs'],
            'total_bytes': pv['total_bytes'],
            'file_found': bool(pv['file']),
        })
        total_bytes += pv['total_bytes']
        if pv['file']:
            file_count += 1
        dir_count += len(pv['dirs'])
    return jsonify({
        'success': True, 'items': items,
        'count': len(items), 'file_count': file_count,
        'dir_count': dir_count, 'total_bytes': total_bytes,
        'unresolved': unresolved,
    })


@guaxiao_bp.route('/api/guaxiao/batch_delete', methods=['POST'])
@validate_csrf
@require_login
def batch_delete_videos():
    """批量删除视频：原文件 + 元数据目录 + 刮削记录 + 视频页移除。

    请求体：
      - vid_ids: [str]     必填，视频 ID（rel_path 形态）
      - delete_files: bool 默认 False，True 时同时删除原视频文件（移入回收站）
      - return_details: bool 默认 True，返回逐项明细

    安全策略：原文件删除全程经 TrashManager（可恢复）；存储根离线时跳过原文件，
    只清元数据，并在响应中回报 files_skipped 供前端提示。
    """
    data = request.get_json(silent=True) or {}
    vid_ids = data.get('vid_ids') or []
    delete_files = bool(data.get('delete_files'))
    if not vid_ids:
        return jsonify({'success': False, 'error': '未指定要删除的视频'})

    username = session.get('username', 'user')
    trash_mgr = current_app.config.get('TRASH_MANAGER')
    entries, unresolved = _resolve_deletable_entries(vid_ids)

    # 1) 磁盘资产：原文件（回收站）+ 元数据目录（候选全扫）
    assets = _deleter.delete_video_assets(
        username, entries, trash_manager=trash_mgr, delete_files=delete_files)
    if unresolved and delete_files:
        for vid in unresolved:
            assets['files_skipped'].append(
                {'path': vid, 'reason': '存储根不可访问或未解析到物理文件'})

    # 2) 刮削记录 + 视频页移除（SQLite 唯一事实源）
    removed = 0
    for vid_id in vid_ids:
        try:
            if _gstore.delete_video_record(username, vid_id):
                removed += 1
            _gstore.delete_video_file(username, vid_id)
        except Exception as e:
            logger.warning(f'批量删除后清理索引失败 {vid_id}: {e}')

    msg = f'已删除 {removed} 条视频记录'
    if delete_files:
        msg += f'，删除原文件 {len(assets["files_deleted"])} 个'
    msg += f'，清理元数据目录 {len(assets["dirs_deleted"])} 个'
    msg += f'，释放 {_fmt_size(assets["freed_bytes"])}'
    if assets['errors']:
        msg += f'（{len(assets["errors"])} 项失败）'

    return jsonify({
        'success': True,
        'deleted': removed,
        'files_deleted': assets['files_deleted'],
        'files_skipped': assets['files_skipped'],
        'dirs_deleted': assets['dirs_deleted'],
        'freed_bytes': assets['freed_bytes'],
        'errors': assets['errors'],
        'message': msg,
    })


def _fmt_size(n):
    """人类可读大小（用于响应文案）。"""
    n = float(n or 0)
    for unit in ('B', 'KB', 'MB', 'GB', 'TB'):
        if n < 1024 or unit == 'TB':
            return f'{n:.0f} {unit}' if unit == 'B' else f'{n:.1f} {unit}'
        n /= 1024
    return f'{n:.1f} TB'
