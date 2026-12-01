# -*- coding: utf-8 -*-
"""服务启动入口（从 web_main.py 的 `__main__` 块抽出）。

为什么必须抽出来：`web_main.py` 会被 Cython 编译成 `.pyd`，
编译模块没有可执行的 `__main__` 代码对象，`python -m` / `runpy` 都跑不起来。
打包态的入口链是：

    runtime/boot.py  →  backend.entry.server.main(argv)

本文件保持"只做启动编排"，业务逻辑一律不进来。
"""
from __future__ import annotations

import os
import sys
import threading
import time

from backend.entry import cli as _cli
from backend.entry.cli import parse_args as _cli_parse_args
from backend.entry.web_main import app, log
from src.core.file.go2rtc_manager import go2rtc


def main(argv=None):
    """启动 HTTP 服务。返回退出码（0 正常）。"""
    argv = list(sys.argv[1:] if argv is None else argv)
    opts = _cli_parse_args(argv)
    if opts['help']:
        print(_cli.USAGE)
        return 0
    if opts['version']:
        log.info(_cli._version())
        return 0
    if opts['doctor']:
        return _cli.doctor()
    srv_cfg = app.config['CONFIG_MANAGER'].get_server_config()
    host = opts['host'] or srv_cfg.get('host', '0.0.0.0')
    port = int(opts['port'] or srv_cfg.get('port', 5000))

    _cli.print_urls(host, port, log)

    # 局域网发现（UDP 广播应答）：只在允许局域网访问时开，手机 App 靠它自动找到服务端。
    # 起不来（端口占用/权限）不影响主服务 —— start() 内部已静默降级。
    if (host or '').strip() not in ('127.0.0.1', 'localhost'):
        def _lan_still_on():
            try:
                cfg = app.config['CONFIG_MANAGER'].get_server_config()
                return (cfg.get('host') or '0.0.0.0').strip() not in ('127.0.0.1', 'localhost')
            except Exception:
                return True

        try:
            from backend.entry.lan_discovery import start as _start_discovery
            _start_discovery(port, app_name='Smedia', version='1.0.0',
                             lan_enabled=_lan_still_on)
        except Exception as _e:
            log.warning('局域网发现服务启动失败（不影响主服务）: %s', _e)

    # 启动媒体扫描
    scanner = app.config.get('MEDIA_SCANNER')
    if scanner:
        scanner.start()

    # 启动 go2rtc 流式服务器（高性能 HLS 传输引擎）- 后台线程启动，不阻塞主线程
    def _start_go2rtc_background():
        try:
            go2rtc.start()
            if go2rtc.is_available:
                log.info(f"go2rtc 运行于 {go2rtc.public_url}")
            else:
                log.warning("go2rtc 未启动，使用 Python 原生传输")
        except Exception as e:
            log.warning(f"go2rtc 启动异常: {e}")

    go2rtc_thread = threading.Thread(target=_start_go2rtc_background, daemon=True)
    go2rtc_thread.start()
    app.config['GO2RTC'] = go2rtc

    # 启动 WebRTC 帧级直推后台信令服务（独立后台线程）
    def _start_webrtc_background():
        try:
            mgr = app.config.get('WEBRTC_STREAM')
            if mgr:
                mgr.start()
        except Exception as e:
            log.warning("WebRTC 信令服务启动异常: %s", e)

    webrtc_thread = threading.Thread(target=_start_webrtc_background, daemon=True)
    webrtc_thread.start()

    # 启动流式识别 WebSocket 服务（端口 5001，独立进程）
    # 提供 mtxt 流式识别能力，与主服务 HTTP 5000 解耦
    def _start_stream_ws_background():
        try:
            from src.core.file.stream_ws_manager import stream_ws
            stream_ws.start()
            if stream_ws.is_available:
                log.info(f"流式识别 WS 服务运行于 {stream_ws.public_url}")
            else:
                log.warning("流式识别 WS 服务未启动（flask_socketio 可能未安装）")
        except Exception as e:
            log.warning(f"流式识别 WS 服务启动异常: {e}")

    stream_ws_thread = threading.Thread(target=_start_stream_ws_background, daemon=True)
    stream_ws_thread.start()

    # 自动扫描并更新二进制元数据（视频文件编码、格式、大小等）
    def _start_binary_meta_scan_background():
        try:
            with app.app_context():
                cfg_mgr = app.config['CONFIG_MANAGER']
                um = app.config['USER_MANAGER']
                from src.core.file.file_manager import FileManager
                from backend.api.guaxiao.services.scanner import VIDEO_EXTS, _scan_videos
                from backend.api.guaxiao.services.binary_meta import run_binary_meta_scan

                users = cfg_mgr.get_users()
                if not users:
                    log.info('无用户配置，跳过二进制元数据扫描')
                    return

                users_video_map = {}
                for username, user_info in users.items():
                    allowed = FileManager._get_allowed_paths(user_info)
                    if not allowed:
                        continue
                    vids = []
                    for base_idx, base in enumerate(allowed):
                        try:
                            abs_base = os.path.abspath(base)
                            if not os.path.isdir(abs_base):
                                continue
                            prefix = f'@{base_idx}/' if len(allowed) > 1 else ''
                            results = _scan_videos(abs_base, prefix)
                            for r in results:
                                vids.append((r['id'], r['full_path']))
                        except Exception:
                            continue
                    if vids:
                        users_video_map[username] = vids

                if users_video_map:
                    log.info('启动二进制元数据扫描（%d 个用户，%d 个视频）',
                             len(users_video_map),
                             sum(len(v) for v in users_video_map.values()))
                    run_binary_meta_scan(users_video_map)
                else:
                    log.info('无视频文件需要扫描')
        except Exception as e:
            log.warning(f'二进制元数据扫描异常: {e}')

    binary_meta_thread = threading.Thread(target=_start_binary_meta_scan_background, daemon=True)
    binary_meta_thread.start()

    # 预热 mtxt 有声书库元数据缓存（首次/重启后把 library 指纹缓存提前建好，
    # 避免用户首次打开"有声"时等待全量解析 3s+）
    def _start_mtxt_library_warm_background():
        try:
            import time as _t
            _t.sleep(1.0)  # 错峰启动，避免与其它后台线程抢 CPU/IO
            with app.app_context():
                um = app.config.get('USER_MANAGER')
                if um is None:
                    return
                from backend.api.mtxt.routes.workshop import scan_mtxt_library
                from src.base.paths import JOIN_USER_DATA_DIR, user_mtxt_dir
                base = os.path.join(JOIN_USER_DATA_DIR)
                if not os.path.isdir(base):
                    return
                warmed = []
                for name in os.listdir(base):
                    try:
                        ui = um.get_user_info(name)
                    except Exception:
                        ui = None
                    if not ui:
                        continue
                    # 只预热存在 mtxt 目录的用户（无成品不必空扫）
                    try:
                        if not os.path.isdir(user_mtxt_dir(name)):
                            continue
                    except Exception:
                        continue
                    try:
                        files = scan_mtxt_library(name, None)
                        warmed.append((name, len(files)))
                    except Exception as e:
                        log.warning('预热 mtxt 书库失败 %s: %s', name, e)
                if warmed:
                    log.info('mtxt 有声书库预热完成: %s', ', '.join('%s(%d)' % (u, n) for u, n in warmed))
        except Exception as e:
            log.warning('mtxt 书库预热异常: %s', e)

    mtxt_warm_thread = threading.Thread(target=_start_mtxt_library_warm_background, daemon=True)
    mtxt_warm_thread.start()

    # 启动时同步刮削索引与 video_Metadata 元数据目录
    # 已移除（2026-09 SQLite 唯一事实源重构）：不再在启动时从 *_metadata.json 备份
    # 反向对账补库，避免把陈旧的旧版备份“复活”成权威数据。备份仅在用户显式导出/恢复。

    # 自动启动磁力下载器服务（如果已启用）
    def _start_cili_downloader_background():
        try:
            with app.app_context():
                from backend.api.download.services.gopeed_service import _ensure_downloader_ready, _check_cili_enabled
                if _check_cili_enabled():
                    _ensure_downloader_ready()
                    log.info("磁力下载器服务已自动启动")
        except Exception as e:
            log.warning(f"磁力下载器自动启动异常: {e}")

    cili_thread = threading.Thread(target=_start_cili_downloader_background, daemon=True)
    cili_thread.start()

    # 自动启动 Gopeed 下载器服务（如果已启用）
    def _start_gopeed_background():
        try:
            with app.app_context():
                from backend.api.download.services.gopeed_service import _ensure_gopeed_running
                cfg = app.config['CONFIG_MANAGER'].get_server_config()
                if cfg.get('gopeed_downloader_enabled', False) and cfg.get('gopeed_auto_start', True):
                    if _ensure_gopeed_running():
                        log.info("Gopeed 下载器服务已自动启动")
        except Exception as e:
            log.warning(f"Gopeed 自动启动异常: {e}")

    gopeed_thread = threading.Thread(target=_start_gopeed_background, daemon=True)
    gopeed_thread.start()

    # 自动清理超期隔离文件（每天执行一次）
    def _quarantine_cleanup_loop():
        try:
            import time
            from src.core.file.file_security import get_scanner
            while True:
                time.sleep(86400)  # 每 24 小时检查一次
                try:
                    cfg = app.config['CONFIG_MANAGER'].get_server_config()
                    if cfg.get('security_scan_enabled', False):
                        retention = int(cfg.get('quarantine_retention_days', 30))
                        scanner = get_scanner()
                        removed = scanner.cleanup_expired(retention)
                        if removed > 0:
                            log.info(f"隔离区自动清理: 已删除 {removed} 个超期文件")
                except Exception as e:
                    log.warning(f"隔离区自动清理异常: {e}")
        except Exception:
            pass

    cleanup_thread = threading.Thread(target=_quarantine_cleanup_loop, daemon=True)
    cleanup_thread.start()

    # 启动下载流式播放会话清理线程
    try:
        from backend.api.download.services.stream_service import start_cleanup_thread as dl_stream_cleanup_start
        dl_stream_cleanup_start()
    except Exception as e:
        log.warning(f'启动下载流式清理线程失败: {e}')

    # 启动 Web 服务（优先使用 Waitress 生产服务器，兼容热点访问）
    #
    # 线程数默认 4 太少：前端上传默认 4 路并发分片，再叠加页面/海报等常规请求
    # 会把队列打满（实测 waitress.queue depth 一路上涨 → 整站排队）。
    # 这里放到 12（可用环境变量覆盖），线程仅在请求在飞时占用，不常驻消耗。
    #
    # recv_bytes 默认仅 8192 —— waitress 的全部 socket 读取都在单主线程完成，
    # 每 8KB 就要走一轮 Python 层 recv + 缓冲搬运，实测上传播吞吐被钉在 ~80MB/s。
    # 独立基准（curl 单流 300MB，仅收包不落盘）：
    #   8K → 77~109 MB/s | 64K → 112~224 | 256K → 144/234 | 1M → 112/224
    # 取 256K（单流/并发综合最优，且避免过大缓冲放大内存与首包延迟）。
    try:
        _threads = max(4, int(os.environ.get('PCLOUD_SERVER_THREADS', '12')))
        _recv_bytes = max(8192, int(os.environ.get('PCLOUD_RECV_BYTES', str(262144))))
    except (TypeError, ValueError):
        _threads, _recv_bytes = 12, 262144

    exit_code = 0
    try:
        try:
            from waitress import serve
            log.info(f"使用 Waitress 服务器 (threads={_threads}, recv_bytes={_recv_bytes})")
            serve(app, host=host, port=port, threads=_threads, recv_bytes=_recv_bytes)
        except ImportError:
            log.info("Waitress 未安装，使用 Flask 开发服务器（热点连接可能受限）")
            log.info("  推荐安装: pip install waitress")
            app.run(host=host, port=port, debug=False, use_reloader=False)
    except KeyboardInterrupt:
        log.info('收到退出信号，开始清理子进程…')
    except Exception as _e:                      # noqa: BLE001
        log.exception('服务异常退出: %s', _e)
        exit_code = 1
    finally:
        # 必须在 finally 里清理：Ctrl+C / 窗口关闭走的是 KeyboardInterrupt，
        # 以前这些清理语句在 serve() 之后，信号一来就整段跳过，
        # go2rtc / 流式识别 WS 变成孤儿进程挂在后台（用户反馈"退出不干净"的根因）。
        try:
            go2rtc.stop()
        except Exception as _e:                  # noqa: BLE001
            log.warning('停止 go2rtc 失败: %s', _e)
        try:
            from src.core.file.stream_ws_manager import stream_ws
            stream_ws.stop()
        except Exception as _e:                  # noqa: BLE001
            log.warning('停止流式识别 WS 失败: %s', _e)
        try:
            from src.base.logger.access_logger import access_logger
            access_logger.flush()
        except Exception:
            pass

    return exit_code


if __name__ == '__main__':
    raise SystemExit(main())
