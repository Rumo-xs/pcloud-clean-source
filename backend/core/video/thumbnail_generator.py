"""缩略图 / 海报生成工具：封装 ffmpeg 生成单张缩略图 + 批量拼接网格

零 Flask 依赖；PIL/Pillow 为可选依赖（缺失时 generate_thumbnail_grid 不拼网格但不抛异常）。

海报规则（2026-09-15 业务约定）：
    视频未刮削出海报时，自动截取**第 40 秒**的一帧作为海报；
    总时长不足 40 秒则截取**第 1 秒**的画面。见 generate_poster_frame()。
"""
from __future__ import annotations

import math
import os
import shutil
import subprocess
import tempfile

from src.base.paths import BIN_DIR

# ===== 自动海报截帧位置（业务约定）=====
POSTER_SEEK_SEC = 40.0        # 时长足够时取第 40 秒
POSTER_SHORT_SEEK_SEC = 1.0   # 总时长不足 40 秒时改取第 1 秒


def _get_ffmpeg_path() -> str:
    is_win = os.name == 'nt'
    exe_name = 'ffmpeg.exe' if is_win else 'ffmpeg'

    p = os.path.join(BIN_DIR, exe_name)
    if os.path.isfile(p):
        return p
    found = shutil.which('ffmpeg')
    return found or ''


def generate_thumbnail(
    video_path: str,
    output_path: str,
    seek_sec: float = 5,
    size: tuple[int, int] = (320, 180)
) -> tuple[bool, str]:
    """调用 ffmpeg 从视频中抽取 1 帧生成缩略图。

    Args:
        video_path: 输入视频路径（必须是存在的文件）
        output_path: 输出缩略图路径（建议 .jpg 或 .png）
        seek_sec: 跳转到第 N 秒再截图（避免全黑片头）
        size: (width, height) 输出像素尺寸

    Returns:
        (success: bool, output_path: str)
    """
    video_path = os.path.abspath(video_path)
    output_path = os.path.abspath(output_path)

    if not os.path.isfile(video_path):
        return False, output_path

    ffmpeg = _get_ffmpeg_path()
    if not ffmpeg:
        return False, output_path

    os.makedirs(os.path.dirname(output_path) or '.', exist_ok=True)
    w, h = size

    try:
        result = subprocess.run(
            [
                ffmpeg,
                '-y',
                '-hide_banner',
                '-loglevel', 'error',
                '-ss', str(seek_sec),
                '-i', video_path,
                '-frames:v', '1',
                '-vf', f'scale={w}:{h}:force_original_aspect_ratio=decrease,pad={w}:{h}:(ow-iw)/2:(oh-ih)/2:color=black',
                '-q:v', '5',
                output_path
            ],
            capture_output=True,
            text=True,
            timeout=60,
            encoding='utf-8',
            errors='replace'
        )
        ok = (result.returncode == 0) and os.path.isfile(output_path)
        return ok, output_path
    except subprocess.TimeoutExpired:
        return False, output_path
    except Exception:
        return False, output_path


def generate_thumbnail_grid(
    video_paths: list[str],
    output_path: str,
    cols: int = 5,
    cell_size: tuple[int, int] = (160, 90),
    seek_sec: float = 5
) -> tuple[bool, str]:
    """批量生成缩略图并拼接成网格（扇子海报基础函数）。

    若 Pillow 未安装 → 不拼网格，直接返回 (False, output_path)，不抛异常。

    Args:
        video_paths: 视频路径列表
        output_path: 拼接后网格图片输出路径
        cols: 网格列数
        cell_size: 单张缩略图尺寸
        seek_sec: 每张截图跳转秒数

    Returns:
        (success: bool, output_path: str)
    """
    output_path = os.path.abspath(output_path)
    if not video_paths:
        return False, output_path

    try:
        from PIL import Image  # type: ignore
    except ImportError:
        return False, output_path

    n = len(video_paths)
    rows = math.ceil(n / cols)
    cw, ch = cell_size
    grid_w = cw * cols
    grid_h = ch * rows

    ok_count = 0
    tmp_files: list[str] = []
    tmpdir = tempfile.mkdtemp(prefix='thumb_grid_')
    try:
        grid = Image.new('RGB', (grid_w, grid_h), (0, 0, 0))

        for idx, vp in enumerate(video_paths):
            ext = '.jpg'
            tmp_out = os.path.join(tmpdir, f't_{idx:04d}{ext}')
            ok, _ = generate_thumbnail(vp, tmp_out, seek_sec=seek_sec, size=cell_size)
            if ok and os.path.isfile(tmp_out):
                tmp_files.append(tmp_out)
                try:
                    thumb = Image.open(tmp_out)
                    thumb.thumbnail(cell_size)
                    r, c = divmod(idx, cols)
                    x = c * cw + (cw - thumb.width) // 2
                    y = r * ch + (ch - thumb.height) // 2
                    grid.paste(thumb, (x, y))
                    ok_count += 1
                except Exception:
                    pass

        if ok_count == 0:
            return False, output_path

        os.makedirs(os.path.dirname(output_path) or '.', exist_ok=True)
        grid.save(output_path, 'JPEG', quality=90)
        return os.path.isfile(output_path), output_path
    finally:
        for f in tmp_files:
            try:
                if os.path.isfile(f):
                    os.remove(f)
            except Exception:
                pass
        try:
            shutil.rmtree(tmpdir, ignore_errors=True)
        except Exception:
            pass


def _probe_duration(video_path: str) -> float:
    """用 ffprobe 探测视频时长（秒）。失败返回 0（由调用方兜底）。"""
    ffmpeg_dir = os.path.dirname(_get_ffmpeg_path()) or '.'
    ffprobe = os.path.join(ffmpeg_dir, 'ffprobe.exe' if os.name == 'nt' else 'ffprobe')
    if not os.path.isfile(ffprobe):
        found = shutil.which('ffprobe')
        if not found:
            return 0.0
        ffprobe = found
    try:
        result = subprocess.run(
            [ffprobe, '-v', 'error', '-show_entries', 'format=duration',
             '-of', 'default=noprint_wrappers=1:nokey=1', video_path],
            capture_output=True, text=True, timeout=15,
            encoding='utf-8', errors='replace'
        )
        if result.returncode != 0:
            return 0.0
        text = (result.stdout or '').strip()
        if not text:
            return 0.0
        return float(text.splitlines()[0])
    except Exception:
        return 0.0


def _extract_frame(ffmpeg: str, video_path: str, output_path: str, seek_sec) -> bool:
    """ffmpeg 抽 1 帧写 output_path（原分辨率）。seek_sec 为 None 时不定位（取首帧）。

    成功返回 True。定位超过文件末尾、或少数不能 seek 的封装（实测某批 MJPEG/AVI
    在 -ss 后解码即报 "Non full-range YUV is non-standard" 而失败，不 seek 却能正常
    解出首帧）都以"是否产出文件"为准判定。
    """
    cmd = [ffmpeg, '-y', '-hide_banner', '-loglevel', 'error']
    if seek_sec is not None:
        cmd += ['-ss', str(seek_sec)]
    cmd += ['-i', video_path, '-frames:v', '1', '-q:v', '3', output_path]
    try:
        subprocess.run(cmd, capture_output=True, text=True, timeout=60,
                       encoding='utf-8', errors='replace')
    except Exception:
        return False
    # 不依赖 returncode：定位越界时 ffmpeg 可能返回 0 但不产出文件
    return os.path.isfile(output_path) and os.path.getsize(output_path) > 0


def generate_poster_frame(
    video_path: str,
    output_path: str,
    seek_sec: float = POSTER_SEEK_SEC,
    short_seek_sec: float = POSTER_SHORT_SEEK_SEC,
    info: dict | None = None,
) -> tuple[bool, str]:
    """按「40 秒规则」抽取单帧作为视频海报。

    规则（业务约定）：总时长 ≥ 40s → 取第 40 秒；< 40s（含时长探测失败）→ 取第 1 秒。
    输出为与源同分辨率的单帧 JPEG，不缩放——卡片放大/悬浮预览都需要足够清晰度。
    第 40 秒定位不到画面时（容器时长元数据不准等）自动回退到第 1 秒再试一次。

    Args:
        video_path: 输入视频路径（必须存在）
        output_path: 输出海报路径（.jpg）
        seek_sec: 正常截取位置（秒），默认 40
        short_seek_sec: 时长不足时的截取位置（秒），默认 1
        info: 可选输出字典，回填 {'duration': float, 'seek': float} 便于日志/诊断

    Returns:
        (success: bool, output_path: str)
    """
    video_path = os.path.abspath(video_path)
    output_path = os.path.abspath(output_path)

    if not os.path.isfile(video_path):
        return False, output_path

    ffmpeg = _get_ffmpeg_path()
    if not ffmpeg:
        return False, output_path

    os.makedirs(os.path.dirname(output_path) or '.', exist_ok=True)
    if os.path.isfile(output_path):
        try:
            os.remove(output_path)   # 避免定位失败时误把旧图当成功
        except OSError:
            pass

    try:
        duration = _probe_duration(video_path)
        # duration == 0 表示探测失败（未知），不能当作"短视频"——可能是容器没写时长
        # 的超长视频；此时仍先试第 40 秒，失败了再逐级回退。
        short = 0 < duration < seek_sec
        target = short_seek_sec if short else seek_sec
        if info is not None:
            info['duration'] = duration
            info['seek'] = target
        if _extract_frame(ffmpeg, video_path, output_path, target):
            return True, output_path
        if target != short_seek_sec:
            # 时长不可信（元数据偏大/未写）或第 40 秒已超片尾 → 回退短位置
            if info is not None:
                info['seek'] = short_seek_sec
            if _extract_frame(ffmpeg, video_path, output_path, short_seek_sec):
                return True, output_path
        # 末级兜底：该封装不支持 seek（实测某批 MJPEG/AVI 一 seek 就解码报错）
        if info is not None:
            info['seek'] = None
        if _extract_frame(ffmpeg, video_path, output_path, None):
            return True, output_path
    except Exception:
        pass
    return False, output_path
