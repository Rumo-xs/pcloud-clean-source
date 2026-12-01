# -*- coding: utf-8 -*-
"""ffmpeg 滤镜链可行性与吞吐基准（subprocess 直传参数，与后端 transcode_ffmpeg.py 调用方式一致）。

用法: .venv/Scripts/python.exe docs/color_grade/ffmpeg_bench.py
"""
import os
import re
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "output")
FFMPEG = os.path.join(os.path.dirname(os.path.dirname(HERE)), "external", "bin", "ffmpeg.exe")
SRC = os.path.join(OUT, "_bench_src.mp4")
CUBE = os.path.join(OUT, "tg_clear.cube").replace("\\", "/")


def run(vf, label, save_png=None):
    cmd = [FFMPEG, "-hide_banner", "-loglevel", "info", "-i", SRC]
    if save_png:
        cmd += ["-vf", vf, "-frames:v", "1", "-y", save_png]
    else:
        cmd += ["-vf", vf, "-f", "null", "NUL"]
    t0 = time.time()
    p = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    wall = time.time() - t0
    out = (p.stdout or "") + (p.stderr or "")
    fps = re.findall(r"fps=\s*([\d.]+)", out)
    ok = p.returncode == 0
    err = "" if ok else next((l for l in out.splitlines() if "Error" in l or "Unable" in l), "?")
    print(f"{label:<34} {'OK ' if ok else 'FAIL'}  "
          f"{('fps=' + fps[-1]) if fps and ok else '':<12} wall={wall:5.2f}s  {err[:70]}")
    return ok, float(fps[-1]) if fps and ok else 0.0, wall


def main():
    if not os.path.exists(SRC):
        subprocess.run([FFMPEG, "-y", "-hide_banner", "-loglevel", "error", "-loop", "1",
                        "-i", os.path.join(OUT, "src_B.png"), "-t", "4", "-r", "60",
                        "-s", "1920x1080", "-c:v", "libx264", "-crf", "20",
                        "-pix_fmt", "yuv420p", SRC], check=True)
    print("== 路径写法（lut3d 在 Windows 盘符下必须转义冒号，单引号无法保护）==")
    forms = [
        ("引号包裹（当前后端写法）", f"lut3d='{CUBE}'"),
        ("转义冒号 \\: 无引号", f"lut3d={CUBE.replace(':', chr(92) + ':')}"),
        ("filename= + 转义冒号", f"lut3d=filename={CUBE.replace(':', chr(92) + ':')}"),
        ("双反斜杠转义", f"lut3d={CUBE.replace(':', chr(92) * 2 + ':')}"),
    ]
    good = None
    for label, vf in forms:
        ok, _, _ = run(vf, label)
        if ok and good is None:
            good = vf
    if not good:
        print("!! 没有可用写法"); return 1

    print("\n== 滤镜链吞吐（1080p60 / 240 帧，CPU 软解） ==")
    run("null", "0 基线（仅解码）")
    _, fps_lut, w_lut = run(good, "1 一级定调 LUT")
    chain = (f"{good},unsharp=luma_msize_x=13:luma_msize_y=13:luma_amount=0.55,"
             "smartblur=luma_radius=4:luma_strength=0.6:luma_threshold=12,vignette=PI/5")
    _, fps_full, w_full = run(chain, "2 +局部对比+肤色柔化+暗角")
    bloom = (f"{good},split[a][b];[b]gblur=sigma=16[g];[a][g]blend=all_mode=screen:all_opacity=0.22,"
             "unsharp=luma_msize_x=13:luma_msize_y=13:luma_amount=0.55,"
             "smartblur=luma_radius=4:luma_strength=0.6:luma_threshold=12,vignette=PI/5")
    _, fps_bloom, w_bloom = run(bloom, "3 +光晕(blend=screen)")
    print(f"\n单帧耗时: LUT {1000/max(fps_lut,1e-6):.1f}ms | 全链 {1000/max(fps_full,1e-6):.1f}ms | "
          f"含光晕 {1000/max(fps_bloom,1e-6):.1f}ms")
    run(chain, "出图验证", save_png=os.path.join(OUT, "ffmpeg_out_frame.png"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
