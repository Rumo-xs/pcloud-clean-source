"""web_pages.py - 通用页面路由（书架/阅读器/登录/文件/视频/管理/设置/隔离区/图库）。

由 web_main.create_app 拆出：这些路由只依赖 flask 与 _is_mobile，与启动装配逻辑无关。
注册入口 register_pages(app) 由 create_app 调用；路由路径与 endpoint 名保持不变。
"""
from flask import redirect, render_template, request, session


def _forbidden_page():
    """非管理员访问管理页面时给一个正常的 403 页。

    以前这里是 `return '无权访问', 403` —— 浏览器拿到的是一段没有样式的裸文本，
    整页白底，用户看到的就是"卡住 / 空白"（用户 2026-10-25 反馈）。
    """
    return render_template('error_403.html'), 403


def _is_mobile(req):
    """根据 User-Agent 判断是否为移动端手机。

    平板（iPad / Android Tablet / 折叠屏）**不算移动端** —— 大屏默认走 PC 布局，
    否则整页按手机单列渲染，信息密度低、还要放大才能看清。
    需要手机版时可用 ?device=mobile 强制。
    """
    ua = (req.headers.get('User-Agent') or '').lower()
    # 移动壳（Flutter/WebView）根据实际屏宽追加的标记，优先级最高。
    # 为什么不能只靠 UA 里的设备型号：折叠屏展开后 UA 还是手机型号，
    # 但屏宽已经 825 CSS px，该走 PC 布局。
    if 'smeditablet' in ua:
        return False
    if 'smediaphone' in ua:
        return True
    # cookie 作为第二优先（WebView 对 IP domain 的 cookie 支持不稳定）
    shell = (req.cookies.get('smedia_shell') or '').strip().lower()
    if shell == 'pc':
        return False
    if shell == 'mobile':
        return True
    tablet_keywords = ['ipad', 'tablet', 'kindle', 'silk', 'playbook']
    if any(kw in ua for kw in tablet_keywords):
        return False
    # 注意：'ipad' 不能留在 mobile 列表里，否则上面刚否掉又在这里命中
    mobile_keywords = ['mobile', 'android', 'iphone', 'ipod', 'windows phone',
                       'blackberry', 'nokia', 'opera mini', 'ucweb', 'symbian', 'iemobile',
                       'webos', 'fennec', 'maemo', 'midp', 'wap', 'phone', 'touch',
                       'mqqbrowser', 'micromessenger', 'ucbrowser', 'baiduboxapp',
                       'miuibrowser', 'huaweibrowser', 'opr/', 'edga/']
    if any(kw in ua for kw in mobile_keywords):
        return True
    return False

# 持久化 Session Key（从 paths.py 导入 SESSION_KEY_FILE）


def register_pages(app):
    @app.route('/books')
    def books_page():
        if 'username' not in session:
            return redirect('/login')
        force = request.args.get('device', '')
        if force == 'mobile':
            tpl = 'books_mobile.html'
        elif force == 'pc':
            tpl = 'books.html'
        else:
            tpl = 'books_mobile.html' if _is_mobile(request) else 'books.html'
        return render_template(tpl)

    @app.route('/reader')
    def reader_page():
        if 'username' not in session:
            return redirect('/login')
        return render_template('reader.html')

    # ========== 原有页面路由 ==========
    @app.route('/')
    def index():
        # 原来无条件 redirect('/login')：浏览器里登录后前端自己跳 /video，
        # 所以看不出问题；但移动端壳、书签、PWA 都是以 '/' 为入口，
        # 已登录也会被踢回登录页 —— 表现为"一进 App 就掉登录 / 返回就退出登录"。
        if 'username' not in session:
            return redirect('/login')
        return redirect('/video')

    @app.route('/login')
    def login_page():
        return render_template('login.html')

    @app.route('/file')
    def file_page():
        if 'username' not in session:
            return redirect('/login')
        return render_template('file.html')

    @app.route('/video')
    def video_page():
        if 'username' not in session:
            return redirect('/login')
        force = request.args.get('device', '')
        if force == 'mobile':
            tpl = 'video_mobile.html'
        elif force == 'pc':
            tpl = 'video_pc.html'
        else:
            tpl = 'video_mobile.html' if _is_mobile(request) else 'video_pc.html'
        return render_template(tpl)

    @app.route('/admin')
    def admin_page():
        if 'username' not in session:
            return redirect('/login')
        if session.get('role') != 'admin':
            return _forbidden_page()
        return redirect('/admin/dashboard')

    @app.route('/admin/login')
    def admin_login_page():
        if 'username' in session and session.get('role') == 'admin':
            return redirect('/admin/dashboard')
        return render_template('admin_login.html')

    @app.route('/admin/dashboard')
    def admin_dashboard_page():
        if 'username' not in session:
            return redirect('/admin/login')
        if session.get('role') != 'admin':
            return _forbidden_page()
        return render_template('admin_dashboard.html')

    @app.route('/admin/engines')
    def admin_engines_page():
        if 'username' not in session:
            return redirect('/login')
        if session.get('role') != 'admin':
            return _forbidden_page()
        return render_template('admin_engines.html')

    # 设置页：框架 + 按需加载架构，每个 tab 渲染独立子模板（含侧边栏宏）
    SETTINGS_TABS = {
        'video-mgr': 'settings_video-mgr.html',
        'books': 'settings_books.html',
        'torrent': 'settings_torrent.html',
        'cili': 'settings_cili.html',
        'ai': 'settings_ai.html',
        'aihub': 'settings_aihub.html',
        'mtxt': 'settings_mtxt.html',
        'superres': 'settings_superres.html',
        'plugin': 'settings_plugin.html',
        'inventory': 'settings_inventory.html',
    }

    @app.route('/settings')
    def settings_page():
        if 'username' not in session:
            return redirect('/login')
        # 手机设置中心是分组总览，具体功能仍在 /settings/<tab> 子页；
        # PC 保留原有直接进入视频管理的路径，避免改变桌面工作流。
        force = request.args.get('device', '')
        if force == 'mobile' or (not force and _is_mobile(request)):
            return render_template('settings_home.html')
        return redirect('/settings/video-mgr')

    @app.route('/settings/<tab>')
    def settings_tab_page(tab):
        if 'username' not in session:
            return redirect('/login')
        tpl = SETTINGS_TABS.get(tab)
        if tpl is None:
            return redirect('/settings/video-mgr')
        return render_template(tpl, active=tab)

    @app.route('/cili')
    def cili_page():
        if 'username' not in session:
            return redirect('/login')
        return render_template('cili.html')

    @app.route('/quarantine')
    def quarantine_page():
        if 'username' not in session:
            return redirect('/login')
        # 开放给普通用户，仅看自己的隔离文件（API 层做过滤）
        return render_template('quarantine.html')

    @app.route('/gallery')
    def gallery_page():
        if 'username' not in session:
            return redirect('/login')
        force = request.args.get('device', '')
        if force == 'mobile':
            tpl = 'gallery_mobile.html'
        elif force == 'pc':
            tpl = 'gallery.html'
        else:
            tpl = 'gallery_mobile.html' if _is_mobile(request) else 'gallery.html'
        return render_template(tpl)
