"""滤镜预设 + 智能滤镜分析路由。

FR-8 合规：JSON 写入已下沉 services/storage.write_json_file。
"""
from src.base.paths import USER_FILTER_PRESETS_DIR, USER_LUT_DIR
import os
import json
import time

from flask import request, session, jsonify, current_app, Response

from src.control.security.decorators import require_login

from backend.api.video.routes.playback import video_bp
from backend.api.video.services.storage import write_json_file
from backend.api.video.services.lut_parser import parse_cube, lut_to_tiled_rgba
from backend.api.video.services.color_detect import probe_color_info
from backend.api.video.services.scanner import _find_actual_file


# ===== 素材色彩类型自动识别（ffprobe）=====

@video_bp.route('/filter/color-info', methods=['POST'])
@require_login
def filter_color_info():
    """探测视频色彩类型，供滤镜「基础校正 → 素材类型」自动填充。

    body: {video_path: <用户库相对路径或绝对路径>}
    返回: {success, inputColorSpace, label, confidence, reason, raw}
    """
    data = request.get_json(silent=True) or {}
    video_path = (data.get('video_path') or '').strip()
    if not video_path:
        return jsonify({'error': '缺少 video_path'}), 400

    um = current_app.config.get('USER_MANAGER')
    if not um:
        return jsonify({'error': '用户管理器未初始化'}), 500
    user = um.get_user_info(session['username'])
    real_path = _find_actual_file(user, video_path)
    if not real_path:
        return jsonify({'error': '视频不存在'}), 404

    info = probe_color_info(real_path)
    return jsonify({'success': True, **info})


# ===== 滤镜预设 API =====

def _get_filter_presets_path(username):
    """获取用户滤镜预设存储路径"""
    presets_dir = USER_FILTER_PRESETS_DIR
    os.makedirs(presets_dir, exist_ok=True)
    return os.path.join(presets_dir, f'{username}.json')


def _load_filter_presets(username):
    """加载用户滤镜预设"""
    path = _get_filter_presets_path(username)
    if os.path.exists(path):
        try:
            with open(path, 'r', encoding='utf-8') as f:
                return json.load(f)
        except Exception:
            pass
    return []


def _save_filter_presets(username, presets):
    """保存用户滤镜预设"""
    path = _get_filter_presets_path(username)
    return write_json_file(path, presets)


@video_bp.route('/filter/presets', methods=['GET'])
@require_login
def get_filter_presets():
    """获取当前用户的所有滤镜预设"""
    username = session['username']
    presets = _load_filter_presets(username)
    return jsonify({'success': True, 'presets': presets})


@video_bp.route('/filter/presets', methods=['POST'])
@require_login
def add_filter_preset():
    """新增滤镜预设"""
    username = session['username']
    data = request.get_json()
    name = (data.get('name') or '').strip()
    settings = data.get('settings') or {}

    if not name:
        return jsonify({'error': '预设名称不能为空'}), 400

    presets = _load_filter_presets(username)

    # 检查重名
    if any(p.get('name') == name for p in presets):
        return jsonify({'error': '已存在同名预设'}), 400

    new_preset = {
        'id': str(int(time.time() * 1000)),
        'name': name,
        'settings': settings,
        'created_at': time.strftime('%Y-%m-%d %H:%M:%S'),
        'updated_at': time.strftime('%Y-%m-%d %H:%M:%S')
    }
    presets.append(new_preset)

    if _save_filter_presets(username, presets):
        return jsonify({'success': True, 'preset': new_preset, 'presets': presets})
    return jsonify({'error': '保存失败'}), 500


@video_bp.route('/filter/presets/<preset_id>', methods=['PUT'])
@require_login
def update_filter_preset(preset_id):
    """更新滤镜预设"""
    username = session['username']
    data = request.get_json()

    presets = _load_filter_presets(username)
    idx = next((i for i, p in enumerate(presets) if p.get('id') == preset_id), -1)
    if idx < 0:
        return jsonify({'error': '预设不存在'}), 404

    if 'name' in data:
        new_name = (data['name'] or '').strip()
        if not new_name:
            return jsonify({'error': '预设名称不能为空'}), 400
        # 检查重名
        if any(p.get('name') == new_name and p.get('id') != preset_id for p in presets):
            return jsonify({'error': '已存在同名预设'}), 400
        presets[idx]['name'] = new_name

    if 'settings' in data:
        presets[idx]['settings'] = data['settings']

    presets[idx]['updated_at'] = time.strftime('%Y-%m-%d %H:%M:%S')

    if _save_filter_presets(username, presets):
        return jsonify({'success': True, 'preset': presets[idx], 'presets': presets})
    return jsonify({'error': '保存失败'}), 500


@video_bp.route('/filter/presets/<preset_id>', methods=['DELETE'])
@require_login
def delete_filter_preset(preset_id):
    """删除滤镜预设"""
    username = session['username']

    presets = _load_filter_presets(username)
    presets = [p for p in presets if p.get('id') != preset_id]

    if _save_filter_presets(username, presets):
        return jsonify({'success': True, 'presets': presets})
    return jsonify({'error': '删除失败'}), 500


# ===== 用户 LUT（.cube）API =====

def _get_user_lut_dir(username):
    d = os.path.join(USER_LUT_DIR, username)
    os.makedirs(d, exist_ok=True)
    return d


def _get_user_luts_meta(username):
    path = os.path.join(USER_LUT_DIR, username, 'luts.json')
    if os.path.exists(path):
        try:
            with open(path, 'r', encoding='utf-8') as f:
                return json.load(f)
        except Exception:
            pass
    return []


def _save_user_luts_meta(username, meta):
    path = os.path.join(USER_LUT_DIR, username, 'luts.json')
    return write_json_file(path, meta)


def _safe_lut_name(name):
    name = (name or 'lut').strip().replace('\\', '_').replace('/', '_')
    if name.lower().endswith('.cube'):
        name = name[:-5]
    return (name or 'lut')[:80]


@video_bp.route('/filter/luts', methods=['GET'])
@require_login
def list_filter_luts():
    """列出当前用户导入的 LUT"""
    username = session['username']
    return jsonify({'success': True, 'luts': _get_user_luts_meta(username)})


@video_bp.route('/filter/luts', methods=['POST'])
@require_login
def upload_filter_lut():
    """上传 .cube LUT 文件并解析"""
    username = session['username']
    f = request.files.get('file')
    if not f:
        return jsonify({'error': '未收到文件'}), 400
    orig = f.filename or ''
    if not orig.lower().endswith('.cube'):
        return jsonify({'error': '仅支持 .cube 格式'}), 400
    raw = f.read()
    if not raw:
        return jsonify({'error': '文件为空'}), 400
    try:
        parsed = parse_cube(raw)
    except ValueError as e:
        return jsonify({'error': 'LUT 解析失败：' + str(e)}), 400

    lut_dir = _get_user_lut_dir(username)
    lut_id = str(int(time.time() * 1000))
    cube_path = os.path.join(lut_dir, f'{lut_id}.cube')
    with open(cube_path, 'wb') as out:
        out.write(raw)

    meta = _get_user_luts_meta(username)
    entry = {
        'id': lut_id,
        'name': _safe_lut_name(orig),
        'size': parsed['size'],
        'title': parsed.get('title', ''),
        'created_at': time.strftime('%Y-%m-%d %H:%M:%S'),
    }
    meta.append(entry)
    _save_user_luts_meta(username, meta)
    return jsonify({'success': True, 'lut': entry, 'luts': meta})


@video_bp.route('/filter/luts/<lut_id>', methods=['DELETE'])
@require_login
def delete_filter_lut(lut_id):
    """删除用户 LUT"""
    username = session['username']
    lut_dir = _get_user_lut_dir(username)
    cube_path = os.path.join(lut_dir, f'{lut_id}.cube')
    if os.path.exists(cube_path):
        try:
            os.remove(cube_path)
        except Exception:
            pass
    meta = _get_user_luts_meta(username)
    meta = [m for m in meta if m.get('id') != lut_id]
    _save_user_luts_meta(username, meta)
    return jsonify({'success': True, 'luts': meta})


@video_bp.route('/filter/luts/<lut_id>/data', methods=['GET'])
@require_login
def get_filter_lut_data(lut_id):
    """返回解析后的 LUT 数据，供前端 WebGL 采样。

    v2（2026-09-29 P1）：JSON 浮点数组在 33³ 网格下达 ~6.3MB 文本
    （107811 个 float repr + 前端 JSON.parse 双重开销），改为 tiled RGBA
    uint8 二进制（33³ → 198×198×4 = 153KB，约 40 倍），前端免解析直接
    texImage2D。布局与前端 buildLutAtlas 逐像素一致（tile 内 x=g、y=r，
    切片索引=b）；尺寸经 X-Lut-Size / X-Lut-W / X-Lut-H 响应头传递
    （纯 ASCII 数字，满足响应头 latin-1 约束）。no-store：LUT 更新/删除后
    同 id 不会复用旧缓存体。
    错误仍走 JSON（前端按 Content-Type 分支读取 error 文本）。
    """
    username = session['username']
    cube_path = os.path.join(USER_LUT_DIR, username, f'{lut_id}.cube')
    if not os.path.exists(cube_path):
        return jsonify({'error': 'LUT 不存在'}), 404
    try:
        with open(cube_path, 'rb') as fh:
            parsed = parse_cube(fh.read())
    except ValueError as e:
        return jsonify({'error': 'LUT 解析失败：' + str(e)}), 500
    atlas, w, h, size = lut_to_tiled_rgba(parsed)
    resp = Response(atlas, mimetype='application/octet-stream')
    resp.headers['X-Lut-Size'] = str(size)
    resp.headers['X-Lut-W'] = str(w)
    resp.headers['X-Lut-H'] = str(h)
    resp.headers['Cache-Control'] = 'no-store'
    return resp
