"""SubtitleManager 任务队列管理与执行逻辑"""
import os
import time
import logging
from .subtitle_task_model import SubtitleTask
from src.core.file.tree_search import search_tree

logger = logging.getLogger(__name__)


class _TaskQueueMixin:
    """SubtitleManager 任务队列管理与执行混入类"""

    def submit_task(self, video_path, output_dir=None, auto_translate=None, target_lang=None, source_lang=None, prompt_name=None, task_modes=None, engine_provider='local'):
        config = self.cfg.get_server_config()
        if output_dir is None:
            base_output_dir = config.get('subtitle_output_dir', 'huanchun/subtitles')
        else:
            base_output_dir = output_dir
        # 规范：每个视频的字幕保存到以视频名命名的子目录
        video_base = os.path.splitext(os.path.basename(video_path))[0]
        # 优先使用 video_Metadata 字幕目录
        try:
            from src.base.paths import JOIN_USER_DATA_DIR, sanitize_metadata_base
            username = None
            users = self.cfg.get_users() if hasattr(self.cfg, 'get_users') else {}
            # 用根+分隔符匹配防兄弟前缀目录误判；取最长匹配者（多用户 allowed 根重叠时归属最深根）
            best_len = -1
            vp = os.path.abspath(video_path).lower()
            for uname, uinfo in users.items():
                allowed = uinfo.get('allowed_paths', []) if isinstance(uinfo, dict) else []
                for bp in allowed:
                    if not (bp and os.path.isabs(bp)):
                        continue
                    root = os.path.abspath(bp)
                    root = root if root.endswith(os.sep) else root + os.sep
                    root = root.lower()
                    if vp.startswith(root) and len(root) > best_len:
                        best_len = len(root)
                        username = uname
            if username:
                safe_base = sanitize_metadata_base(video_base)
                vm_sub_dir = os.path.join(JOIN_USER_DATA_DIR, username, 'video_Metadata', safe_base, 'subtitles')
                os.makedirs(vm_sub_dir, exist_ok=True)
                output_dir = vm_sub_dir
            else:
                output_dir = os.path.join(base_output_dir, video_base)
                os.makedirs(output_dir, exist_ok=True)
        except Exception:
            output_dir = os.path.join(base_output_dir, video_base)
            os.makedirs(output_dir, exist_ok=True)
        if auto_translate is None:
            auto_translate = config.get('translate_mode', 'local') != 'none'
        if target_lang is None:
            target_lang = config.get('translate_target', 'zh')
        task = SubtitleTask(video_path, output_dir, auto_translate=auto_translate,
                           target_lang=target_lang, source_lang=source_lang,
                           prompt_name=prompt_name, task_modes=task_modes,
                           engine_provider=engine_provider)
        task.total_duration = self.get_audio_duration(video_path)
        with self.lock:
            self.tasks[task.id] = task
            self.queue.append(task)
        return task.id

    def cancel_task(self, task_id):
        """
        取消指定任务

        如果任务在队列中，直接移除
        如果任务正在运行，标记为取消状态
        """
        with self.lock:
            # 先从队列中移除（如果还在队列中）
            for i, t in enumerate(self.queue):
                if t.id == task_id:
                    self.queue.pop(i)
                    t.status = 'cancelled'
                    t.error = '用户取消'
                    self.log(f"任务 {task_id} 已从队列移除")
                    return True

            # 如果任务正在运行，标记为取消
            if task_id in self.tasks:
                task = self.tasks[task_id]
                if task.status == 'running':
                    task.cancelled = True
                    task.status = 'cancelled'
                    self.log(f"任务 {task_id} 正在取消...")
                    return True
                elif task.status == 'queued':
                    task.status = 'cancelled'
                    task.error = '用户取消'
                    return True

        return False

    def submit_folder(self, folder_path, recursive=True):
        exts = ('.mp4','.mkv','.avi','.mov','.flv','.wmv')
        # 遍历统一委托 tree_search.search_tree（scandir DFS + 线程池分片）
        items = search_tree([(folder_path, '')], '', exts=exts, dirs=False,
                            timeout=3600.0, max_results=10 ** 9, recursive=recursive)
        video_files = [os.path.join(folder_path, it['path'].replace('/', os.sep)) for it in items]
        ids = []
        for vf in video_files:
            ids.append(self.submit_task(vf))
        return ids

    def submit_single_file(self, file_path):
        return self.submit_task(file_path)

    def _process_queue(self):
        while True:
            time.sleep(0.5)
            task = None
            with self.lock:
                if self.queue:
                    task = self.queue.pop(0)
            if task is None:
                continue
            # vivo 插件任务不依赖本地 whisper/funasr 引擎
            needs_local_engine = (getattr(task, 'engine_provider', None) or 'local') != 'vivo'
            if self.engine is None and needs_local_engine:
                task.status = 'error'
                task.error = '引擎未初始化或模型未下载'
                continue
            try:
                task.status = 'running'
                self._run_task(task)
                if task.status != 'cancelled':  # 如果不是被取消，标记为完成
                    task.status = 'done'
            except InterruptedError:
                # 任务被取消，不做额外处理
                pass
            except Exception as e:
                if task.status != 'cancelled':  # 如果不是被取消，标记为错误
                    task.status = 'error'
                    task.error = str(e)
                    self.log(f"任务 {task.id} 错误: {e}")

    def _run_task(self, task):
        start_time = time.time()
        total_duration = task.total_duration or 0.0

        def task_log(msg):
            """同时写入任务日志和系统日志"""
            task.add_log(msg)
            self.log(msg)

        task_log(f"开始处理: {os.path.basename(task.video_path)} (时长: {total_duration:.1f}s)")

        def progress_callback(ratio):
            # 检查是否被取消
            if task.cancelled:
                raise InterruptedError("任务被用户取消")
            self._update_progress(task, ratio, start_time, total_duration)
            # 在关键进度点记录日志
            pct = int(ratio * 100)
            if pct % 25 == 0 and pct > 0:
                task_log(f"转录进度: {pct}%")

        try:
            # 解析任务模式
            modes = task.get_effective_modes()
            need_asr = 'asr' in modes
            need_translate = 'translate' in modes
            need_t2s = 't2s' in modes
            task_log(f"任务模式: {'+'.join(modes)}")

            # 工具方法：构造基础路径与扩展名
            base = os.path.splitext(os.path.basename(task.video_path))[0]
            try:
                max_base_len = 80
                if len(base) > max_base_len:
                    import hashlib as _hl
                    short_hash = _hl.md5(base.encode('utf-8')).hexdigest()[:8]
                    base = base[:max_base_len - 12] + '_' + short_hash
                    self.log(f"文件名过长，已截断为: {base}")
            except Exception:
                pass

            fmt = self.cfg.get_server_config().get('subtitle_format', 'vtt')
            if fmt == 'srt':
                orig_ext = '.srt'
                trans_ext = '.zh.srt'
                bilingual_ext = '.bilingual.srt'
                gen_func = self._segments_to_srt
                biling_func = self._segments_to_bilingual_srt
            else:
                orig_ext = '.vtt'
                trans_ext = '.zh.vtt'
                bilingual_ext = '.bilingual.vtt'
                gen_func = self._segments_to_vtt
                biling_func = self._segments_to_bilingual_vtt

            orig_path = os.path.join(task.output_dir, f"{base}{orig_ext}")
            # 路径过长保护
            try:
                os.makedirs(task.output_dir, exist_ok=True)
            except Exception as _mk_err:
                self.log(f"警告: 创建字幕目录失败，尝试短路径回退: {_mk_err}")
                base_output_dir = self.cfg.get_server_config().get('subtitle_output_dir', 'huanchun/subtitles')
                task.output_dir = os.path.join(base_output_dir, base)
                os.makedirs(task.output_dir, exist_ok=True)
                orig_path = os.path.join(task.output_dir, f"{base}{orig_ext}")
            try:
                final_len = len(os.path.abspath(orig_path))
                if final_len > 240:
                    import tempfile
                    fallback_dir = os.path.join(tempfile.gettempdir(), 'pcloud_subtitles', base)
                    os.makedirs(fallback_dir, exist_ok=True)
                    task.output_dir = fallback_dir
                    orig_path = os.path.join(task.output_dir, f"{base}{orig_ext}")
                    self.log(f"路径过长({final_len}字符)，回退到临时目录: {fallback_dir}")
            except Exception:
                pass

            # ===== 阶段 1：ASR 语音识别（可选） =====
            results = None
            src_lang = task.source_lang  # 用户指定或 None（自动检测）

            # 解析 ASR 提供方：local → self.engine（本地/云端ASR）；vivo → vivo 语音转写插件
            asr_engine = None
            if need_asr:
                provider = getattr(task, 'engine_provider', None) or 'local'
                if provider == 'vivo':
                    # 延迟加载：宿主只认「ASR 引擎」这个能力，不认具体插件。
                    # 插件缺失时抛出并写入任务错误，不影响其它任务。
                    try:
                        from backend.api.plugin.adapters import load_asr_part
                        _engine_mod = load_asr_part('engine')
                        if _engine_mod is None:
                            raise RuntimeError('未安装可用的语音转写插件')
                        asr_engine = _engine_mod.build_engine()
                    except Exception as _ve:
                        task_log(f"vivo 插件不可用: {_ve}")
                        raise RuntimeError(f"vivo 语音转写插件不可用: {_ve}") from _ve
                else:
                    asr_engine = self.engine
                if asr_engine is None:
                    raise RuntimeError('字幕引擎未初始化，无法执行语音识别')

            if need_asr:
                task_log(f"启动 ASR 引擎: {getattr(asr_engine, 'engine', 'unknown')} (provider: {getattr(task, 'engine_provider', None) or 'local'})")
                results, info = asr_engine.transcribe(
                    task.video_path,
                    progress_callback=progress_callback,
                    language=task.source_lang
                )
                if task.cancelled:
                    raise InterruptedError("任务被用户取消")

                if isinstance(info, dict):
                    task.total_duration = info.get('duration', 0)
                    src_lang = info.get('language', 'en') or src_lang
                else:
                    task.total_duration = info.duration
                    src_lang = info.language or src_lang

                task.device_used = getattr(asr_engine, 'device', 'unknown')
                # 中文源语言落盘前执行繁简转换（兜底）
                zh_langs = {'zh', 'zh-cn', 'zh-tw', 'zh-hans', 'zh-hant', 'yue', 'wuu', 'cmn'}
                if src_lang and src_lang.lower() in zh_langs:
                    for seg in results:
                        if seg.get('text'):
                            seg['text'] = self._ensure_simplified_chinese(seg['text'])
                # 时间偏移
                offset_ms = self.cfg.get_server_config().get('subtitle_time_offset_ms', 0)
                if offset_ms:
                    results = self._apply_time_offset(results, offset_ms)
                gen_func(results, orig_path)
                task.vtt_original = orig_path
                task_log(f"ASR 完成: {len(results)} 条字幕, 检测语言={src_lang}")
            else:
                task_log("跳过 ASR 识别（任务模式不含 asr）")

            # ===== 阶段 2：翻译（可选） =====
            # 决定用于翻译的源字幕路径
            translate_src = orig_path if (need_asr and os.path.exists(orig_path)) else None
            if not translate_src and need_translate:
                # 尝试查找 video_Metadata 下的原语言字幕作为输入
                candidates = []
                for ext_name in (orig_ext, '.srt', '.vtt'):
                    # 优先带 zh 之外的标识（视为原语言字幕）
                    p = os.path.join(task.output_dir, f"{base}{ext_name}")
                    if os.path.exists(p):
                        candidates.append(p)
                # 选取第一个存在的字幕文件作为翻译源
                if candidates:
                    translate_src = candidates[0]
                    task_log(f"未运行 ASR，使用已有字幕作为翻译源: {os.path.basename(translate_src)}")
                else:
                    task_log("未找到可翻译的源字幕文件，已跳过翻译")

            if need_translate and translate_src and task.auto_translate:
                target_lang = task.target_lang
                translate_mode = self.cfg.get_server_config().get('translate_mode', 'local')
                # 若未通过 ASR 检测语言，使用任务指定或默认 'en'
                detected_src = src_lang or task.source_lang or 'en'
                zh_langs = {'zh', 'zh-cn', 'zh-tw', 'zh-hans', 'zh-hant', 'yue', 'wuu', 'cmn'}
                is_chinese = detected_src and detected_src.lower() in zh_langs

                if target_lang == 'zh' and is_chinese:
                    # 中文源：仅繁简转换
                    task_log(f"源语言已是中文 ({detected_src})，执行繁简转换")
                    trans_path = os.path.join(task.output_dir, f"{base}{trans_ext}")
                    try:
                        with open(translate_src, 'r', encoding='utf-8') as f:
                            content = f.read()
                        content = self._ensure_simplified_chinese(content)
                        content = self._clean_vtt_content(content)
                        with open(trans_path, 'w', encoding='utf-8') as f:
                            f.write(content)
                        task.vtt_translated = trans_path
                    except Exception:
                        import shutil
                        shutil.copy2(translate_src, trans_path)
                        task.vtt_translated = trans_path
                elif target_lang == 'zh':
                    if translate_mode == 'api':
                        task_log(f"API翻译中 (源语言: {detected_src} -> 中文) ...")
                        try:
                            from src.core.engine.ai_translator import AITranslator
                            api_trans = AITranslator(config_manager=self.cfg, log_callback=self.log)
                            if api_trans.is_available():
                                trans_path = os.path.join(task.output_dir, f"{base}{trans_ext}")
                                api_trans.translate_vtt(translate_src, trans_path, detected_src, 'zh', prompt_name=task.prompt_name)
                                if os.path.exists(trans_path):
                                    task.vtt_translated = trans_path
                                    biling_path = os.path.join(task.output_dir, f"{base}{bilingual_ext}")
                                    biling_func(translate_src, trans_path, biling_path)
                                    if os.path.exists(biling_path):
                                        task.vtt_bilingual = biling_path
                                    task_log("API翻译完成")
                                else:
                                    task_log("API翻译失败，复制原字幕作为翻译版")
                                    import shutil
                                    shutil.copy2(translate_src, trans_path)
                                    task.vtt_translated = trans_path
                            else:
                                task_log("API翻译未配置，回退到本地翻译")
                                trans_path = os.path.join(task.output_dir, f"{base}{trans_ext}")
                                self._translate_vtt(translate_src, trans_path, detected_src)
                                if os.path.exists(trans_path):
                                    task.vtt_translated = trans_path
                                    biling_path = os.path.join(task.output_dir, f"{base}{bilingual_ext}")
                                    biling_func(translate_src, trans_path, biling_path)
                                    if os.path.exists(biling_path):
                                        task.vtt_bilingual = biling_path
                        except Exception as e:
                            task_log(f"API翻译异常: {e}，回退到本地翻译")
                            trans_path = os.path.join(task.output_dir, f"{base}{trans_ext}")
                            self._translate_vtt(translate_src, trans_path, detected_src)
                            if os.path.exists(trans_path):
                                task.vtt_translated = trans_path
                                biling_path = os.path.join(task.output_dir, f"{base}{bilingual_ext}")
                                biling_func(translate_src, trans_path, biling_path)
                                if os.path.exists(biling_path):
                                    task.vtt_bilingual = biling_path
                    elif translate_mode == 'local':
                        task_log(f"本地翻译中 (源语言: {detected_src} -> 中文) ...")
                        trans_path = os.path.join(task.output_dir, f"{base}{trans_ext}")
                        self._translate_vtt(translate_src, trans_path, detected_src)
                        if os.path.exists(trans_path):
                            task.vtt_translated = trans_path
                            biling_path = os.path.join(task.output_dir, f"{base}{bilingual_ext}")
                            biling_func(translate_src, trans_path, biling_path)
                            if os.path.exists(biling_path):
                                task.vtt_bilingual = biling_path
                        else:
                            task_log("翻译失败，复制原字幕作为翻译版")
                            import shutil
                            shutil.copy2(translate_src, trans_path)
                            task.vtt_translated = trans_path
                    else:
                        task_log("翻译模式为 'none'，跳过翻译")
                else:
                    if target_lang != 'zh':
                        task_log(f"目标语言 '{target_lang}' 暂不支持，仅支持翻译为中文，跳过翻译")
                    else:
                        task_log(f"不支持从 {detected_src} 翻译，跳过翻译")
            elif need_translate and not task.auto_translate:
                task_log("任务配置为不翻译（auto_translate=False），跳过翻译")
            elif need_translate and not translate_src:
                task_log("无可用源字幕，跳过翻译")

            # ===== 阶段 3：繁简转换（独立模式） =====
            if need_t2s:
                t2s_target = os.path.join(task.output_dir, f"{base}.zh.simplified{orig_ext}")
                t2s_source = None
                # 优先使用翻译版（如果存在），否则用原语言字幕
                for cand in (task.vtt_translated, orig_path):
                    if cand and os.path.exists(cand):
                        t2s_source = cand
                        break
                if t2s_source:
                    try:
                        with open(t2s_source, 'r', encoding='utf-8') as f:
                            content = f.read()
                        converted = self._ensure_simplified_chinese(content)
                        converted = self._clean_vtt_content(converted)
                        with open(t2s_target, 'w', encoding='utf-8') as f:
                            f.write(converted)
                        task.vtt_t2s = t2s_target
                        task_log(f"繁简转换完成: {os.path.basename(t2s_target)}")
                    except Exception as e:
                        task_log(f"繁简转换失败: {e}")
                else:
                    task_log("繁简转换：未找到可处理的中文字幕文件")

            # ===== 汇总 =====
            elapsed = time.time() - start_time
            outputs = []
            if task.vtt_original: outputs.append('原语言')
            if task.vtt_translated: outputs.append('中文')
            if task.vtt_bilingual: outputs.append('双语')
            if getattr(task, 'vtt_t2s', None): outputs.append('繁转简')
            task_log(f"完成: {','.join(outputs) or '无输出'}, 耗时 {elapsed:.1f}s")

            # 记录字幕来源到 source.json
            try:
                import json as _json
                source_path = os.path.join(task.output_dir, 'source.json')
                source_data = {}
                if os.path.exists(source_path):
                    with open(source_path, 'r', encoding='utf-8') as f:
                        source_data = _json.load(f)
                if task.vtt_original and os.path.exists(task.vtt_original):
                    source_data[os.path.basename(task.vtt_original)] = {
                        'source': 'ai_generated', 'language': src_lang or '', 'translated': False
                    }
                if task.vtt_translated and os.path.exists(task.vtt_translated):
                    source_data[os.path.basename(task.vtt_translated)] = {
                        'source': 'ai_generated', 'language': 'zh', 'translated': True
                    }
                if task.vtt_bilingual and os.path.exists(task.vtt_bilingual):
                    source_data[os.path.basename(task.vtt_bilingual)] = {
                        'source': 'ai_generated', 'language': 'bilingual', 'translated': True
                    }
                with open(source_path, 'w', encoding='utf-8') as f:
                    _json.dump(source_data, f, ensure_ascii=False, indent=2)
            except Exception:
                pass

        except InterruptedError as e:
            # 任务被取消，清理已生成的文件
            task_log(f"任务已取消: {os.path.basename(task.video_path)}")
            task.status = 'cancelled'
            task.error = '用户取消'
            # 删除可能已生成的部分文件
            for path_attr in ['vtt_original', 'vtt_translated', 'vtt_bilingual']:
                path = getattr(task, path_attr, None)
                if path and os.path.exists(path):
                    try:
                        os.remove(path)
                        self.log(f"已删除部分文件: {path}")
                    except OSError:
                        pass
            raise  # 重新抛出，让 _process_queue 处理

    def _update_progress(self, task, ratio, start_time, total_duration):
        task.progress = ratio
        if total_duration > 0:
            task.current_time = ratio * total_duration
            elapsed = time.time() - start_time
            if elapsed > 0.5:
                task.speed = task.current_time / elapsed
            else:
                task.speed = 0.0
        else:
            task.current_time = 0.0
            task.speed = 0.0
