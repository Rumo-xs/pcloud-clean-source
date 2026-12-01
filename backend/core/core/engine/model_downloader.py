"""模型下载逻辑 - download_model / delete_model + 镜像源配置"""
import os
import shutil
import threading
import logging

try:
    from huggingface_hub import snapshot_download
    HAS_HF = True
except ImportError:
    HAS_HF = False


MIRROR_DICT = {
    "auto": "自动选择",
    "https://hf-mirror.com": "国内镜像 (hf-mirror.com)",
    "https://hf.xeduapi.com": "学术镜像 (hf.xeduapi.com)",
    "https://hf-api.mirror.ink": "镜像站 (hf-api.mirror.ink)",
    "https://hf.lixk.com": "个人镜像 (hf.lixk.com)",
    "https://huggingface-mirror.com": "备用镜像 (huggingface-mirror.com)",
    "https://huggingface.co": "官方源 (huggingface.co)"
}
MIRROR_CHOICES = list(MIRROR_DICT.keys())


class ModelDownloaderMixin:
    """模型下载 Mixin

    提供模型下载和删除功能，支持多镜像源。
    依赖组合类提供:
    - self.registry (ModelRegistry)
    - self.log, self.hf_token, self.proxies
    - self.map_size(), self._get_model_dir(), self.is_model_downloaded()
    - self._downloading_lock, self._downloading
    """

    def download_model(self, engine_id: str, model_size: str, source: str = 'auto') -> bool:
        info = self.registry.get(engine_id)
        if not info:
            self.log(f"❌ 不支持的引擎: {engine_id}")
            return False

        mapped_size = self.map_size(engine_id, model_size)
        model_info = info.models.get(mapped_size)
        if not model_info:
            self.log(f"❌ 不支持的模型: {model_size} (映射后: {mapped_size})")
            return False

        model_dir = self._get_model_dir(engine_id, mapped_size)
        if self.is_model_downloaded(engine_id, mapped_size):
            self.log(f"✅ 模型 {info.display_name}/{model_size} 已存在")
            return True

        download_key = f"{engine_id}_{mapped_size}"
        with self._downloading_lock:
            if self._downloading.get(download_key):
                self.log(f"⚠️ 模型 {download_key} 正在下载中...")
                return False
            self._downloading[download_key] = True

        try:
            repo_id = info.repo_pattern.format(size=mapped_size) if '{size}' in info.repo_pattern else info.repo_pattern

            if source == 'auto':
                mirrors = [m for m in MIRROR_CHOICES[1:] if m != 'https://huggingface.co']
            else:
                mirrors = [source]

            for mirror in mirrors:
                friendly = MIRROR_DICT.get(mirror, mirror)
                self.log(f"🔄 尝试下载源: {friendly}")

                try:
                    snapshot_download(
                        repo_id,
                        local_dir=model_dir,
                        endpoint=mirror if mirror != 'https://huggingface.co' else None,
                        token=self.hf_token,
                        local_files_only=False,
                        proxies=self.proxies,
                        etag_timeout=30
                    )
                    self.log(f"✅ 模型下载成功 → {model_dir}")
                    return True
                except Exception as e:
                    self.log(f"⚠️ 下载失败: {str(e)[:100]}")

            self.log("❌ 所有镜像下载失败，请检查网络或手动下载")
            return False
        finally:
            with self._downloading_lock:
                self._downloading.pop(download_key, None)

    def delete_model(self, engine_id: str, model_size: str) -> bool:
        mapped_size = self.map_size(engine_id, model_size)
        model_dir = self._get_model_dir(engine_id, mapped_size)
        if os.path.exists(model_dir):
            shutil.rmtree(model_dir)
            self.log(f"🗑️ 已删除模型: {model_dir}")
            return True
        self.log(f"⚠️ 模型目录不存在: {model_dir}")
        return False
