"""web_pages_media.py - 媒体与播放页面路由（漫画/播放器/分享/音乐/系列/mtxt/外部书院/App 连接）。

由 web_main.create_app 拆出；注册入口 register_media_pages(app) 由 create_app 调用。
路由路径与 endpoint 名保持不变（模板里的 url_for 不受影响）。
"""
from flask import jsonify, redirect, render_template, render_template_string, request, session

from backend.entry.web_pages import _is_mobile



def register_media_pages(app):
    @app.route('/comics')
    def comics_page():
        if 'username' not in session:
            return redirect('/login')
        force = request.args.get('device', '')
        if force == 'mobile':
            tpl = 'comics_mobile.html'
        elif force == 'pc':
            tpl = 'comics.html'
        else:
            tpl = 'comics_mobile.html' if _is_mobile(request) else 'comics.html'
        return render_template(tpl)

    @app.route('/comic-reader')
    def comic_reader_page():
        if 'username' not in session:
            return redirect('/login')
        return render_template('comic_reader.html')

    @app.route('/player')
    def player_page():
        if 'username' not in session:
            return redirect('/login')
        force = request.args.get('device', '')
        player = request.args.get('player', 'xgplayer')
        if player == 'videojs':
            if force == 'mobile':
                tpl = 'player_mobile.html'
            elif force == 'pc':
                tpl = 'player_pc.html'
            else:
                tpl = 'player_mobile.html' if _is_mobile(request) else 'player_pc.html'
        else:
            if force == 'mobile':
                tpl = 'player_mobile_xg.html'
            elif force == 'pc':
                tpl = 'player_pc_xg.html'
            else:
                tpl = 'player_mobile_xg.html' if _is_mobile(request) else 'player_pc_xg.html'
        return render_template(tpl)

    @app.route('/player/xg')
    def player_xg_page():
        if 'username' not in session:
            return redirect('/login')
        force = request.args.get('device', '')
        if force == 'mobile':
            tpl = 'player_mobile_xg.html'
        elif force == 'pc':
            tpl = 'player_pc_xg.html'
        else:
            tpl = 'player_mobile_xg.html' if _is_mobile(request) else 'player_pc_xg.html'
        return render_template(tpl)

    @app.route('/player/swipe')
    def player_swipe_page():
        if 'username' not in session:
            return redirect('/login')
        player = request.args.get('player', 'xgplayer')
        if player == 'videojs':
            return render_template('player_swipe.html')
        return render_template('player_swipe_xg.html')

    @app.route('/player/swipe/xg')
    def player_swipe_xg_page():
        if 'username' not in session:
            return redirect('/login')
        return render_template('player_swipe_xg.html')

    @app.route('/player/source')
    def player_source_page():
        """外部影视源专用播放页（唯一加载 hls.js 的页面）。

        为什么单开一页：主站播放器按项目契约不引入 HLS 路径，而外部源多为 HLS。
        本页与宿主配套集成：滤镜引擎零改动命中（视频装在 `#xg-player` 容器）、
        字幕样式沿用主站同一个 localStorage key、书签/进度/元数据落 SQL 并带
        `owner=external:<plugin>` 归属声明。

        深链：`?u=src://<plugin_id>/<item_id>[#<vid>]`（与 /api/source/* 同一套寻址）。
        """
        if 'username' not in session:
            return redirect('/login')
        force = request.args.get('device', '')
        if force == 'mobile':
            tpl = 'player_source_m.html'
        elif force == 'pc':
            tpl = 'player_source.html'
        else:
            tpl = 'player_source_m.html' if _is_mobile(request) else 'player_source.html'
        return render_template(tpl)

    @app.route('/share/<token>')
    def share_page(token):
        from src.core.file.share_manager import ShareManager
        sm = ShareManager()
        share = sm.get_share(token)
        if not share:
            return '分享链接不存在或已过期', 404
        if share.get('has_password'):
            return render_template('share_verify.html', token=token)
        return render_template('share_download.html', share=share)

    @app.route('/share/list')
    def share_list_page():
        if 'username' not in session:
            return redirect('/login')
        return render_template('share_list.html')

    @app.route('/music')
    def music_page():
        if 'username' not in session:
            return redirect('/login')
        return render_template('music.html')

    @app.route('/favorites')
    def favorites_page():
        if 'username' not in session:
            return redirect('/login')
        return render_template('favorites.html')

    @app.route('/recent')
    def recent_page():
        if 'username' not in session:
            return redirect('/login')
        return render_template('recent.html')

    @app.route('/search')
    def search_page():
        if 'username' not in session:
            return redirect('/login')
        keyword = request.args.get('q', '').strip()
        return render_template('search.html', keyword=keyword)

    @app.route('/series')
    def series_page():
        if 'username' not in session:
            return redirect('/login')
        return render_template('series.html')

    @app.route('/series/<series_id>')
    def series_detail_page(series_id):
        if 'username' not in session:
            return redirect('/login')
        return render_template('series.html')

    # ===== 有声小说 mtxt =====
    @app.route('/mtxt/workshop')
    def mtxt_workshop_page():
        if 'username' not in session:
            return redirect('/login')
        return render_template('mtxt_workshop.html')

    @app.route('/mtxt/reader')
    def mtxt_reader_page():
        if 'username' not in session:
            return redirect('/login')
        # 校对/AI校对是桌面专业阅读器的能力：带相关参数强制走桌面版
        proof_params = request.args.get('ai_proof') or request.args.get('proof') or request.args.get('edit')
        force = request.args.get('device', '')
        use_mobile = force == 'mobile' or (not force and not proof_params and _is_mobile(request))
        if use_mobile:
            return render_template('mtxt_mobile_reader.html')
        return render_template('mtxt_reader.html')

    @app.route('/m/mtxt')
    def mtxt_mobile_page():
        """手机端有声小说入口（工坊页，与 PC 端共用模板）"""
        if 'username' not in session:
            return redirect('/login')
        return render_template('mtxt_workshop.html')

    @app.route('/m/mtxt/reader')
    def mtxt_mobile_reader_page():
        """手机端有声小说阅读器入口（有声书库打开阅读走这里）"""
        if 'username' not in session:
            return redirect('/login')
        return render_template('mtxt_mobile_reader.html')

    # 插件自带的独立页面统一走通用入口 `/plugin/<plugin_id>/<page>`
    # （见 backend/api/plugin/routes/assets.py；页面白名单来自插件 head.json 的 ui.entries）。
    # 主程序不再为单个插件保留专属页面路由。

    # ===== App 连接支持（二维码 + 健康检查）=====
    @app.route('/api/check')
    def api_check():
        """App 探测服务器是否在线"""
        return jsonify({'status': 'ok', 'server': 'Smedia', 'version': '1.0'})

    @app.route('/app/connect')
    def app_connect_page():
        """生成 App 连接二维码页面，供手机扫码连接"""
        import socket
        try:
            hostname = socket.gethostname()
            local_ip = socket.gethostbyname(hostname)
            # 过滤非 IPv4 结果
            if local_ip.startswith('127.') or ':' in local_ip:
                raise ValueError('loopback or ipv6')
        except Exception:
            local_ip = request.host.split(':')[0] if ':' in request.host else request.host
        port = request.host.split(':')[1] if ':' in request.host else '5000'
        server_url = "http://" + local_ip + ":" + port
        return render_template_string("""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Smedia App 连接</title>
<script src="https://cdn.jsdelivr.net/npm/qrcodejs@1.0.0/qrcode.min.js"></script>
<style>
* { box-sizing: border-box; }
body { font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "Microsoft YaHei", sans-serif; background: linear-gradient(135deg, #667eea 0%, #764ba2 100%); margin: 0; padding: 20px; display: flex; justify-content: center; align-items: center; min-height: 100vh; }
.card { background: #fff; border-radius: 16px; padding: 32px 28px; box-shadow: 0 10px 40px rgba(0,0,0,0.2); text-align: center; max-width: 380px; width: 100%; }
h1 { color: #333; margin: 0 0 8px; font-size: 22px; }
.sub { color: #999; font-size: 13px; margin: 0 0 20px; }
.url-box { background: #f5f7fa; border: 1px solid #e4e7ed; padding: 12px; border-radius: 8px; font-family: Consolas, Monaco, monospace; word-break: break-all; margin: 16px 0; font-size: 14px; color: #333; }
#qrcode { display: flex; justify-content: center; margin: 20px 0; padding: 20px; background: #fff; border-radius: 8px; border: 1px solid #eee; }
#qrcode img, #qrcode canvas { margin: 0 auto; }
.tip { color: #666; font-size: 13px; line-height: 1.7; margin: 16px 0 0; }
.tip strong { color: #409eff; }
.refresh { display: inline-block; margin-top: 12px; color: #409eff; font-size: 12px; text-decoration: none; }
</style>
</head>
<body>
<div class="card">
  <h1>Smedia 连接二维码</h1>
  <p class="sub">使用 App 扫描下方二维码快速连接</p>
  <div id="qrcode"></div>
  <div class="url-box">{{ server_url }}</div>
  <p class="tip">打开 <strong>Smedia App</strong> &rarr; 选择 <strong>扫码连接</strong><br>对准上方二维码即可自动完成配置<br><br>也可手动输入上方地址进行连接</p>
  <a class="refresh" href="/app/connect">刷新</a>
</div>
<script>
new QRCode(document.getElementById("qrcode"), { text: "{{ server_url }}", width: 220, height: 220, correctLevel: QRCode.CorrectLevel.M });
</script>
</body>
</html>""", server_url=server_url)
