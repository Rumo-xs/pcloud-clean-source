"""
二维码连接 API
提供手机端扫描二维码快速连接服务器的功能
"""
import os
import json
import uuid
import time
import socket
import threading
from flask import Blueprint, request, jsonify, session, current_app, render_template_string

qr_connect_bp = Blueprint('qr_connect', __name__)

_qr_sessions = {}
_qr_lock = threading.Lock()
QR_SESSION_TTL = 300


def _get_local_ips():
    """获取本机所有非回环 IPv4 地址"""
    ips = []
    try:
        hostname = socket.gethostname()
        addrs = socket.getaddrinfo(hostname, None, socket.AF_INET, socket.SOCK_STREAM)
        for info in addrs:
            ip = info[4][0]
            if ip != '127.0.0.1' and ip not in ips:
                ips.append(ip)
    except Exception:
        pass
    
    try:
        out = __import__('subprocess').check_output(
            'ipconfig' if os.name == 'nt' else 'ip addr',
            shell=True, text=True, encoding='utf-8', errors='replace'
        )
        import re
        for m in re.finditer(r'IPv4[^\n]*?:\s*(\d+\.\d+\.\d+\.\d+)', out):
            ip = m.group(1)
            if ip != '127.0.0.1' and not ip.startswith('169.254.') and ip not in ips:
                ips.append(ip)
    except Exception:
        pass
    
    return ips


@qr_connect_bp.route('/info')
def get_connect_info():
    """获取连接信息（生成二维码用）"""
    srv_cfg = current_app.config.get('CONFIG_MANAGER')
    if srv_cfg:
        server_cfg = srv_cfg.get_server_config()
        port = int(server_cfg.get('port', 5000))
    else:
        port = int(request.host.split(':')[-1]) if ':' in request.host else 5000
    
    ips = _get_local_ips()
    
    urls = []
    for ip in ips:
        urls.append(f'http://{ip}:{port}')
    
    return jsonify({
        'success': True,
        'server_name': '私有云媒体管理系统',
        'ips': ips,
        'urls': urls,
        'primary_url': urls[0] if urls else f'http://127.0.0.1:{port}',
        'port': port,
    })


@qr_connect_bp.route('/page')
def qr_page():
    """二维码展示页面（Web端用）"""
    srv_cfg = current_app.config.get('CONFIG_MANAGER')
    if srv_cfg:
        server_cfg = srv_cfg.get_server_config()
        port = int(server_cfg.get('port', 5000))
    else:
        port = int(request.host.split(':')[-1]) if ':' in request.host else 5000
    
    ips = _get_local_ips()
    primary_url = f'http://{ips[0]}:{port}' if ips else f'http://127.0.0.1:{port}'
    
    html = '''
<!DOCTYPE html>
<html lang="zh-CN">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>手机连接 - 扫码登录</title>
    <style>
        * { margin: 0; padding: 0; box-sizing: border-box; }
        body {
            font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif;
            background: linear-gradient(135deg, #667eea 0%, #764ba2 100%);
            min-height: 100vh;
            display: flex;
            align-items: center;
            justify-content: center;
            padding: 20px;
        }
        .card {
            background: white;
            border-radius: 20px;
            padding: 40px;
            max-width: 400px;
            width: 100%;
            box-shadow: 0 20px 60px rgba(0,0,0,0.3);
            text-align: center;
        }
        h1 {
            color: #1a202c;
            font-size: 24px;
            margin-bottom: 8px;
        }
        .subtitle {
            color: #718096;
            font-size: 14px;
            margin-bottom: 30px;
        }
        .qr-container {
            background: #f7fafc;
            border-radius: 16px;
            padding: 30px;
            margin-bottom: 24px;
            display: flex;
            align-items: center;
            justify-content: center;
        }
        .qr-container img {
            width: 200px;
            height: 200px;
            border-radius: 8px;
        }
        .url-box {
            background: #edf2f7;
            border-radius: 12px;
            padding: 16px;
            margin-bottom: 20px;
            word-break: break-all;
        }
        .url-label {
            font-size: 12px;
            color: #718096;
            margin-bottom: 6px;
        }
        .url-text {
            font-size: 14px;
            color: #2d3748;
            font-family: monospace;
        }
        .tips {
            text-align: left;
            background: #ebf8ff;
            border-radius: 12px;
            padding: 16px;
        }
        .tips h3 {
            color: #2b6cb0;
            font-size: 14px;
            margin-bottom: 8px;
        }
        .tips ol {
            color: #2c5282;
            font-size: 13px;
            padding-left: 20px;
            line-height: 1.8;
        }
        .network-tip {
            margin-top: 16px;
            padding-top: 16px;
            border-top: 1px solid #e2e8f0;
            font-size: 12px;
            color: #a0aec0;
        }
    </style>
</head>
<body>
    <div class="card">
        <h1>📱 手机扫码连接</h1>
        <p class="subtitle">使用 APP 扫描二维码快速连接服务器</p>
        
        <div class="qr-container" id="qrcode"></div>
        
        <div class="url-box">
            <div class="url-label">服务器地址</div>
            <div class="url-text" id="serverUrl">''' + primary_url + '''</div>
        </div>
        
        <div class="tips">
            <h3>💡 连接步骤</h3>
            <ol>
                <li>确保手机和电脑在同一局域网</li>
                <li>打开私有云 APP</li>
                <li>点击"扫码连接"</li>
                <li>扫描左侧二维码</li>
            </ol>
        </div>
        
        <div class="network-tip">
            可用 IP 地址：''' + ', '.join(ips) + '''
        </div>
    </div>
    
    <script src="https://cdn.jsdelivr.net/npm/qrcodejs@1.0.0/qrcode.min.js"></script>
    <script>
        var url = document.getElementById('serverUrl').textContent;
        new QRCode(document.getElementById('qrcode'), {
            text: JSON.stringify({t: 'pcloud', u: url, n: '私有云媒体管理系统'}),
            width: 200,
            height: 200,
            colorDark : "#000000",
            colorLight : "#ffffff",
            correctLevel : QRCode.CorrectLevel.H
        });
    </script>
</body>
</html>
    '''
    return render_template_string(html)


@qr_connect_bp.route('/session/create', methods=['POST'])
def create_session():
    """创建扫码登录会话（Web端触发）"""
    session_id = str(uuid.uuid4())
    with _qr_lock:
        _qr_sessions[session_id] = {
            'status': 'pending',
            'created_at': time.time(),
            'user_info': None,
            'device_info': None,
        }
    return jsonify({
        'success': True,
        'session_id': session_id,
        'expires_in': QR_SESSION_TTL,
    })


@qr_connect_bp.route('/session/<session_id>/status')
def check_session(session_id):
    """检查扫码会话状态（Web端轮询）"""
    with _qr_lock:
        sess = _qr_sessions.get(session_id)
        if not sess:
            return jsonify({'success': False, 'error': '会话不存在'}), 404
        
        if time.time() - sess['created_at'] > QR_SESSION_TTL:
            del _qr_sessions[session_id]
            return jsonify({'success': False, 'error': '会话已过期'}), 410
        
        return jsonify({
            'success': True,
            'status': sess['status'],
            'user_info': sess['user_info'],
            'scanned': sess['status'] != 'pending',
        })


@qr_connect_bp.route('/session/<session_id>/scan', methods=['POST'])
def scan_session(session_id):
    """手机端扫描二维码后确认（APP端调用）"""
    data = request.get_json(silent=True) or {}
    device_info = data.get('device_info', {})
    
    with _qr_lock:
        sess = _qr_sessions.get(session_id)
        if not sess:
            return jsonify({'success': False, 'error': '会话不存在'}), 404
        
        if time.time() - sess['created_at'] > QR_SESSION_TTL:
            del _qr_sessions[session_id]
            return jsonify({'success': False, 'error': '会话已过期'}), 410
        
        sess['status'] = 'scanned'
        sess['device_info'] = device_info
        
        return jsonify({
            'success': True,
            'message': '扫码成功，请在手机上确认登录',
        })


@qr_connect_bp.route('/session/<session_id>/confirm', methods=['POST'])
def confirm_session(session_id):
    """手机端确认登录（APP端调用）"""
    data = request.get_json(silent=True) or {}
    username = data.get('username', '')
    device_info = data.get('device_info', {})
    
    with _qr_lock:
        sess = _qr_sessions.get(session_id)
        if not sess:
            return jsonify({'success': False, 'error': '会话不存在'}), 404
        
        sess['status'] = 'confirmed'
        sess['user_info'] = {'username': username}
        sess['device_info'] = device_info
        
        return jsonify({'success': True, 'message': '登录确认成功'})
