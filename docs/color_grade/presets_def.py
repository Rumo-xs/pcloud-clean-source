# -*- coding: utf-8 -*-
"""「通透舒服光影」四个预设的数据定义（一级定调 profile + 滑块/空间算子预设）。

参数取值依据：docs/color_grade/analyze_refs.py 对 5 张参考图的量化分析结果
（双端无裁切 / 黑点微抬 / 中调上提 / 低饱和+强调色 / 高光暖暗部冷 / 肤色高亮低对比）。

profile 字段语义见 grade_engine.T_lut；preset 字段语义见 runtime.js FILTER_PARAMS。
"""

# ============ 一级定调（逐像素可烘焙为 .cube） ============
PROFILES = {
    'tg_clear': {
        'title': '通透自然 Clear',
        'desc': '通用：双端保住细节、中调上提、肤色微暖，任何素材都不会翻车',
        'temp': 0, 'tint': 0, 'exposure': 0,
        'veil': 0.018, 'shoulder_t': 0.78, 'shoulder_k': 3.0, 'black_lift': 0.004,
        'mid_gamma': 1.00, 's_curve': 0.22,
        'hi_hue': 42, 'hi_sat': 0.050, 'sh_hue': 210, 'sh_sat': 0.050,
        'sat_scale': 1.00, 'vib': 0.20,
        'skin': {'lift': 0.025, 'warm': 0.020, 'desat': 0.030, 'mask': 0.90},
    },
    'tg_cream': {
        'title': '奶油柔光 Cream',
        'desc': '室内/人像特写：中高调抬亮、柔光扩散、皮肤白皙自带光感',
        'temp': 6, 'tint': 4, 'exposure': 3,
        'veil': 0.012, 'shoulder_t': 0.72, 'shoulder_k': 2.6, 'black_lift': 0.007,
        'mid_gamma': 1.08, 's_curve': 0.16,
        'hi_hue': 35, 'hi_sat': 0.075, 'sh_hue': 25, 'sh_sat': 0.030,
        'sat_scale': 0.96, 'vib': 0.22,
        'skin': {'lift': 0.050, 'warm': 0.030, 'desat': 0.080, 'mask': 1.00},
    },
    'tg_jp': {
        'title': '日系清透 Japanese',
        'desc': '户外日光：冷青暗部 + 干净高光，通透感最强',
        'temp': -5, 'tint': 0, 'exposure': 2,
        'veil': 0.018, 'shoulder_t': 0.80, 'shoulder_k': 3.4, 'black_lift': 0.010,
        'mid_gamma': 1.06, 's_curve': 0.20,
        'hi_hue': 45, 'hi_sat': 0.030, 'sh_hue': 215, 'sh_sat': 0.090,
        'sat_scale': 0.97, 'vib': 0.20,
        'skin': {'lift': 0.040, 'warm': 0.015, 'desat': 0.050, 'mask': 0.90},
    },
    'tg_night': {
        'title': '暗部透亮 Night',
        'desc': '暗光/室内：强去纱 + 暗部抬亮但保留黑密度，闷片救回',
        'temp': 2, 'tint': 0, 'exposure': 4,
        'veil': 0.026, 'shoulder_t': 0.74, 'shoulder_k': 2.8, 'black_lift': 0.006,
        'mid_gamma': 1.14, 's_curve': 0.24,
        'hi_hue': 38, 'hi_sat': 0.060, 'sh_hue': 212, 'sh_sat': 0.120,
        'sat_scale': 0.98, 'vib': 0.22,
        'skin': {'lift': 0.040, 'warm': 0.020, 'desat': 0.060, 'mask': 1.00},
    },
}

# ============ 滑块 + 空间算子预设（与 LUT 叠加：LUT 定调，本层管质感） ============
PRESETS = {
    'tg_clear': {
        'name': '通透自然', 'lutId': 'tg_clear', 'lutStrength': 100,
        'params': {
            'exposure': 2, 'contrast': 3, 'highlights': -8, 'shadows': 6,
            'whites': -4, 'blacks': -4, 'saturation': 0, 'vibrance': 12, 'clarity': -3,
            'localContrast': 30, 'localContrastRadius': 0.012,
            'dehaze': 22, 'dehazeRadius': 0.020, 'bloom': 8, 'skinSmooth': 20,
            'sharpen': 10, 'usmRadius': 5, 'usmThreshold': 8, 'vignette': 8, 'grain': 0,
        },
    },
    'tg_cream': {
        'name': '奶油柔光', 'lutId': 'tg_cream', 'lutStrength': 100,
        'params': {
            'exposure': 3, 'contrast': -2, 'highlights': -6, 'shadows': 8,
            'whites': -2, 'blacks': 3, 'saturation': -2, 'vibrance': 16, 'clarity': -6,
            'localContrast': 8, 'localContrastRadius': 0.016,
            'dehaze': 6, 'dehazeRadius': 0.024, 'bloom': 14, 'skinSmooth': 35,
            'sharpen': 6, 'usmRadius': 4, 'usmThreshold': 10, 'vignette': 10,
            'grain': 5,
        },
    },
    'tg_jp': {
        'name': '日系清透', 'lutId': 'tg_jp', 'lutStrength': 100,
        'params': {
            'exposure': 4, 'contrast': 2, 'highlights': -6, 'shadows': 8,
            'whites': 2, 'blacks': 4, 'saturation': 0, 'vibrance': 14, 'clarity': -2,
            'localContrast': 16, 'localContrastRadius': 0.012,
            'dehaze': 18, 'dehazeRadius': 0.020, 'bloom': 10, 'skinSmooth': 28,
            'sharpen': 12, 'usmRadius': 5, 'usmThreshold': 8, 'vignette': 6, 'grain': 0,
        },
    },
    'tg_night': {
        'name': '暗部透亮', 'lutId': 'tg_night', 'lutStrength': 100,
        'params': {
            'exposure': 5, 'contrast': 6, 'highlights': -10, 'shadows': 10,
            'whites': -6, 'blacks': -6, 'saturation': 2, 'vibrance': 16, 'clarity': 2,
            'localContrast': 24, 'localContrastRadius': 0.014,
            'dehaze': 24, 'dehazeRadius': 0.022, 'bloom': 12, 'skinSmooth': 18,
            'sharpen': 8, 'usmRadius': 4, 'usmThreshold': 12, 'vignette': 6, 'grain': 8,
        },
    },
}


def degrade_flat(img):
    """合成"典型平片"：模拟手机/室内直出 + 雾感（低对比、黑点浮起、偏黄绿、高光溢出）。"""
    import numpy as np
    from grade_engine import linear_to_srgb, srgb_to_linear
    c = np.clip(np.asarray(img, dtype=np.float32), 0, 1)
    lin = srgb_to_linear(c)
    lin = np.clip(lin * 0.90 + 0.022, 0, 1)                       # 压缩动态 + 抬黑点
    lin = lin * np.array([0.98, 1.00, 1.10], dtype=np.float32)    # 偏冷/发灰
    lin = np.clip(lin * 1.06, 0, 1)                               # 高光溢出
    out = linear_to_srgb(lin)
    from grade_engine import luma, mix
    out = mix(luma(out)[..., None], out, 0.80)                    # 掉饱和度
    out = (out - 0.5) * 0.82 + 0.5 + 0.028                        # 反差拉平 + 纱光
    return np.clip(out, 0, 1)
