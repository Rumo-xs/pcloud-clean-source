/**
 * 流式单句重识别入口。
 *
 * 职责：阅读器右键「流式重识别」入口，调用流式弹窗进行单句重识别，
 * 识别完成后调用现有校对接口保存到 mtxt。
 *
 * 依赖：StreamDialog（弹窗）、reader 的 _state（句子上下文）、_csrfHeaders
 * 复用：/api/mtxt/proof/sentence/<file>/<id> 校对保存接口
 */
(function () {
    'use strict';
    /**
     * 右键菜单「流式重识别」入口。
     * 从 reader 的 _state.currentSentenceCtx 获取当前句子上下文。
     */
    window.ctxStreamRecognize = function () {
        // 访问 reader 的内部状态（通过全局函数获取）
        if (!window._reader_getSentenceCtx || !window._reader_getState) {
            _toast('阅读器状态未就绪', 'error');
            return;
        }
        var ctx = window._reader_getSentenceCtx();
        if (!ctx) {
            _toast('请先右键选择一个句子', 'error');
            return;
        }
        var state = window._reader_getState();
        var meta = state.meta || {};
        var audioPath = meta.source_audio || '';
        if (!audioPath) {
            _toast('源音频路径未知，无法流式重识别', 'error');
            return;
        }
        // 获取用户名（从页面 meta 或 cookie）
        var username = _getUsername();
        // 打开流式弹窗，开始识别
        window.StreamDialog.open({
            audio_path: audioPath,
            start_ms: ctx.startMs,
            end_ms: ctx.endMs,
            engine: 'funasr',
            language: 'zh',
            username: username,
            title: '流式重识别 · 句子 #' + ctx.sentenceId,
        }, function (text, segments) {
            // 保存回调：调用校对接口写入 mtxt
            _saveToMtxt(ctx.sentenceId, text, state.filename);
        });
    };
    /**
     * 调用校对接口保存识别结果到 mtxt。
     * 复用现有 /api/mtxt/proof/sentence/<file>/<id> 接口。
     */
    function _saveToMtxt(sentenceId, newText, filename) {
        if (!newText || !newText.trim()) {
            _toast('识别结果为空，未保存', 'error');
            return;
        }
        if (!filename) {
            _toast('文件名未知，无法保存', 'error');
            return;
        }
        // 获取 CSRF token
        var headers = { 'Content-Type': 'application/json' };
        if (window._csrfHeaders) {
            headers = Object.assign(headers, window._csrfHeaders());
        }
        fetch('/api/mtxt/proof/sentence/' + encodeURIComponent(filename) + '/' + sentenceId, {
            method: 'POST',
            headers: headers,
            body: JSON.stringify({
                action: 'edit',
                new_text: newText.trim(),
            }),
        }).then(function (r) { return r.json(); }).then(function (data) {
            if (data.success) {
                _toast('已保存到 mtxt', 'success');
                // 刷新阅读器内容
                if (window._reader_reload) {
                    window._reader_reload();
                }
            }
            else {
                _toast(data.error || '保存失败', 'error');
            }
        }).catch(function (err) {
            _toast('保存失败: ' + err.message, 'error');
        });
    }
    /**
     * 获取当前登录用户名。
     * 优先从 meta 标签，其次从 cookie。
     */
    function _getUsername() {
        var meta = document.querySelector('meta[name="username"]');
        if (meta && meta.content)
            return meta.content;
        // 从 cookie 读取
        var match = document.cookie.match(/username=([^;]+)/);
        if (match)
            return decodeURIComponent(match[1]);
        return '';
    }
    /**
     * 简易 toast（若 reader 的 _toast 可用则复用）。
     */
    function _toast(msg, type) {
        if (window._toast) {
            window._toast(msg, type);
            return;
        }
        if (window.auroraToast) {
            window.auroraToast(msg, type || 'info', 2000);
        }
    }
})();
