/**
 * 流式识别弹窗交互。
 *
 * 职责：管理弹窗状态机（待开始→识别中→完成/停止→编辑→保存）。
 * 依赖：StreamClient（WS 客户端）
 *
 * 状态流转：
 * - idle：待开始（显示关闭按钮）
 * - running：识别中（显示停止按钮，文本只读）
 * - done/stopped：识别完成（显示编辑/保存按钮）
 * - editing：编辑模式（文本可编辑，显示保存按钮）
 */
(function () {
    'use strict';
    var _state = {
        open: false,
        phase: 'idle', // idle / running / done / stopped / error / editing
        sessionId: null,
        segments: [], // 累积的段列表
        fullText: '', // 累积的完整文本
        onSave: null, // 保存回调
        audioRange: { start_ms: 0, end_ms: 0 },
        segmentCount: 0,
        username: ''
    };
    /**
     * 打开弹窗，开始流式识别。
     * @param {Object} opts - {audio_path, start_ms, end_ms, engine, language, username, title, onSave}
     * @param {Function} onSave - 保存回调，参数为 (text, segments)
     */
    function open(opts, onSave) {
        opts = opts || {};
        _state.onSave = onSave;
        _state.segments = [];
        _state.fullText = '';
        _state.segmentCount = 0;
        _state.audioRange = {
            start_ms: opts.start_ms || 0,
            end_ms: opts.end_ms || -1,
        };
        _state.username = opts.username || '';
        // 设置标题
        var titleEl = document.getElementById('stream-dialog-title');
        if (titleEl)
            titleEl.textContent = opts.title || '流式识别';
        // 显示弹窗
        var dlg = document.getElementById('stream-dialog');
        if (dlg)
            dlg.classList.add('show');
        _state.open = true;
        // 重置 UI
        _setText('');
        _setStatus('待开始', '');
        _setButtons('idle');
        _setProgress(0, 0, 0);
        // 注册事件监听（仅注册一次，通过 _state.open 判断有效性）
        _registerListeners();
        // 连接 WS 并开始识别
        _setPhase('running');
        _setStatus('连接中...', 'running');
        window.StreamClient.connect().then(function () {
            _setStatus('识别中', 'running');
            window.StreamClient.startStream({
                audio_path: opts.audio_path,
                start_ms: opts.start_ms || 0,
                end_ms: opts.end_ms || -1,
                engine: opts.engine || 'funasr',
                language: opts.language || 'zh',
                username: _state.username,
            });
        }).catch(function (err) {
            _setStatus('连接失败: ' + (err.message || err), 'error');
            _setPhase('error');
        });
    }
    /**
     * 注册 WS 事件监听器（幂等，重复调用安全）。
     */
    var _listenersRegistered = false;
    function _registerListeners() {
        if (_listenersRegistered)
            return;
        _listenersRegistered = true;
        window.StreamClient.on('started', function (data) {
            _state.sessionId = data.session_id;
        });
        window.StreamClient.on('segment', function (data) {
            if (!_state.open)
                return;
            _state.segmentCount++;
            if (data.text) {
                if (_state.fullText && !_state.fullText.endsWith('\n')) {
                    _state.fullText += '\n';
                }
                _state.fullText += data.text;
                _setText(_state.fullText);
            }
            _setProgress(_state.segmentCount, data.start_ms, data.end_ms);
            if (data.error) {
                console.warn('[stream_dialog] 段错误:', data.error);
            }
        });
        window.StreamClient.on('done', function (data) {
            if (!_state.open)
                return;
            var phase = data.state === 'done' ? 'done' :
                data.state === 'stopped' ? 'stopped' :
                    data.state === 'error' ? 'error' : 'done';
            _setPhase(phase);
            var label = phase === 'done' ? '识别完成' :
                phase === 'stopped' ? '已停止' : '错误';
            _setStatus(label + ' · ' + _state.segmentCount + ' 段', phase);
            // 完成后允许编辑
            _setButtons(phase === 'done' || phase === 'stopped' ? 'editable' : 'idle');
        });
        window.StreamClient.on('error', function (data) {
            if (!_state.open)
                return;
            _setPhase('error');
            _setStatus('错误: ' + (data.error || '未知'), 'error');
        });
        window.StreamClient.on('stopped', function () {
            if (!_state.open)
                return;
            _setPhase('stopped');
            _setStatus('已停止 · ' + _state.segmentCount + ' 段', 'stopped');
            _setButtons('editable');
        });
    }
    /**
     * 停止识别。
     */
    function stop() {
        if (_state.sessionId) {
            window.StreamClient.stopStream(_state.sessionId);
        }
    }
    /**
     * 切换编辑模式。
     */
    function toggleEdit() {
        if (_state.phase === 'editing') {
            // 退出编辑，恢复只读
            _setPhase('done');
            _setButtons('editable');
        }
        else {
            _setPhase('editing');
            _setButtons('editing');
        }
    }
    /**
     * 保存结果（触发 onSave 回调）。
     */
    function save() {
        if (!_state.onSave) {
            close();
            return;
        }
        var text = document.getElementById('stream-text').value || _state.fullText;
        try {
            _state.onSave(text, _state.segments);
        }
        catch (e) {
            console.error('[stream_dialog] onSave 回调异常:', e);
        }
        close();
    }
    /**
     * 关闭弹窗。
     */
    function close() {
        // 若识别中，先停止
        if (_state.phase === 'running' && _state.sessionId) {
            window.StreamClient.stopStream(_state.sessionId);
        }
        var dlg = document.getElementById('stream-dialog');
        if (dlg)
            dlg.classList.remove('show');
        _state.open = false;
        _state.phase = 'idle';
        _state.sessionId = null;
    }
    /**
     * 设置文本框内容。
     */
    function _setText(text) {
        var el = document.getElementById('stream-text');
        if (el) {
            el.value = text;
            // 自动滚动到底
            el.scrollTop = el.scrollHeight;
        }
    }
    /**
     * 设置状态标签。
     */
    function _setStatus(text, cls) {
        var el = document.getElementById('stream-status-badge');
        if (el) {
            el.textContent = text;
            el.className = 'stream-dialog-status ' + (cls || '');
        }
    }
    /**
     * 设置按钮显示。
     * mode: idle / running / editable / editing
     */
    function _setButtons(mode) {
        var stopBtn = document.getElementById('stream-btn-stop');
        var editBtn = document.getElementById('stream-btn-edit');
        var saveBtn = document.getElementById('stream-btn-save');
        var textEl = document.getElementById('stream-text');
        if (stopBtn)
            stopBtn.style.display = (mode === 'running') ? 'inline-flex' : 'none';
        if (editBtn)
            editBtn.style.display = (mode === 'editable' || mode === 'editing') ? 'inline-flex' : 'none';
        if (saveBtn)
            saveBtn.style.display = (mode === 'editable' || mode === 'editing') ? 'inline-flex' : 'none';
        // 编辑模式切换文本框可写性
        if (textEl) {
            textEl.readOnly = (mode !== 'editing');
        }
        // 编辑按钮文案
        if (editBtn) {
            editBtn.innerHTML = (mode === 'editing')
                ? '<img src="/icons/ic_lock.svg" alt=""> 只读'
                : '<img src="/icons/ic_edit.svg" alt=""> 编辑';
        }
    }
    /**
     * 设置进度信息。
     */
    function _setProgress(segCount, startMs, endMs) {
        var countEl = document.getElementById('stream-segment-count');
        var timeEl = document.getElementById('stream-time-range');
        var fillEl = document.getElementById('stream-progress-fill');
        if (countEl)
            countEl.textContent = segCount + ' 段';
        if (timeEl) {
            var fmt = function (ms) {
                var s = Math.floor((ms || 0) / 1000);
                var m = Math.floor(s / 60);
                var sec = s % 60;
                return (m < 10 ? '0' : '') + m + ':' + (sec < 10 ? '0' : '') + sec;
            };
            timeEl.textContent = fmt(startMs) + ' / ' + fmt(endMs);
        }
        // 进度条：按音频区间占比
        if (fillEl && _state.audioRange.end_ms > 0) {
            var total = _state.audioRange.end_ms - _state.audioRange.start_ms;
            var cur = (endMs || 0) - _state.audioRange.start_ms;
            var pct = total > 0 ? Math.min(100, Math.round(cur / total * 100)) : 0;
            fillEl.style.width = pct + '%';
        }
    }
    /**
     * 设置阶段。
     */
    function _setPhase(phase) {
        _state.phase = phase;
    }
    // 暴露到全局
    window.StreamDialog = {
        open: open,
        stop: stop,
        toggleEdit: toggleEdit,
        save: save,
        close: close
    };
})();
