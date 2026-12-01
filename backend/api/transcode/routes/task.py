"""转码任务路由：任务 CRUD + 预估 + 统计。

定义唯一的 transcode_bp Blueprint 实例（url_prefix='/api/transcode'），config.py 共用此实例。
FR-8 合规：routes 层禁 subprocess/ffmpeg/ffprobe/sqlite3/open('w')（已下沉 services/transcode_service.py）。
"""
import os

from flask import Blueprint, request, jsonify, session, current_app

from src.control.security.decorators import require_login, require_permission
from src.core.file.file_manager import FileManager

from backend.api.transcode.services.transcode_service import (
    resolve_paths,
    probe_video_bitrate,
    gpu_status,
)

# ===== 唯一 transcode_bp 实例（config.py from .task import transcode_bp）=====
transcode_bp = Blueprint('transcode', __name__, url_prefix='/api/transcode')


def _get_manager():
    """获取转码管理器实例（依赖 current_app，留在 routes）。"""
    return current_app.config.get('TRANSCODE_MANAGER')


# ===== 任务接口 =====

@transcode_bp.route('/jobs', methods=['GET'])
@require_login
@require_permission('video')
def list_jobs():
    """获取转码任务列表"""
    mgr = _get_manager()
    if not mgr:
        return jsonify({'error': '转码服务未启用'}), 503

    status = request.args.get('status', '').strip()
    limit = int(request.args.get('limit', '100'))
    limit = max(1, min(500, limit))

    jobs = mgr.get_job_list(status_filter=status, limit=limit)
    return jsonify({
        'success': True,
        'jobs': jobs,
        'total': len(jobs),
    })


@transcode_bp.route('/jobs/<job_id>', methods=['GET'])
@require_login
@require_permission('video')
def get_job(job_id):
    """获取单个任务状态"""
    mgr = _get_manager()
    if not mgr:
        return jsonify({'error': '转码服务未启用'}), 503

    job = mgr.get_job_status(job_id)
    if not job:
        return jsonify({'error': '任务不存在'}), 404
    return jsonify({'success': True, 'job': job})


@transcode_bp.route('/jobs', methods=['POST'])
@require_login
@require_permission('video')
def create_job():
    """创建转码任务（单个或批量）"""
    mgr = _get_manager()
    if not mgr:
        return jsonify({'error': '转码服务未启用'}), 503

    um = current_app.config.get('USER_MANAGER')
    if not um:
        return jsonify({'error': '用户管理器未初始化'}), 500

    user = um.get_user_info(session['username'])

    data = request.get_json(silent=True) or {}
    paths = data.get('paths', [])
    if not paths:
        single = data.get('path', '')
        if single:
            paths = [single]

    if not paths:
        return jsonify({'error': '请选择视频文件'}), 400

    real_paths = resolve_paths(user, paths)
    if not real_paths:
        return jsonify({'error': '没有可转码的文件'}), 400

    default_params = {}
    for k in ['output_format', 'video_codec', 'audio_codec',
              'bitrate_mode', 'bitrate_value', 'slim_level',
              'delete_source', 'output_dir', 'temp_dir',
              'inherit_metadata']:
        if k in data:
            default_params[k] = data[k]

    items = data.get('items', [])
    item_params_map = {}
    if items and isinstance(items, list):
        for item in items:
            p = item.get('path', '') if isinstance(item, dict) else ''
            if not p:
                continue
            try:
                real_p = FileManager.resolve_path(user, p)
            except Exception:
                real_p = p
            item_params = {}
            for k in ['output_format', 'video_codec', 'audio_codec',
                      'bitrate_mode', 'bitrate_value', 'slim_level',
                      'delete_source', 'output_dir', 'temp_dir',
                      'inherit_metadata']:
                if k in item and item[k] is not None and item[k] != '':
                    item_params[k] = item[k]
            if item_params:
                item_params_map[p] = item_params
                if real_p and real_p != p:
                    item_params_map[real_p] = item_params

    final_params_list = []
    for rp in real_paths:
        params = dict(default_params)
        found_params = None
        if rp in item_params_map:
            found_params = item_params_map[rp]
        else:
            for p_key, p_val in item_params_map.items():
                try:
                    real_key = FileManager.resolve_path(user, p_key)
                    if real_key == rp:
                        found_params = p_val
                        break
                except Exception:
                    continue
        if found_params:
            params.update(found_params)
        final_params_list.append(params)

    max_queue = 60
    current_queued = len([j for j in mgr.jobs.values()
                          if j.status in ('queued', 'running')])
    if current_queued + len(real_paths) > max_queue:
        return jsonify({
            'error': f'队列已满（最多 {max_queue} 个任务），请等待完成后再添加'
        }), 400

    jobs = []
    for rp, params in zip(real_paths, final_params_list):
        job = mgr.create_job(rp, params)
        if job:
            jobs.append(job)

    return jsonify({
        'success': True,
        'jobs': [j.to_dict() for j in jobs],
        'created': len(jobs),
        'skipped': len(real_paths) - len(jobs),
    })


@transcode_bp.route('/jobs/<job_id>/cancel', methods=['POST'])
@require_login
@require_permission('video')
def cancel_job(job_id):
    """取消任务"""
    mgr = _get_manager()
    if not mgr:
        return jsonify({'error': '转码服务未启用'}), 503

    ok = mgr.cancel_job(job_id)
    return jsonify({'success': ok, 'job_id': job_id})


@transcode_bp.route('/jobs/<job_id>', methods=['DELETE'])
@require_login
@require_permission('video')
def remove_job(job_id):
    """删除任务记录"""
    mgr = _get_manager()
    if not mgr:
        return jsonify({'error': '转码服务未启用'}), 503

    ok = mgr.remove_job(job_id)
    if not ok:
        return jsonify({'error': '无法删除（任务正在运行或不存在）'}), 400
    return jsonify({'success': True, 'job_id': job_id})


@transcode_bp.route('/jobs/clear_finished', methods=['POST'])
@require_login
@require_permission('video')
def clear_finished():
    """清除已完成/失败/取消的任务"""
    mgr = _get_manager()
    if not mgr:
        return jsonify({'error': '转码服务未启用'}), 503

    count = mgr.clear_finished()
    return jsonify({'success': True, 'cleared': count})


@transcode_bp.route('/gpu', methods=['GET'])
@require_login
@require_permission('video')
def get_gpu_status():
    """实时 GPU 快照（利用率 / 显存占用 / 显存上限），供设置页展示限制是否生效"""
    return jsonify({'success': True, 'gpu': gpu_status()})


# ===== 预估接口 =====

@transcode_bp.route('/estimate', methods=['POST'])
@require_login
@require_permission('video')
def estimate_size():
    """预估转码输出文件大小"""
    mgr = _get_manager()
    if not mgr:
        return jsonify({'error': '转码服务未启用'}), 503

    um = current_app.config.get('USER_MANAGER')
    if not um:
        return jsonify({'error': '用户管理器未初始化'}), 500

    user = um.get_user_info(session['username'])
    data = request.get_json(silent=True) or {}

    video_path = data.get('video_path', '')
    if not video_path:
        return jsonify({'error': '请提供视频路径'}), 400

    real_path = FileManager.resolve_path(user, video_path)
    if not real_path or not os.path.isfile(real_path):
        return jsonify({'error': '视频文件不存在'}), 400

    ffprobe = mgr._get_ffprobe_path()
    if not ffprobe:
        return jsonify({'error': 'ffprobe 不可用'}), 500

    probe = probe_video_bitrate(real_path, ffprobe)
    if probe is None:
        return jsonify({'error': '无法探测视频信息'}), 500

    duration_seconds = probe['duration_seconds']
    video_bitrate_bps = probe['video_bitrate_bps']
    format_bitrate_bps = probe['format_bitrate_bps']
    source_size_bytes = probe['source_size_bytes']

    # 音频码率：用容器总码率减去视频码率，无法计算则默认128kbps
    audio_bitrate_bps = 128000
    if format_bitrate_bps > 0 and video_bitrate_bps > 0 and format_bitrate_bps > video_bitrate_bps:
        audio_bitrate_bps = format_bitrate_bps - video_bitrate_bps

    codec = data.get('video_codec', 'libx264')
    bitrate_mode = data.get('bitrate_mode', 'percent')
    try:
        bitrate_value = float(data.get('bitrate_value', '100'))
    except Exception:
        bitrate_value = 100.0
    slim_level = data.get('slim_level', 'standard')

    target_video_bitrate_bps = 0
    estimate_note = ''

    if codec == 'copy':
        estimate_note = '直接复制模式，不重新编码，大小不变'
        estimated_size_bytes = source_size_bytes
    else:
        if bitrate_mode == 'value':
            target_video_bitrate_bps = int(bitrate_value * 1000)

        elif bitrate_mode == 'percent':
            if video_bitrate_bps > 0:
                target_video_bitrate_bps = int(video_bitrate_bps * (bitrate_value / 100.0))
            else:
                target_video_bitrate_bps = int(5000000 * (bitrate_value / 100.0))
                estimate_note = '源视频码率未知，基于 5Mbps 估算'

        elif bitrate_mode == 'crf':
            crf = bitrate_value if 0 < bitrate_value <= 51 else 26
            if video_bitrate_bps > 0:
                crf_ratio = 2 ** ((23 - crf) / 6.0)
                if '265' in codec:
                    crf_ratio *= 0.5
                target_video_bitrate_bps = int(video_bitrate_bps * crf_ratio)
                estimate_note = f'CRF {crf:.0f} 估算（实际取决于视频内容复杂度）'
            else:
                target_video_bitrate_bps = 3000000
                estimate_note = '源码率未知，CRF 估算仅供参考'

        elif bitrate_mode == 'auto_crf':
            if video_bitrate_bps > 0:
                if slim_level == 'light':
                    ratio = 0.75
                elif slim_level == 'extreme':
                    ratio = 0.35
                else:
                    ratio = 0.55
                if '265' in codec:
                    ratio *= 0.6
                target_video_bitrate_bps = int(video_bitrate_bps * ratio)
                estimate_note = f'智能瘦身({slim_level})估算，实际效果取决于视频内容'
            else:
                target_video_bitrate_bps = 2500000
                estimate_note = '源码率未知，估算仅供参考'

        if duration_seconds > 0 and target_video_bitrate_bps > 0:
            total_bitrate_bps = target_video_bitrate_bps + audio_bitrate_bps
            estimated_size_bytes = int(total_bitrate_bps * duration_seconds / 8)
        else:
            estimated_size_bytes = 0

    def format_size(bytes_val):
        if bytes_val >= 1073741824:
            return f"{bytes_val / 1073741824:.2f} GB"
        elif bytes_val >= 1048576:
            return f"{bytes_val / 1048576:.1f} MB"
        else:
            return f"{bytes_val / 1024:.0f} KB"

    def format_bitrate(bps):
        if bps >= 1000000:
            return f"{bps / 1000000:.2f} Mbps"
        elif bps > 0:
            return f"{bps / 1000:.0f} kbps"
        return '-'

    def format_duration(secs):
        if secs <= 0:
            return '-'
        h = int(secs // 3600)
        m = int((secs % 3600) // 60)
        s = int(secs % 60)
        if h > 0:
            return f'{h}:{m:02d}:{s:02d}'
        return f'{m:02d}:{s:02d}'

    compression_ratio = 0
    if source_size_bytes > 0 and estimated_size_bytes > 0:
        compression_ratio = estimated_size_bytes / source_size_bytes

    return jsonify({
        'success': True,
        'video_info': {
            'duration': format_duration(duration_seconds),
            'size': format_size(source_size_bytes),
            'bitrate': format_bitrate(video_bitrate_bps),
            'resolution': '',
        },
        'target_bitrate': format_bitrate(target_video_bitrate_bps),
        'estimated_size': format_size(estimated_size_bytes),
        'estimated_size_bytes': estimated_size_bytes,
        'source_size': format_size(source_size_bytes),
        'compression_ratio': f"{compression_ratio * 100:.0f}%" if compression_ratio > 0 else '未知',
        'note': estimate_note,
    })


# ===== 统计接口 =====

@transcode_bp.route('/stats', methods=['GET'])
@require_login
@require_permission('video')
def get_stats():
    """获取转码统计信息"""
    mgr = _get_manager()
    if not mgr:
        return jsonify({'error': '转码服务未启用'}), 503

    stats = {
        'queued': 0,
        'running': 0,
        'completed': 0,
        'error': 0,
        'cancelled': 0,
        'total': 0,
    }
    for job in mgr.jobs.values():
        stats['total'] += 1
        if job.status in stats:
            stats[job.status] += 1

    stats['max_concurrent'] = mgr.settings.max_concurrent
    stats['gpu_enabled'] = mgr.settings.gpu_enabled
    stats['gpu_info'] = mgr._detect_gpu()

    return jsonify({'success': True, 'stats': stats})


__all__ = ['transcode_bp']
