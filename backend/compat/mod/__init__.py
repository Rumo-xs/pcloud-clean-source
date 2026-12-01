import sys

class _ModuleRedirect:
    def __init__(self, module_path):
        self._module_path = module_path
    
    def __getattr__(self, name):
        full_path = f"{self._module_path}.{name}"
        if full_path not in sys.modules:
            try:
                __import__(full_path)
            except ImportError:
                raise AttributeError(f"module '{self._module_path}' has no attribute '{name}'")
        return sys.modules[full_path]

sys.modules['mod.config_manager'] = _ModuleRedirect('src.base.config')
sys.modules['mod.user_manager'] = _ModuleRedirect('src.control.access')
sys.modules['mod.hardware_info'] = _ModuleRedirect('src.control.hardware')
sys.modules['mod.env_diagnoser'] = _ModuleRedirect('src.control.hardware')
sys.modules['mod.system_monitor'] = _ModuleRedirect('src.control.monitor')
sys.modules['mod.resource_controller'] = _ModuleRedirect('src.control.monitor')
sys.modules['mod.monitor'] = _ModuleRedirect('src.control.monitor')
sys.modules['mod.media_scanner'] = _ModuleRedirect('src.core.media')
sys.modules['mod.music_manager'] = _ModuleRedirect('src.core.media')
sys.modules['mod.frame_indexer'] = _ModuleRedirect('src.core.media')
sys.modules['mod.duration_detector'] = _ModuleRedirect('src.core.media')
sys.modules['mod.i18n'] = _ModuleRedirect('src.core.media')
sys.modules['mod.hls_manager'] = _ModuleRedirect('src.core.task')
sys.modules['mod.subtitle_manager'] = _ModuleRedirect('src.core.task')
sys.modules['mod.auto_subtitle'] = _ModuleRedirect('src.core.task')
sys.modules['mod.asr_engine'] = _ModuleRedirect('src.core.engine')
sys.modules['mod.subtitle_engine'] = _ModuleRedirect('src.core.engine')
sys.modules['mod.engine_downloader'] = _ModuleRedirect('src.core.engine')
sys.modules['mod.model_manager'] = _ModuleRedirect('src.core.engine')
sys.modules['mod.smart_engine'] = _ModuleRedirect('src.core.engine')
sys.modules['mod.ai_translator'] = _ModuleRedirect('src.core.engine')
sys.modules['mod.local_translator'] = _ModuleRedirect('src.core.engine')
sys.modules['mod.translator_adapter'] = _ModuleRedirect('src.core.engine')
sys.modules['mod.file_manager'] = _ModuleRedirect('src.core.file')
sys.modules['mod.trash_manager'] = _ModuleRedirect('src.core.file')
sys.modules['mod.share_manager'] = _ModuleRedirect('src.core.file')
sys.modules['mod.aria2_manager'] = _ModuleRedirect('src.core.file')
sys.modules['mod.download_manager'] = _ModuleRedirect('src.core.file')
sys.modules['mod.go2rtc_manager'] = _ModuleRedirect('src.core.file')
sys.modules['mod.user_data'] = _ModuleRedirect('src.base.storage')
sys.modules['mod.playback_history'] = _ModuleRedirect('src.base.storage')
sys.modules['mod.csrf'] = _ModuleRedirect('src.control.security')
sys.modules['mod.decorators'] = _ModuleRedirect('src.control.security')
sys.modules['mod.error_codes'] = _ModuleRedirect('src.base.logger')

from src.base.config.config_manager import ConfigManager
from src.control.access.user_manager import UserManager
from src.control.hardware.hardware_info import CPUInfo, GPUInfo, MemoryInfo, SystemLoad, HardwareDetector
from src.control.hardware.env_diagnoser import EnvDiagnoser
from src.control.monitor.system_monitor import SystemMonitor
from src.control.monitor.resource_controller import TranscodeTask, FFmpegPreset, ResourceController
from src.core.media.media_scanner import MediaScanner
from src.core.media.music_manager import MusicManager
from src.core.media.frame_indexer import FrameIndexer
from src.core.media.duration_detector import DurationDetector
from src.core.media.i18n import set_language, get_language, t, get_available_languages
from src.core.task.hls_manager import StreamingSession, HLSManager
from src.core.task.subtitle_manager import SubtitleTask, SubtitleManager
from src.core.task.auto_subtitle import AutoSubtitleMonitor
from src.core.engine.asr_engine import _ASRInfoWrapper, ASRCloudEngine
from src.core.engine.subtitle_engine import _InfoWrapper, SubtitleEngine
from src.core.engine.engine_downloader import EngineDownloader
from src.core.engine.model_manager import ModelInfo, EngineInfo, ModelRegistry, ModelManager
from src.core.engine.smart_engine import HardwareInfo, SmartEngine
from src.core.engine.ai_translator import AITranslator
from src.core.engine.local_translator import LocalTranslator
try:
    from src.core.engine.translator_adapter import VideoTransTranslator
except ImportError:
    VideoTransTranslator = None
from src.core.file.file_manager import FileManager
from src.core.file.trash_manager import TrashManager
from src.core.file.share_manager import ShareManager
from src.core.file.aria2_manager import Aria2Manager
from src.core.file.download_manager import DownloadManager
from src.core.file.go2rtc_manager import Go2RTCManager
from src.base.storage.user_data import UserDataManager
from src.base.storage.playback_history import PlaybackHistory
from src.control.security.csrf import generate_csrf_token, validate_csrf
from src.control.security.decorators import require_login, require_permission
from src.base.logger.error_codes import error_response

__all__ = [
    'ConfigManager', 'UserManager', 'CPUInfo', 'GPUInfo', 'MemoryInfo', 'SystemLoad',
    'HardwareDetector', 'EnvDiagnoser', 'SystemMonitor', 'TranscodeTask', 'FFmpegPreset',
    'ResourceController', 'MediaScanner', 'MusicManager', 'FrameIndexer', 'DurationDetector',
    'set_language', 'get_language', 't', 'get_available_languages', 'StreamingSession',
    'HLSManager', 'SubtitleTask', 'SubtitleManager', 'AutoSubtitleMonitor', '_ASRInfoWrapper',
    'ASRCloudEngine', '_InfoWrapper', 'SubtitleEngine', 'EngineDownloader', 'ModelInfo',
    'EngineInfo', 'ModelRegistry', 'ModelManager', 'HardwareInfo', 'SmartEngine', 'AITranslator',
    'LocalTranslator', 'VideoTransTranslator', 'FileManager', 'TrashManager', 'ShareManager',
    'Aria2Manager', 'DownloadManager', 'Go2RTCManager', 'UserDataManager', 'PlaybackHistory',
    'generate_csrf_token', 'validate_csrf', 'require_login', 'require_permission', 'error_response'
]
