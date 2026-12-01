/**
 * reader_video_split.ts — `frontend/web/js/reader_video_split.js` 的 TypeScript 源（唯一事实源）。
 *
 * 编译产物原地覆盖 `frontend/web/js/reader_video_split.js`，文件名/路径不变。
 * 书城阅读器「分屏视频」（手机竖屏适配）：在阅读器工具栏注入「分屏视频」菜单。
 *
 * 出口：`window.RVideoSplit = { enable, disable, playPath }`（`reader.js` / 工具栏驱动）。
 *
 * 迁移策略（token 级等价优先）：
 *  - 仅给 `state` / DOM 查询 / 事件参数加最小 `any` 类型标注，
 *    **不改逻辑顺序、不改 `window.X` 名字、不改任何内联 HTML/CSS 字符串**。
 *  - `state._toastTimer` / `state._ovTimer` 是挂在 state 上的运行期字段，用 `any` 容纳。
 */
(function () {
    'use strict';
    var state = {
        active: false,
        folders: [], // 文件夹树 [{type:'dir'|'video', name, path, children, open}]
        queue: [], // 已选视频 path 列表
        queueIdx: 0,
        currentPath: ''
    };
    // ===== 工具 =====
    function el(tag, cls, html) {
        var n = document.createElement(tag);
        if (cls)
            n.className = cls;
        if (html !== undefined)
            n.innerHTML = html;
        return n;
    }
    function esc(s) {
        return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) {
            return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
        });
    }
    function toast(msg) {
        var t = document.getElementById('rsplit-toast');
        if (!t) {
            t = el('div', 'rsplit-toast');
            t.id = 'rsplit-toast';
            document.body.appendChild(t);
        }
        t.textContent = msg;
        t.style.opacity = '1';
        clearTimeout(state._toastTimer);
        state._toastTimer = setTimeout(function () { t.style.opacity = '0'; }, 1800);
    }
    // ===== 加载系列/队列列表（统一队列）=====
    function loadSeriesQueues() {
        var box = document.getElementById('rsplit-series-list');
        if (!box)
            return;
        fetch('/api/video/queues?include_series=1')
            .then(function (r) { return r.json(); })
            .then(function (d) {
            if (!d.success) {
                box.innerHTML = '<div class="rsplit-tip">加载失败</div>';
                return;
            }
            var items = (d.queues || []).concat(d.series || []);
            if (!items.length) {
                box.innerHTML = '<div class="rsplit-tip">暂无系列或队列</div>';
                return;
            }
            box.innerHTML = items.map(function (it) {
                var label = esc(it.name) + (it.type === 'series' ? ' [系列]' : '') + ' (' + (it.video_count || 0) + ')';
                return '<div class="rsplit-series-item" data-id="' + esc(it.id) + '" data-type="' + esc(it.type) + '">' +
                    '<span class="rsplit-series-name">' + label + '</span></div>';
            }).join('');
            Array.prototype.forEach.call(box.querySelectorAll('.rsplit-series-item'), function (el) {
                el.onclick = function () { loadSeriesQueue(el.dataset.id, el.dataset.type); };
            });
        })
            .catch(function () { box.innerHTML = '<div class="rsplit-tip">加载失败</div>'; });
    }
    function loadSeriesQueue(id, type) {
        var url = type === 'series' ? '/api/video/series/' + id : '/api/video/queues/' + id;
        fetch(url)
            .then(function (r) { return r.json(); })
            .then(function (d) {
            var videos = d.videos || (d.series && d.series.videos) || [];
            if (!videos.length) {
                toast('该队列没有视频');
                return;
            }
            state.queue = videos.map(function (v) { return v.path; });
            state.queueIdx = 0;
            updateQueueUI();
            playQueueItem();
            closeModal();
            toast('已加载: ' + (d.name || d.series.name || ''));
        })
            .catch(function () { toast('加载失败'); });
    }
    // ===== 视频库加载（按文件夹折叠）=====
    function loadLibrary() {
        var box = document.getElementById('rsplit-lib-body');
        box.innerHTML = '<div class="rsplit-tip">加载视频库中...</div>';
        fetch('/api/video/list?sort_by=name&sort_order=asc&page=1&per_page=100')
            .then(function (r) { return r.json(); })
            .then(function (d) {
            var videos = Array.isArray(d.videos) ? d.videos : [];
            buildFolders(videos);
            refreshLibrary();
        })
            .catch(function () { box.innerHTML = '<div class="rsplit-tip">加载失败，请重试</div>'; });
    }
    function buildFolders(videos) {
        state.folders = [];
        videos.forEach(function (v) {
            var p = v.path || '';
            var parts = p.split('/').filter(Boolean);
            if (!parts.length)
                return;
            var cursor = state.folders, acc = [];
            for (var i = 0; i < parts.length; i++) {
                acc.push(parts[i]);
                var full = acc.join('/');
                var isFile = i === parts.length - 1;
                if (isFile) {
                    cursor.push({ type: 'video', name: parts[i], path: full });
                }
                else {
                    var dir = null;
                    for (var j = 0; j < cursor.length; j++) {
                        if (cursor[j].type === 'dir' && cursor[j].name === parts[i]) {
                            dir = cursor[j];
                            break;
                        }
                    }
                    if (!dir) {
                        dir = { type: 'dir', name: parts[i], path: full, children: [], open: false };
                        cursor.push(dir);
                    }
                    cursor = dir.children;
                }
            }
        });
        state.folders.sort(sortNode);
    }
    function sortNode(a, b) {
        if (a.type !== b.type)
            return a.type === 'dir' ? -1 : 1;
        return a.name.localeCompare(b.name, 'zh');
    }
    function refreshLibrary() {
        var box = document.getElementById('rsplit-lib-body');
        box.innerHTML = '';
        if (!state.folders.length) {
            box.innerHTML = '<div class="rsplit-tip">视频库为空</div>';
            return;
        }
        state.folders.forEach(function (n) { box.appendChild(renderNode(n, 0)); });
    }
    function renderNode(node, depth) {
        var row = el('div', 'rsplit-node');
        row.style.paddingLeft = (10 + depth * 16) + 'px';
        if (node.type === 'dir') {
            row.className += ' rsplit-dir';
            row.innerHTML = '<span class="rsplit-caret">' + (node.open ? '▾' : '▸') + '</span>' +
                '<span class="rsplit-dir-name">' + esc(node.name) + '</span>' +
                '<span class="rsplit-count">' + node.children.length + '</span>';
            row.onclick = function () { node.open = !node.open; refreshLibrary(); };
            var holder = el('div');
            holder.appendChild(row);
            var wrap = el('div', 'rsplit-dir-children');
            if (node.open)
                node.children.slice().sort(sortNode).forEach(function (c) { wrap.appendChild(renderNode(c, depth + 1)); });
            holder.appendChild(wrap);
            return holder;
        }
        var checked = state.queue.indexOf(node.path) >= 0 ? ' checked' : '';
        row.innerHTML = '<input type="checkbox" class="rsplit-check"' + checked +
            '><span class="rsplit-video-name">' + esc(node.name) + '</span>';
        row.querySelector('input').onchange = function (e) {
            if (e.target.checked) {
                if (state.queue.indexOf(node.path) < 0)
                    state.queue.push(node.path);
            }
            else {
                state.queue = state.queue.filter(function (p) { return p !== node.path; });
            }
            updateQueueUI();
        };
        return row;
    }
    // ===== 队列 UI =====
    function updateQueueUI() {
        var list = document.getElementById('rsplit-queue');
        if (!list)
            return;
        var countEl = document.getElementById('rsplit-queue-count');
        list.innerHTML = '';
        state.queue.forEach(function (p, i) {
            var name = p.split('/').pop();
            var item = el('div', 'rsplit-qitem' + (i === state.queueIdx ? ' active' : ''));
            item.innerHTML = '<span class="rsplit-qidx">' + (i + 1) + '</span>' +
                '<span class="rsplit-qname">' + esc(name) + '</span>' +
                '<span class="rsplit-qdel" title="移除">✕</span>';
            item.onclick = function (e) {
                if (e.target.classList.contains('rsplit-qdel')) {
                    state.queue.splice(i, 1);
                    if (state.queueIdx >= state.queue.length)
                        state.queueIdx = 0;
                    updateQueueUI();
                    return;
                }
                state.queueIdx = i;
                playQueueItem();
                closeModal();
            };
            list.appendChild(item);
        });
        if (countEl)
            countEl.textContent = state.queue.length;
    }
    // ===== 播放 =====
    function playQueueItem() {
        if (!state.queue.length)
            return;
        if (state.queueIdx >= state.queue.length)
            state.queueIdx = 0;
        state.currentPath = state.queue[state.queueIdx];
        var frame = document.getElementById('rsplit-frame');
        if (frame)
            frame.src = '/player/xg?video=' + encodeURIComponent(state.currentPath);
        updateQueueUI();
    }
    function playPath(path) {
        state.queue = [path];
        state.queueIdx = 0;
        playQueueItem();
    }
    // ===== 分屏布局 =====
    function enableSplit() {
        if (state.active)
            return;
        state.active = true;
        var app = document.getElementById('reader-app') || document.querySelector('.reader-app');
        if (!app)
            return;
        // 视频在上、阅读在下
        var split = el('div', 'rsplit');
        split.id = 'rsplit';
        split.innerHTML =
            '<div class="rsplit-video" id="rsplit-video">' +
                '  <div class="rsplit-frame-wrap"><iframe id="rsplit-frame" frameborder="0" allowfullscreen allow="autoplay"></iframe></div>' +
                '  <div class="rsplit-ov" id="rsplit-ov">' +
                '    <button class="rsplit-ovbtn" data-act="subtitle" title="字幕">字幕</button>' +
                '    <button class="rsplit-ovbtn" data-act="filter" title="滤镜">滤镜</button>' +
                '    <button class="rsplit-ovbtn" data-act="audio" title="音效">音效</button>' +
                '    <button class="rsplit-ovbtn" data-act="queue" title="播放队列">队列<em id="rsplit-queue-count">0</em></button>' +
                '    <button class="rsplit-ovbtn" data-act="close" id="rsplit-close" title="关闭分屏">关闭</button>' +
                '  </div>' +
                '</div>' +
                '<div class="rsplit-gutter" id="rsplit-gutter"><div class="rsplit-gutter-line"></div></div>' +
                '<div class="rsplit-reader" id="rsplit-reader"></div>' +
                '<div class="rsplit-modal" id="rsplit-modal">' +
                '  <div class="rsplit-modal-box">' +
                '    <div class="rsplit-modal-head">' +
                '      <span>播放队列</span>' +
                '      <button id="rsplit-modal-close">✕</button>' +
                '    </div>' +
                '<div class="rsplit-lib-head"><span>已选队列（点击播放）</span><button id="rsplit-clear-q">清空</button></div>' +
                '    <div class="rsplit-queue" id="rsplit-queue"></div>' +
                '    <div class="rsplit-lib-head"><span>系列/队列 - 点击加载</span></div>' +
                '    <div class="rsplit-series-list" id="rsplit-series-list"></div>' +
                '    <div class="rsplit-lib-head"><span>视频库 - 勾选加入队列</span></div>' +
                '    <div class="rsplit-lib-body" id="rsplit-lib-body"></div>' +
                '  </div>' +
                '</div>';
        // 移入阅读器内容到下方，隐藏 app 空壳
        var reader = split.querySelector('#rsplit-reader');
        while (app.firstChild)
            reader.appendChild(app.firstChild);
        app.style.display = 'none';
        document.body.appendChild(split);
        // 分隔条拖拽
        initGutter(split);
        // 事件绑定
        document.getElementById('rsplit-modal-close').onclick = closeModal;
        document.getElementById('rsplit-clear-q').onclick = function () { state.queue = []; state.queueIdx = 0; updateQueueUI(); };
        Array.prototype.forEach.call(split.querySelectorAll('.rsplit-ovbtn'), function (b) {
            b.onclick = function () {
                var act = b.dataset.act;
                if (act === 'queue')
                    openModal();
                else if (act === 'close')
                    disableSplit();
                else
                    callFrame(act);
            };
        });
        // 视频区域触摸/点击时显示按钮条，几秒后自动隐藏
        var videoBox = split.querySelector('#rsplit-video');
        var ovBar = split.querySelector('#rsplit-ov');
        function peekBar() {
            if (!ovBar)
                return;
            ovBar.classList.remove('rsplit-ov-hide');
            clearTimeout(state._ovTimer);
            state._ovTimer = setTimeout(hideBar, 3000);
        }
        function hideBar() {
            if (ovBar)
                ovBar.classList.add('rsplit-ov-hide');
        }
        videoBox.addEventListener('touchstart', peekBar, { passive: true });
        videoBox.addEventListener('mousedown', peekBar);
        // 点击按钮后保持显示，避免立即隐藏
        ovBar.addEventListener('touchstart', function (e) { e.stopPropagation(); clearTimeout(state._ovTimer); }, { passive: true });
        ovBar.addEventListener('mousedown', function (e) { e.stopPropagation(); clearTimeout(state._ovTimer); });
        peekBar();
        // 移除 iframe 播放器上栏（mp-top-bar）
        stripFrameTopBar();
        // 盛满浏览器视口
        hideBrowserBars();
        loadLibrary();
        loadSeriesQueues();
    }
    // ===== 调用 iframe 内播放器功能（字幕/滤镜/音效）=====
    function callFrame(act) {
        var frame = document.getElementById('rsplit-frame');
        if (!frame || !frame.contentWindow) {
            toast('播放器未就绪');
            return;
        }
        var fn = act === 'subtitle' ? 'toggleSubtitleMenu'
            : act === 'filter' ? 'toggleFilterMenu'
                : act === 'audio' ? 'toggleAudioMenu' : '';
        if (!fn)
            return;
        try {
            if (typeof frame.contentWindow[fn] === 'function')
                frame.contentWindow[fn]();
            else
                toast('播放器功能不可用');
        }
        catch (e) {
            toast('播放器功能不可用');
        }
    }
    // ===== 移除 iframe 播放器上栏（mp-top-bar）并隐藏系统级提示 =====
    function stripFrameTopBar() {
        var frame = document.getElementById('rsplit-frame');
        if (!frame || !frame.contentDocument)
            return;
        try {
            var doc = frame.contentDocument;
            var bar = doc.querySelector('.mp-top-bar');
            if (bar)
                bar.style.display = 'none';
            // 顶部上栏隐藏后，播放器容器顶部不再留白，同步调整
            var wrap = doc.querySelector('.mp-video-wrap');
            if (wrap && bar) {
                wrap.style.marginTop = '-1px';
            }
        }
        catch (e) { }
        // 每次加载视频后再次清理（iframe 重新导航时上栏会重建）
        frame.addEventListener('load', function () {
            try {
                var d = frame.contentDocument;
                var b = d.querySelector('.mp-top-bar');
                if (b)
                    b.style.display = 'none';
            }
            catch (e2) { }
        }, true);
    }
    // ===== 隐藏浏览器上下栏（Via/Edge 等移动浏览器滚动隐藏地址栏）=====
    function hideBrowserBars() {
        // 让 body 有一小段可滚动空间，触发移动浏览器下滑隐藏地址栏/下栏
        document.body.style.overflow = 'hidden';
        try {
            window.scrollTo(0, 1);
            setTimeout(function () { window.scrollTo(0, 1); }, 200);
        }
        catch (e) { }
    }
    function openModal() {
        var m = document.getElementById('rsplit-modal');
        m.classList.add('show');
        loadLibrary();
        loadSeriesQueues();
    }
    function closeModal() {
        document.getElementById('rsplit-modal').classList.remove('show');
    }
    // ===== 分隔条拖拽（修复：改用 flex-basis）=====
    function initGutter(split) {
        var gutter = split.querySelector('#rsplit-gutter');
        var video = split.querySelector('#rsplit-video');
        var reader = split.querySelector('#rsplit-reader');
        var dragging = false, startY = 0, startVideo = 0;
        function setRatio(videoH) {
            var total = split.offsetHeight;
            var minV = Math.round(total * 0.3), maxV = Math.round(total * 0.7);
            var vh = Math.max(minV, Math.min(maxV, videoH));
            video.style.height = vh + 'px';
            video.style.flex = '0 0 ' + vh + 'px';
            reader.style.height = (total - vh - gutter.offsetHeight) + 'px';
            reader.style.flex = '1 1 auto';
        }
        gutter.addEventListener('mousedown', function (e) {
            dragging = true;
            startY = e.clientY;
            startVideo = video.offsetHeight;
            gutter.classList.add('dragging');
            e.preventDefault();
        });
        gutter.addEventListener('touchstart', function (e) {
            if (e.touches.length !== 1)
                return;
            dragging = true;
            startY = e.touches[0].clientY;
            startVideo = video.offsetHeight;
            gutter.classList.add('dragging');
        }, { passive: true });
        function move(clientY) {
            if (!dragging)
                return;
            setRatio(startVideo + (clientY - startY));
        }
        document.addEventListener('mousemove', function (e) { move(e.clientY); });
        document.addEventListener('touchmove', function (e) {
            if (e.touches.length === 1)
                move(e.touches[0].clientY);
        }, { passive: true });
        function end() {
            if (dragging) {
                dragging = false;
                gutter.classList.remove('dragging');
            }
        }
        document.addEventListener('mouseup', end);
        document.addEventListener('touchend', end);
        // 初始比例与窗口变化
        setRatio(Math.round(split.offsetHeight * 0.55));
        window.addEventListener('resize', function () { setRatio(video.offsetHeight); });
    }
    function disableSplit() {
        if (!state.active)
            return;
        state.active = false;
        document.body.style.overflow = '';
        var split = document.getElementById('rsplit');
        if (split) {
            var app = document.getElementById('reader-app') || document.querySelector('.reader-app');
            var reader = document.getElementById('rsplit-reader');
            if (app && reader) {
                while (reader.firstChild)
                    app.appendChild(reader.firstChild);
                app.style.display = '';
            }
            split.remove();
        }
    }
    // ===== 注入工具栏菜单按钮 =====
    function injectMenu() {
        var bar = document.querySelector('.reader-toolbar');
        if (!bar || document.getElementById('rsplit-toggle-btn'))
            return;
        var btn = el('button', 'reader-tool-btn');
        btn.id = 'rsplit-toggle-btn';
        btn.title = '分屏视频';
        btn.style.pointerEvents = 'auto';
        btn.style.position = 'relative';
        btn.style.zIndex = '20';
        btn.innerHTML = '<svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><rect x="2" y="4" width="20" height="16" rx="2"/><line x1="2" y1="12" x2="22" y2="12"/><line x1="12" y1="12" x2="12" y2="20"/></svg>';
        btn.onclick = function () { enableSplit(); };
        bar.insertBefore(btn, bar.querySelector('#reader-add-shelf-btn') || null);
    }
    // ===== 样式 =====
    var _CSS = '.rsplit{position:fixed;inset:0;z-index:9999;display:flex;flex-direction:column;background:#000;font-family:system-ui,sans-serif;width:100vw;height:100vh;height:100dvh;overscroll-behavior:none}' +
        '.rsplit-video{position:relative;flex:0 0 55%;height:55%;background:#000;min-height:0}.rsplit-frame-wrap{position:absolute;inset:0}.rsplit-frame-wrap iframe{width:100%;height:100%;border:0}' +
        '.rsplit-ov{position:absolute;left:0;right:0;bottom:0;display:flex;align-items:center;gap:8px;padding:8px 10px;background:linear-gradient(transparent,rgba(0,0,0,.55));opacity:0;transform:translateY(100%);z-index:10;pointer-events:none;transition:opacity .25s ease,transform .25s ease}' +
        '.rsplit-ov:not(.rsplit-ov-hide){opacity:1;transform:translateY(0);pointer-events:auto}' +
        '.rsplit-ovbtn{display:flex;align-items:center;gap:4px;padding:6px 12px;border:1px solid rgba(255,255,255,.3);border-radius:16px;background:rgba(20,26,38,.7);color:#fff;font-size:12px;cursor:pointer}.rsplit-ovbtn em{font-style:normal;background:#3b82f6;border-radius:8px;padding:0 5px;font-size:11px}' +
        '.rsplit-gutter{flex:0 0 10px;height:10px;background:transparent;cursor:row-resize;position:relative;z-index:5}.rsplit-gutter:hover,.rsplit-gutter.dragging{background:rgba(59,130,246,.35)}.rsplit-gutter-line{position:absolute;left:8%;right:8%;top:50%;transform:translateY(-50%);height:4px;border-radius:2px;background:rgba(59,130,246,.8)}' +
        '.rsplit-reader{position:relative;display:flex;flex-direction:column;flex:1 1 auto;overflow:hidden;background:#fff}.rsplit-reader .reader-toolbar,.rsplit-reader .reader-controls{position:absolute}' +
        '.rsplit-queue{flex:0 0 auto;max-height:120px;overflow-y:auto;background:#0f141d;border-bottom:1px solid #1f2735}' +
        '.rsplit-qitem{display:flex;align-items:center;gap:8px;padding:6px 10px;color:#cbd5e1;font-size:13px;cursor:pointer}.rsplit-qitem:hover{background:#1a2230}.rsplit-qitem.active{background:rgba(59,130,246,.2);color:#fff}' +
        '.rsplit-qidx{width:18px;height:18px;border-radius:50%;background:#1f2735;display:flex;align-items:center;justify-content:center;font-size:11px;flex-shrink:0}.rsplit-qname{flex:1;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}.rsplit-qdel{color:#f85149;cursor:pointer;flex-shrink:0}' +
        '.rsplit-modal{display:none;position:absolute;inset:0;background:rgba(0,0,0,.6);z-index:30}.rsplit-modal.show{display:flex;align-items:center;justify-content:center}' +
        '.rsplit-modal-box{width:92%;max-width:420px;max-height:80%;background:#0f141d;border:1px solid #2a3448;border-radius:12px;display:flex;flex-direction:column;overflow:hidden}' +
        '.rsplit-modal-head{display:flex;justify-content:space-between;align-items:center;padding:12px 14px;background:#141a26;color:#fff;font-size:14px;font-weight:600;border-bottom:1px solid #1f2735}.rsplit-modal-head button{background:none;border:none;color:#8b93a7;font-size:16px;cursor:pointer}' +
        '.rsplit-lib-head{display:flex;justify-content:space-between;align-items:center;padding:8px 14px;color:#8b93a7;font-size:12px;border-bottom:1px solid #1f2735}.rsplit-lib-head button{background:none;border:1px solid #2a3448;border-radius:6px;color:#f85149;padding:3px 10px;font-size:12px;cursor:pointer}' +
        '.rsplit-lib-body{flex:1;overflow-y:auto;min-height:120px}' +
        '.rsplit-series-list{max-height:140px;overflow-y:auto;background:#0a0e16;border-bottom:1px solid #1f2735}' +
        '.rsplit-series-item{display:flex;align-items:center;padding:7px 10px;color:#cbd5e1;font-size:13px;cursor:pointer}.rsplit-series-item:hover{background:#1a2230}' +
        '.rsplit-series-name{flex:1;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}' +
        '.rsplit-node{display:flex;align-items:center;gap:6px;padding:7px 10px;color:#cbd5e1;font-size:14px;cursor:pointer}.rsplit-node:hover{background:#1a2230}' +
        '.rsplit-caret{width:14px;color:#8b93a7;flex-shrink:0}.rsplit-dir-name,.rsplit-video-name{flex:1;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}.rsplit-count{color:#8b93a7;font-size:11px;flex-shrink:0}' +
        '.rsplit-check{flex-shrink:0;accent-color:#3b82f6;width:18px;height:18px}.rsplit-tip{padding:24px;text-align:center;color:#8b93a7;font-size:13px}.rsplit-dir-children{margin:0}' +
        '.rsplit-toast{position:fixed;left:50%;bottom:20px;transform:translateX(-50%);background:rgba(0,0,0,.85);color:#fff;padding:8px 16px;border-radius:8px;z-index:10000;font-size:13px;opacity:0;transition:opacity .3s}';
    function injectStyle() {
        if (document.getElementById('rsplit-style'))
            return;
        var css = document.createElement('style');
        css.id = 'rsplit-style';
        css.textContent = _CSS;
        document.head.appendChild(css);
    }
    function init() {
        injectStyle();
        injectMenu();
    }
    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', init);
    }
    else {
        init();
    }
    window.RVideoSplit = { enable: enableSplit, disable: disableSplit, playPath: playPath };
})();
