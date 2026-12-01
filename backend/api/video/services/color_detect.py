"""视频色彩类型自动识别（ffprobe + 内容级灰片检测）

用途：滤镜「基础校正 → 素材类型」不再由用户手选，而是程序探测后自动判定。

判据优先级：
  1. transfer_characteristics —— 直接决定「是不是 HDR / 是不是 LOG 曲线」：
       smpte2084 (PQ) / arib-std-b67 (HLG)  → HDR
       bt2020-10 / bt2020-12                → HDR（BT.2020 传输，多为 HDR 母版）
       smpte428 / linear / log100 / log316  → LOG 灰片
  2. 明确的非 HDR/LOG 传输特性（如 bt709）→ SDR Rec.709
     （🔴 优先级必须高于 primaries 旁证：trc=bt709 + prim=bt2020 的矛盾组合
       按 SDR 处理才对 —— 传输特性是比原色更强的证据）
  3. 🔴 10bit 且无有效传输标签 → **内容级灰片检测**（2026-09-29 新增）：
       v1 直接判「疑似 HDR 母版」是错的 —— 相机 log 灰片（S-Log3/C-Log3/V-Log）
       几乎从不写 transfer 标签（它们不是 H.264/H.265 的标准 VUI 值），而真 HDR
       内容几乎必带 PQ/HLG 标签（否则任何播放器都解不对）。用户实锤：
       10bit log 灰片被判成「疑似 HDR」。⇒ 「10bit 无 HDR 标签」判 log 的
       先验概率远高于判 hdr。抽 3 帧统计亮度分布，命中灰片特征 → log（medium）；
       不命中再走 primaries/bt2020 旁证 → hdr。
  4. 兜底 rec709（SDR 普通）

内容级灰片检测原理（_looks_like_log_stats）：
  log 曲线把场景黑抬到 ~12-23% 信号、把场景白压到 ~77-90% —— 全画面既无接近
  纯黑也无接近纯白的像素；而 709/PQ/HLG 的黑都在 ~0（PQ 的 100nit 中灰 ≈ 58%
  信号但黑仍是 0）。所以用 p5/p95 分位数当指纹：
    p5 ≥ 30（11.8%）且 p95 ≤ 212（83%）且 p95-p5 ≥ 60（23.5%，排除雾天/全灰）
  三帧两票命中才判 log（防黑场/转场单帧误判）；抽帧数据不足 → 返回 None 走旁证。

🔴 **ffprobe JSON 字段名的坑（2026-09-29 实测）**：
   ffprobe 输出的是 `color_transfer` / `color_primaries` / `color_space`，
   **不是** ffmpeg CLI 参数名 `transfer_characteristics` / `matrix_coefficients`。
   写错键名会静默拿到 None ⇒ 全部退化成 rec709（不报错，极难发现）。
   ⇒ 本模块同时兼容两套键名。

🔴 **容器/编码对色彩元数据的保留能力（实测，构建测试样本时必读）**：
   - `libx264` + mp4：只能写入 `color_space`，**primaries/transfer 被 muxer 丢弃**
   - `libx265` + mp4：同样丢 primaries/transfer（`-tag:v hvc1` 也救不回来）
   - `libx265` + **mkv**（配 `-x265-params colorprim=..:transfer=..:colormatrix=..`）：**完整保留**
   ⇒ 造 HDR/LOG 测试样本必须用 **MKV 容器**，否则测出来永远是 rec709。

⚠ 关键背景（见 MEMORY-视频与滤镜.md「HDR」节）：
  本库所有转码出口都是 8-bit，且转码链路**不写** color_primaries/-trc/-colorspace
  （ffmpeg 硬编码 `-pix_fmt yuv420p` 时无标签）⇒ 「无标签 8-bit」= 灰片。
  因此 `*_unspecified` 标签**不能**直接判 rec709，需与 pix_fmt 位深联合判断。
"""
from __future__ import annotations

import json
import os
import subprocess

from src.base.paths import BIN_DIR

# ---- 传输特性 → 素材类型 ----
_TRC_HDR = {'smpte2084', 'arib-std-b67', 'smpte-st-2084', 'bt2020-10', 'bt2020-12'}
_TRC_LOG = {'smpte428', 'linear', 'log100', 'log316', 'smpte428_1'}

# ---- 色彩原色 → 素材类型 ----
_PRIM_HDR = {'bt2020', 'bt2020nc', 'bt2020c', 'smpte428'}

# ---- 内容级灰片检测参数 ----
# 阈值依据（2026-09-29 对 64x36 灰度抽帧实测标定）：
#   log10 灰片:  p1=56 p5=58 p50=115 p95=195 p99=198（黑抬升到 ~23%、白压到 ~77%）
#   testsrc2 原生: p1=26 p5=29 p50=112 p95=226 p99=230（合成图的黑不纯,是边界样本）
#   night SDR:   p5=26 p95=226（暗部抬升但高光顶格）
#   真实素材先验: S-Log3 场景黑(0% 反射)≈32/255；709/夜景高光会顶到 240-255。
# ⇒ p5/p95 双门槛 + 动态范围,三帧两票。误判后果可控（medium 置信,UI 可手改）。
_FRAME_W, _FRAME_H = 64, 36          # 抽帧缩放尺寸（统计用，无需清晰度）
_LOG_P5_MIN = 30                     # 11.8%：log 黑抬升下限（S-Log3 纯黑 ≈32；709 暗部 ≈0-16）
_LOG_P95_MAX = 212                   # 83%：log 白上限（S-Log3 90% 白 ≈201；709/夜景高光 240+）
_LOG_DYNAMIC_MIN = 60                # 23.5%：有动态范围，排除雾天/全灰低对比画面
_CONTENT_SAMPLES = 3                 # 抽 3 帧投票
_CONTENT_FFMPEG_TIMEOUT = 3          # 单帧抽取超时（秒）

# 素材类型 → 中文展示名（与前端 <select> 的 value 一一对应）
TYPE_LABELS = {
    'rec709': 'Rec.709 普通',
    'log': 'LOG 灰片',
    'hlg': 'HLG (HDR)',
    'hdr': 'HDR / PQ',
}


def _ffprobe_path() -> str:
    exe = 'ffprobe.exe' if os.name == 'nt' else 'ffprobe'
    p = os.path.join(BIN_DIR, exe)
    return p if os.path.isfile(p) else 'ffprobe'


def _ffmpeg_path() -> str:
    exe = 'ffmpeg.exe' if os.name == 'nt' else 'ffmpeg'
    p = os.path.join(BIN_DIR, exe)
    return p if os.path.isfile(p) else 'ffmpeg'


def _looks_like_log_stats(px: bytes) -> bool:
    """单帧灰度字节（full range 0-255）是否呈 LOG 灰片特征。

    特征：p5 ≥ 30（黑被抬升）且 p95 ≤ 212（高光被压缩）且 p95-p5 ≥ 60（排除全灰）。
    阈值标定数据见模块 docstring「内容级灰片检测参数」。
    """
    if not px:
        return False
    s = sorted(px)
    n = len(s)
    p5 = s[min(n - 1, int(n * 0.05))]
    p95 = s[min(n - 1, int(n * 0.95))]
    return p5 >= _LOG_P5_MIN and p95 <= _LOG_P95_MAX and (p95 - p5) >= _LOG_DYNAMIC_MIN


def _probe_content_log(video_path: str, duration: float):
    """内容级检测：抽 3 帧统计亮度分布，≥2 帧命中灰片特征 → True。

    Returns:
        True/False：抽到 ≥2 帧时的投票结论
        None：抽帧失败/数据不足（调用方应回退元数据旁证，不要当作 False）
    """
    cmd_base = [_ffmpeg_path(), '-v', 'error', '-i', video_path, '-frames:v', '1',
                '-vf', f'scale={_FRAME_W}:{_FRAME_H}:out_range=full,format=gray',
                '-f', 'rawvideo', 'pipe:']
    if duration and duration > 0.4:
        ts = [duration * 0.10, duration * 0.50, duration * 0.85]
    else:
        ts = [0.0]
    hits, frames = 0, 0
    for t in ts:
        cmd = list(cmd_base)
        if t > 0:
            # -ss 放 -i 前快速 seek；超短视频对超出时长的 seek 会输出 0 帧，属正常
            cmd[1:1] = ['-ss', f'{t:.3f}']
        try:
            res = subprocess.run(cmd, capture_output=True, timeout=_CONTENT_FFMPEG_TIMEOUT)
        except Exception:  # noqa: BLE001 - 单帧失败不阻塞，跳过
            continue
        data = res.stdout or b''
        if len(data) < _FRAME_W * _FRAME_H:
            continue
        frames += 1
        if _looks_like_log_stats(data[:_FRAME_W * _FRAME_H]):
            hits += 1
        if frames >= 2 and abs(hits * 2 - frames) >= frames:  # 已定局（2:0 / 2:2 / …）提前收
            break
    if frames < 2:
        return None
    return hits * 2 > frames


def probe_color_info(video_path: str) -> dict:
    """探测视频色彩元信息（单次 ffprobe +（10bit 无标签时）抽帧内容检测）。

    Returns:
        dict: {
          'inputColorSpace': 'rec709'|'log'|'hlg'|'hdr',
          'label': 中文名,
          'confidence': 'high'|'medium'|'low',
          'reason': 判定依据（面向用户/排查）,
          'raw': {transfer, primaries, matrix, pix_fmt, codec, bit_depth},
          'ok': bool
        }
        失败时返回 {'ok': False, 'error': '...', 'inputColorSpace': 'rec709', ...}
    """
    fallback = {
        'ok': False,
        'inputColorSpace': 'rec709',
        'label': TYPE_LABELS['rec709'],
        'confidence': 'low',
        'reason': '探测失败，回退 Rec.709',
        'raw': {},
    }
    if not video_path:
        return {**fallback, 'error': '未提供视频路径'}

    path = os.path.abspath(video_path)
    if not os.path.isfile(path):
        return {**fallback, 'error': f'文件不存在: {path}'}

    cmd = [
        _ffprobe_path(), '-v', 'quiet', '-print_format', 'json',
        '-show_streams', '-show_format', '-select_streams', 'v:0', path,
    ]
    try:
        res = subprocess.run(
            cmd, capture_output=True, text=True, timeout=10,
            encoding='utf-8', errors='replace',
        )
        if res.returncode != 0:
            return {**fallback, 'error': f'ffprobe 退出码 {res.returncode}'}
        parsed = json.loads(res.stdout or '{}') or {}
        streams = parsed.get('streams') or []
        if not streams:
            return {**fallback, 'error': '未找到视频流'}
        st = streams[0]
        try:
            duration = float((parsed.get('format') or {}).get('duration') or 0)
        except (TypeError, ValueError):
            duration = 0.0
    except subprocess.TimeoutExpired:
        return {**fallback, 'error': 'ffprobe 超时'}
    except Exception as e:  # noqa: BLE001 - 任何解析异常都走兜底
        return {**fallback, 'error': f'探测异常: {e}'}

    # ⚠ ffprobe 的 JSON 键是 color_transfer / color_primaries / color_space；
    #   兼容 ffmpeg CLI 风格的 transfer_characteristics / matrix_coefficients 命名。
    trc = (st.get('color_transfer') or st.get('transfer_characteristics') or '').lower()
    prim = (st.get('color_primaries') or '').lower()
    matrix = (st.get('color_space') or st.get('matrix_coefficients') or '').lower()
    pix_fmt = (st.get('pix_fmt') or '').lower()
    codec = (st.get('codec_name') or '').lower()

    # 位深：优先 ffprobe 的 bits_per_raw_sample，其次从 pix_fmt 推断（10le/12le）
    bit_depth = 8
    bprs = str(st.get('bits_per_raw_sample') or '').strip()
    if bprs.isdigit() and int(bprs) in (10, 12):
        bit_depth = int(bprs)
    else:
        for d in ('12', '10'):
            if f'{d}le' in pix_fmt or f'{d}be' in pix_fmt:
                bit_depth = int(d)
                break

    raw = {
        'transfer': trc or '(未标注)',
        'primaries': prim or '(未标注)',
        'matrix': matrix or '(未标注)',
        'pix_fmt': pix_fmt or '(未知)',
        'codec': codec or '(未知)',
        'bit_depth': bit_depth,
    }

    # 归一化：unknown/unspecified/reserved 一律视为「无标签」
    _BLANK = {'', 'unknown', 'unspecified', 'reserved', 'n/a', 'none'}
    trc_known = trc not in _BLANK
    prim_known = prim not in _BLANK

    # ===== 判定 =====
    space, conf, reason = 'rec709', 'low', '未探测到 HDR/LOG 标签，按 SDR Rec.709 处理'

    if trc in _TRC_HDR:
        conf = 'high'
        if trc == 'arib-std-b67':
            space, reason = 'hlg', '传输特性 HLG (arib-std-b67) → HLG (HDR)'
        elif trc in ('bt2020-10', 'bt2020-12'):
            space, reason = 'hlg', f'传输特性 {trc} → BT.2020 HDR'
        else:
            space, reason = 'hdr', f'传输特性 {trc} → PQ (HDR10)'
    elif trc in _TRC_LOG:
        space, conf, reason = 'log', 'high', f'传输特性 {trc} → LOG 灰片'
    elif trc_known:
        # 明确的非 HDR/LOG 传输特性（如 bt709）⇒ 标准 SDR。
        # 🔴 顺序修正（2026-09-29）：此分支必须优先于 primaries 旁证 ——
        #    trc=bt709 + prim=bt2020 是矛盾组合，传输特性是更强证据，按 SDR。
        conf, reason = 'high', f'传输特性 {trc} / 原色 {prim or "未标注"} → SDR Rec.709'
    elif bit_depth >= 10:
        # 🔴 10bit 无 HDR/LOG 传输标签：相机 log 灰片几乎从不写 transfer 标签，
        #    而真 HDR 几乎必带 PQ/HLG 标签 ⇒ 先做内容级灰片检测（2026-09-29，
        #    用户实锤 10bit log 灰片被 v1 判成「疑似 HDR」）。
        is_log = _probe_content_log(path, duration)
        if is_log is True:
            space, conf = 'log', 'medium'
            reason = (f'无传输标签 + {bit_depth}bit + 画面呈灰片特征'
                      '（暗部抬升、高光不过曝）→ LOG 灰片')
        elif prim_known and prim in _PRIM_HDR:
            space, conf = 'hdr', 'medium'
            reason = f'原色 {prim} + {bit_depth}bit（传输特性缺失、画面非灰片）→ HDR 母版'
        else:
            space, conf = 'hdr', 'low'
            reason = f'无色彩标签但为 {bit_depth}bit（画面非灰片）→ 疑似 HDR（建议人工确认）'
    elif prim_known and prim in _PRIM_HDR:
        space, conf, reason = 'hlg', 'medium', f'原色 {prim}（传输特性缺失、8bit）→ 按 HLG 宽色域处理'
    else:
        space, conf = 'rec709', 'medium'
        reason = '无色彩标签的 8-bit SDR' if pix_fmt else '无色彩标签，按 SDR 处理'

    return {
        'ok': True,
        'inputColorSpace': space,
        'label': TYPE_LABELS.get(space, space),
        'confidence': conf,
        'reason': reason,
        'raw': raw,
    }
