"""管理控制台入口 - 启动Web服务并打开浏览器"""
import sys
import os
import threading
import webbrowser
import logging

logger = logging.getLogger(__name__)

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from web_main import app
from src.base.config.config_manager import ConfigManager


def open_browser(url):
    """延迟打开浏览器，等待服务启动"""
    import time
    time.sleep(1.5)
    webbrowser.open(url)


if __name__ == '__main__':
    cfg = ConfigManager()
    srv_cfg = cfg.get_server_config()
    host = srv_cfg.get('host', '0.0.0.0')
    port = int(srv_cfg.get('port', 5000))

    url = 'http://127.0.0.1:%d/admin/login' % port
    logger.info("=" * 60)
    logger.info("  私有云管理控制台")
    logger.info("  访问地址: %s", url)
    logger.info("=" * 60)

    # 后台线程打开浏览器
    threading.Thread(target=open_browser, args=(url,), daemon=True).start()

    # 启动媒体扫描
    scanner = app.config.get('MEDIA_SCANNER')
    if scanner:
        scanner.start()

    # 启动 go2rtc
    from src.core.file.go2rtc_manager import go2rtc
    go2rtc.start()
    if go2rtc.is_available:
        logger.info("go2rtc 运行于 %s", go2rtc.public_url)
    app.config['GO2RTC'] = go2rtc

    # 启动Web服务
    try:
        from waitress import serve
        # threads / recv_bytes 与 web_main.py 保持一致（理由见该文件注释）
        try:
            _threads = max(4, int(os.environ.get('PCLOUD_SERVER_THREADS', '12')))
            _recv_bytes = max(8192, int(os.environ.get('PCLOUD_RECV_BYTES', str(262144))))
        except (TypeError, ValueError):
            _threads, _recv_bytes = 12, 262144
        logger.info("使用 Waitress 服务器 (threads=%d, recv_bytes=%d)", _threads, _recv_bytes)
        serve(app, host=host, port=port, threads=_threads, recv_bytes=_recv_bytes)
    except ImportError:
        logger.warning("Waitress 未安装，使用 Flask 开发服务器")
        logger.warning("推荐安装: pip install waitress")
        app.run(host=host, port=port, debug=False, use_reloader=False)

    go2rtc.stop()
