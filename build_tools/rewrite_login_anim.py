# -*- coding: utf-8 -*-
"""把 login.html 里"关闭动画"的降级块替换为"合成层动画"优化块。"""
import io
import sys

P = r'<APP_ROOT>\frontend\web\templates\login.html'

NEW_BLOCK = '''        /* ===== 移动端渲染优化（动画全部保留，只换实现方式）=====
         * 卡顿不是"动画太多"，是动画用错了属性：
         *   · box-shadow / filter: drop-shadow 做动画 → 每帧重新光栅化整个元素
         *   · filter: blur(60px) → 每个光斑分配一张大尺寸离屏纹理，
         *     三张叠加 = 三倍 GPU 内存 + 三遍全屏填充
         * 正确做法：
         *   动效只碰 transform / opacity（合成层，零重绘）
         *   柔光用 radial-gradient 画（一次光栅化，之后零成本）
         * 覆盖范围按 1400px：这台 pad 横屏 CSS 宽 1238px，用 1024 会漏掉。 */
        @media (max-width: 1400px) {
            /* 光斑：blur(60px) → radial-gradient。
               同样边缘柔化，但不需要离屏缓冲，也不参与每帧滤镜。 */
            .aurora-orb {
                filter: none !important;
                -webkit-filter: none !important;
                will-change: transform;
                contain: layout style paint;
            }
            .aurora-orb.orb-1 {
                background: radial-gradient(circle at 50% 50%,
                    rgba(34,211,238,0.26) 0%, rgba(34,211,238,0.09) 46%, transparent 70%) !important;
            }
            .aurora-orb.orb-2 {
                background: radial-gradient(circle at 50% 50%,
                    rgba(59,130,246,0.24) 0%, rgba(59,130,246,0.08) 46%, transparent 70%) !important;
            }
            .aurora-orb.orb-3 {
                background: radial-gradient(circle at 50% 50%,
                    rgba(124,111,247,0.20) 0%, rgba(124,111,247,0.07) 46%, transparent 70%) !important;
            }

            /* 卡片：backdrop-filter 每帧要重新采样并模糊背后内容 → 换高不透明度底。
               呼吸光晕改由独立伪元素做 opacity 动画（合成层，不重绘）。 */
            .login-card {
                backdrop-filter: none !important;
                -webkit-backdrop-filter: none !important;
                background: rgba(22, 27, 40, 0.94) !important;
                animation: card-in 0.45s ease-out both !important;
            }
            html.theme-light .login-card {
                background: rgba(252, 253, 255, 0.97) !important;
            }
            .login-card::before {
                content: '';
                position: absolute;
                inset: -32px;
                border-radius: 36px;
                background: radial-gradient(ellipse at center,
                    rgba(34,211,238,0.16), rgba(34,211,238,0.05) 55%, transparent 72%);
                opacity: 0.55;
                animation: halo-breathe 6s ease-in-out infinite;
                will-change: opacity;
                pointer-events: none;
                z-index: -1;
            }
            @keyframes halo-breathe {
                0%, 100% { opacity: 0.45; }
                50%      { opacity: 1; }
            }

            /* Logo：drop-shadow 做动画 = 每帧重跑滤镜。
               阴影保持静态，动效换成 scale（transform，合成层）。 */
            .login-logo {
                animation: logo-scale 3.5s ease-in-out infinite !important;
                will-change: transform;
            }
            @keyframes logo-scale {
                0%, 100% { transform: scale(1); }
                50%      { transform: scale(1.06); }
            }
            html.theme-light .login-logo {
                filter: drop-shadow(0 0 10px rgba(34,211,238,0.35)) !important;
            }

            /* 小绿点：box-shadow 动画 → opacity 动画（阴影保持静态） */
            .login-card::after {
                animation: dot-blink 2s ease-in-out infinite !important;
                will-change: opacity;
            }
            @keyframes dot-blink {
                0%, 100% { opacity: 1; }
                50%      { opacity: 0.4; }
            }

            /* 输入框 / 主题按钮的毛玻璃：换半透明实色。
               深色底上几乎看不出差别，但省掉每帧背景采样。 */
            .login-field,
            .login-input-wrap,
            .login-input {
                backdrop-filter: none !important;
                -webkit-backdrop-filter: none !important;
                background: rgba(255, 255, 255, 0.06) !important;
            }
            .login-theme-toggle {
                backdrop-filter: none !important;
                -webkit-backdrop-filter: none !important;
                background: rgba(255, 255, 255, 0.10) !important;
            }
        }
'''


def main():
    with io.open(P, encoding='utf-8') as f:
        s = f.read()

    marker = '/* ===== 移动端性能降级 ====='
    start = s.index(marker)
    end = s.index('    </style>', start)

    old = s[start:end]
    s = s[:start] + NEW_BLOCK + s[end:]

    with io.open(P, 'w', encoding='utf-8') as f:
        f.write(s)

    print('替换 %d 字符 -> %d 字符' % (len(old), len(NEW_BLOCK)))
    print('检查: halos =', s.count('halo-breathe'), ' dot =', s.count('dot-blink'),
          ' logo-scale =', s.count('logo-scale'))


if __name__ == '__main__':
    sys.exit(main())
