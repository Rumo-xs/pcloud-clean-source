/* ===================== 传输中心 =====================
 * 一块面板管两类任务：
 *   上传 —— 复用 upload.js 的并发分片引擎，渲染容器是 #transfer-upload-list
 *   下载 —— 本文件实现：fetch 流式读取（有进度/速度/可取消），大文件交浏览器原生
 * 面板与弹窗的区别：常驻右侧、可切 tab、进行中数量在徽标上，不遮挡文件列表。
 */

var _transferTab = 'up';

/* 下载队列（同时下载的文件数；分片并发对单文件收益小，多文件并行才有用） */
var _dlTasks = [];
var _dlSeq = 0;
var _DL_CONCURRENCY = 2;
/* 超过该体积直接交给浏览器原生下载：Blob 要整块进内存，太大会拖垮页面 */
var _DL_STREAM_LIMIT = 300 * 1024 * 1024;

/* ---------- 面板控制 ---------- */
function toggleTransferPanel(force) {
    var el = document.getElementById('transfer-panel');
    if (!el) return;
    var show = (typeof force === 'boolean') ? force : !el.classList.contains('show');
    el.classList.toggle('show', show);
    if (show) {
        _updateTransferBadge();
        _dlRender();
    }
}

function switchTransferTab(tab) {
    _transferTab = (tab === 'down') ? 'down' : 'up';
    var upPane = document.getElementById('transfer-pane-up');
    var downPane = document.getElementById('transfer-pane-down');
    if (upPane) upPane.style.display = _transferTab === 'up' ? '' : 'none';
    if (downPane) downPane.style.display = _transferTab === 'down' ? '' : 'none';
    var tabs = document.querySelectorAll('#transfer-panel .transfer-tab');
    for (var i = 0; i < tabs.length; i++) {
        tabs[i].classList.toggle('active', tabs[i].getAttribute('data-tab') === _transferTab);
    }
    if (_transferTab === 'down') _dlRender();
}

function _setCount(id, n) {
    var el = document.getElementById(id);
    if (el) el.textContent = String(n);
}

function _updateTransferBadge() {
    var upRunning = 0;
    if (typeof _upState !== 'undefined' && _upState && _upState.items) {
        for (var i = 0; i < _upState.items.length; i++) {
            var it = _upState.items[i];
            if (!it.ok && !it.failed) upRunning++;
        }
        _setCount('transfer-up-count', _upState.items.length);
    }
    var dlRunning = 0;
    for (var j = 0; j < _dlTasks.length; j++) {
        if (_dlTasks[j].status === 'running' || _dlTasks[j].status === 'pending') dlRunning++;
    }
    _setCount('transfer-down-count', _dlTasks.length);
    var badge = document.getElementById('transfer-badge');
    if (badge) {
        var n = upRunning + dlRunning;
        badge.textContent = String(n);
        badge.setAttribute('data-zero', n === 0 ? '1' : '0');
    }
    var upEmpty = document.getElementById('transfer-up-empty');
    if (upEmpty) upEmpty.style.display = (typeof _upState !== 'undefined' && _upState && _upState.items && _upState.items.length) ? 'none' : '';
    var downEmpty = document.getElementById('transfer-down-empty');
    if (downEmpty) downEmpty.style.display = _dlTasks.length ? 'none' : '';
}

/* ---------- 下载队列 ---------- */
function queueFileDownload(path, filename) {
    if (!path) return;
    var name = filename || (path.split('/').pop() || 'download');
    var task = {
        id: 'dl' + (++_dlSeq),
        path: path,
        name: name,
        size: 0,
        received: 0,
        status: 'pending',
        ctrl: null,
        bps: 0,
        hist: [],
        err: ''
    };
    _dlTasks.push(task);
    toggleTransferPanel(true);
    switchTransferTab('down');
    _dlRender();
    _pumpDownloads();
    return task.id;
}

function _pumpDownloads() {
    var running = 0;
    for (var i = 0; i < _dlTasks.length; i++) {
        if (_dlTasks[i].status === 'running') running++;
    }
    for (var j = 0; j < _dlTasks.length && running < _DL_CONCURRENCY; j++) {
        if (_dlTasks[j].status === 'pending') {
            running++;
            _dlRun(_dlTasks[j]);
        }
    }
}

function _dlBps(task) {
    var now = Date.now();
    task.hist.push([now, task.received]);
    /* 保留最近 1.5 秒采样 */
    while (task.hist.length > 2 && now - task.hist[0][0] > 1500) task.hist.shift();
    var first = task.hist[0];
    var dt = (now - first[0]) / 1000;
    if (dt > 0.25) {
        var bps = (task.received - first[1]) / dt;
        if (bps > 0) task.bps = bps;
    }
}

async function _dlRun(task) {
    task.status = 'running';
    task.ctrl = (typeof AbortController === 'function') ? new AbortController() : null;
    _dlRender();
    var url = '/api/file/download?path=' + encodeURIComponent(task.path);
    try {
        var res = await fetch(url, {
            credentials: 'same-origin',
            signal: task.ctrl ? task.ctrl.signal : undefined
        });
        if (!res.ok) {
            var msg = 'HTTP ' + res.status;
            try { var j = await res.json(); msg = j.error || msg; } catch (e) { /* 非 JSON */ }
            throw new Error(msg);
        }
        var total = parseInt(res.headers.get('Content-Length') || '0', 10) || 0;
        task.size = total;

        /* 大文件：不把整块塞进内存，直接交浏览器（无进度但稳） */
        if (total > _DL_STREAM_LIMIT || !res.body || typeof res.body.getReader !== 'function') {
            task.status = 'native';
            _dlRender();
            var a = document.createElement('a');
            a.href = url;
            a.download = task.name;
            document.body.appendChild(a);
            a.click();
            a.remove();
            return;
        }

        var reader = res.body.getReader();
        var chunks = [];
        var tick = setInterval(function () { _dlBps(task); _dlPatchRow(task); }, 400);
        while (true) {
            var r = await reader.read();
            if (r.done) break;
            chunks.push(r.value);
            task.received += r.value.length;
        }
        clearInterval(tick);
        var blob = new Blob(chunks, { type: res.headers.get('Content-Type') || 'application/octet-stream' });
        var objUrl = URL.createObjectURL(blob);
        var link = document.createElement('a');
        link.href = objUrl;
        link.download = task.name;
        document.body.appendChild(link);
        link.click();
        link.remove();
        setTimeout(function () { URL.revokeObjectURL(objUrl); }, 30000);
        task.status = 'done';
        if (!task.size) task.size = task.received;
    } catch (e) {
        if (task.ctrl && task.ctrl.signal && task.ctrl.signal.aborted) {
            task.status = 'cancelled';
        } else {
            task.status = 'failed';
            task.err = String(e.message || e);
        }
    }
    _dlRender();
    _updateTransferBadge();
    _pumpDownloads();
}

function cancelTransferDownload(id) {
    for (var i = 0; i < _dlTasks.length; i++) {
        var t = _dlTasks[i];
        if (t.id !== id) continue;
        if (t.ctrl) { try { t.ctrl.abort(); } catch (e) { /* 已结束 */ } }
        if (t.status === 'pending') { t.status = 'cancelled'; _dlRender(); _pumpDownloads(); }
        return;
    }
}

function clearTransferDone() {
    var keep = [];
    for (var i = 0; i < _dlTasks.length; i++) {
        var s = _dlTasks[i].status;
        if (s === 'done' || s === 'failed' || s === 'cancelled' || s === 'native') continue;
        keep.push(_dlTasks[i]);
    }
    _dlTasks = keep;
    /* 上传侧：清掉已完成/失败的行（保留进行中的） */
    if (typeof _upState !== 'undefined' && _upState && _upState.items) {
        var host = document.getElementById('transfer-upload-list');
        var rows = host ? host.querySelectorAll('.upload-item') : [];
        for (var j = 0; j < rows.length; j++) {
            var st = rows[j].getAttribute('data-status') || '';
            if (st === 'ok' || st === 'failed' || st === 'done') rows[j].remove();
        }
    }
    _dlRender();
    _updateTransferBadge();
}

/* ---------- 渲染 ---------- */
function _fmtSpeed(bps) {
    if (!bps || !isFinite(bps) || bps < 1024) return '';
    return formatSize(bps) + '/s';
}

function _dlPatchRow(task) {
    var row = document.getElementById('dlrow-' + task.id);
    if (!row) return;
    var pct = task.size > 0 ? Math.min(100, (task.received / task.size) * 100) : 0;
    var fill = row.querySelector('.transfer-bar > i');
    if (fill) fill.style.width = pct.toFixed(1) + '%';
    var meta = row.querySelector('.transfer-item-meta');
    if (meta) {
        meta.innerHTML = '<span>' + formatSize(task.received) + (task.size ? ' / ' + formatSize(task.size) : '') + '</span>'
            + '<span>' + _fmtSpeed(task.bps) + '</span>';
    }
}

function _dlRender() {
    var host = document.getElementById('transfer-download-list');
    if (!host) return;
    var html = '';
    for (var i = 0; i < _dlTasks.length; i++) {
        var t = _dlTasks[i];
        var pct = t.size > 0 ? Math.min(100, (t.received / t.size) * 100) : (t.status === 'done' ? 100 : 0);
        var statusText = {
            pending: '排队中…', running: '', done: '已完成', failed: '失败：' + (t.err || ''),
            cancelled: '已取消', native: '已交给浏览器下载'
        }[t.status] || '';
        var left = t.status === 'done' || t.status === 'native'
            ? formatSize(t.size || t.received)
            : formatSize(t.received) + (t.size ? ' / ' + formatSize(t.size) : '');
        var right = (t.status === 'running') ? _fmtSpeed(t.bps) : statusText;
        var act = (t.status === 'running' || t.status === 'pending')
            ? '<button class="transfer-item-act" title="取消" onclick="cancelTransferDownload(\'' + t.id + '\')">×</button>'
            : '';
        html += '<div class="transfer-item" id="dlrow-' + t.id + '" data-status="'
            + (t.status === 'done' ? 'done' : (t.status === 'failed' ? 'failed' : '')) + '">'
            +   '<div class="transfer-item-main">'
            +     '<div class="transfer-item-name" title="' + escapeHtml(t.name) + '">' + escapeHtml(t.name) + '</div>'
            +     '<div class="transfer-item-meta"><span>' + left + '</span><span>' + escapeHtml(right) + '</span></div>'
            +     '<div class="transfer-bar"><i style="width:' + pct.toFixed(1) + '%"></i></div>'
            +   '</div>'
            +   act
            + '</div>';
    }
    host.innerHTML = html;
    var empty = document.getElementById('transfer-down-empty');
    if (empty) empty.style.display = _dlTasks.length ? 'none' : '';
}
