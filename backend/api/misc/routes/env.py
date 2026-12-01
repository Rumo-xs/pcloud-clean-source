import json
import sys
import os
import subprocess
from flask import Blueprint, request, jsonify, session, current_app
from src.control.hardware.env_diagnoser import EnvDiagnoser

env_bp = Blueprint('env', __name__)


def _get_diagnoser():
    if 'ENV_DIAGNOSER' not in current_app.config:
        current_app.config['ENV_DIAGNOSER'] = EnvDiagnoser()
    return current_app.config['ENV_DIAGNOSER']


def _require_login():
    if 'username' not in session:
        return None
    return session['username']


@env_bp.route('/diagnose')
def diagnose():
    user = _require_login()
    if not user:
        return jsonify({'error': '未登录'}), 401
    um = current_app.config['USER_MANAGER']
    user_info = um.get_user_info(user)
    if not user_info or user_info.get('role') != 'admin':
        return jsonify({'error': '需要管理员权限'}), 403
    refresh = request.args.get('refresh', '0') == '1'
    diagnoser = _get_diagnoser()
    result = diagnoser.run_diagnosis(refresh=refresh)
    return jsonify({'success': True, 'result': result})


@env_bp.route('/mirrors')
def mirrors():
    diagnoser = _get_diagnoser()
    return jsonify({'success': True, 'mirrors': diagnoser.MIRRORS})


@env_bp.route('/install', methods=['POST'])
def install_package():
    user = _require_login()
    if not user:
        return jsonify({'error': '未登录'}), 401
    data = request.get_json(silent=True) or {}
    package = data.get('package', '')
    mirror = data.get('mirror', '')
    install_type = data.get('type', 'pip')

    if not package:
        return jsonify({'error': '缺少 package 参数'}), 400

    diagnoser = _get_diagnoser()

    if install_type == 'pytorch':
        if mirror not in diagnoser.MIRRORS['pytorch']:
            mirror = 'CPU Only'
        return jsonify({'success': True, 'message': diagnoser.get_pytorch_install_cmd(mirror)})

    if mirror and mirror in diagnoser.MIRRORS['pypi']:
        mirror_url = diagnoser.MIRRORS['pypi'][mirror]
    else:
        mirror_url = ''

    cmd = diagnoser.get_install_command(package, mirror if mirror else '官方 (PyPI)')
    return jsonify({'success': True, 'command': cmd, 'mirror': mirror or '官方 (PyPI)'})


@env_bp.route('/install/run', methods=['POST'])
def run_install():
    user = _require_login()
    if not user:
        return jsonify({'error': '未登录'}), 401
    data = request.get_json(silent=True) or {}
    package = data.get('package', '')
    mirror = data.get('mirror', '')
    install_type = data.get('type', 'pip')

    if not package:
        return jsonify({'error': '缺少 package 参数'}), 400

    diagnoser = _get_diagnoser()

    if install_type == 'pytorch':
        if mirror not in diagnoser.MIRRORS['pytorch']:
            mirror = 'CPU Only'
        diagnoser.install_pytorch(mirror)
        return jsonify({'success': True, 'package': 'torch torchvision torchaudio'})

    mirror_url = ''
    if mirror and mirror in diagnoser.MIRRORS['pypi']:
        mirror_url = diagnoser.MIRRORS['pypi'][mirror]

    diagnoser.install_package(package, mirror_url)
    return jsonify({'success': True, 'package': package})


@env_bp.route('/install/status/<package>')
def install_status(package):
    diagnoser = _get_diagnoser()
    status = diagnoser.get_install_progress(package)
    return jsonify({'success': True, 'status': status})


@env_bp.route('/ffmpeg/check')
def ffmpeg_check():
    diagnoser = _get_diagnoser()
    health = diagnoser.check_ffmpeg_health()
    return jsonify({'success': True, 'health': health})


@env_bp.route('/system/quick')
def system_quick():
    import platform
    info = {
        'os': platform.system(),
        'python': sys.version.split()[0],
        'arch': platform.machine(),
        'cwd': os.getcwd(),
    }
    try:
        out = subprocess.run(['nvidia-smi'], capture_output=True, text=True, timeout=5)
        if out.returncode == 0:
            for line in out.stdout.split('\n'):
                if 'NVIDIA GeForce' in line or 'NVIDIA RTX' in line:
                    info['gpu'] = line.strip()[:60]
                    break
    except Exception:
        pass
    return jsonify(info)
