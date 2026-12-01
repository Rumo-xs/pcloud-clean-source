/* admin_dashboard_inline.js - 从 admin_dashboard.html 抽取的内联 JS */
/* 抽取时间: 2026-08-04 */
/* 原内联 JS 行数: 248 行 */
/* 注意：保留全局作用域，因 HTML 中 onclick 等内联事件需访问全局函数 */

function loadGopeedConfig() {
    fetch('/api/gopeed/config')
        .then(function(r) { return r.json(); })
        .then(function(data) {
            if (data.error) return;
            var el = function(id) { return document.getElementById(id); };
            if (el('gsw-gopeed_downloader_enabled')) setSwitch('gsw-gopeed_downloader_enabled', data.gopeed_downloader_enabled);
            if (el('gsw-gopeed_auto_start')) setSwitch('gsw-gopeed_auto_start', data.gopeed_auto_start);
            if (el('gcfg-gopeed_max_concurrent')) el('gcfg-gopeed_max_concurrent').value = data.gopeed_max_concurrent || 3;
            if (el('gsw-security_scan_enabled')) setSwitch('gsw-security_scan_enabled', data.security_scan_enabled);
            if (el('gcfg-clamav_path')) el('gcfg-clamav_path').value = data.clamav_path || '';
            if (el('gcfg-quarantine_retention_days')) el('gcfg-quarantine_retention_days').value = data.quarantine_retention_days || 30;
        })
        .catch(function() {});
}
function saveGopeedConfig() {
    var payload = {};
    var gsw = function(id) { var el = document.getElementById(id); return el ? el.classList.contains('active') : false; };
    payload.gopeed_downloader_enabled = gsw('gsw-gopeed_downloader_enabled');
    payload.gopeed_auto_start = gsw('gsw-gopeed_auto_start');
    var maxCon = document.getElementById('gcfg-gopeed_max_concurrent');
    payload.gopeed_max_concurrent = maxCon ? (parseInt(maxCon.value) || 3) : 3;
    payload.security_scan_enabled = gsw('gsw-security_scan_enabled');
    var clamav = document.getElementById('gcfg-clamav_path');
    payload.clamav_path = clamav ? clamav.value : '';
    var days = document.getElementById('gcfg-quarantine_retention_days');
    payload.quarantine_retention_days = days ? (parseInt(days.value) || 30) : 30;
    fetch('/api/gopeed/config', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload)
    })
    .then(function(r) { return r.json(); })
    .then(function(data) {
        if (data.success) { toast('下载与安全配置已保存'); }
        else { toast('保存失败: ' + (data.error || '未知错误'), 'error'); }
    })
    .catch(function(e) { toast('保存失败: ' + e.message, 'error'); });
}
document.addEventListener('DOMContentLoaded', function() {
    loadGopeedConfig();
});

// ========== 分词引擎 ==========
function getCsrfToken() {
    var meta = document.querySelector('meta[name="csrf-token"]');
    return meta ? meta.getAttribute('content') : '';
}

function _setSegmenterButtonsDisabled(backend, disabled) {
    var row = document.getElementById('segmenter-' + backend + '-status');
    if (!row) return;
    var card = row.closest('div[style*="padding:12px"]');
    if (!card) return;
    var btns = card.querySelectorAll('button');
    btns.forEach(function(b) { b.disabled = disabled; });
}

async function checkSegmenterStatus() {
    try {
        var res = await fetch('/api/admin/segmenter/status');
        var data = await res.json();
        var backends = [['jieba', 'segmenter-jieba-status'], ['hanlp', 'segmenter-hanlp-status']];
        var anyInstalling = false;
        backends.forEach(function(pair) {
            var key = pair[0], elId = pair[1];
            var el = document.getElementById(elId);
            if (!el || !data[key]) return;
            if (data[key].installing) {
                el.textContent = '安装中...';
                el.style.background = '#3b82f6';
                _setSegmenterButtonsDisabled(key, true);
                anyInstalling = key;
            } else {
                _setSegmenterButtonsDisabled(key, false);
                if (data[key].installed) {
                    el.textContent = '已安装';
                    el.style.background = '#10b981';
                } else if (data[key].last_status === 'failed') {
                    el.textContent = '安装失败';
                    el.style.background = '#ef4444';
                } else {
                    el.textContent = '未安装';
                    el.style.background = '#6b7280';
                }
            }
        });
        // 页面加载时如果发现有正在安装的任务，自动恢复轮询
        if (anyInstalling && (!_segmenterPollBackend || _segmenterPollBackend !== anyInstalling)) {
            startSegmenterProgressPolling(anyInstalling);
        }
    } catch (e) {
        console.error('检查分词引擎状态失败:', e);
    }
}
async function installSegmenter(backend) {
    if (!confirm('确认安装 ' + backend + '？这可能需要几分钟，安装过程中请耐心等待。')) return;
    try {
        _setSegmenterButtonsDisabled(backend, true);
        var res = await fetch('/api/admin/segmenter/install', {
            method: 'POST',
            headers: {'Content-Type': 'application/json', 'X-CSRF-Token': getCsrfToken()},
            body: JSON.stringify({backend: backend})
        });
        var data = await res.json();
        if (data.success) {
            toast(data.message || '安装已开始，请查看下方进度');
            startSegmenterProgressPolling(backend);
        } else {
            _setSegmenterButtonsDisabled(backend, false);
            toast('安装失败: ' + (data.error || '未知错误'), 'error');
        }
    } catch (e) {
        _setSegmenterButtonsDisabled(backend, false);
        toast('安装请求失败: ' + e.message, 'error');
    }
}
async function uninstallSegmenter(backend) {
    if (!confirm('确认卸载 ' + backend + '？')) return;
    try {
        var res = await fetch('/api/admin/segmenter/uninstall', {
            method: 'POST',
            headers: {'Content-Type': 'application/json', 'X-CSRF-Token': getCsrfToken()},
            body: JSON.stringify({backend: backend})
        });
        var data = await res.json();
        if (data.success) {
            toast(data.message || '已卸载');
            checkSegmenterStatus();
        } else {
            toast('卸载失败: ' + (data.error || '未知错误'), 'error');
        }
    } catch (e) {
        toast('卸载请求失败: ' + e.message, 'error');
    }
}
// ========== 分词引擎安装进度轮询 ==========
var _segmenterPollTimer = null;
var _segmenterPollBackend = null;
var _segmenterDotCount = 0;

function startSegmenterProgressPolling(backend) {
    stopSegmenterProgressPolling();
    _segmenterPollBackend = backend;
    var panel = document.getElementById('segmenter-progress-panel');
    if (panel) panel.style.display = 'block';
    var titleEl = document.getElementById('segmenter-progress-title');
    if (titleEl) titleEl.textContent = backend + ' 安装进度';
    var statusEl = document.getElementById('segmenter-progress-status');
    if (statusEl) { statusEl.textContent = '启动中...'; statusEl.style.background = '#3b82f6'; }
    var logEl = document.getElementById('segmenter-progress-log');
    if (logEl) { logEl.textContent = '正在启动 pip 安装进程...'; logEl.scrollTop = logEl.scrollHeight; }
    document.getElementById('segmenter-progress-time').textContent = '';
    document.getElementById('segmenter-progress-file').textContent = '';
    pollSegmenterProgressOnce();
    _segmenterPollTimer = setInterval(pollSegmenterProgressOnce, 1000);
}

function stopSegmenterProgressPolling() {
    if (_segmenterPollTimer) {
        clearInterval(_segmenterPollTimer);
        _segmenterPollTimer = null;
    }
    _segmenterPollBackend = null;
}

async function pollSegmenterProgressOnce() {
    if (!_segmenterPollBackend) return;
    var backend = _segmenterPollBackend;
    try {
        var res = await fetch('/api/admin/segmenter/progress/' + encodeURIComponent(backend) + '?t=' + Date.now());
        var data = await res.json();
        if (data.error) {
            stopSegmenterProgressPolling();
            toast('获取进度失败: ' + data.error, 'error');
            _setSegmenterButtonsDisabled(backend, false);
            return;
        }
        updateSegmenterProgressUI(data);
        if (data.status === 'success' || data.status === 'failed') {
            stopSegmenterProgressPolling();
            setTimeout(checkSegmenterStatus, 500);
            if (data.status === 'success') {
                toast(backend + ' 安装成功！', 'success');
            } else {
                toast(backend + ' 安装失败，请查看日志详情', 'error');
            }
            _setSegmenterButtonsDisabled(backend, false);
        }
    } catch (e) {
        console.error('轮询分词安装进度失败:', e);
    }
}

function updateSegmenterProgressUI(data) {
    var statusEl = document.getElementById('segmenter-progress-status');
    var logEl = document.getElementById('segmenter-progress-log');
    var fileEl = document.getElementById('segmenter-progress-file');
    var timeEl = document.getElementById('segmenter-progress-time');
    if (statusEl) {
        var statusMap = {
            'idle': { text: '空闲', bg: '#6b7280' },
            'installing': { text: '安装中', bg: '#3b82f6' },
            'success': { text: '安装成功', bg: '#10b981' },
            'failed': { text: '安装失败', bg: '#ef4444' },
        };
        var s = statusMap[data.status] || statusMap['idle'];
        var label = s.text;
        if (data.status === 'installing') {
            _segmenterDotCount = (_segmenterDotCount + 1) % 4;
            label += ' .'.repeat(_segmenterDotCount);
        }
        statusEl.textContent = label;
        statusEl.style.background = s.bg;
    }
    if (logEl) {
        var logText = data.log_tail || '(等待输出...)';
        if (logEl.textContent !== logText) {
            logEl.textContent = logText;
            logEl.scrollTop = logEl.scrollHeight;
        }
    }
    if (fileEl) fileEl.textContent = data.log_file ? ('日志: ' + data.log_file) : '';
    if (timeEl) {
        var parts = [];
        if (data.started_at) {
            var d = new Date(data.started_at * 1000);
            parts.push('开始: ' + d.toLocaleTimeString());
            if (data.status === 'installing') {
                var elapsed = Math.floor((Date.now() - d.getTime()) / 1000);
                var mm = Math.floor(elapsed / 60), ss = elapsed % 60;
                parts.push('已用: ' + mm + '分' + ss + '秒');
            }
        }
        if (data.finished_at) parts.push('结束: ' + new Date(data.finished_at * 1000).toLocaleTimeString());
        timeEl.textContent = parts.join('  ');
    }
}

function closeSegmenterProgressPanel() {
    stopSegmenterProgressPolling();
    var panel = document.getElementById('segmenter-progress-panel');
    if (panel) panel.style.display = 'none';
}

document.addEventListener('DOMContentLoaded', function() {
    setTimeout(checkSegmenterStatus, 500);
});
