"""批量刮削路由：自动刮削 + 批量刮削。

FR-8 合规：routes 层禁 subprocess/ffmpeg/ffprobe/sqlite3。
"""
import logging

from flask import request, jsonify

from src.control.security.decorators import require_login
from src.control.security.csrf import validate_csrf
from src.core.file.poster_searcher import (
    PosterSearcher, FaacdSearcher, BingImageSearcher,
)

from backend.api.guaxiao.routes.status import guaxiao_bp
from backend.api.guaxiao.services.config import (
    _get_guaxiao_config, _build_scraped_id_set, _is_scraped,
)
from backend.api.guaxiao.services.poster import DEFAULT_POSTER_SITES
from backend.api.guaxiao.services.name import _extract_code_from_filename
from backend.core.core.guaxiao.smart_scraper import (
    smart_scrape_items, extract_code_from_filename,
)
from backend.api.guaxiao.services.translator import _detect_lang
from backend.api.guaxiao.routes._helpers import (
    _get_all_videos_for_user, _get_translator,
    _build_video_data, _save_manual_video,
)

logger = logging.getLogger('guaxiao')


@guaxiao_bp.route('/api/guaxiao/autoscrape', methods=['POST'])
@validate_csrf
@require_login
def autoscrape_video():
    """联网自动刮削：根据媒体编号搜索并获取完整视频元数据，返回多源聚合"""
    data = request.get_json() or {}
    keyword = data.get('keyword', '').strip()
    if not keyword:
        return jsonify({'success': False, 'error': '关键词不能为空'})

    logger.info(f'autoscrape_video: keyword={keyword!r}')

    guaxiao = _get_guaxiao_config()
    enabled_sites = guaxiao.get('poster_sites', DEFAULT_POSTER_SITES)

    try:
        searcher = PosterSearcher(
            enabled_sites=enabled_sites,
            custom_sites_config=guaxiao.get('custom_sites', [])
        )
        results = searcher.search(keyword)

        if not results:
            return jsonify({'success': False, 'error': '未找到相关视频信息'})

        # 选择最佳结果
        best_result = None
        for r in results:
            if r.get('source') == 'njavtv' and r.get('poster'):
                best_result = r
                break
        if not best_result:
            best_result = results[0]

        actors = best_result.get('actors', [])
        actor_images = []

        faacd_enabled = 'faacd' in enabled_sites
        bing_enabled = 'bing_image' in enabled_sites

        faacd_searcher = FaacdSearcher() if faacd_enabled else None
        baidu_searcher = BingImageSearcher() if bing_enabled else None

        for actor_name in actors:
            all_images = []

            njavtv_images = best_result.get('actor_images', [])
            for ai in njavtv_images:
                if ai.get('name') == actor_name and ai.get('image'):
                    all_images.append(ai['image'])

            if faacd_searcher:
                faacd_images = faacd_searcher.search_actor_images(actor_name)
                all_images.extend(faacd_images)

            if baidu_searcher:
                baidu_images = baidu_searcher.search_actor_images(actor_name)
                all_images.extend(baidu_images)

            all_images = list(set(all_images))[:10]

            actor_images.append({
                'name': actor_name,
                'images': all_images,
                'selected': 0 if all_images else -1
            })

        # 构建多源字段数据
        field_sources = {}
        for field in ['title', 'code', 'poster', 'actors', 'tags', 'description',
                      'publisher', 'director', 'release_date', 'duration']:
            field_sources[field] = []
            for r in results:
                val = r.get(field)
                if val is not None and val != '' and val != []:
                    if field in ['actors', 'tags']:
                        if isinstance(val, list) and val:
                            field_sources[field].append({
                                'source': r.get('source', ''),
                                'value': val
                            })
                    else:
                        field_sources[field].append({
                            'source': r.get('source', ''),
                            'value': val
                        })

        scraped_data = {
            'code': best_result.get('code', '').strip() or '未知',
            'title': best_result.get('title', '').strip() or '未知',
            'poster': best_result.get('poster', ''),
            'actors': ', '.join(actors) or '未知',
            'actor_images': actor_images,
            'tags': best_result.get('tags', []),
            'author': best_result.get('publisher', '').strip() or best_result.get('director', '').strip() or '未知',
            'description': best_result.get('description', '').strip() or best_result.get('title', '').strip() or '未知',
            'duration': best_result.get('duration', ''),
            'release_date': best_result.get('release_date', ''),
            'source': best_result.get('source', ''),
        }

        return jsonify({
            'success': True,
            'data': scraped_data,
            'field_sources': field_sources,
            'all_results': results,
            'count': len(results)
        })
    except Exception as e:
        logger.error(f'autoscrape_video 出错: {e}')
        return jsonify({'success': False, 'error': f'自动刮削失败: {e}'})


def _smart_batch_scrape(vid_id, limit):
    """智能刮削分支：AI 解析文件名（不含路径等物理元数据）→ 写入待手工处理 + 落库。"""
    translator = _get_translator()
    if not translator.is_llm_available():
        return jsonify({
            'success': False,
            'error': '智能刮削需要 AI 服务：请在「AI 设置」中启用翻译 API 并选择 LLM 型 Provider'
        })

    guaxiao = _get_guaxiao_config()
    all_videos = _get_all_videos_for_user()

    if vid_id:
        tasks = [v for v in all_videos if v['id'] == vid_id]
        if not tasks:
            return jsonify({'success': False, 'error': '视频不存在'})
        remaining = 0
    else:
        scraped_id_set = _build_scraped_id_set(guaxiao)
        unscraped = [v for v in sorted(all_videos, key=lambda x: x['name'].lower())
                     if not _is_scraped(v['id'], scraped_id_set)]
        if not unscraped:
            return jsonify({'success': False, 'error': '没有未刮削的视频'})
        tasks = unscraped[:limit]
        remaining = len(unscraped) - len(tasks)

    items = [{'id': v['id'], 'name': v['name']} for v in tasks]
    logger.info(f'smart_scrape: 解析 {len(items)} 个文件名, remaining={remaining}')
    smart_results = smart_scrape_items(items, translator)

    results = []
    for r in smart_results:
        sid, sname, meta = r['id'], r['name'], r.get('meta') or {}
        if r.get('ok') and meta:
            try:
                _build_video_data(
                    sid, sname,
                    code=meta.get('code') or extract_code_from_filename(sname) or '',
                    title=meta.get('title', ''),
                    poster='',
                    author=meta.get('studio', ''),
                    actors=', '.join(meta.get('actors') or []),
                    actor_images=[],
                    tags=meta.get('tags') or [],
                    description=meta.get('description', ''),
                    manual=True,
                    reason='智能刮削（AI解析），待人工确认'
                )
                results.append({
                    'id': sid, 'name': sname,
                    'success': True, 'manual': True,
                    'message': f'智能刮削完成（{r["source"]}），待人工确认'
                })
            except Exception as e:
                logger.error(f'smart_scrape: {sname} 写库失败: {e}')
                try:
                    _save_manual_video(guaxiao, sid, sname, f'智能刮削写库失败: {e}')
                except Exception as save_err:
                    logger.error(f'smart_scrape: 保存待手工记录也失败 {sname}: {save_err}')
                results.append({
                    'id': sid, 'name': sname,
                    'success': False, 'manual': True,
                    'message': f'智能刮削写库失败: {e}'
                })
        elif r.get('source') == 'error':
            # AI 请求/解析异常：不写库，保留未刮削状态以便重试，避免污染待手工处理区
            results.append({
                'id': sid, 'name': sname,
                'success': False, 'manual': False,
                'message': 'AI 请求失败，未写入（可稍后重试）'
            })
        else:
            _save_manual_video(guaxiao, sid, sname, 'AI 未能解析，待手工处理')
            results.append({
                'id': sid, 'name': sname,
                'success': False, 'manual': True,
                'message': 'AI 未能解析，已写入待手工处理'
            })

    return jsonify({
        'success': True, 'smart': True,
        'results': results,
        'processed': len(results),
        'success_count': sum(1 for r in results if r['success']),
        'remaining': remaining
    })


@guaxiao_bp.route('/api/guaxiao/batch_scrape', methods=['POST'])
@validate_csrf
@require_login
def batch_scrape():
    data = request.get_json() or {}
    max_tasks = min(data.get('max_tasks', 3), 10)
    vid_id = data.get('vid_id', '')

    # 新增统一开关
    online_match = data.get('online_match', True)
    translate_non_chinese = data.get('translate_non_chinese', True)
    # 兼容旧字段（旧前端可能仍传 translate_tags/translate_desc）
    translate_tags = data.get('translate_tags', True) and translate_non_chinese
    translate_desc = data.get('translate_desc', True) and translate_non_chinese

    # 智能刮削（纯 AI 解析），与联网匹配/翻译开关互斥
    if data.get('smart_scrape'):
        limit = max(1, min(int(data.get('limit', 20) or 20), 50))
        logger.info(f'batch_scrape(smart): limit={limit}, vid_id={vid_id!r}')
        return _smart_batch_scrape(vid_id, limit)

    logger.info(f'batch_scrape: max_tasks={max_tasks}, online_match={online_match}, '
                f'translate_non_chinese={translate_non_chinese}, vid_id={vid_id!r}')

    guaxiao = _get_guaxiao_config()
    enabled_sites = guaxiao.get('poster_sites', DEFAULT_POSTER_SITES)

    if vid_id:
        all_videos = _get_all_videos_for_user()
        tasks = [v for v in all_videos if v['id'] == vid_id]
        if not tasks:
            return jsonify({'success': False, 'error': '视频不存在'})
    else:
        all_videos = _get_all_videos_for_user()
        scraped_id_set = _build_scraped_id_set(guaxiao)

        unscraped = []
        for vid in sorted(all_videos, key=lambda x: x['name'].lower()):
            if not _is_scraped(vid['id'], scraped_id_set):
                unscraped.append(vid)

        if not unscraped:
            return jsonify({'success': False, 'error': '没有未刮削的视频'})

        tasks = unscraped[:max_tasks]
    results = []

    for vid in tasks:
        vid_id = vid['id']
        vid_name = vid['name']
        try:
            # ====== 不联网匹配：直接用默认值填充并写入待手工处理 ======
            if not online_match:
                _save_manual_video(guaxiao, vid_id, vid_name,
                                   reason='未启用联网匹配，待手工处理')
                results.append({
                    'id': vid_id, 'name': vid_name,
                    'success': False, 'manual': True,
                    'message': '未联网匹配，已写入待手工处理（默认值+截帧海报）'
                })
                logger.info(f'batch_scrape: {vid_name} 跳过联网，写入待手工处理')
                continue

            # ====== 联网匹配 ======
            keyword = _extract_code_from_filename(vid_name)

            searcher = PosterSearcher(
                enabled_sites=enabled_sites,
                custom_sites_config=guaxiao.get('custom_sites', [])
            )
            search_results = searcher.search(keyword)

            if not search_results:
                logger.info(f'batch_scrape: {vid_name} 未找到结果')
                _save_manual_video(guaxiao, vid_id, vid_name, '未找到匹配结果，待手工处理')
                results.append({
                    'id': vid_id, 'name': vid_name,
                    'success': False, 'manual': True,
                    'message': '未找到匹配结果，待手工处理（默认值+截帧海报）'
                })
                continue

            best_result = None
            for r in search_results:
                if r.get('source') == 'njavtv' and r.get('poster'):
                    best_result = r
                    break
            if not best_result:
                best_result = search_results[0]

            actors = best_result.get('actors', [])
            actor_images = []

            faacd_enabled = 'faacd' in enabled_sites
            bing_enabled = 'bing_image' in enabled_sites

            faacd_searcher = FaacdSearcher() if faacd_enabled else None
            baidu_searcher = BingImageSearcher() if bing_enabled else None

            for actor_name in actors:
                all_images = []
                njavtv_images = best_result.get('actor_images', [])
                for ai in njavtv_images:
                    if ai.get('name') == actor_name and ai.get('image'):
                        all_images.append(ai['image'])

                if faacd_searcher:
                    try:
                        faacd_images = faacd_searcher.search_actor_images(actor_name)
                        all_images.extend(faacd_images)
                    except Exception as e:
                        logger.error(f'batch_scrape: faacd images failed {actor_name}: {e}')

                if baidu_searcher:
                    try:
                        baidu_images = baidu_searcher.search_actor_images(actor_name)
                        all_images.extend(baidu_images)
                    except Exception as e:
                        logger.error(f'batch_scrape: bing images failed {actor_name}: {e}')

                # 去重保序，最多10张
                seen = set()
                unique_imgs = []
                for u in all_images:
                    if u and u not in seen:
                        seen.add(u)
                        unique_imgs.append(u)
                unique_imgs = unique_imgs[:10]

                actor_images.append({
                    'name': actor_name,
                    'images': unique_imgs,
                    'selected': 0 if unique_imgs else -1
                })

            tags = best_result.get('tags', []) or []
            description = best_result.get('description', '').strip() or ''

            # 自动翻译非中文（受 translate_non_chinese 统一控制）
            if translate_tags and tags:
                try:
                    translator = _get_translator()
                    tags_str = ', '.join(tags)
                    src_lang = _detect_lang(tags_str)
                    if src_lang != 'zh':
                        tags = translator.translate_list(tags, source_lang=src_lang,
                                                         target_lang='zh', category='scrape_tags')
                except Exception as e:
                    logger.error(f'batch_scrape: tags translation failed for {vid_name}: {e}')

            if translate_desc and description:
                try:
                    translator = _get_translator()
                    src_lang = _detect_lang(description)
                    if src_lang != 'zh':
                        description = translator.translate_text(
                            description, source_lang=src_lang, target_lang='zh',
                            category='scrape_description')
                except Exception as e:
                    logger.error(f'batch_scrape: description translation failed for {vid_name}: {e}')

            # 统一构建（自动填充元数据/序号/默认值/截帧海报）
            _build_video_data(
                vid_id, vid_name,
                code=best_result.get('code', ''),
                title=best_result.get('title', ''),
                poster=best_result.get('poster', ''),
                author=best_result.get('publisher', '') or best_result.get('director', ''),
                actors=', '.join(actors) if actors else '',
                actor_images=actor_images,
                tags=tags,
                description=description,
                manual=False
            )

            results.append({
                'id': vid_id, 'name': vid_name,
                'success': True, 'manual': False,
                'message': '刮削成功'
            })

            logger.info(f'batch_scrape: {vid_name} 刮削成功')

        except Exception as e:
            logger.error(f'batch_scrape: {vid_name} 刮削失败: {e}')
            try:
                _save_manual_video(guaxiao, vid_id, vid_name, f'刮削失败: {e}')
            except Exception as save_err:
                logger.error(f'batch_scrape: 保存待手工记录也失败 {vid_name}: {save_err}')
            results.append({
                'id': vid_id, 'name': vid_name,
                'success': False, 'manual': True,
                'message': f'刮削失败: {e}'
            })

    return jsonify({
        'success': True,
        'results': results,
        'total': len(results),
        'success_count': sum(1 for r in results if r['success']),
        'manual_count': sum(1 for r in results if r['manual'])
    })
