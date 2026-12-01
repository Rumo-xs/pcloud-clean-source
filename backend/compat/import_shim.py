"""
Import Shim: 旧 src/ 下的模块路径，如果有朝一日 JUNCTION 缺失可作为备用。
当前 JUNCTION(src→backend/core) 完全工作，本文件目前只做可选备用转发，
不 monkey-patch sys.modules（避免副作用）。
使用方式（仅当 JUNCTION 故障时启用）：
  import backend.compat.import_shim; backend.compat.import_shim.patch_all()
"""
import sys

_COMPAT_MAP = {
    'src.core.video': 'backend.core.video',
    'src.core.video.ffprobe': 'backend.core.video.ffprobe',
    'src.core.video.thumbnail_generator': 'backend.core.video.thumbnail_generator',
    'src.core.video.path_resolver': 'backend.core.video.path_resolver',
}

def patch_all() -> None:
    """仅 JUNCTION 故障时调用：把 3 个 compat 入口绑定到 sys.modules"""
    for old, new in _COMPAT_MAP.items():
        try:
            mod = __import__(new, fromlist=['*'])
            sys.modules[old] = mod
        except ImportError:
            pass
