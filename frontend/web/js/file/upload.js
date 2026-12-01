/* file/upload.js - 文件上传 + 单文件下载
 * 拆分自原 file_inline.js (2026-08-18)
 * 职责：并发分片上传（裸 body）、实时速度/剩余时间、上传弹窗、单文件下载、批量下载
 * 加载顺序：第 3 个加载
 *
 * ── 上传通道（2026-09-22 性能改造）──────────────────────────────
 * 旧实现：2MB 分片 + 严格串行 + multipart/form-data。
 *   实测（本机回环，300MB，curl/requests 单客户端）：15.4 MB/s。
 * 新实现：16MB 分片 + 4 路并发 + 裸 body（application/octet-stream）。
 *   元数据走 query string，body 是纯字节流 → 省掉 Werkzeug 表单解析与
 *   SpooledTemporaryFile 的中转落盘（整条链路只写盘一次）。
 *   300MB 实测（同一台机器，同一后端）：
 *     2MB × 150 串行  15.4 MB/s   ← 旧方案
 *     16MB × 19 串行  96.4 MB/s
 *     16MB × 4 并发  100.7 MB/s
 *     32MB × 4 并发  113.4 MB/s
 *     64MB × 4 并发  159.6 MB/s
 *   选 16MB 而非更大：并发场景下收益已经饱和（16→64MB 只多 1.6×，但单分片
 *   重传代价涨 4×），16MB 是「吞吐 / 重传粒度」的平衡点。
 * 另注：服务端 waitress 的 recv_bytes 默认 8192 会单独把上限钉在 ~80MB/s，
 *   已在 backend/entry/web_main.py 调到 256K（详见该文件注释）。
 * 后端合并条件同时改为「分片齐了就合并」——并发时尾片可能先到，旧实现会
 * 误判缺片并返回 500。
 * ──────────────────────────────────────────────────────────────
 */

/* 分片与并发（同机实测，300MB 单文件）：
 *   16MB × 4 并发  ≈100 MB/s
 *   32MB × 4 并发  ≈113 MB/s
 *   64MB × 4 并发  ≈160 MB/s
 * 取 32MB × 6：分片大→HTTP 开销占比低；并发 6 与 waitress threads=12 配合（留一半给页面请求）。*/
var UPLOAD_CHUNK_SIZE = 32 * 1024 * 1024;   // 32MB/分片
var UPLOAD_CONCURRENCY = 6;                 // 并发分片数（与 waitress threads 配合）
var UPLOAD_MAX_RETRY = 3;
var UPLOAD_TICK_MS = 400;                   // 速度采样/渲染节流
var UPLOAD_SPEED_WINDOW_MS = 1200;          // 速度滑窗长度

var _upState = null;   // 当前上传会话（null = 空闲）

async function handleFileUpload(files) {
    if (!files || files.length === 0) return;
    if (_upState && _upState.running) {
        if (typeof showToast === 'function') showToast('上传进行中，请等待当前批次完成或点击「中止」');
        return;
    }
    pauseFileAutoRefresh();

    const p = panels[activePanel];
    // 传输中心（页面内面板）取代原来遮挡页面的弹窗
    if (typeof toggleTransferPanel === 'function') { toggleTransferPanel(true); switchTransferTab('up'); }
    const modal = document.getElementById('upload-progress-modal');
    if (modal) modal.style.display = 'none';

    const itemsDiv = document.getElementById('transfer-upload-list')
        || document.getElementById('upload-items');
    itemsDiv.innerHTML = `
        <div style="padding:10px 12px;margin-bottom:10px;font-size:13px;color:var(--fm-text2);background:var(--fm-bg3);border-radius:8px;border:1px solid var(--fm-border);">
            <div style="display:flex;justify-content:space-between;align-items:center;">
                <span>📍 目标位置：<strong style="color:var(--fm-text);">${p.currentDir || '根目录'}</strong></span>
                <span style="color:var(--fm-text3);"><img src="/icons/ic_package.svg" alt="" class="icon-sm"> 共 ${files.length} 个文件</span>
            </div>
            <div id="upload-overall-progress" style="margin-top:8px;display:none;">
                <div style="display:flex;justify-content:space-between;font-size:11px;color:var(--fm-text3);margin-bottom:4px;">
                    <span id="upload-overall-text">总进度</span>
                    <span id="upload-overall-pct">0%</span>
                </div>
                <div style="height:4px;background:var(--fm-border);border-radius:2px;overflow:hidden;">
                    <div id="upload-overall-bar" style="height:100%;width:0%;background:var(--fm-accent);border-radius:2px;transition:width 0.2s ease;"></div>
                </div>
                <div style="display:flex;justify-content:space-between;font-size:11px;color:var(--fm-text3);margin-top:5px;">
                    <span id="upload-overall-speed">连接中…</span>
                    <span id="upload-overall-eta"></span>
                </div>
            </div>
            <div id="upload-result-line" style="margin-top:8px;display:none;"></div>
        </div>`;

    const total = files.length;
    let totalSize = 0;
    for (let i = 0; i < total; i++) totalSize += files[i].size;

    for (let i = 0; i < total; i++) {
        const f = files[i];
        itemsDiv.insertAdjacentHTML('beforeend', `
            <div class="upload-item" id="up-${i}" data-status="pending">
                <span class="upload-item-icon">${getIcon(f.name, 'file')}</span>
                <span class="upload-item-name" title="${escapeAttr(f.name)}">${escapeHtml(f.name)}</span>
                <span class="upload-item-size">${formatSize(f.size)}</span>
                <span class="upload-item-speed"></span>
                <span class="upload-item-status" data-status="pending">排队中</span>
                <span class="upload-item-bar">
                    <span class="upload-item-fill"></span>
                </span>
            </div>`);
    }

    if (total > 0) {
        document.getElementById('upload-overall-progress').style.display = 'block';
    }
    const abortBtn = document.getElementById('upload-abort-btn');
    if (abortBtn) abortBtn.style.display = 'inline-block';

    const state = {
        running: true,
        aborted: false,
        totalSize: totalSize,
        confirmed: 0,     // 已完成分片的字节数
        live: 0,          // 在飞分片已发出的字节数
        hist: [{ t: Date.now(), b: 0 }],   // 速度滑窗
        bps: 0,
        finished: 0,
        failed: 0,
        jobs: [],
        items: [],
        liveXhrs: [],
        targetDir: p.currentDir || '',
        path: null,
    };
    _upState = state;

    for (let i = 0; i < total; i++) {
        const f = files[i];
        const item = {
            index: i,
            file: f,
            fileId: 'up_' + Date.now() + '_' + i + '_' + Math.random().toString(36).slice(2, 8),
            totalChunks: Math.max(1, Math.ceil(f.size / UPLOAD_CHUNK_SIZE)),
            doneChunks: 0,
            confirmed: 0,
            live: 0,
            hist: [{ t: Date.now(), b: 0 }],
            bps: 0,
            ok: false,
            failed: false,
        };
        state.items.push(item);
        for (let c = 0; c < item.totalChunks; c++) {
            state.jobs.push({ item: item, chunk: c, size: Math.min(UPLOAD_CHUNK_SIZE, f.size - c * UPLOAD_CHUNK_SIZE) });
        }
    }

    const tick = setInterval(() => _upRender(state), UPLOAD_TICK_MS);
    await _upRunPool(state);
    clearInterval(tick);
    state.running = false;
    _upRender(state, true);

    // 汇总（只填结果行，保留总进度/速度区块，便于回看最终速率）
    const resultEl = document.getElementById('upload-result-line');
    if (resultEl) {
        const successCount = total - state.failed;
        const parts = [`成功 ${successCount}，失败 ${state.failed}`];
        if (state.aborted) parts.push('已手动中止');
        if (!state.failed && !state.aborted && state.bps > 0) parts.push(_upSpeedText(state.bps));
        resultEl.style.display = 'block';
        resultEl.innerHTML = `<div style="display:flex;justify-content:space-between;align-items:center;">
            <span style="color:var(--fm-success);"><img src="/icons/${state.failed ? 'ic_close' : 'ic_check2'}.svg" alt="" class="icon-sm"> 上传${state.aborted ? '已中止' : '完成'}</span>
            <span style="color:var(--fm-text3);font-size:12px;">${parts.join(' · ')}</span>
        </div>`;
    }
    if (abortBtn) abortBtn.style.display = 'none';
    const footer = document.getElementById('upload-footer');
    if (footer) footer.style.display = 'flex';          // 旧弹窗容器（若存在）
    if (typeof _updateTransferBadge === 'function') _updateTransferBadge();
    if (!state.aborted) loadFiles(p.currentDir, activePanel);
    resumeFileAutoRefresh();
    _upState = state;   // 保留只读结果供再次打开时展示
}

/* 滑动窗口瞬时速度：只用最近 UPLOAD_SPEED_WINDOW_MS 内的字节增量，
 * 比 EMA 更贴合「当前实际速率」，也不会在起步阶段报出虚高值。 */
function _upWindowBps(hist, now, cur) {
    hist.push({ t: now, b: cur });
    while (hist.length > 2 && now - hist[0].t > UPLOAD_SPEED_WINDOW_MS) hist.shift();
    const dt = (now - hist[0].t) / 1000;
    if (dt < 0.3) return 0;                       // 样本不足，先按「计算中」处理
    const bps = (cur - hist[0].b) / dt;
    if (!isFinite(bps) || bps < 0 || bps > 20 * 1024 * 1024 * 1024) return 0;
    return bps;
}

/* ── 渲染：进度条 + 速度 + 剩余时间（400ms 一次，避免高频 DOM 抖动）── */
function _upRender(state, final) {
    const now = Date.now();
    const cur = state.confirmed + state.live;
    if (state.totalSize > 0) {
        // 只在窗口能算出正速率时更新；否则沿用上一次——避免分片间隙/收尾时
        // 速度在「数值 ↔ 计算中…」之间反复跳动。
        const nb = _upWindowBps(state.hist, now, cur);
        if (nb > 0) state.bps = nb;
    }

    const percent = state.totalSize > 0 ? Math.round((cur / state.totalSize) * 100) : 0;
    const overallBar = document.getElementById('upload-overall-bar');
    if (overallBar) overallBar.style.width = percent + '%';
    const overallPct = document.getElementById('upload-overall-pct');
    if (overallPct) overallPct.textContent = percent + '%';
    const overallText = document.getElementById('upload-overall-text');
    if (overallText) overallText.textContent = `总进度 (${formatSize(cur)} / ${formatSize(state.totalSize)})`;
    const speedEl = document.getElementById('upload-overall-speed');
    if (speedEl) speedEl.textContent = _upSpeedText(state.bps, 0);
    const etaEl = document.getElementById('upload-overall-eta');
    if (etaEl) etaEl.textContent = final ? '' : _upEtaText(state.bps, state.totalSize - cur);

    if (typeof _updateTransferBadge === 'function') _updateTransferBadge();
    for (let i = 0; i < state.items.length; i++) {
        const item = state.items[i];
        const el = document.getElementById('up-' + item.index);
        if (!el) continue;
        const done = item.confirmed + item.live;
        const pct = item.file.size > 0 ? (done / item.file.size) * 100 : 100;
        const fill = el.querySelector('.upload-item-fill');
        if (fill) fill.style.width = Math.min(100, pct) + '%';
        const sp = el.querySelector('.upload-item-speed');
        if (!sp) continue;
        if (item.failed || item.ok) { sp.textContent = ''; continue; }
        const nb = _upWindowBps(item.hist, now, done);
        if (nb > 0) item.bps = nb;
        sp.textContent = item.bps ? _upSpeedText(item.bps) : '';
    }
}

function _upSpeedText(bps) {
    if (!bps || !isFinite(bps) || bps < 1024) return '计算中…';
    return formatSize(bps) + '/s';
}

function _upEtaText(bps, remain) {
    if (!bps || !isFinite(bps) || bps < 1024 || remain <= 0) return '';
    const s = Math.round(remain / bps);
    if (s < 60) return `剩余 ${s} 秒`;
    if (s < 3600) return `剩余 ${Math.floor(s / 60)} 分 ${s % 60} 秒`;
    return `剩余 ${Math.floor(s / 3600)} 小时 ${Math.floor((s % 3600) / 60)} 分`;
}

/* ── 并发池：所有文件的所有分片共用一个队列 ── */
function _upRunPool(state) {
    let cursor = 0;
    function next() {
        if (state.aborted) return Promise.resolve();
        if (cursor >= state.jobs.length) return Promise.resolve();
        const job = state.jobs[cursor++];
        if (job.item.failed || job.item.doneChunks >= job.item.totalChunks) return next();
        return _upSendJob(state, job).then(next, next);
    }
    const lanes = [];
    const n = Math.max(1, Math.min(UPLOAD_CONCURRENCY, state.jobs.length));
    for (let i = 0; i < n; i++) lanes.push(next());
    return Promise.all(lanes);
}

/* 单个分片：裸 body 直传，失败重试 UPLOAD_MAX_RETRY 次 */
function _upSendJob(state, job) {
    const item = job.item;
    let attempt = 0;

    function send() {
        return new Promise(function (resolve) {
            if (state.aborted) { resolve(false); return; }
            const start = job.chunk * UPLOAD_CHUNK_SIZE;
            const end = Math.min(start + UPLOAD_CHUNK_SIZE, item.file.size);
            const blob = item.file.slice(start, end);
            const dir = state.targetDir || '';
            const qs = 'filename=' + encodeURIComponent(item.file.name)
                + '&chunkIndex=' + job.chunk
                + '&totalChunks=' + item.totalChunks
                + '&dir=' + encodeURIComponent(dir)
                + '&fileId=' + encodeURIComponent(item.fileId);

            let sent = 0;
            const xhr = new XMLHttpRequest();
            xhr.open('POST', '/api/file/upload/chunk?' + qs, true);
            xhr.setRequestHeader('Content-Type', 'application/octet-stream');

            xhr.upload.onprogress = function (evt) {
                if (!evt.lengthComputable) return;
                const d = evt.loaded - sent;
                sent = evt.loaded;
                item.live += d;
                state.live += d;
            };

            let settled = false;
            state.liveXhrs.push(xhr);
            function finish() {
                const k = state.liveXhrs.indexOf(xhr);
                if (k >= 0) state.liveXhrs.splice(k, 1);
            }
            function retryOrFail() {
                if (settled) return;
                settled = true;
                finish();
                _upDropLive(item, state, sent);
                if (attempt < UPLOAD_MAX_RETRY) {
                    attempt++;
                    setTimeout(send, 600 * attempt);
                } else {
                    _upMarkFailed(state, item);
                    resolve(false);
                }
            }

            xhr.onload = function () {
                if (settled) return;
                let data = null;
                try { data = JSON.parse(xhr.responseText); } catch (e) { data = null; }
                if (xhr.status >= 200 && xhr.status < 300 && data && data.success) {
                    settled = true;
                    finish();
                    _upDropLive(item, state, sent);
                    item.confirmed += blob.size;
                    state.confirmed += blob.size;
                    item.doneChunks++;
                    if (item.doneChunks >= item.totalChunks) {
                        item.ok = true;
                        state.finished++;
                        _upMarkItem(item, 'done', '<img src="/icons/ic_check2.svg" alt="" class="icon-sm"> 成功');
                    }
                    if (data.path) state.path = data.path;
                    resolve(true);
                } else {
                    retryOrFail();
                }
            };
            xhr.onerror = retryOrFail;
            xhr.ontimeout = retryOrFail;
            xhr.onabort = function () { settled = true; finish(); _upDropLive(item, state, sent); resolve(false); };
            xhr.send(blob);
        });
    }
    return send();
}

/* 把「已发出但未确认」的字节从 live 计数中扣回 */
function _upDropLive(item, state, sent) {
    if (!sent) return;
    item.live -= sent;
    state.live -= sent;
    if (item.live < 0) item.live = 0;
    if (state.live < 0) state.live = 0;
}

function _upMarkItem(item, status, html) {
    const el = document.getElementById('up-' + item.index);
    if (!el) return;
    el.dataset.status = status;
    const st = el.querySelector('.upload-item-status');
    if (st) { st.innerHTML = html; st.dataset.status = status; }
    if (status === 'done') { const f = el.querySelector('.upload-item-fill'); if (f) f.style.width = '100%'; }
}

function _upMarkFailed(state, item) {
    if (item.failed) return;
    item.failed = true;
    state.failed++;
    _upMarkItem(item, 'failed', '<img src="/icons/ic_close.svg" alt="" class="icon-sm"> 失败');
}

function uploadAbort() {
    if (!_upState || !_upState.running) return;
    _upState.aborted = true;
    const live = _upState.liveXhrs.slice();
    _upState.liveXhrs.length = 0;
    for (let i = 0; i < live.length; i++) { try { live[i].abort(); } catch (e) {} }
    for (let i = 0; i < _upState.items.length; i++) {
        const item = _upState.items[i];
        if (!item.ok && !item.failed) _upMarkItem(item, 'failed', '已中止');
    }
}

function closeUploadModal() {
    if (_upState && _upState.running) {
        if (typeof showToast === 'function') showToast('上传进行中，可点击「中止」后关闭');
        return;
    }
    const modal = document.getElementById('upload-progress-modal');
    if (modal) modal.style.display = 'none';
    const fi = document.getElementById('fm-file-input');
    if (fi) fi.value = '';
    if (typeof toggleTransferPanel === 'function') toggleTransferPanel(false);
}

function downloadFile(path) {
    if (typeof queueFileDownload === 'function') {
        queueFileDownload(path, path.split('/').pop());
        return;
    }
    const link = document.createElement('a');
    link.href = `/api/file/download?path=${encodeURIComponent(path)}`;
    link.click();
}

function downloadSelected() {
    const p = panels[activePanel];
    const paths = Array.from(p.selectedFiles);
    if (paths.length === 0) return;

    const dangerousPaths = paths.filter(path => {
        const cached = p.securityCache[path];
        if (cached && cached.status === 'dangerous') return true;
        const items = document.querySelectorAll(`#file-grid-${activePanel} .fm-grid-item, #file-list-${activePanel} .fm-list-item`);
        for (const item of items) {
            if (item.dataset.path === path && item.classList.contains('dangerous-file')) return true;
        }
        return false;
    });

    if (dangerousPaths.length > 0) {
        const names = dangerousPaths.map(path => {
            const file = p.allFiles.find(f => f.path === path);
            return file ? file.name : path;
        }).join('、');
        showConfirm(
            '以下文件被安全系统标记为威胁：' + names + '，是否仍要下载？',
            () => paths.forEach(path => downloadFile(path)),
            '安全警告'
        );
        return;
    }

    paths.forEach(path => downloadFile(path));
}
