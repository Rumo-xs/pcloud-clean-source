"""字幕下载器多源聚合器
聚合 avsubtitles + OpenSubtitles + 射手网 + 侧载的字幕插件（kind=subtitle）。

⚠ 合规说明：迅雷字幕源（api-shoulei-ssl.xunlei.com）**已从主程序移除**，
改由 `external/Plugin/xunlei_subtitle/` 以插件形式侧载，默认不存在。
"""
import os
import threading
from typing import List, Dict, Optional
from urllib.parse import quote

import requests

from .subtitle_source_base import (
    DEFAULT_HEADERS,
    SEARCH_TIMEOUT,
    DOWNLOAD_TIMEOUT,
    _clean_keyword,
    _lang_score,
    _log,
)
from .subtitle_avsub import AvSubtitlesSource
from .subtitle_opensubtitles import OpenSubtitlesSource
from .subtitle_assrt import ShooterSource


class SubtitleDownloader:
    """在线字幕下载器（多源聚合：迅雷 + avsubtitles + OpenSubtitles + 射手网）"""

    _instance = None
    _lock = threading.Lock()

    def __new__(cls):
        with cls._lock:
            if cls._instance is None:
                cls._instance = super().__new__(cls)
                cls._instance._initialized = False
            return cls._instance

    def __init__(self):
        if self._initialized:
            return
        self._initialized = True
        self.session = requests.Session()
        self.session.headers.update(DEFAULT_HEADERS)
        self.avsub = AvSubtitlesSource(self.session)
        self.opensubtitles = OpenSubtitlesSource(self.session)
        self.shooter = ShooterSource(self.session)
        # 字幕源开关（默认：插件 + avsubtitles 开，另外两个需凭据）
        self.source_flags = {
            'plugin': True,        # 侧载的字幕插件（kind=subtitle）
            'avsub': True,
            'opensubtitles': False,
            'shooter': False,
        }
        _log.info('字幕下载器初始化完成（插件 + avsubtitles + OpenSubtitles + 射手网）')

    def update_config(self, config: dict):
        """根据配置更新字幕源开关和 API 凭证"""
        self.source_flags['plugin'] = bool(config.get('subtitle_source_plugin_enabled', True))
        self.source_flags['avsub'] = bool(config.get('subtitle_source_avsub_enabled', True))
        self.source_flags['opensubtitles'] = bool(config.get('subtitle_source_opensubtitles_enabled', False))
        self.source_flags['shooter'] = bool(config.get('subtitle_source_shooter_enabled', False))
        self.opensubtitles.set_api_key(config.get('opensubtitles_api_key', ''))
        self.shooter.set_token(config.get('assrt_api_token', ''))
        _log.info(f'字幕源配置已更新: {self.source_flags}')

    # ===== 搜索（多源聚合）=====
    def search(self, keyword: str, timeout: int = SEARCH_TIMEOUT) -> List[Dict]:
        """
        搜索字幕（根据开关启用状态聚合多个字幕源）
        :param keyword: 搜索关键词（视频文件名或关键词）
        :return: 字幕列表，每项包含 name/ext/languages/duration/url/score/source 等
        """
        results = []
        errors = []
        threads = []

        def make_worker(func, target_list, err_list, name):
            def worker():
                try:
                    subs = func()
                    target_list.extend(subs)
                except Exception as e:
                    err_list.append(f'{name}: {e}')
            return worker

        tasks = []
        if self.source_flags.get('plugin', True):
            # 侧载的字幕插件（kind=subtitle），每个插件一个 worker
            for _p in self._subtitle_plugins():
                tasks.append((_p.name or _p.id, make_worker(
                    lambda p=_p: self._search_plugin(p, keyword, timeout),
                    results, errors, _p.id)))
        if self.source_flags.get('avsub', True):
            tasks.append(('avsubtitles', make_worker(
                lambda: self.avsub.search(keyword, timeout), results, errors, 'avsubtitles')))
        if self.source_flags.get('opensubtitles', False):
            tasks.append(('OpenSubtitles', make_worker(
                lambda: self.opensubtitles.search(keyword, timeout), results, errors, 'OpenSubtitles')))
        if self.source_flags.get('shooter', False):
            tasks.append(('射手网', make_worker(
                lambda: self.shooter.search(keyword, timeout), results, errors, '射手网')))

        if not tasks:
            _log.warning('所有字幕源均已关闭，无法搜索')
            return []

        # 并行搜索
        thread_list = []
        for name, worker in tasks:
            t = threading.Thread(target=worker, daemon=True, name=f'sub-search-{name}')
            t.start()
            thread_list.append(t)
        for t in thread_list:
            t.join(timeout=timeout + 10)

        if errors:
            _log.warning(f'部分字幕源搜索出错: {errors}')

        _log.info(f'多源聚合搜索到 {len(results)} 个字幕')
        return results

    # ===== 插件源（侧载，kind=subtitle）=====
    def _subtitle_plugins(self) -> list:
        """发现 kind=subtitle 且可用的侧载插件。

        registry 只做文件系统扫描（不联网、不起进程），可安全在请求线程调用；
        每次搜索都重新发现，插件放进目录后无需重启即可生效。
        """
        try:
            from backend.api.plugin.registry import discover_plugins
            return [
                p for p in discover_plugins()
                if (getattr(p, 'kind', '') == 'subtitle'
                    and getattr(p, 'available', False)
                    and getattr(p, 'exec_file', ''))
            ]
        except Exception as e:
            _log.warning(f'字幕插件发现失败: {e}')
            return []

    def _search_plugin(self, plugin, keyword: str, timeout: int) -> List[Dict]:
        """调用插件的 search 命令（形态 A：一次性 CLI + --json）。"""
        try:
            from backend.api.plugin.runner import run_json, PluginError
        except Exception as e:
            _log.warning(f'插件调用器不可用: {e}')
            return []

        try:
            data = run_json(
                plugin.exec_file,
                'search', '--keyword', keyword,
                timeout=timeout + 5,
                log_tag=f'subtitle_plugin:{plugin.id}',
            )
        except PluginError as e:
            _log.warning(f'{plugin.id} 调用失败: {e}')
            return []
        except Exception as e:
            _log.warning(f'{plugin.id} 异常: {e}')
            return []

        items = (data or {}).get('items') or []
        for it in items:
            if isinstance(it, dict):
                it.setdefault('source', plugin.id)
        _log.info(f'{plugin.id} 搜到 {len(items)} 个字幕')
        return items

    # ===== 下载 =====
    def download(self, subtitle_url: str, save_path: str, timeout: int = DOWNLOAD_TIMEOUT) -> bool:
        """
        下载字幕文件到指定路径
        支持迅雷直链、avsubtitles、OpenSubtitles、射手网
        :return: 成功与否
        """
        # avsubtitles 源
        if subtitle_url.startswith('avsubtitles:'):
            return self.avsub.download(subtitle_url, save_path, timeout)

        # OpenSubtitles 源
        if subtitle_url.startswith('opensubtitles:'):
            return self.opensubtitles.download(subtitle_url, save_path, timeout)

        # 射手网源
        if subtitle_url.startswith('shooter:'):
            return self.shooter.download(subtitle_url, save_path, timeout)

        # 迅雷源（直链）
        try:
            r = self.session.get(subtitle_url, timeout=timeout, stream=True)
            if r.status_code != 200:
                _log.warning(f'下载失败 HTTP {r.status_code}')
                return False
            os.makedirs(os.path.dirname(save_path), exist_ok=True)
            with open(save_path, 'wb') as f:
                for chunk in r.iter_content(chunk_size=8192):
                    if chunk:
                        f.write(chunk)
            _log.info(f'字幕已保存: {save_path}')
            return True
        except requests.Timeout:
            _log.error('下载超时')
            return False
        except (OSError, IOError) as e:
            _log.error(f'保存文件失败: {e}')
            return False
        except Exception as e:
            _log.error(f'下载出错: {e}')
            return False

    # ===== 自动匹配下载 =====
    def auto_match(self, video_path: str, save_dir: Optional[str] = None,
                   prefer_lang: str = '简体', overwrite: bool = False) -> Dict:
        """
        自动搜索并下载最佳匹配字幕
        :param video_path: 视频文件路径
        :param save_dir: 保存目录（None 则与视频同目录）
        :param prefer_lang: 偏好语言
        :param overwrite: 是否覆盖已有字幕
        :return: {success, saved_path, subtitle, reason}
        """
        video_name = os.path.basename(video_path)
        video_base = os.path.splitext(video_name)[0]

        # 搜索
        subs = self.search(video_path)
        if not subs:
            return {'success': False, 'reason': '未找到字幕', 'subtitles': []}

        # 按语言优先级 + 分数排序
        def sort_key(s):
            lang_s = _lang_score(s.get('languages'))
            # 偏好语言加分
            if prefer_lang and prefer_lang in (s.get('languages') or []):
                lang_s -= 0.5
            score = -(s.get('score') or 0)
            mt_penalty = 1 if s.get('mt') else 0  # 人工翻译优先于机器翻译
            return (lang_s, mt_penalty, score)

        subs_sorted = sorted(subs, key=sort_key)
        best = subs_sorted[0]

        # 保存路径
        if save_dir is None:
            save_dir = os.path.dirname(video_path)
        ext = best.get('ext', 'srt')
        if not ext.startswith('.'):
            ext = '.' + ext
        save_path = os.path.join(save_dir, video_base + ext)

        # 重名处理
        if os.path.exists(save_path) and not overwrite:
            i = 1
            while os.path.exists(os.path.join(save_dir, f'{video_base}.{i}{ext}')):
                i += 1
            save_path = os.path.join(save_dir, f'{video_base}.{i}{ext}')

        ok = self.download(best['url'], save_path)
        if ok:
            return {
                'success': True,
                'saved_path': save_path,
                'subtitle': best,
                'all_count': len(subs),
            }
        return {'success': False, 'reason': '下载失败', 'subtitle': best, 'all_count': len(subs)}

    # ===== 批量自动下载 =====
    def batch_auto_match(self, video_paths: List[str], save_dir: Optional[str] = None,
                         prefer_lang: str = '简体', overwrite: bool = False,
                         max_workers: int = 3) -> List[Dict]:
        """
        批量自动匹配下载字幕
        :return: 每个视频的结果列表
        """
        results = [None] * len(video_paths)
        sem = threading.Semaphore(max(1, max_workers))

        def worker(idx, vp):
            with sem:
                results[idx] = self.auto_match(vp, save_dir, prefer_lang, overwrite)

        threads = []
        for i, vp in enumerate(video_paths):
            t = threading.Thread(target=worker, args=(i, vp), daemon=True)
            t.start()
            threads.append(t)
        for t in threads:
            t.join()
        return results


def get_downloader() -> SubtitleDownloader:
    """获取字幕下载器单例"""
    return SubtitleDownloader()
