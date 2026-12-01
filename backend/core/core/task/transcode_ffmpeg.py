"""ffmpeg 执行与系统负载检查

从 transcode_manager.py 拆分而来，提供：
- TranscodeFfmpegMixin：转码执行主流程、系统负载检查、ffmpeg/ffprobe 路径与时长探测（混入 TranscodeManager）
"""
import os
import re
import shutil
import logging
import subprocess

from .transcode_settings import APP_DIR
from .transcode_job import TranscodeJob
from .transcode_gpu_guard import GPUGuard, est_job_mem_mb
from src.base.paths import BIN_DIR
from backend.api.video.services.lut_parser import premix_cube

_log = logging.getLogger('transcode')


class TranscodeFfmpegMixin:
    """ffmpeg 执行相关方法（混入 TranscodeManager）"""

    @staticmethod
    def _cleanup_premix_lut(job):
        """删除 LUT 预混合临时 .cube（lut_strength < 100 时生成）"""
        path = getattr(job, '_premix_lut_tmp', '')
        if path and os.path.exists(path):
            try:
                os.remove(path)
            except Exception:
                pass
        job._premix_lut_tmp = ''

    def _run_transcode(self, job: TranscodeJob):
        """执行转码"""
        ffmpeg = self._get_ffmpeg_path()
        if not ffmpeg:
            raise RuntimeError("ffmpeg 未找到")

        if not os.path.isfile(job.video_path):
            raise FileNotFoundError(f"源文件不存在: {job.video_path}")

        # 构建码率/CRF 参数
        bitrate_kbps = 0
        crf_value = 0
        if job.bitrate_mode == 'crf':
            try:
                crf_value = float(job.bitrate_value)
            except (ValueError, TypeError):
                crf_value = 26.0
        elif job.bitrate_mode == 'auto_crf':
            # 动态CRF：根据源视频自动计算
            crf_value = self._calculate_auto_crf(job)
        else:
            bitrate_kbps = self._calculate_bitrate(job)

        # LUT 烧录需要重编码，copy 模式无效（提前判定：硬件解码需要据此决定是否禁用）
        lut_burn = bool(job.lut_path and os.path.isfile(job.lut_path))

        # 源像素格式（nvenc 场景才需要；提前探测以便下面两处复用）
        src_pix_fmt = ''
        if 'nvenc' in (job.video_codec or ''):
            src_pix_fmt = self._get_pix_fmt(job.video_path) or ''
        is_10bit = '10le' in src_pix_fmt

        # ===== 硬件解码（NVDEC）+ 硬件编码（NVENC）零拷贝 =====
        # 背景：此前只在编码端用了 h264_nvenc，解码端仍是 CPU 软解，帧要在
        # 系统内存与显存之间来回搬运 —— 实测 4K H.264 转码 CPU 高达 369%（峰值 660%）。
        # 加上 -hwaccel cuda -hwaccel_output_format cuda 后整条链路留在显存内，
        # 实测 CPU 降到 14%，速度由 2.43x 提升到 3.57x（见 CODE_MEMORY.md 2026-09-15）。
        # 不启用的两种例外（帧必须在系统内存）：
        #   1) CPU 侧滤镜（lut3d 等）
        #   2) 10-bit 源需降为 8-bit（pix_fmt 转换走 CPU）
        hwaccel_args = []
        guard = GPUGuard(self.settings)
        if (self.settings.gpu_enabled and 'nvenc' in (job.video_codec or '')
                and not lut_burn and not is_10bit):
            # 零拷贝最快但最吃显存（实测 4K 单路 ~850MB）。显存余量不足时自动降级为
            # CPU 解码 + NVENC 编码：显存省 43%（847→484MB），代价是 GPU 利用率升高。
            w, h = self._get_resolution(job.video_path)
            if guard.hwaccel_allowed(w, h):
                hwaccel_args = ['-hwaccel', 'cuda', '-hwaccel_output_format', 'cuda']
                _log.info("启用 GPU 零拷贝转码（NVDEC 解码 -> NVENC 编码）")
            else:
                _log.warning(f"显存余量不足（{w}x{h} 零拷贝预估 {est_job_mem_mb(w, h, True)}MB），"
                             f"本次降级为 CPU 解码 + NVENC 编码以省显存")

        cmd = [ffmpeg, '-y', '-hide_banner'] + hwaccel_args + [
            '-i', job.video_path,
        ]

        # 视频编码
        effective_codec = job.video_codec
        codec_from_copy = False
        # CRF/auto_crf/value/percent 模式下 copy 无意义（不会重编码，码率/CRF 参数失效），自动回退到默认编码器
        if (job.bitrate_mode in ('crf', 'auto_crf', 'value', 'percent') and effective_codec == 'copy') or \
           (lut_burn and effective_codec == 'copy'):
            effective_codec = self.settings.default_codec if self.settings.default_codec != 'copy' else 'libx264'
            codec_from_copy = True
            _log.warning(f"{'LUT烧录' if lut_burn else job.bitrate_mode}模式下编码器不能为copy，自动切换为 {effective_codec}")

        if effective_codec == 'copy':
            cmd.extend(['-c:v', 'copy'])
        else:
            cmd.extend(['-c:v', effective_codec])

            # 10-bit 源视频兼容：h264_nvenc 不支持 10-bit，自动降为 8-bit
            if is_10bit and 'h264_nvenc' in effective_codec:
                cmd.extend(['-pix_fmt', 'yuv420p'])
                _log.warning(f"源视频为 10-bit({src_pix_fmt})，h264_nvenc 不支持，自动降为 8-bit yuv420p")

            # 码率控制：CRF 模式（含动态CRF） 或 ABR 模式
            if job.bitrate_mode in ('crf', 'auto_crf') and crf_value > 0:
                if 'nvenc' in effective_codec:
                    # NVENC 恒定质量模式：必须配合 -rc vbr -b:v 0 才能真正启用 CQ
                    cmd.extend(['-rc', 'vbr', '-cq', str(crf_value), '-b:v', '0'])
                elif 'qsv' in effective_codec:
                    cmd.extend(['-global_quality:v', str(crf_value)])
                else:
                    cmd.extend(['-crf', str(crf_value)])
            elif bitrate_kbps and bitrate_kbps > 0:
                if 'nvenc' in effective_codec:
                    # NVENC 使用 VBR 模式，比 CBR 质量更好
                    cmd.extend(['-rc', 'vbr', '-b:v', f'{bitrate_kbps}k'])
                else:
                    cmd.extend(['-b:v', f'{bitrate_kbps}k'])
                    cmd.extend(['-maxrate', f'{int(bitrate_kbps * 1.5)}k'])
                    cmd.extend(['-bufsize', f'{int(bitrate_kbps * 2)}k'])

            # 预设（根据编码调整）
            if 'nvenc' in effective_codec:
                cmd.extend(['-preset', 'p4'])
            elif 'qsv' in effective_codec:
                cmd.extend(['-preset', 'medium'])
            else:
                cmd.extend(['-preset', 'medium'])

        # 调色烧录：3D LUT（.cube），ffmpeg 原生 lut3d 滤镜直接吃 .cube 文件
        # 2026-09-29 P3：lut_strength 此前是死参数（job 定义了但烧录恒 100%），
        # 与预览端 mix(color, lut(color), strength) 不一致。修法=预混合：
        # 生成临时 .cube 使 lut'(x) = x + s·(lut(x) − x)，lut' 直烧与预览在
        # 网格点上严格等价（数学依据见 lut_parser.premix_cube）。
        premix_tmp_path = ''
        if lut_burn:
            try:
                lut_strength_val = float(job.lut_strength)
            except (TypeError, ValueError):
                lut_strength_val = 100.0
            lut_strength_val = max(0.0, min(100.0, lut_strength_val))

            if lut_strength_val <= 0.0:
                _log.info(f"LUT 强度为 0，跳过烧录（等效无 LUT）: {job.lut_path}")
                lut_burn = False
            elif lut_strength_val < 100.0:
                try:
                    premix_dir = job.temp_dir or os.path.dirname(job.output_path)
                    os.makedirs(premix_dir, exist_ok=True)
                    premix_tmp_path = os.path.join(premix_dir, f'.premix_{job.job_id}.cube')
                    with open(job.lut_path, 'r', encoding='utf-8', errors='replace') as fh:
                        cube_text = fh.read()
                    with open(premix_tmp_path, 'w', encoding='utf-8') as out:
                        out.write(premix_cube(cube_text, lut_strength_val / 100.0))
                    job._premix_lut_tmp = premix_tmp_path
                    _log.info(f"启用 LUT 烧录（强度 {lut_strength_val:.0f}%，预混合）: {job.lut_path}")
                except Exception as e:
                    premix_tmp_path = ''
                    _log.warning(f"LUT 预混合失败，退回 100% 强度直烧: {e}")

        if lut_burn:
            # ffmpeg filtergraph 用 ':' 分隔选项，Windows 盘符（E:）会被当成选项名：
            #   实测 lut3d='E:/x.cube' → "Unable to parse option value "/x.cube""（单引号无法保护）
            # 正确写法是把冒号转义成 '\\:'（filtergraph 与 option 两层解析），且不要再用单引号包裹。
            burn_path = premix_tmp_path or job.lut_path
            safe_path = burn_path.replace('\\', '/').replace(':', '\\\\:')
            cmd.extend(['-vf', f'lut3d={safe_path}'])
            _log.info(f"启用 LUT 烧录: {burn_path}")

        # 音频编码
        if job.audio_codec == 'copy':
            cmd.extend(['-c:a', 'copy'])
        else:
            cmd.extend(['-c:a', job.audio_codec, '-b:a', '128k'])

        # 输出
        cmd.append(job.output_path)

        _log.info(f"转码开始: {job.job_id} -> {job.video_name}")
        _log.info(f"源文件: {job.video_path}")
        _log.info(f"输出路径: {job.output_path}")
        _log.info(f"输出目录: {os.path.dirname(job.output_path)}")
        _log.info(f"命令: {' '.join(cmd)}")

        out_dir = os.path.dirname(job.output_path)
        if os.path.exists(out_dir):
            _log.info(f"输出目录存在: {out_dir}")
            if os.access(out_dir, os.W_OK):
                _log.info(f"输出目录可写: {out_dir}")
            else:
                _log.warning(f"输出目录不可写: {out_dir}")

        # 启动进程（指定 utf-8 解码，避免中文路径导致 GBK 解码失败）
        # 先用 Python 验证能否创建目标文件，提前发现权限问题
        # 注意：Windows 下 os.access 和 open() 可能因杀毒软件/文件系统驱动不一致，
        # 预测试失败时不直接中止，而是回退到系统临时目录
        out_path_dir = os.path.dirname(job.output_path)
        try:
            test_file = os.path.join(out_path_dir, f'.write_test_{job.job_id}')
            with open(test_file, 'w') as f:
                f.write('test')
            os.remove(test_file)
            _log.info(f"文件写入测试通过: {job.output_path}")
        except Exception as e:
            _log.warning(f"文件写入测试失败(非致命): {job.output_path}, 错误: {e}")
            # 尝试回退到系统临时目录
            import tempfile as _tmpmod
            fallback_dir = _tmpmod.gettempdir()
            try:
                test_file2 = os.path.join(fallback_dir, f'.write_test_{job.job_id}')
                with open(test_file2, 'w') as f:
                    f.write('test')
                os.remove(test_file2)
                _log.info(f"回退到系统临时目录: {fallback_dir}")
                # 更新输出路径到回退目录
                old_output = job.output_path
                job.output_path = os.path.join(fallback_dir, os.path.basename(job.output_path))
                # 更新命令中的输出路径
                cmd[-1] = job.output_path
                _log.info(f"输出路径已回退: {old_output} -> {job.output_path}")
            except Exception as e2:
                _log.error(f"系统临时目录也不可写: {fallback_dir}, 错误: {e2}")

        # ===== 执行 ffmpeg（硬件解码失败时自动回退 CPU 解码重试一次）=====
        # hwaccel 参数固定插在 cmd[3:]（ffmpeg, -y, -hide_banner 之后）
        attempts = [cmd]
        if hwaccel_args and cmd[3:3 + len(hwaccel_args)] == hwaccel_args:
            attempts.append(cmd[:3] + cmd[3 + len(hwaccel_args):])

        time_pattern = re.compile(r'time=(\d+):(\d+):(\d+\.\d+)')
        speed_pattern = re.compile(r'speed=([\d\.]+)x')
        process = None
        stderr_lines = []

        # 转码是后台重活：Windows 下降为"低于正常"优先级，保证即使转码占满 CPU，
        # 播放/UI 等前台进程仍能优先拿到时间片（不会因转码导致播放卡顿）。
        _popen_kwargs = {}
        if os.name == 'nt':
            _popen_kwargs['creationflags'] = 0x00004000  # BELOW_NORMAL_PRIORITY_CLASS

        for _attempt_idx, _run_cmd in enumerate(attempts):
            if _attempt_idx > 0:
                _log.warning("GPU 硬件解码转码失败，回退到 CPU 解码重试: %s", job.job_id)
                job.progress = 0.0
                job.current_time = 0.0

            process = subprocess.Popen(
                _run_cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                bufsize=1,
                universal_newlines=True,
                encoding='utf-8',
                errors='replace',
                **_popen_kwargs,
            )
            job.process_pid = process.pid
            cmd = _run_cmd  # 保证后续日志/报错输出的是实际执行的命令
            stderr_lines = []

            # GPU 任务挂上节流器：周期采样，超限时挂起 ffmpeg 让出 GPU 时间片
            is_gpu_job = bool(hwaccel_args) or 'nvenc' in effective_codec or 'qsv' in effective_codec
            throttle = guard.throttle_for(process.pid, job.job_id) if is_gpu_job else None
            if throttle:
                throttle.start()

            try:
                for line in process.stderr:
                    if job.status == 'cancelled':
                        process.terminate()
                        break

                    line = line.strip()
                    if not line:
                        continue
                    stderr_lines.append(line)

                    # 解析进度
                    time_match = time_pattern.search(line)
                    speed_match = speed_pattern.search(line)

                    if time_match and job.total_duration > 0:
                        h = int(time_match.group(1))
                        m = int(time_match.group(2))
                        s = float(time_match.group(3))
                        current = h * 3600 + m * 60 + s
                        job.current_time = current
                        job.progress = min(1.0, current / job.total_duration) * 100

                    if speed_match:
                        job.speed = speed_match.group(1) + 'x'

                process.wait()
            except Exception as e:
                _log.error(f"读取转码输出异常: {e}")
                process.terminate()
            finally:
                if throttle:
                    throttle.stop()
                    if throttle.held_ms:
                        _log.info(f"转码 {job.job_id} 因 GPU 限制累计让出 {throttle.held_ms}ms")

            if process.returncode == 0 or job.status == 'cancelled':
                break
            # 失败且还有退路 → 进入下一次尝试

        if job.status == 'cancelled':
            # 清理输出文件
            if os.path.exists(job.output_path):
                try:
                    os.remove(job.output_path)
                except Exception:
                    pass
            self._cleanup_premix_lut(job)
            return

        # 预混合 LUT 临时文件：无论后续成功/失败都清理（统一收口，早于 raise）
        self._cleanup_premix_lut(job)

        if process.returncode != 0:
            # 提取关键错误行（含常见 ffmpeg 错误关键词）
            error_keywords = ('error', 'invalid', 'no such', 'cannot', 'failed',
                              'not found', 'denied', 'corrupt', 'broken', 'unsupported')
            key_errors = [l for l in stderr_lines
                          if any(kw in l.lower() for kw in error_keywords)]
            # 拼接：关键错误行 + 最后 5 行上下文
            tail = stderr_lines[-5:] if stderr_lines else []
            parts = []
            if key_errors:
                parts.append('关键错误: ' + ' | '.join(key_errors[:5]))
            parts.append('最后输出: ' + ' | '.join(tail))
            error_detail = '  '.join(parts) if parts else f'返回码 {process.returncode}'
            # 完整 stderr 也写入应用日志，方便排查
            full_stderr = '\n'.join(stderr_lines[-30:])
            _log.error(f"转码失败 job={job.job_id} returncode={process.returncode}\n"
                       f"源文件: {job.video_path}\n命令: {' '.join(cmd)}\n"
                       f"stderr(最后30行):\n{full_stderr}")
            raise RuntimeError(error_detail[:1000])

        # 完成
        if os.path.exists(job.output_path):
            job.size_after = os.path.getsize(job.output_path)

            # 瘦身模式下的体积校验：如果输出比源文件大，记录警告
            if job.bitrate_mode in ('auto_crf', 'crf') and job.size_before > 0 and job.size_after > job.size_before:
                size_ratio = job.size_after / job.size_before
                _log.warning(f"警告：瘦身转码后文件变大！{job.job_id}: "
                           f"源={job.size_before/1024/1024:.1f}MB, "
                           f"输出={job.size_after/1024/1024:.1f}MB, "
                           f"比例={size_ratio:.2f}x")

            # 继承元数据 + 临时文件模式：先删除源文件，再移动临时文件为最终文件名
            # 最终文件名 = 源文件名 + 新输出格式扩展名（如 xxx.mov → xxx.mp4）
            if job.inherit_metadata and job.use_temp_output:
                src_dir = os.path.dirname(job.video_path)
                src_base = os.path.splitext(os.path.basename(job.video_path))[0]
                final_path = os.path.join(src_dir, f'{src_base}.{job.output_format}')
                _log.info(f"继承元数据: 最终文件名 {job.video_path} -> {final_path}")
                # 删除源文件（避免重命名冲突）
                if os.path.exists(job.video_path):
                    try:
                        os.remove(job.video_path)
                        _log.info(f"已删除源文件(临时模式): {job.video_path}")
                    except Exception as e:
                        _log.warning(f"删除源文件失败(临时模式): {e}")
                # 如果 final_path 已存在（同名不同格式），也删除
                if os.path.exists(final_path) and os.path.abspath(final_path) != os.path.abspath(job.output_path):
                    try:
                        os.remove(final_path)
                    except Exception as e:
                        _log.warning(f"删除同名文件失败: {e}")
                try:
                    # 跨盘符时 os.rename 会失败，使用 shutil.move 兼容
                    if os.path.abspath(job.output_path)[:1].lower() != os.path.abspath(final_path)[:1].lower():
                        _log.info(f"跨盘符移动: {job.output_path} -> {final_path}")
                        shutil.move(job.output_path, final_path)
                    else:
                        os.rename(job.output_path, final_path)
                    job.output_path = final_path
                    _log.info(f"临时文件已移动为: {final_path}")
                except Exception as e:
                    _log.warning(f"移动临时文件失败: {e}")

            job.status = 'completed'
            job.progress = 100.0

            # 更新刮削元数据：继承元数据模式，或删除源文件（输出成为唯一文件）时，
            # 都要让 guaxiao 记录指向新文件并刷新技术字段（format/codec/bitrate/fps 等），
            # 否则详情页会一直显示转码前的旧格式/编码。
            if job.inherit_metadata or job.delete_source:
                try:
                    self._update_guaxiao_metadata(job)
                except Exception as e:
                    _log.warning(f"更新刮削元数据失败: {e}")

            # 删除源文件（非临时模式，临时模式已在上面处理）
            if job.delete_source and not job.use_temp_output and os.path.exists(job.video_path):
                try:
                    os.remove(job.video_path)
                    _log.info(f"已删除源文件: {job.video_path}")
                except Exception as e:
                    _log.warning(f"删除源文件失败: {e}")
        else:
            raise RuntimeError("输出文件未生成")

    def _check_system_load_ok(self) -> bool:
        """检查系统负载是否允许启动新转码"""
        try:
            import psutil
            cpu = psutil.cpu_percent(interval=0.3)
            mem = psutil.virtual_memory().percent
            if cpu > 90:
                _log.debug(f"系统负载过高(cpu={cpu}%)，推迟转码任务")
                return False
            if mem > 90:
                _log.debug(f"系统内存过高(mem={mem}%)，推迟转码任务")
                return False
            _log.debug(f"系统负载正常(cpu={cpu}%, mem={mem}%)，允许执行转码")
            return True
        except Exception as e:
            _log.warning(f"系统负载检查失败({e})，跳过检查继续执行")
            return True

    def _get_ffmpeg_path(self) -> str:
        p = os.path.join(BIN_DIR, 'ffmpeg.exe' if os.name == 'nt' else 'ffmpeg')
        if os.path.isfile(p):
            return p
        f = shutil.which('ffmpeg')
        return f or ''

    def _get_ffprobe_path(self) -> str:
        p = os.path.join(BIN_DIR, 'ffprobe.exe' if os.name == 'nt' else 'ffprobe')
        if os.path.isfile(p):
            return p
        f = shutil.which('ffprobe')
        return f or ''

    def _get_duration(self, video_path: str) -> float:
        ffprobe = self._get_ffprobe_path()
        if not ffprobe:
            return 0.0
        try:
            result = subprocess.run(
                [ffprobe, '-v', 'error', '-show_entries', 'format=duration',
                 '-of', 'default=noprint_wrappers=1:nokey=1', video_path],
                capture_output=True, text=True, timeout=15,
                encoding='utf-8', errors='replace'
            )
            return float(result.stdout.strip() or '0')
        except Exception:
            return 0.0

    def _get_resolution(self, video_path: str):
        """探测视频分辨率 (width, height)，失败返回 (0, 0)。

        显存预估需要：零拷贝帧池随分辨率线性放大（实测 1080p 增量 311MB、4K 847MB）。
        """
        ffprobe = self._get_ffprobe_path()
        if not ffprobe:
            return 0, 0
        try:
            result = subprocess.run(
                [ffprobe, '-v', 'error', '-select_streams', 'v:0',
                 '-show_entries', 'stream=width,height',
                 '-of', 'csv=p=0:s=x', video_path],
                capture_output=True, text=True, timeout=15,
                encoding='utf-8', errors='replace'
            )
            text = (result.stdout or '').strip().split('\n')[0]
            if 'x' in text:
                w, h = text.split('x')[:2]
                return int(w), int(h)
        except Exception:
            pass
        return 0, 0

    def _get_pix_fmt(self, video_path: str) -> str:
        """探测视频的像素格式，用于检测 10-bit 源"""
        ffprobe = self._get_ffprobe_path()
        if not ffprobe:
            return ''
        try:
            result = subprocess.run(
                [ffprobe, '-v', 'error', '-select_streams', 'v:0',
                 '-show_entries', 'stream=pix_fmt',
                 '-of', 'default=noprint_wrappers=1:nokey=1', video_path],
                capture_output=True, text=True, timeout=15,
                encoding='utf-8', errors='replace'
            )
            return result.stdout.strip()
        except Exception:
            return ''
