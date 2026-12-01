/**
 * 有声小说加工坊交互逻辑
 *
 * 职责：标签切换、任务提交、任务列表轮询、书库展示、文件选择
 * 依赖：FileSelector（统一文件选择组件）
 */
(function () {
    'use strict';
    // ===== 全局状态 =====
    var _state = {
        activeTab: 'new',
        taskPollTimer: null,
        libraryLoaded: false,
        enginesLoaded: false,
        selectedAudioPath: ''
    };
    // 音频文件后缀白名单
    var AUDIO_EXTS = ['mp3', 'm4a', 'wav', 'flac', 'aac', 'ogg', 'wma', 'opus', 'm4b', 'aiff', 'aif'];
    // CSRF token：先读 meta，无则异步从 /api/auth/csrf_token 拉取
    var _csrfTokenCache = null;
    function _readMetaToken() {
        var meta = document.querySelector('meta[name="csrf-token"]');
        return meta ? meta.content : '';
    }
    function _csrfHeaders() {
        var h = {};
        var t = _csrfTokenCache || _readMetaToken();
        if (t)
            h['X-CSRF-Token'] = t;
        return h;
    }
    // 启动时异步获取并缓存 token，避免首次 POST 拿不到
    fetch('/api/auth/csrf_token').then(function (r) { return r.json(); }).then(function (d) {
        if (d && d.csrf_token)
            _csrfTokenCache = d.csrf_token;
    }).catch(function () { });
    // ===== Toast =====
    function toast(msg, type) {
        var el = document.getElementById('mtxt-toast');
        if (!el)
            return;
        el.textContent = msg;
        el.className = 'mtxt-toast' + (type ? ' mtxt-toast-' + type : '');
        requestAnimationFrame(function () {
            el.classList.add('show');
        });
        clearTimeout(el._timer);
        el._timer = setTimeout(function () {
            el.classList.remove('show');
        }, 2500);
    }
    window._mtxtToast = toast;
    // ===== 标签切换 =====
    window.switchMtxtTab = function (tabName) {
        _state.activeTab = tabName;
        document.querySelectorAll('.mtxt-tab').forEach(function (el) {
            el.classList.toggle('active', el.dataset.tab === tabName);
        });
        document.querySelectorAll('.mtxt-tab-panel').forEach(function (el) {
            el.classList.toggle('active', el.id === 'panel-' + tabName);
        });
        if (tabName === 'tasks') {
            loadTaskList();
            loadConcurrency();
            _startTaskPolling();
        }
        else {
            _stopTaskPolling();
        }
        if (tabName === 'library' && !_state.libraryLoaded) {
            loadLibrary();
        }
        if (tabName === 'books') {
            loadArsmBooks();
            _arsmStartPoll();
        }
        else {
            _arsmStopPoll();
        }
        if (tabName === 'hotword' && typeof loadHotwords === 'function') {
            loadHotwords();
        }
        if (tabName === 'knowledge' && typeof loadKnowledge === 'function') {
            loadKnowledge();
        }
    };
    // ===== 文件选择（复用 FileSelector） =====
    window.openFilePicker = function () {
        if (typeof FileSelector === 'undefined') {
            toast('文件选择组件未加载', 'error');
            return;
        }
        FileSelector.open({
            title: '选择音频文件',
            mode: 'file',
            multiple: false,
            extensions: AUDIO_EXTS,
            onConfirm: function (files) {
                if (files && files.length > 0) {
                    _state.selectedAudioPath = files[0].path;
                    var input = document.getElementById('audio-path-input');
                    input.value = files[0].path;
                    // 自动填充书名（如未填）
                    var titleInput = document.getElementById('book-title-input');
                    if (!titleInput.value) {
                        titleInput.value = files[0].name.replace(/\.[^.]+$/, '');
                    }
                    var outputInput = document.getElementById('output-name-input');
                    if (!outputInput.value) {
                        outputInput.value = files[0].name.replace(/\.[^.]+$/, '');
                    }
                }
            }
        });
    };
    // 兼容旧调用（自定义弹窗的回调）
    window.closeFilePicker = function (e) {
        if (e && e.target !== e.currentTarget)
            return;
        document.getElementById('file-modal').classList.remove('show');
    };
    window.filterFileList = function () { };
    window.confirmFilePicker = function () { };
    // ===== 输出目录选择（目录模式） =====
    window.openOutputDirPicker = function () {
        if (typeof FileSelector === 'undefined') {
            toast('文件选择组件未加载', 'error');
            return;
        }
        FileSelector.open({
            title: '选择输出目录',
            mode: 'dir',
            multiple: false,
            confirmText: '选择此目录',
            onConfirm: function (dirs) {
                if (dirs && dirs.length > 0) {
                    document.getElementById('output-dir-input').value = dirs[0].path;
                }
            }
        });
    };
    window.clearOutputDir = function () {
        document.getElementById('output-dir-input').value = '';
    };
    // ===== 高级设置展开/收起 =====
    window.toggleAdvancedSettings = function () {
        var panel = document.getElementById('advanced-settings');
        var icon = document.getElementById('adv-icon');
        var shown = panel.style.display !== 'none';
        panel.style.display = shown ? 'none' : 'block';
        icon.style.transform = shown ? '' : 'rotate(90deg)';
    };
    // ===== 引擎切换联动：FunASR 强制中文 / 外部插件引擎按能力限制语种 =====
    // 内置引擎之外的引擎 id 都来自插件（引擎 id = 插件 id）；可用语种由 AsrCaps 提供
    // （后端按插件能力矩阵下发，插件升级语种后前端零改动）。能力未就绪时不禁用，避免误伤。
    var _BUILTIN_ASR = { auto: 1, funasr: 1, whisper: 1, cloud_asr: 1, cloud_api: 1 };
    function _capsApi() {
        var w = window;
        return w.AsrCaps || w.VivoCaps || null;
    }
    function _isExternalAsrEngine(engine) {
        return !!engine && !_BUILTIN_ASR[engine];
    }
    function _externalAllowsLang(lang) {
        var api = _capsApi();
        return api ? api.allows(lang) : true;
    }
    window.onEngineChange = function () {
        var engine = document.getElementById('engine-select').value;
        var langSelect = document.getElementById('language-select');
        if (engine === 'funasr') {
            // FunASR 仅支持中文，强制切到 zh 并禁用
            langSelect.value = 'zh';
            langSelect.disabled = true;
            langSelect.title = 'FunASR 仅支持中文';
            return;
        }
        if (_isExternalAsrEngine(engine)) {
            // 外部转写插件：可用语种与提示文案都来自插件能力矩阵
            var api = _capsApi();
            langSelect.disabled = false;
            langSelect.title = api ? api.hint() : '';
            for (var i = 0; i < langSelect.options.length; i++) {
                var v = langSelect.options[i].value || '';
                langSelect.options[i].disabled = !_externalAllowsLang(v);
            }
            if (langSelect.value && !_externalAllowsLang(langSelect.value)) {
                langSelect.value = 'auto';
            }
            return;
        }
        langSelect.disabled = false;
        langSelect.title = '';
        // 恢复全部语言选项可用（此前可能被插件引擎/funasr 限制）
        for (var j = 0; j < langSelect.options.length; j++) {
            langSelect.options[j].disabled = false;
        }
    };
    // 引擎下拉由后端统一引擎视图重建（本地 funasr/whisper、云端ASR共享需配置才出现、
    // 外部插件引擎检测到才出现；默认引擎跟随「识别与模型」中心页设置 mtxt_default_engine）
    function _initEngineOptions() {
        // 预热插件能力矩阵（就绪后语种联动自动采用插件实测能力，而非兜底表）
        var _cap = _capsApi();
        if (_cap)
            _cap.load();
        var sel = document.getElementById('engine-select');
        if (!sel)
            return;
        fetch('/api/mtxt/engines')
            .then(function (r) { return r.json(); })
            .then(function (data) {
            if (!data || !data.success)
                return;
            var engines = data.engines || [];
            var labels = data.labels || {};
            var def = data.default || 'auto';
            // 仅保留用户正在使用的引擎；初次为默认引擎
            var cur = sel.value || '';
            sel.innerHTML = '';
            function add(val, label) {
                var o = document.createElement('option');
                o.value = val;
                o.textContent = label || val;
                sel.appendChild(o);
            }
            add('auto', labels['auto'] || '自动（本地优先 → 云端兜底）');
            engines.forEach(function (id) {
                if (id === 'auto')
                    return;
                add(id, labels[id] || id);
            });
            if (cur && cur !== 'auto' && engines.indexOf(cur) >= 0) {
                sel.value = cur;
            }
            else {
                sel.value = (def !== 'auto' && engines.indexOf(def) >= 0) ? def : 'auto';
            }
            if (typeof onEngineChange === 'function')
                onEngineChange();
        })
            .catch(function () {
            // 接口失败：保留 HTML 内置的 auto 兜底选项
        });
    }
    function _log(msg) {
        if (typeof console !== 'undefined')
            console.log('[mtxt] ' + msg);
    }
    // ===== 任务提交 =====
    window.submitTask = function () {
        var audioPath = document.getElementById('audio-path-input').value.trim();
        if (!audioPath) {
            toast('请先选择音频文件', 'error');
            return;
        }
        var title = document.getElementById('book-title-input').value.trim();
        var outputName = document.getElementById('output-name-input').value.trim();
        var engine = document.getElementById('engine-select').value;
        var mode = parseInt(document.getElementById('mode-select').value, 10);
        var language = document.getElementById('language-select').value;
        var outputDir = document.getElementById('output-dir-input').value.trim();
        var silenceThreshold = parseInt(document.getElementById('silence-threshold-input').value, 10) || 1500;
        var maxSentences = parseInt(document.getElementById('max-sentences-input').value, 10) || 5;
        var autoT2s = document.getElementById('auto-t2s-input').checked;
        var btn = document.getElementById('submit-btn');
        btn.disabled = true;
        btn.innerHTML = '<img src="/icons/ic_clock.svg" alt=""> 提交中...';
        fetch('/api/mtxt/submit', {
            method: 'POST',
            headers: Object.assign({ 'Content-Type': 'application/json' }, _csrfHeaders()),
            body: JSON.stringify({
                audio_path: audioPath,
                title: title,
                output_name: outputName,
                engine: engine,
                mode: mode,
                language: language,
                output_dir: outputDir,
                paragraph_silence_ms: silenceThreshold,
                paragraph_max_sentences: maxSentences,
                auto_t2s: autoT2s
            })
        }).then(function (r) { return r.json(); }).then(function (data) {
            if (data.success) {
                toast('任务已提交，正在后台识别', 'success');
                // 跳转到任务列表
                switchMtxtTab('tasks');
                // 重置表单（保留引擎/语言/段落设置，方便连续提交同类任务）
                document.getElementById('audio-path-input').value = '';
                document.getElementById('book-title-input').value = '';
                document.getElementById('output-name-input').value = '';
                document.getElementById('output-dir-input').value = '';
                _state.selectedAudioPath = '';
            }
            else {
                toast(data.error || '提交失败', 'error');
            }
        }).catch(function (err) {
            toast('网络错误: ' + err.message, 'error');
        }).finally(function () {
            btn.disabled = false;
            btn.innerHTML = '<img src="/icons/ic_check2.svg" alt=""> 提交识别任务';
        });
    };
    // ===== 预览识别 =====
    window.previewRecognize = function () {
        var audioPath = document.getElementById('audio-path-input').value.trim();
        if (!audioPath) {
            toast('请先选择音频文件', 'error');
            return;
        }
        var engine = document.getElementById('engine-select').value;
        var language = document.getElementById('language-select').value;
        var previewCard = document.getElementById('preview-card');
        var contentEl = document.getElementById('preview-content');
        previewCard.style.display = 'block';
        contentEl.innerHTML = '<div style="color:var(--text3)">识别中，请稍候（最多 60 秒）...</div>';
        fetch('/api/mtxt/recognize/preview', {
            method: 'POST',
            headers: Object.assign({ 'Content-Type': 'application/json' }, _csrfHeaders()),
            body: JSON.stringify({ audio_path: audioPath, engine: engine, language: language })
        }).then(function (r) { return r.json(); }).then(function (data) {
            if (data.success) {
                var html = '<div style="margin-bottom:8px;color:var(--text3);font-size:12px">引擎: ' + data.engine + ' · 句子数: ' + data.sentences.length + '</div>';
                html += '<div style="border-left:3px solid var(--accent);padding-left:12px">';
                data.sentences.forEach(function (s) {
                    html += '<div style="margin-bottom:6px">' + _escapeHtml(s.text) + '</div>';
                });
                html += '</div>';
                contentEl.innerHTML = html;
            }
            else {
                contentEl.innerHTML = '<div style="color:#ef4444">' + _escapeHtml(data.error || '识别失败') + '</div>';
            }
        }).catch(function (err) {
            contentEl.innerHTML = '<div style="color:#ef4444">网络错误: ' + _escapeHtml(err.message) + '</div>';
        });
    };
    function _escapeHtml(s) {
        if (s == null)
            return '';
        return String(s).replace(/[&<>"']/g, function (c) {
            return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
        });
    }
    // ===== 任务列表（分页 + 滚动懒加载） =====
    var _taskListState = { offset: 0, total: 0, hasMore: false, loading: false };
    var TASK_PAGE_SIZE = 50;
    function _taskListEl() { return document.getElementById('task-list'); }
    function _taskListFooterHtml() {
        var st = _taskListState;
        if (st.total === 0)
            return '';
        var text = '共 ' + st.total + ' 条';
        if (st.hasMore) {
            text = '已显示 ' + st.offset + ' / ' + st.total + ' 条 · 继续上滑加载';
        }
        return '<div id="task-list-footer" style="padding:8px;text-align:center;font-size:12px;color:var(--text3)">' + text + '</div>';
    }
    function _taskCardHtml(t) {
        var statusText = _statusText(t.status);
        var statusClass = 'mtxt-status-' + t.status;
        var progress = Math.round(t.progress || 0);
        var createTime = _formatTime(t.created_at);
        var durationText = t.duration_ms > 0 ? _formatDuration(t.duration_ms) : '-';
        var hasRunning = (t.status === 'running' || t.status === 'pending');
        var html = '';
        html += '<div class="mtxt-task-item">';
        html += '  <div class="mtxt-task-head">';
        html += '    <div class="mtxt-task-title"><img src="/icons/ic_doc.svg" alt=""><span class="title-text">' + _escapeHtml(t.title || t.audio_path) + '</span></div>';
        html += '    <span class="mtxt-task-status ' + statusClass + '">' + statusText + '</span>';
        html += '  </div>';
        html += '  <div class="mtxt-task-progress">';
        html += '    <div class="mtxt-progress-bar"><div class="mtxt-progress-fill" style="width:' + progress + '%"></div></div>';
        html += '    <span class="mtxt-progress-text">' + progress + '%</span>';
        html += '  </div>';
        html += '  <div class="mtxt-task-meta">';
        html += '    <span><img src="/icons/ic_clock.svg" alt="" style="width:12px;height:12px"> ' + createTime + '</span>';
        html += '    <span>时长: ' + durationText + '</span>';
        if (t.sentence_count > 0)
            html += '<span>句子: ' + t.sentence_count + '</span>';
        if (t.engine)
            html += '<span>引擎: ' + _escapeHtml(t.engine) + '</span>';
        if (t.stage)
            html += '<span>阶段: ' + _escapeHtml(t.stage) + '</span>';
        html += '  </div>';
        if (t.error) {
            html += '<div style="font-size:12px;color:#ef4444;padding:6px 10px;background:rgba(239,68,68,.08);border-radius:6px">' + _escapeHtml(t.error) + '</div>';
        }
        html += '  <div class="mtxt-task-actions">';
        if (hasRunning) {
            html += '<button class="mtxt-btn mtxt-btn-danger" onclick="cancelTask(\'' + t.task_id + '\')"><img src="/icons/ic_close.svg" alt=""> 取消</button>';
        }
        if (t.status === 'done') {
            var readerFile = t.rel_path || _extractFilename(t.output_path);
            html += '<button class="mtxt-btn mtxt-btn-primary" onclick="location.href=\'/mtxt/reader?file=' + encodeURIComponent(readerFile) + '\'"><img src="/icons/ic_book.svg" alt=""> 阅读</button>';
        }
        if (t.status === 'error' || t.status === 'canceled') {
            html += '<button class="mtxt-btn" onclick="retryTask(\'' + t.task_id + '\')" title="使用原参数重新识别"><img src="/icons/ic_refresh.svg" alt=""> 重试</button>';
        }
        if (!hasRunning) {
            html += '<button class="mtxt-btn mtxt-btn-danger" onclick="deleteTask(\'' + t.task_id + '\')"><img src="/icons/ic_delete.svg" alt=""> 删除</button>';
        }
        html += '  </div>';
        html += '</div>';
        return html;
    }
    function _setTaskListFooter() {
        var el = _taskListEl();
        if (!el)
            return;
        var old = document.getElementById('task-list-footer');
        if (old)
            old.remove();
        var html = _taskListFooterHtml();
        if (html)
            el.insertAdjacentHTML('beforeend', html);
    }
    function _bindTaskListScroll() {
        var el = _taskListEl();
        if (!el || el.dataset.lazyBound)
            return;
        el.dataset.lazyBound = '1';
        el.addEventListener('scroll', function () {
            if (_taskListState.loading || !_taskListState.hasMore)
                return;
            if (el.scrollTop + el.clientHeight >= el.scrollHeight - 140) {
                loadTaskList(false); // 追加下一页
            }
        });
    }
    function _updateRetryAllBtn(failedCount) {
        var btn = document.getElementById('retry-all-failed-btn');
        if (!btn)
            return;
        var n = failedCount || 0;
        if (n > 0) {
            btn.style.display = '';
            btn.textContent = '重试全部失败(' + n + ')';
        }
        else {
            btn.style.display = 'none';
        }
    }
    window.retryAllFailed = function () {
        var btn = document.getElementById('retry-all-failed-btn');
        if (btn) {
            btn.disabled = true;
            btn.textContent = '重试中…';
        }
        fetch('/api/mtxt/tasks/retry-failed', { method: 'POST', headers: _csrfHeaders() })
            .then(function (r) { return r.json(); })
            .then(function (data) {
            if (btn)
                btn.disabled = false;
            if (data.success) {
                toast('已重试 ' + data.retried + ' 个任务', 'success');
            }
            else {
                toast('重试失败: ' + (data.error || ''), 'error');
            }
            loadTaskList();
            _refreshQueueStats();
        })
            .catch(function () {
            if (btn) {
                btn.disabled = false;
                btn.textContent = '重试全部失败';
            }
            toast('网络错误', 'error');
        });
    };
    window.loadTaskList = function (reset) {
        _bindTaskListScroll();
        var doReset = reset !== false;
        if (_taskListState.loading)
            return;
        var offset = doReset ? 0 : _taskListState.offset;
        _taskListState.loading = true;
        var el = _taskListEl();
        if (el)
            el.style.opacity = 0.7;
        fetch('/api/mtxt/tasks?limit=' + TASK_PAGE_SIZE + '&offset=' + offset)
            .then(function (r) { return r.json(); })
            .then(function (data) {
            _taskListState.loading = false;
            if (el)
                el.style.opacity = 1;
            if (!el)
                return;
            if (!data.success) {
                if (doReset)
                    el.innerHTML = '<div class="empty-tip">加载失败</div>';
                return;
            }
            var arr = data.tasks || [];
            _taskListState.total = data.total || 0;
            _updateRetryAllBtn(data.failed_count);
            if (doReset) {
                el.innerHTML = arr.map(_taskCardHtml).join('');
                if (!arr.length) {
                    el.innerHTML = '<div class="empty-tip"><img src="/icons/ic_clipboard.svg" alt=""><div>暂无任务</div></div>';
                }
                _taskListState.offset = arr.length;
            }
            else {
                el.insertAdjacentHTML('beforeend', arr.map(_taskCardHtml).join(''));
                _taskListState.offset = offset + arr.length;
            }
            _taskListState.hasMore = _taskListState.offset < _taskListState.total;
            _setTaskListFooter();
        })
            .catch(function () {
            _taskListState.loading = false;
            if (el)
                el.style.opacity = 1;
        });
    };
    function _statusText(s) {
        return {
            'pending': '等待中',
            'running': '识别中',
            'done': '已完成',
            'error': '失败',
            'canceled': '已取消'
        }[s] || s;
    }
    function _formatTime(ts) {
        if (!ts)
            return '-';
        var d = new Date(ts * 1000);
        var pad = function (n) { return n < 10 ? '0' + n : n; };
        return d.getMonth() + 1 + '/' + d.getDate() + ' ' + pad(d.getHours()) + ':' + pad(d.getMinutes());
    }
    function _formatDuration(ms) {
        var s = Math.floor(ms / 1000);
        var h = Math.floor(s / 3600);
        var m = Math.floor((s % 3600) / 60);
        var sec = s % 60;
        var pad = function (n) { return n < 10 ? '0' + n : n; };
        if (h > 0)
            return h + ':' + pad(m) + ':' + pad(sec);
        return m + ':' + pad(sec);
    }
    function _extractFilename(path) {
        if (!path)
            return '';
        return path.split(/[\\/]/).pop();
    }
    window.cancelTask = function (taskId) {
        if (!confirm('确认取消该任务？'))
            return;
        fetch('/api/mtxt/task/' + taskId + '/cancel', {
            method: 'POST',
            headers: _csrfHeaders()
        }).then(function (r) { return r.json(); }).then(function (data) {
            if (data.success) {
                toast('任务已取消', 'success');
                loadTaskList();
            }
            else {
                toast(data.error || '取消失败', 'error');
            }
        });
    };
    window.deleteTask = function (taskId) {
        if (!confirm('确认删除该任务记录？（不会删除已生成的 mtxt 文件）'))
            return;
        fetch('/api/mtxt/task/' + taskId, {
            method: 'DELETE',
            headers: _csrfHeaders()
        }).then(function (r) { return r.json(); }).then(function (data) {
            if (data.success) {
                toast('任务已删除', 'success');
                loadTaskList();
            }
            else {
                toast(data.error || '删除失败', 'error');
            }
        });
    };
    window.retryTask = function (taskId) {
        if (!confirm('确认重试该任务？将使用原参数（音频/引擎/语言/段落划分）重新识别。'))
            return;
        fetch('/api/mtxt/task/' + taskId + '/retry', {
            method: 'POST',
            headers: _csrfHeaders()
        }).then(function (r) { return r.json(); }).then(function (data) {
            if (data.success) {
                toast('任务已重新入队', 'success');
                loadTaskList();
            }
            else {
                toast(data.error || '重试失败', 'error');
            }
        }).catch(function (err) { toast('网络错误: ' + err.message, 'error'); });
    };
    // ===== 任务轮询 =====
    function _startTaskPolling() {
        _stopTaskPolling();
        loadConcurrency(); // 进入任务列表时同步并发数显示
        _state.taskPollTimer = setInterval(function () {
            // 列表在顶部才整页刷新（状态变化可见）；深滚阅读时不打扰，滚动到底可手动刷新
            var tl = _taskListEl();
            var atTop = !tl || tl.scrollTop < 60;
            if (atTop)
                loadTaskList(true);
            // 同时刷新队列统计（轻量接口）
            _refreshQueueStats();
        }, 3000);
    }
    function _stopTaskPolling() {
        if (_state.taskPollTimer) {
            clearInterval(_state.taskPollTimer);
            _state.taskPollTimer = null;
        }
    }
    // ===== 任务队列并发配置 =====
    window.loadConcurrency = function () {
        fetch('/api/mtxt/workshop/concurrency')
            .then(function (r) { return r.json(); })
            .then(function (data) {
            if (!data.success || !data.stats)
                return;
            _applyQueueStats(data.stats);
        })
            .catch(function () { });
    };
    // 仅刷新统计文本（用于轮询时调用，避免覆盖用户输入中的并发数）
    function _refreshQueueStats() {
        fetch('/api/mtxt/workshop/concurrency')
            .then(function (r) { return r.json(); })
            .then(function (data) {
            if (!data.success || !data.stats)
                return;
            _applyQueueStatsText(data.stats);
        })
            .catch(function () { });
    }
    function _applyQueueStats(stats) {
        var input = document.getElementById('concurrency-input');
        if (input)
            input.value = stats.concurrency;
        _applyQueueStatsText(stats);
    }
    function _applyQueueStatsText(stats) {
        var el = document.getElementById('queue-stats-text');
        if (!el)
            return;
        var parts = ['活跃: ' + stats.alive_workers, '运行中: ' + stats.running_tasks, '等待: ' + stats.pending_tasks];
        if (stats.paused)
            parts.unshift('已暂停');
        el.textContent = parts.join(' · ');
        var pb = document.getElementById('queue-pause-btn');
        if (pb) {
            pb.style.display = '';
            pb.textContent = stats.paused ? '继续' : '暂停';
            pb.classList.toggle('mtxt-btn-primary', !!stats.paused);
        }
    }
    window.toggleQueuePause = function () {
        var pb = document.getElementById('queue-pause-btn');
        var willPause = !(pb && pb.textContent === '继续');
        fetch('/api/mtxt/workshop/' + (willPause ? 'pause' : 'resume'), {
            method: 'POST',
            headers: _csrfHeaders()
        }).then(function (r) { return r.json(); }).then(function (data) {
            if (!data.success) {
                toast('操作失败', 'error');
                return;
            }
            toast(willPause ? '队列已暂停' : '队列已继续', 'success');
            _applyQueueStatsText(data.stats || {});
        }).catch(function () { toast('网络错误', 'error'); });
    };
    window.saveConcurrency = function () {
        var input = document.getElementById('concurrency-input');
        if (!input)
            return;
        var n = parseInt(input.value, 10);
        if (isNaN(n)) {
            toast('请输入有效的数字', 'error');
            return;
        }
        fetch('/api/mtxt/workshop/concurrency', {
            method: 'POST',
            headers: Object.assign({ 'Content-Type': 'application/json' }, _csrfHeaders()),
            body: JSON.stringify({ concurrency: n })
        }).then(function (r) { return r.json(); }).then(function (data) {
            if (data.success) {
                if (input)
                    input.value = data.concurrency;
                _applyQueueStatsText(data.stats);
                toast('并发数已设置为 ' + data.concurrency, 'success');
            }
            else {
                toast(data.error || '设置失败', 'error');
            }
        }).catch(function (err) {
            toast('网络错误: ' + err.message, 'error');
        });
    };
    // ===== 有声书库 =====
    window.loadLibrary = function () {
        fetch('/api/mtxt/library').then(function (r) { return r.json(); }).then(function (data) {
            if (data.success) {
                _state.libraryLoaded = true;
                _renderLibrary(data.files);
            }
            else {
                toast(data.error || '加载书库失败', 'error');
            }
        }).catch(function (err) {
            toast('网络错误: ' + err.message, 'error');
        });
    };
    // 书库选择状态
    var _libSelected = {}; // {filename: true}
    var _libSelectAll = false;
    window._libSelectAll = _libSelectAll;
    function _renderLibrary(files) {
        var el = document.getElementById('library-grid');
        if (!files || files.length === 0) {
            el.innerHTML = '<div class="empty-tip"><img src="/icons/ic_book.svg" alt=""><div>书库空空如也，去新建一个任务吧</div></div>';
            return;
        }
        var html = '';
        files.forEach(function (f) {
            var isBook = f.type === 'book';
            var readerFile = f.rel_path || f.filename;
            var downloadFile = f.rel_path || f.filename;
            var title = f.title || f.filename;
            var sizeText = _formatSize(f.size_bytes || 0);
            var durText = f.duration_ms > 0 ? _formatDuration(f.duration_ms) : '-';
            var timeText = _formatTime(f.created_at);
            var chapterText = isBook ? ((f.episode_count || 0) + ' 集') : ((f.chapter_count || 0) + ' 章');
            var hasError = !!f.error;
            var fileKey = f.rel_path || f.filename;
            var checked = _libSelected[fileKey] ? 'checked' : '';
            html += '<div class="mtxt-lib-card">';
            html += '  <div class="mtxt-lib-title" title="' + _escapeHtml(title) + '">';
            if (!isBook) {
                html += '    <input type="checkbox" style="width:16px;height:16px;cursor:pointer;margin-right:6px;flex-shrink:0" ' + checked + ' onchange="toggleLibSelect(\'' + _escapeHtml(fileKey).replace(/'/g, "\\'") + '\', this.checked)">';
            }
            html += '    <span style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap;flex:1">' + _escapeHtml(title) + '</span>';
            if (isBook) {
                html += '<span style="font-size:11px;color:#b45309;border:1px solid #b45309;border-radius:4px;padding:0 6px;flex-shrink:0">目录书</span>';
                if ((f.missing_count || 0) > 0)
                    html += '<span style="font-size:11px;color:#ef4444;flex-shrink:0">缺 ' + f.missing_count + ' 集</span>';
            }
            html += '  </div>';
            if (hasError) {
                html += '<div style="font-size:12px;color:#ef4444">读取失败: ' + _escapeHtml(f.error) + '</div>';
            }
            else {
                html += '  <div class="mtxt-lib-meta">';
                html += '    <span><img src="/icons/ic_clock.svg" alt="" style="width:12px;height:12px"> 时长: ' + durText + '</span>';
                html += '    <span><img src="/icons/ic_book.svg" alt="" style="width:12px;height:12px"> ' + chapterText + '</span>';
                if (!isBook)
                    html += '    <span><img src="/icons/ic_file.svg" alt="" style="width:12px;height:12px"> 大小: ' + sizeText + '</span>';
                html += '    <span><img src="/icons/ic_calendar.svg" alt="" style="width:12px;height:12px"> ' + timeText + '</span>';
                if (f.engine)
                    html += '<span>引擎: ' + _escapeHtml(f.engine) + '</span>';
                html += '  </div>';
            }
            html += '  <div class="mtxt-lib-actions">';
            if (!hasError) {
                if (isBook) {
                    html += '<button class="mtxt-btn mtxt-btn-primary" onclick="location.href=\'/mtxt/reader?book=' + encodeURIComponent(readerFile) + '\'"><img src="/icons/ic_book.svg" alt=""> 阅读</button>';
                }
                else {
                    html += '<button class="mtxt-btn mtxt-btn-primary" onclick="location.href=\'/mtxt/reader?file=' + encodeURIComponent(readerFile) + '\'"><img src="/icons/ic_book.svg" alt=""> 阅读</button>';
                    html += '<button class="mtxt-btn" onclick="location.href=\'/mtxt/reader?file=' + encodeURIComponent(readerFile) + '&ai_proof=1\'"><img src="/icons/ic_cog.svg" alt=""> AI校对</button>';
                }
            }
            if (!isBook)
                html += '<button class="mtxt-btn" onclick="downloadMtxt(\'' + encodeURIComponent(downloadFile) + '\')"><img src="/icons/ic_download.svg" alt=""> 下载</button>';
            html += '  </div>';
            html += '</div>';
        });
        el.innerHTML = html;
    }
    function _formatSize(bytes) {
        if (bytes < 1024)
            return bytes + ' B';
        if (bytes < 1024 * 1024)
            return (bytes / 1024).toFixed(1) + ' KB';
        if (bytes < 1024 * 1024 * 1024)
            return (bytes / 1024 / 1024).toFixed(1) + ' MB';
        return (bytes / 1024 / 1024 / 1024).toFixed(2) + ' GB';
    }
    window.downloadMtxt = function (filename) {
        window.location.href = '/api/mtxt/download/' + filename;
    };
    // ===== 书库勾选 + 批量AI校对 =====
    window.toggleLibSelect = function (fileKey, checked) {
        if (checked) {
            _libSelected[fileKey] = true;
        }
        else {
            delete _libSelected[fileKey];
        }
    };
    window.selectAllLibrary = function (selectAll) {
        _libSelectAll = selectAll;
        window._libSelectAll = _libSelectAll;
        var grid = document.getElementById('library-grid');
        if (!grid)
            return;
        var checkboxes = grid.querySelectorAll('input[type=checkbox]');
        checkboxes.forEach(function (cb) {
            cb.checked = selectAll;
            // 从 onchange 中提取 fileKey 太复杂，直接重新渲染
        });
        // 直接清空或全选
        if (!selectAll) {
            _libSelected = {};
        }
        else {
            // 重新加载书库以填充 _libSelected
            fetch('/api/mtxt/library').then(function (r) { return r.json(); }).then(function (data) {
                if (data.success && data.files) {
                    data.files.forEach(function (f) {
                        _libSelected[f.rel_path || f.filename] = true;
                    });
                }
                document.getElementById('lib-select-all-text').textContent = selectAll ? '取消全选' : '全选';
            });
            return;
        }
        document.getElementById('lib-select-all-text').textContent = selectAll ? '取消全选' : '全选';
    };
    window.batchAiProofread = function () {
        var selected = Object.keys(_libSelected);
        if (selected.length === 0) {
            toast('请先勾选要校对的文件', 'error');
            return;
        }
        if (!confirm('确认对 ' + selected.length + ' 个文件进行 AI 批量校对？\n每个文件处理第 1 章，串行执行。'))
            return;
        var progBox = document.getElementById('batch-progress');
        var progText = document.getElementById('batch-progress-text');
        var progCount = document.getElementById('batch-progress-count');
        var progFill = document.getElementById('batch-progress-fill');
        var progLog = document.getElementById('batch-progress-log');
        progBox.style.display = 'block';
        progLog.innerHTML = '';
        progFill.style.width = '0%';
        progText.textContent = '开始批量校对...';
        progCount.textContent = '0/' + selected.length;
        fetch('/api/mtxt/ai/proofread_batch', {
            method: 'POST',
            headers: Object.assign({ 'Content-Type': 'application/json' }, _csrfHeaders()),
            body: JSON.stringify({ filenames: selected })
        }).then(function (r) { return r.json(); }).then(function (data) {
            if (!data.success) {
                progText.textContent = '校对失败: ' + (data.error || '未知错误');
                progText.style.color = '#ef4444';
                return;
            }
            var results = data.data.results || [];
            var totalErrors = data.data.total_errors || 0;
            var successCount = results.filter(function (r) { return r.success; }).length;
            var failCount = results.length - successCount;
            // 逐条输出日志
            var logHtml = '';
            results.forEach(function (r, idx) {
                var fname = r.filename.split('/').pop();
                if (r.success) {
                    var s = r.summary || {};
                    logHtml += '<div style="color:#22c55e">[' + (idx + 1) + '] ✓ ' + _escapeHtml(fname) + ' - 段落:' + (s.total || 0) + ' 错误:' + (s.error_count || 0) + '</div>';
                }
                else {
                    logHtml += '<div style="color:#ef4444">[' + (idx + 1) + '] ✗ ' + _escapeHtml(fname) + ' - ' + _escapeHtml(r.error || '失败') + '</div>';
                }
            });
            progLog.innerHTML = logHtml;
            progFill.style.width = '100%';
            progText.textContent = '完成: 成功 ' + successCount + ' / 失败 ' + failCount + ' / 纠错 ' + totalErrors + ' 处';
            progText.style.color = failCount > 0 ? '#f59e0b' : '#22c55e';
            progCount.textContent = results.length + '/' + selected.length;
            toast('批量校对完成，纠错 ' + totalErrors + ' 处', 'success');
        }).catch(function (err) {
            progText.textContent = '网络错误: ' + err.message;
            progText.style.color = '#ef4444';
        });
    };
    // ===== 初始化 =====
    document.addEventListener('DOMContentLoaded', function () {
        // file_selector.js 已在 head_extra 中同步加载，DOMContentLoaded 时应已就绪
        if (typeof FileSelector === 'undefined') {
            console.warn('[mtxt] FileSelector 未加载，文件浏览功能将不可用。请检查 /js/file_selector.js 是否可访问。');
        }
        else {
            console.log('[mtxt] FileSelector 已就绪');
        }
        // 加载上次提交时记忆的转写参数，自动回显到表单
        _loadWorkshopDefaults();
        // 检测外部应用插件（vivo 语音转写）并注入引擎选项（无插件时静默跳过）
        _initEngineOptions();
    });
    // 从后端加载记忆的转写参数（语言/输出目录/段落划分/繁转简），回显到表单
    function _loadWorkshopDefaults() {
        fetch('/api/mtxt/workshop/defaults')
            .then(function (r) { return r.json(); })
            .then(function (data) {
            if (!data.success || !data.defaults)
                return;
            var d = data.defaults;
            var langSel = document.getElementById('language-select');
            if (langSel && d.language)
                langSel.value = d.language;
            var outDir = document.getElementById('output-dir-input');
            if (outDir && d.output_dir)
                outDir.value = d.output_dir;
            var silence = document.getElementById('silence-threshold-input');
            if (silence && d.paragraph_silence_ms)
                silence.value = d.paragraph_silence_ms;
            var maxSent = document.getElementById('max-sentences-input');
            if (maxSent && d.paragraph_max_sentences)
                maxSent.value = d.paragraph_max_sentences;
            var t2s = document.getElementById('auto-t2s-input');
            if (t2s)
                t2s.checked = !!d.auto_t2s;
        }).catch(function () { });
    }
    // 暴露给 hotword_manage.js / knowledge_base.js 复用
    window._csrfHeaders = _csrfHeaders;
    // ===== 有声书集 · 整书转写（arsm） =====
    var _arsmState = { scan: null, timer: null };
    function _arsmEl(id) { return document.getElementById(id); }
    window.openArsmDirPicker = function () {
        if (typeof FileSelector === 'undefined') {
            toast('文件选择组件未加载', 'error');
            return;
        }
        FileSelector.open({
            title: '选择书集顶层目录',
            mode: 'dir',
            multiple: false,
            confirmText: '选择此目录',
            onConfirm: function (dirs) {
                if (dirs && dirs.length > 0) {
                    _arsmEl('arsm-dir-input').value = dirs[0].path;
                }
            }
        });
    };
    function _fillArsmSelects() {
        var sel = _arsmEl('arsm-engine-select');
        var langSel = _arsmEl('arsm-language-select');
        if (langSel) {
            var src = _arsmEl('language-select');
            if (src)
                langSel.innerHTML = src.innerHTML;
        }
        if (!sel)
            return;
        sel.innerHTML = '<option value="auto">自动（本地优先 → 云端兜底）</option>';
        fetch('/api/mtxt/engines').then(function (r) { return r.json(); }).then(function (data) {
            if (!data || !data.success)
                return;
            var cur = sel.value;
            (data.engines || []).forEach(function (id) {
                var label = (data.labels && data.labels[id]) || id;
                var opt = document.createElement('option');
                opt.value = id;
                opt.textContent = label;
                sel.appendChild(opt);
            });
            if (cur && cur !== 'auto')
                sel.value = cur;
        }).catch(function () { });
    }
    window.arsmScan = function () {
        var dir = (_arsmEl('arsm-dir-input').value || '').trim();
        if (!dir) {
            toast('请先选择目录', 'error');
            return;
        }
        var resEl = _arsmEl('arsm-scan-result');
        resEl.style.display = 'block';
        resEl.innerHTML = '<div style="color:var(--text3)">扫描中…</div>';
        _arsmEl('arsm-create-btn').disabled = true;
        fetch('/api/mtxt/arsm/scan?dir=' + encodeURIComponent(dir))
            .then(function (r) { return r.json(); })
            .then(function (data) {
            if (!data.success) {
                resEl.innerHTML = '<div style="color:#ef4444">' + _escapeHtml(data.error || '扫描失败') + '</div>';
                return;
            }
            var s = data.scan || {};
            _arsmState.scan = s;
            var eps = s.episodes || [];
            var h = '';
            h += '<div style="font-size:14px;font-weight:600;color:var(--text);margin-bottom:4px">' + _escapeHtml(s.book_name || '') + (s.narrator ? ' · ' + _escapeHtml(s.narrator) : '') + '</div>';
            h += '<div><b style="color:var(--accent)">' + eps.length + '</b> 集</div>';
            if (s.warnings && s.warnings.length) {
                h += '<div style="color:#b45309;margin-top:6px;max-height:120px;overflow-y:auto">' + _escapeHtml(s.warnings.slice(0, 8).join('；')) + '</div>';
            }
            if (s.ignored && s.ignored.length) {
                h += '<div style="color:var(--text3);margin-top:4px">忽略 ' + s.ignored.length + ' 个非音频文件</div>';
            }
            if (!eps.length) {
                h += '<div style="color:#ef4444;margin-top:6px">未识别到音频</div>';
            }
            resEl.innerHTML = h;
            _arsmEl('arsm-create-btn').disabled = !eps.length;
        })
            .catch(function (err) {
            resEl.innerHTML = '<div style="color:#ef4444">网络错误</div>';
        });
    };
    window.arsmCreate = function () {
        var dir = (_arsmEl('arsm-dir-input').value || '').trim();
        var engine = (_arsmEl('arsm-engine-select').value || 'auto');
        var lang = (_arsmEl('arsm-language-select').value || 'auto');
        var limit = parseInt(_arsmEl('arsm-limit-input').value, 10) || 0;
        if (!dir) {
            toast('请先选择目录', 'error');
            return;
        }
        var btn = _arsmEl('arsm-create-btn');
        btn.disabled = true;
        btn.innerHTML = '<img src="/icons/ic_zap.svg" alt=""> 正在创建…';
        var body = { root_dir: dir, engine: engine, language: lang, limit_first_n: limit };
        fetch('/api/mtxt/arsm/books', { method: 'POST', headers: Object.assign({ 'Content-Type': 'application/json' }, _csrfHeaders()), body: JSON.stringify(body) })
            .then(function (r) { return r.json(); })
            .then(function (data) {
            btn.innerHTML = '<img src="/icons/ic_zap.svg" alt=""> 创建整书任务';
            if (!data.success) {
                btn.disabled = false;
                toast('创建失败: ' + (data.error || '未知错误'), 'error');
                return;
            }
            var b = data.book || {};
            toast('已创建，' + (b.submitted_episodes || 0) + ' 集进入队列', 'success');
            _arsmState.scan = null;
            _arsmEl('arsm-scan-result').style.display = 'none';
            loadArsmBooks();
        })
            .catch(function (err) {
            btn.innerHTML = '<img src="/icons/ic_zap.svg" alt=""> 创建整书任务';
            btn.disabled = false;
            toast('网络错误', 'error');
        });
    };
    function _arsmStatusText(b) {
        if (b.status === 'merge_error')
            return '<span style="color:#ef4444">合并失败</span>';
        if (b.status === 'failed')
            return '<span style="color:#ef4444">无成功集，请重试失败集</span>';
        if (b.merged) {
            var outdated = b.merge_outdated || (b.done_episodes || 0) < (b.submitted_episodes || b.total_episodes || 0);
            var lacks = (b.missing_episodes && b.missing_episodes.length) ? '（缺 ' + b.missing_episodes.length + ' 集）' : '';
            if (outdated)
                return '<span style="color:#b45309">有新集完成，点「重新合并」补齐' + lacks + '</span>';
            return '<span style="color:#16a34a">已合并完成' + lacks + '</span>';
        }
        if (b.status === 'merging')
            return '<span style="color:#b45309">合并中…</span>';
        var done = b.done_episodes || 0, err = b.error_episodes || 0;
        var sub = b.submitted_episodes || b.total_episodes || 0;
        if (done + err >= sub && sub > 0)
            return '<span style="color:#b45309">等待合并…</span>';
        return '<span>转写中 ' + done + '/' + sub + ' 集' + (err ? ' · 失败 ' + err + ' 集' : '') + '</span>';
    }
    window.loadArsmBooks = function () {
        fetch('/api/mtxt/arsm/books').then(function (r) { return r.json(); }).then(function (data) {
            var el = _arsmEl('arsm-books-list');
            if (!el)
                return;
            if (!data.success) {
                el.innerHTML = '<div class="empty-tip">加载失败</div>';
                return;
            }
            var books = data.books || [];
            var html = '';
            if (data.queue_paused) {
                html += '<div style="padding:8px 12px;border:1px solid #b45309;border-radius:8px;margin-bottom:10px;font-size:12px;color:#b45309">队列已暂停，任务等待中（在「任务列表」点击「继续」恢复）</div>';
            }
            if (!books.length) {
                el.innerHTML = html + '<div class="empty-tip"><img src="/icons/ic_book.svg" alt=""><div>暂无任务</div></div>';
                return;
            }
            books.forEach(function (b) {
                var done = b.done_episodes || 0, err = b.error_episodes || 0;
                var sub = b.submitted_episodes || b.total_episodes || 0;
                var pct = sub ? Math.round(done * 100 / sub) : 0;
                html += '<div style="padding:12px 14px;border:1px solid var(--border);border-radius:10px;margin-bottom:10px;background:var(--bg2)">';
                html += '<div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap">';
                html += '<span style="font-size:14px;font-weight:600;color:var(--text)">' + _escapeHtml(b.book_name || '') + '</span>';
                if (b.narrator)
                    html += '<span style="font-size:12px;color:var(--text3)">' + _escapeHtml(b.narrator) + '</span>';
                html += '<span style="margin-left:auto;font-size:12px;color:var(--text3)">' + _escapeHtml(b.engine || 'auto') + ' · ' + _escapeHtml(b.language || 'auto') + '</span>';
                html += '</div>';
                html += '<div style="display:flex;align-items:center;gap:10px;margin:8px 0">';
                html += '<div style="flex:1;height:6px;background:var(--bg);border-radius:3px;overflow:hidden"><div style="width:' + pct + '%;height:100%;background:var(--accent);transition:width .4s"></div></div>';
                html += '<span style="font-size:12px;color:var(--text2);white-space:nowrap">' + done + '/' + sub + ' 集 (' + pct + '%)</span>';
                html += '</div>';
                html += '<div style="font-size:12px;line-height:1.8;margin-bottom:8px">' + _arsmStatusText(b) + '</div>';
                html += '<div style="display:flex;gap:8px;flex-wrap:wrap">';
                if (b.merged && b.final_rel) {
                    if (b.final_type === 'dir') {
                        html += '<button class="mtxt-btn mtxt-btn-primary" onclick="location.href=\'/mtxt/reader?book=' + encodeURIComponent(b.final_rel) + '\'"><img src="/icons/ic_book.svg" alt=""> 阅读大书</button>';
                    }
                    else {
                        html += '<button class="mtxt-btn mtxt-btn-primary" onclick="location.href=\'/mtxt/reader?file=' + encodeURIComponent(b.final_rel) + '\'"><img src="/icons/ic_book.svg" alt=""> 阅读大书</button>';
                        html += '<button class="mtxt-btn" onclick="location.href=\'/mtxt/reader?file=' + encodeURIComponent(b.final_rel) + '&ai_proof=1\'"><img src="/icons/ic_cog.svg" alt=""> AI校对</button>';
                    }
                }
                if (err > 0) {
                    html += '<button class="mtxt-btn" onclick="arsmRetry(\'' + b.book_id + '\')">重试失败集(' + err + ')</button>';
                }
                var needReMerge = b.merge_outdated || (b.done_episodes || 0) < (b.submitted_episodes || b.total_episodes || 0);
                if (needReMerge || !b.merged) {
                    var btnLabel = !b.merged ? '合并' : (b.final_type === 'dir' ? '更新目录' : '重新合并');
                    html += '<button class="mtxt-btn" onclick="arsmMerge(\'' + b.book_id + '\')"><img src="/icons/ic_check2.svg" alt=""> ' + btnLabel + '</button>';
                }
                html += '</div></div>';
            });
            el.innerHTML = html;
        }).catch(function () { });
    };
    window.arsmRetry = function (bookId) {
        fetch('/api/mtxt/arsm/books/' + bookId + '/retry', { method: 'POST', headers: _csrfHeaders() })
            .then(function (r) { return r.json(); })
            .then(function (data) {
            toast(data.success ? '失败集已重新入队' : '重试失败', data.success ? 'success' : 'error');
            loadArsmBooks();
        }).catch(function () { toast('网络错误', 'error'); });
    };
    window.arsmMerge = function (bookId) {
        toast('合并中…', 'success');
        fetch('/api/mtxt/arsm/books/' + bookId + '/merge', { method: 'POST', headers: Object.assign({ 'Content-Type': 'application/json' }, _csrfHeaders()) })
            .then(function (r) { return r.json(); })
            .then(function (data) {
            if (!data.success) {
                toast('合并失败: ' + (data.error || ''), 'error');
            }
            loadArsmBooks();
        }).catch(function () { toast('网络错误', 'error'); });
    };
    function _arsmStartPoll() {
        if (_arsmState.timer)
            return;
        _arsmState.timer = setInterval(function () {
            if (_state.activeTab === 'books')
                loadArsmBooks();
        }, 5000);
    }
    function _arsmStopPoll() {
        if (_arsmState.timer) {
            clearInterval(_arsmState.timer);
            _arsmState.timer = null;
        }
    }
    _fillArsmSelects();
})();
