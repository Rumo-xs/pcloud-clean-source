/* ===== 外部影视源专用副本（复刻自宿主 frontend/web/js/player_mobile/xg.js）
 * 版本：20260918-source-1    差异：取参额外接受 ?u=src://<plugin>/<item>[#<vid>]
 * 宿主原件不动；宿主演进时按本版本号对账（见 CODE_MEMORY）。
 */
/* xg.js - xgplayer 播放器集成 */
/* 职责：xgplayer播放器初始化、书签管理、字幕功能、手势、画质切换、收藏、滤镜/音效、启动引导 */
/* 来源：仅从 player_mobile_xg_inline.js 抽取 */
/* 注意：保留全局作用域，因 HTML 中 onclick 等内联事件需访问全局函数 */
/* 说明：本模块自包含，加载后覆盖 controls.js/subtitles.js 中同名函数以适配 xgplayer */
(function () {
    // ===== 悬浮窗模式 =====
    ;
    window.enterFloatingMode = function () {
        const player = XgPlayerHelper.getPlayer();
        if (!player)
            return;
        let videoEl = null;
        try {
            videoEl = player.video || document.querySelector('#xg-player video');
        }
        catch (e) { }
        if (!videoEl)
            return;
        const currentTime = videoEl.currentTime || 0;
        const playing = !videoEl.paused;
        // 悬浮窗用 <video src> 直接播放，因此必须是可直连的 raw 地址。
        // 注意不能读 videoEl.src：WebRTC 播放时它是空串（MediaStream 走 srcObject），
        // 而原代码引用的 currentPlayUrl 全仓未声明 → 会抛 ReferenceError 导致悬浮窗失效。
        const videoSrc = '/api/video/raw?path=' + encodeURIComponent(currentVideoPath);
        const state = {
            active: true,
            videoPath: currentVideoPath,
            videoName: currentVideoName,
            url: videoSrc,
            currentTime: currentTime,
            playing: playing
        };
        // 异步全量拉取视频列表作为播放队列，再保存到悬浮窗状态
        // API 单页上限 200，需循环分页拉取全部
        const fetchAllForQueue = () => {
            const all = [];
            let page = 1;
            const perPage = 200;
            const fetchPage = () => fetch(`/api/video/list?sort_by=name&sort_order=asc&page=${page}&per_page=${perPage}`)
                .then(r => r.json())
                .then(data => {
                const list = (data && data.videos) || [];
                all.push(...list);
                if (list.length < perPage || all.length >= 2000)
                    return all;
                page++;
                return fetchPage();
            });
            return fetchPage();
        };
        fetchAllForQueue()
            .then(list => {
            state.queue = list.map(v => ({ path: v.path, name: v.title || v.name || v.path }));
            let idx = -1;
            for (let i = 0; i < state.queue.length; i++) {
                if (state.queue[i].path === currentVideoPath) {
                    idx = i;
                    break;
                }
            }
            state.queueIndex = idx >= 0 ? idx : 0;
            FloatingPlayer.enterFloatingMode(state);
        })
            .catch(() => {
            // 拉取失败时仍进入悬浮窗（队列数据将在浮窗中按需拉取）
            FloatingPlayer.enterFloatingMode(state);
        });
    };
    window.restoreFromFloating = function () {
        const params = new URLSearchParams(location.search);
        if (params.get('floating') !== '1')
            return;
        const state = FloatingPlayer.restoreToPlayer();
        if (!state)
            return;
        // 等待播放器就绪后恢复进度和播放状态
        const checkReady = setInterval(function () {
            const p = XgPlayerHelper.getPlayer();
            if (!p)
                return;
            let v = null;
            try {
                v = p.video || document.querySelector('#xg-player video');
            }
            catch (e) { }
            if (!v || !v.duration)
                return;
            clearInterval(checkReady);
            try {
                v.currentTime = state.currentTime || 0;
                if (state.playing) {
                    v.play().catch(function () { });
                }
            }
            catch (e) { }
        }, 200);
        setTimeout(function () { clearInterval(checkReady); }, 15000);
    };
    // ===== 加载视频元数据（刮削信息） =====
    function showMetaRow(rowId, valueElId, value) {
        const row = document.getElementById(rowId);
        const valEl = document.getElementById(valueElId);
        if (!row || !valEl)
            return;
        if (value == null || value === '' || (Array.isArray(value) && value.length === 0)) {
            row.style.display = 'none';
            return;
        }
        valEl.innerHTML = value;
        row.style.display = '';
    }
    ;
    window.loadVideoMetadata = async function () {
        if (!currentVideoPath)
            return;
        try {
            const resp = await fetch('/api/guaxiao/get?path=' + encodeURIComponent(currentVideoPath));
            const data = await resp.json();
            const grid = document.getElementById('mp-meta-grid');
            if (!grid)
                return;
            if (!data.success || !data.video) {
                grid.style.display = 'none';
                return;
            }
            const v = data.video;
            // 视频名：优先刮削标题，回退到文件名
            const titleEl = document.getElementById('video-title');
            const playerNameEl = document.getElementById('player-name');
            const displayName = v.title || v.name || currentVideoName;
            if (titleEl)
                titleEl.textContent = displayName;
            if (playerNameEl)
                playerNameEl.textContent = displayName;
            // 媒体编号
            showMetaRow('mp-meta-code-row', 'mp-meta-code', escapeMetaHtml(v.code));
            // 主演（兼容字符串和数组）：含分隔符的字符串拆分为 chip
            let actorsHtml = '';
            let actorsList = [];
            if (Array.isArray(v.actors)) {
                actorsList = v.actors.filter(a => a && String(a).trim());
            }
            else if (typeof v.actors === 'string' && v.actors.trim() && v.actors !== '未知') {
                actorsList = v.actors.split(/[,，/、\s]+/).filter(a => a.trim());
            }
            if (actorsList.length) {
                actorsHtml = '<div class="mp-meta-tags">' +
                    actorsList.map(a => '<span class="mp-tag-chip">' + escapeMetaHtml(a.trim()) + '</span>').join('') +
                    '</div>';
            }
            showMetaRow('mp-meta-actors-row', 'mp-meta-actors', actorsHtml);
            // 标签（兼容字符串和数组）
            let tagsHtml = '';
            let tagsList = [];
            if (Array.isArray(v.tags)) {
                tagsList = v.tags.filter(t => t && String(t).trim());
            }
            else if (typeof v.tags === 'string' && v.tags.trim()) {
                tagsList = v.tags.split(/[,，/、\s]+/).filter(t => t.trim());
            }
            if (tagsList.length) {
                tagsHtml = '<div class="mp-meta-tags">' +
                    tagsList.map(t => '<span class="mp-tag-chip">' + escapeMetaHtml(t.trim()) + '</span>').join('') +
                    '</div>';
            }
            showMetaRow('mp-meta-tags-row', 'mp-meta-tags', tagsHtml);
            // 厂商
            showMetaRow('mp-meta-author-row', 'mp-meta-author', escapeMetaHtml(v.author));
            // 格式
            showMetaRow('mp-meta-format-row', 'mp-meta-format', escapeMetaHtml(v.format));
            // 码率
            showMetaRow('mp-meta-bitrate-row', 'mp-meta-bitrate', escapeMetaHtml(v.bitrate));
            // 帧率
            showMetaRow('mp-meta-fps-row', 'mp-meta-fps', escapeMetaHtml(v.fps));
            // 简介
            const descEl = document.getElementById('mp-meta-desc');
            if (descEl) {
                if (v.description && v.description.trim()) {
                    descEl.textContent = v.description;
                    descEl.style.display = '';
                }
                else {
                    descEl.style.display = 'none';
                }
            }
            // 统计区补充：时长、分辨率、大小
            if (v.duration) {
                const el = document.getElementById('video-duration');
                if (el)
                    el.textContent = v.duration;
            }
            if (v.resolution) {
                const el = document.getElementById('video-resolution');
                if (el)
                    el.textContent = v.resolution;
            }
            if (v.size) {
                const el = document.getElementById('video-size');
                if (el)
                    el.textContent = v.size;
            }
            // 至少有一项元数据则显示整个网格
            const anyVisible = ['mp-meta-code-row', 'mp-meta-actors-row', 'mp-meta-tags-row', 'mp-meta-author-row', 'mp-meta-format-row', 'mp-meta-bitrate-row', 'mp-meta-fps-row']
                .some(id => { const r = document.getElementById(id); return r && r.style.display !== 'none'; });
            grid.style.display = anyVisible || (descEl && descEl.style.display !== 'none') ? '' : 'none';
        }
        catch (e) {
            // 静默失败
        }
    };
    window.bootstrapPlayer = async function (startOverride) {
        const container = document.getElementById('xg-player');
        if (!currentVideoPath) {
            container.innerHTML = '<div class="player-error">未指定视频路径</div>';
            return;
        }
        // 拉取播放进度用于断点续播；startOverride（秒）用于"切后台回来接着播"等需要精确定位的场景
        let startTime = 0;
        if (typeof startOverride === 'number' && startOverride > 0) {
            startTime = startOverride;
        }
        else {
            try {
                startTime = await XgPlayerHelper.getProgress(currentVideoPath);
            }
            catch (e) {
                // 静默失败，从 0 开始播放
            }
        }
        const options = {
            videoName: currentVideoName,
            startTime: startTime,
            enableHistory: true,
            autoplay: true,
            ignores: ['cssFullscreen'],
            onEnded: () => {
                showToast('播放结束');
                // 自动连播（剧集/同系列下一个）——PC 端有、手机端原先完全没接
                try {
                    handleVideoEnded();
                }
                catch (e) { }
            }
        };
        const player = await XgPlayerHelper.initPlayer('xg-player', currentVideoPath, options);
        if (!player)
            return;
        // 移除自定义初始加载占位（避免一直显示"加载中"和蓝色圈圈）
        const loadingEl = container.querySelector('.player-loading');
        if (loadingEl)
            loadingEl.remove();
        // 监听播放事件，二次确保 loading 被清除
        const removeLoading = function () {
            const ld = container.querySelector('.player-loading');
            if (ld)
                ld.remove();
            try {
                player.off('playing', removeLoading);
            }
            catch (e) { }
            try {
                player.off('canplay', removeLoading);
            }
            catch (e) { }
        };
        try {
            player.on('playing', removeLoading);
            player.on('canplay', removeLoading);
        }
        catch (e) { }
        // 设置书签渲染回调（在 TIME_UPDATE 时触发）
        XgPlayerHelper.setBookmarkRenderer(updateBookmarkActiveState);
        // 加载书签列表
        await XgPlayerHelper.loadBookmarks(currentVideoPath);
        videoBookmarks = XgPlayerHelper.getBookmarks();
        renderBookmarkList();
        ;
        window.renderBookmarkMarkers();
        // 适配竖屏视频
        ;
        window.adjustVerticalLayout();
        // 绑定手势（延迟以等待 video 元素就绪）
        setTimeout(window.setupTouchGestures, 800);
        // 进度展示更新
        setInterval(updateProgressDisplay, 1000);
    };
    window.resumeAfterInterruption = async function () {
        if (!XgPlayerHelper.needsResume || !XgPlayerHelper.needsResume())
            return;
        const pos = XgPlayerHelper.getResumePosition();
        XgPlayerHelper.clearResumeFlag();
        try {
            XgPlayerHelper.destroyPlayer();
        }
        catch (e) { }
        showToast && showToast('恢复播放中…');
        await window.bootstrapPlayer(pos);
    };
    function updateProgressDisplay() {
        const player = XgPlayerHelper.getPlayer();
        if (!player)
            return;
        const cur = player.currentTime || 0;
        const dur = player.duration || 0;
        if (dur > 0) {
            const pct = Math.min(100, Math.round(cur / dur * 100));
            const el = document.getElementById('video-progress');
            if (el)
                el.textContent = pct + '%';
        }
    }
    // ===== 竖屏视频适配 =====
    ;
    window.adjustVerticalLayout = function () {
        const player = XgPlayerHelper.getPlayer();
        if (!player)
            return;
        const video = document.querySelector('#xg-player video');
        const wrap = document.getElementById('video-wrap');
        if (!video || !wrap)
            return;
        // 等待 metadata 加载后判断视频方向
        const check = () => {
            const w = video.videoWidth || 0;
            const h = video.videoHeight || 0;
            if (w > 0 && h > 0) {
                // 竖屏视频（高>宽）：拉高播放器区域
                if (h > w) {
                    wrap.classList.add('vertical-video');
                }
                else {
                    wrap.classList.remove('vertical-video');
                }
                ;
                window.adjustContentMargin();
            }
        };
        if (video.readyState >= 1) {
            check();
        }
        else {
            video.addEventListener('loadedmetadata', check, { once: true });
        }
    };
    window.adjustContentMargin = function () {
        // 内容区域 margin-top 跟随播放器高度
        const playerSection = document.getElementById('player-section');
        const content = document.getElementById('content-area');
        if (playerSection && content) {
            content.style.marginTop = playerSection.offsetHeight + 'px';
        }
    };
    // ===== 书签 CRUD =====
    function renderBookmarkList() {
        const container = document.getElementById('bookmark-list');
        if (!container)
            return;
        if (!videoBookmarks.length) {
            container.innerHTML = '<div class="mp-bookmark-empty">暂无书签，播放时点击"添加书签"标记重要节点</div>';
            return;
        }
        // 按时间升序
        const sorted = videoBookmarks.slice().sort((a, b) => a.time - b.time);
        container.innerHTML = sorted.map(bm => {
            const isRange = bm.end != null && bm.end > bm.time;
            const timeText = isRange ? (formatTime(bm.time) + ' - ' + formatTime(bm.end)) : formatTime(bm.time);
            return `
        <div class="mp-bookmark-item${isRange ? ' is-range' : ''}" data-id="${escapeHtml(bm.id)}" data-time="${bm.time}" onclick="jumpToBookmark(${bm.time})">
            <span class="mp-bookmark-time">${timeText}</span>
            ${isRange ? '<span class="mp-bookmark-kind">章节</span>' : ''}
            <span class="mp-bookmark-name">${escapeHtml(bm.title || '未命名书签')}</span>
            <span class="mp-bookmark-edit" onclick="event.stopPropagation();renameBookmark('${bm.id}', ${JSON.stringify(bm.title || '')})" style="display:flex;align-items:center;justify-content:center;"><span class="xg-ui-icon sm"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 20h9"/><path d="M16.5 3.5a2.12 2.12 0 0 1 3 3L7 19l-4 1 1-4z"/></svg></span></span>
            <span class="mp-bookmark-delete" onclick="event.stopPropagation();deleteBookmark('${bm.id}')" style="display:flex;align-items:center;justify-content:center;"><span class="xg-ui-icon sm"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><line x1="18" y1="6" x2="6" y2="18"/><line x1="6" y1="6" x2="18" y2="18"/></svg></span></span>
        </div>`;
        }).join('');
    }
    /** 重命名书签（PC 端有、手机端原先缺失 → 与 PC 对齐同一套书签能力）。 */
    ;
    window.renameBookmark = async function (bookmarkId, oldTitle) {
        // Electron 壳不支持 window.prompt（不弹窗、返回 null），改走通用输入浮层
        const _v = await uiPrompt({ title: '重命名书签', defaultValue: oldTitle || '' });
        if (_v === null)
            return;
        const name = String(_v || '').trim();
        if (!name)
            return;
        const result = await XgPlayerHelper.updateBookmark(bookmarkId, currentVideoPath, { title: name });
        if (result && result.success !== false) {
            videoBookmarks = XgPlayerHelper.getBookmarks();
            renderBookmarkList();
            ;
            window.renderBookmarkMarkers();
            showToast('书签已重命名');
        }
        else {
            showToast((result && result.error) || '重命名失败');
        }
    };
    window.renderBookmarkMarkers = function () {
        // 在 xgplayer 进度条上渲染书签标记（仅显示，不弹原生 tooltip）
        const player = XgPlayerHelper.getPlayer();
        if (!player)
            return;
        const duration = player.duration || 0;
        if (duration <= 0) {
            setTimeout(window.renderBookmarkMarkers, 800);
            return;
        }
        const progressEl = document.querySelector('.xgplayer-progress') ||
            document.querySelector('.xg-progress');
        if (!progressEl) {
            setTimeout(window.renderBookmarkMarkers, 800);
            return;
        }
        // 清理旧标记
        const old = progressEl.querySelectorAll('.xg-bookmark-marker');
        old.forEach(el => el.remove());
        videoBookmarks.forEach(bm => {
            const pct = (bm.time / duration) * 100;
            if (pct < 0 || pct > 100)
                return;
            const isRange = bm.end != null && bm.end > bm.time;
            const marker = document.createElement('div');
            marker.className = 'xg-bookmark-marker' + (isRange ? ' range' : '');
            marker.style.left = pct + '%';
            if (isRange) {
                const endPct = Math.min(100, (bm.end / duration) * 100);
                marker.style.width = Math.max(0.6, endPct - pct) + '%';
                marker.dataset.end = bm.end;
            }
            marker.setAttribute('data-time', bm.time);
            // 不使用原生 title（不会自动隐藏）
            const tipText = (bm.title || '未命名书签') + ' · ' +
                (isRange ? (formatTime(bm.time) + ' - ' + formatTime(bm.end)) : formatTime(bm.time));
            let hideTipTimer = null;
            marker.addEventListener('touchstart', function () {
                showBmTip(marker, tipText);
                clearTimeout(hideTipTimer);
                hideTipTimer = setTimeout(function () { hideBmTip(marker); }, 2000);
            }, { passive: true });
            marker.addEventListener('click', function (e) {
                e.stopPropagation();
                // 点击标记：打开书签列表（而非直接跳转）
                clearTimeout(hideTipTimer);
                hideBmTip(marker);
                ;
                window.toggleBookmarkListPopover();
            });
            progressEl.appendChild(marker);
        });
    };
    // 书签标记浮窗
    function showBmTip(marker, text) {
        let tip = marker.querySelector('.xg-bm-tip');
        if (!tip) {
            tip = document.createElement('div');
            tip.className = 'xg-bm-tip';
            marker.appendChild(tip);
        }
        tip.textContent = text;
        requestAnimationFrame(function () { tip.classList.add('show'); });
    }
    function hideBmTip(marker) {
        const tip = marker.querySelector('.xg-bm-tip');
        if (tip)
            tip.classList.remove('show');
    }
    // 书签列表浮动面板（仅显示已添加书签）
    ;
    window.toggleBookmarkListPopover = function () {
        let popover = document.getElementById('bookmark-list-popover');
        let mask = document.getElementById('bookmark-popover-mask');
        if (!popover) {
            // 动态创建
            popover = document.createElement('div');
            popover.className = 'mp-popover';
            popover.id = 'bookmark-list-popover';
            popover.innerHTML =
                '<div class="mp-popover-header">' +
                    '<span class="mp-popover-title"><span class="xg-ui-icon"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M19 21l-7-5-7 5V5a2 2 0 0 1 2-2h10a2 2 0 0 1 2 2z"/></svg></span>书签列表</span>' +
                    '<button class="mp-popover-close" onclick="toggleBookmarkListPopover()"><span class="xg-ui-icon"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><line x1="18" y1="6" x2="6" y2="18"/><line x1="6" y1="6" x2="18" y2="18"/></svg></span></button>' +
                    '</div>' +
                    '<div class="mp-popover-body" id="bookmark-list-popover-body"></div>';
            document.body.appendChild(popover);
            mask = document.createElement('div');
            mask.className = 'mp-popover-mask';
            mask.id = 'bookmark-popover-mask';
            mask.onclick = function () { ; window.toggleBookmarkListPopover(); };
            document.body.appendChild(mask);
        }
        if (popover.classList.contains('show')) {
            popover.classList.remove('show');
            if (mask)
                mask.classList.remove('show');
            return;
        }
        // 渲染书签列表
        const body = document.getElementById('bookmark-list-popover-body');
        if (!videoBookmarks.length) {
            body.innerHTML = '<div class="mp-bookmark-empty">暂无书签，点击工具栏的钉子按钮添加</div>';
        }
        else {
            body.innerHTML = '<div class="mp-bookmark-list">' + videoBookmarks.map(function (bm) {
                var isRange = bm.end != null && bm.end > bm.time;
                var timeText = isRange ? (formatTime(bm.time) + ' - ' + formatTime(bm.end)) : formatTime(bm.time);
                return '<div class="mp-bookmark-item' + (isRange ? ' is-range' : '') + '" data-id="' + escapeHtml(bm.id) + '" data-time="' + bm.time + '"' +
                    (isRange ? ' data-end="' + bm.end + '"' : '') +
                    ' onclick="jumpToBookmark(' + bm.time + ');toggleBookmarkListPopover();">' +
                    '<span class="mp-bookmark-time">' + timeText + '</span>' +
                    (isRange ? '<span class="mp-bookmark-kind">章节</span>' : '') +
                    '<span class="mp-bookmark-name">' + escapeHtml(bm.title || '未命名书签') + '</span>' +
                    '<span class="mp-bookmark-delete" onclick="event.stopPropagation();deleteBookmark(\'' + bm.id + '\')"><span class="xg-ui-icon sm"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><line x1="18" y1="6" x2="6" y2="18"/><line x1="6" y1="6" x2="18" y2="18"/></svg></span></span>' +
                    '</div>';
            }).join('') + '</div>';
        }
        popover.classList.add('show');
        if (mask)
            mask.classList.add('show');
    };
    function updateBookmarkActiveState(currentTime, duration) {
        // 高亮当前播放位置对应的书签（区间书签按 [time, end) 命中，点位按"最后一个已越过"）
        const sorted = videoBookmarks.slice().sort((a, b) => a.time - b.time);
        let activeId = '';
        for (let i = 0; i < sorted.length; i++) {
            const bm = sorted[i];
            if (currentTime < bm.time)
                break;
            const isRange = bm.end != null && bm.end > bm.time;
            if (isRange && currentTime >= bm.time && currentTime < bm.end) {
                activeId = bm.id;
            }
            else if (!isRange || activeId === '') {
                activeId = bm.id;
            }
        }
        document.querySelectorAll('.mp-bookmark-item').forEach(function (el) {
            el.classList.toggle('active', el.dataset.id === activeId);
        });
        // 标记点高亮（按起点时间匹配，避免两个列表索引错位）
        const activeBm = sorted.find(function (b) { return b.id === activeId; });
        const activeTime = activeBm ? String(activeBm.time) : '';
        document.querySelectorAll('.xg-bookmark-marker').forEach(function (el) {
            el.classList.toggle('active', activeTime !== '' && el.getAttribute('data-time') === activeTime);
        });
    }
    ;
    window.showCreateBookmarkInput = function () {
        document.getElementById('add-bookmark-row').classList.add('show');
        const input = document.getElementById('bookmark-title-input');
        input.value = '';
        setTimeout(() => input.focus(), 100);
    };
    window.hideCreateBookmarkInput = function () {
        document.getElementById('add-bookmark-row').classList.remove('show');
    };
    window.quickAddBookmark = async function () {
        const player = XgPlayerHelper.getPlayer();
        if (!player) {
            showToast('播放器未就绪');
            return;
        }
        const time = player.currentTime || 0;
        if (time <= 0) {
            showToast('请先播放视频到需要标记的位置');
            return;
        }
        const title = '书签 ' + formatTime(time);
        const result = await XgPlayerHelper.createBookmark(currentVideoPath, time, title);
        if (result && result.success !== false) {
            videoBookmarks = XgPlayerHelper.getBookmarks();
            renderBookmarkList();
            ;
            window.renderBookmarkMarkers();
            showToast('已添加书签 ' + formatTime(time));
        }
        else {
            showToast((result && result.error) || '添加失败');
        }
    };
    window.confirmCreateBookmark = async function () {
        const input = document.getElementById('bookmark-title-input');
        const title = input.value.trim();
        const player = XgPlayerHelper.getPlayer();
        if (!player) {
            showToast('播放器未就绪');
            return;
        }
        const time = player.currentTime || 0;
        if (time <= 0) {
            showToast('请先播放视频到需要标记的位置');
            return;
        }
        const result = await XgPlayerHelper.createBookmark(currentVideoPath, time, title || '未命名书签');
        if (result && result.success !== false) {
            videoBookmarks = XgPlayerHelper.getBookmarks();
            renderBookmarkList();
            ;
            window.renderBookmarkMarkers();
            ;
            window.hideCreateBookmarkInput();
            showToast('书签已添加');
        }
        else {
            showToast((result && result.error) || '添加失败');
        }
    };
    window.deleteBookmark = async function (bookmarkId) {
        if (!confirm('确定删除此书签？'))
            return;
        const result = await XgPlayerHelper.deleteBookmark(bookmarkId, currentVideoPath);
        if (result && result.success !== false) {
            videoBookmarks = XgPlayerHelper.getBookmarks();
            renderBookmarkList();
            ;
            window.renderBookmarkMarkers();
            showToast('书签已删除');
        }
        else {
            showToast((result && result.error) || '删除失败');
        }
    };
    window.jumpToBookmark = function (time) {
        XgPlayerHelper.seekToBookmark(time);
        showToast('跳转到 ' + formatTime(time));
    };
    window.refreshSubtitleStatus = async function () {
        const statusEl = document.getElementById('subtitle-status');
        const textEl = document.getElementById('subtitle-status-text');
        const progressWrap = document.getElementById('subtitle-progress-wrap');
        const progressBar = document.getElementById('subtitle-progress-bar');
        if (!currentVideoPath)
            return;
        try {
            const resp = await fetch('/api/video/subtitle/status', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ video_path: currentVideoPath })
            });
            const data = await resp.json();
            const subs = data.subtitles || data.available || [];
            // 渲染字幕列表到模态框
            renderSubtitleList(subs);
            if (subs && subs.length) {
                statusEl.classList.remove('pending');
                statusEl.classList.add('ready');
                textEl.textContent = '字幕可用（' + subs.length + ' 个）';
                progressWrap.style.display = 'none';
                currentSubtitleLabel = subs[0].label || subs[0].filename || '';
            }
            else if (data.task_id) {
                statusEl.classList.remove('ready');
                statusEl.classList.add('pending');
                textEl.textContent = '字幕生成中...';
                progressWrap.style.display = 'block';
                progressBar.style.width = '0%';
                currentSubtitleTaskId = data.task_id;
                pollSubtitleProgress(data.task_id);
            }
            else {
                statusEl.classList.remove('ready', 'pending');
                textEl.textContent = '暂无字幕，可申请 AI 生成';
                progressWrap.style.display = 'none';
            }
        }
        catch (e) {
            textEl.textContent = '字幕状态查询失败';
        }
    };
    function renderSubtitleList(subs) {
        const listEl = document.getElementById('subtitle-list-area');
        if (!listEl)
            return;
        if (!subs || !subs.length) {
            listEl.innerHTML = '<div style="padding:8px 0;color:var(--text3);font-size:12px;display:flex;align-items:center;gap:6px;"><span class="xg-ui-icon muted"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M16 6l4 14"/><path d="M12 6v14"/><path d="M8 8v12"/><path d="M4 4v16"/></svg></span>暂无本地字幕（huanchun/subtitles/视频名/）</div>';
            return;
        }
        // 按 label 分类
        const categories = { '双语字幕': [], '中文翻译': [], '原版字幕': [], '其他': [] };
        subs.forEach(function (s, i) {
            const label = s.label || s.filename || ('字幕' + (i + 1));
            const url = s.url || '';
            const filename = s.filename || '';
            const item = { label: label, url: url, filename: filename };
            if (label.indexOf('双语') >= 0)
                categories['双语字幕'].push(item);
            else if (label.indexOf('中文') >= 0 || label.indexOf('翻译') >= 0)
                categories['中文翻译'].push(item);
            else if (label.indexOf('原版') >= 0)
                categories['原版字幕'].push(item);
            else
                categories['其他'].push(item);
        });
        // 分类图标（lucide 风格 SVG，与 PC 端统一）
        const icons = {
            '双语字幕': '<span class="xg-ui-icon sm accent"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M5 8l6 6"/><path d="M4 14l6-6 2-3"/><path d="M2 5h12"/><path d="M7 2h1"/><path d="M22 22l-5-10-5 10"/><path d="M14 18h6"/></svg></span>',
            '中文翻译': '<span class="xg-ui-icon sm accent"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="10"/><line x1="2" y1="12" x2="22" y2="12"/><path d="M12 2a15.3 15.3 0 0 1 4 10 15.3 15.3 0 0 1-4 10 15.3 15.3 0 0 1-4-10 15.3 15.3 0 0 1 4-10z"/></svg></span>',
            '原版字幕': '<span class="xg-ui-icon sm warning"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 1a3 3 0 0 0-3 3v8a3 3 0 0 0 6 0V4a3 3 0 0 0-3-3z"/><path d="M19 10v2a7 7 0 0 1-14 0v-2"/><line x1="12" y1="19" x2="12" y2="23"/><line x1="8" y1="23" x2="16" y2="23"/></svg></span>',
            '其他': '<span class="xg-ui-icon sm muted"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><polyline points="14 2 14 8 20 8"/><line x1="16" y1="13" x2="8" y2="13"/><line x1="16" y1="17" x2="8" y2="17"/></svg></span>'
        };
        let html = '';
        Object.keys(categories).forEach(function (cat) {
            if (!categories[cat].length)
                return;
            html += '<div style="font-size:11px;color:var(--text3);padding:6px 0 2px;font-weight:600;display:flex;align-items:center;gap:6px;">' + (icons[cat] || icons['其他']) + cat + ' (' + categories[cat].length + ')</div>';
            html += categories[cat].map(function (item) {
                const label = escapeHtml(item.label);
                const filename = item.filename ? escapeHtml(' · ' + item.filename) : '';
                return '<div class="sub-menu-item" onclick="loadSpecificSubtitle(\'' + label + '\',\'' + item.url + '\')"><span class="xg-ui-icon sm accent"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polygon points="5 3 19 12 5 21 5 3"/></svg></span><span>' + label + '<span style="font-size:11px;color:var(--text3);">' + filename + '</span></span></div>';
            }).join('');
        });
        listEl.innerHTML = html || '<div style="padding:8px 0;color:var(--text3);font-size:12px;">暂无字幕</div>';
    }
    ;
    window.loadSpecificSubtitle = function (label, url) {
        const player = XgPlayerHelper.getPlayer();
        if (!player) {
            showToast('播放器未就绪');
            return;
        }
        try {
            const vidEl = player.video || (player.el && player.el().querySelector('video'));
            if (vidEl) {
                vidEl.querySelectorAll('track[data-custom="1"]').forEach(t => t.remove());
                const track = document.createElement('track');
                track.kind = 'subtitles';
                track.label = label;
                track.srclang = 'zh';
                track.src = url;
                track.default = true;
                track.setAttribute('data-custom', '1');
                track.mode = 'showing';
                vidEl.appendChild(track);
            }
            currentSubtitleLabel = label;
            showToast('字幕已加载: ' + label);
        }
        catch (e) {
            showToast('加载字幕失败');
        }
    };
    function startSubtitlePolling() {
        if (subtitlePollingTimer)
            return;
        subtitlePollingTimer = setInterval(async () => {
            if (!currentVideoPath) {
                stopSubtitlePolling();
                return;
            }
            try {
                const resp = await fetch('/api/video/subtitle/status', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ video_path: currentVideoPath })
                });
                const data = await resp.json();
                const subs = data.subtitles || data.available || [];
                if (subs && subs.length) {
                    stopSubtitlePolling();
                    ;
                    window.refreshSubtitleStatus();
                    showToast('字幕已生成');
                }
                else if (data.task_id) {
                    const textEl = document.getElementById('subtitle-status-text');
                    if (textEl)
                        textEl.textContent = '字幕生成中...';
                }
                else {
                    stopSubtitlePolling();
                }
            }
            catch (e) { }
        }, 5000);
    }
    function stopSubtitlePolling() {
        if (subtitlePollingTimer) {
            clearInterval(subtitlePollingTimer);
            subtitlePollingTimer = null;
        }
    }
    ;
    window.requestSubtitle = async function (sourceLang) {
        if (!currentVideoPath) {
            showToast('未指定视频');
            return;
        }
        const progressArea = document.getElementById('subtitle-progress-area');
        const progressText = document.getElementById('subtitle-progress-text');
        const progressFill = document.getElementById('subtitle-progress-fill');
        if (progressArea)
            progressArea.style.display = 'block';
        if (progressFill)
            progressFill.style.width = '0%';
        const langLabel = sourceLang ? ('语言: ' + sourceLang) : '语言: 自动检测';
        if (progressText)
            progressText.textContent = '正在提交 AI 字幕生成请求（' + langLabel + '）...';
        try {
            const payload = { video_path: currentVideoPath };
            if (sourceLang)
                payload.source_lang = sourceLang;
            // 识别引擎：vivo 仅在插件可用且被选中时携带
            const engSel = document.getElementById('ai-sub-engine');
            if (_xgSubVivoReady && engSel && engSel.value === 'vivo')
                payload.provider = 'vivo';
            const resp = await fetch('/api/video/subtitle/request', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(payload)
            });
            const data = await resp.json();
            if (data.success && data.task_id) {
                currentSubtitleTaskId = data.task_id;
                if (progressText)
                    progressText.textContent = '已提交（' + langLabel + '），等待处理...';
                pollSubtitleProgress(data.task_id);
            }
            else {
                if (progressText)
                    progressText.textContent = data.error || '请求失败';
                showToast(data.error || '请求失败');
                setTimeout(() => { if (progressArea)
                    progressArea.style.display = 'none'; }, 5000);
            }
        }
        catch (err) {
            if (progressText)
                progressText.textContent = '网络错误：' + err.message;
            setTimeout(() => { if (progressArea)
                progressArea.style.display = 'none'; }, 5000);
        }
    };
    window.showAISubtitleDialog = function () {
        if (!currentVideoPath) {
            showToast('未指定视频');
            return;
        }
        initXgSubEngineUI();
        document.getElementById('ai-subtitle-lang-dialog').style.display = 'block';
    };
    window.hideAISubtitleDialog = function () {
        document.getElementById('ai-subtitle-lang-dialog').style.display = 'none';
    };
    // ===== 手机 xg：AI 字幕识别引擎（vivo 插件可选） =====
    // 仅在 /api/plugin/status 检测到 vivo 插件时显示；语种能力由 VivoCaps 统一提供。
    let _xgSubVivoReady = false;
    // 能力模块未引入时视为“未知能力” → 不禁用任何语言，避免误伤
    function _xgSubVivoAllows(lang) {
        return (typeof VivoCaps !== 'undefined') ? VivoCaps.allows(lang) : true;
    }
    function initXgSubEngineUI() {
        if (_xgSubVivoReady)
            return;
        if (typeof VivoCaps === 'undefined')
            return;
        VivoCaps.load(function (caps) {
            if (!caps)
                return; // 未检测到插件：行为同旧版
            _xgSubVivoReady = true;
            const wrap = document.getElementById('ai-sub-engine-wrap');
            if (wrap)
                wrap.style.display = 'flex';
            ;
            window.onXgSubEngineChange();
        });
    }
    ;
    window.onXgSubEngineChange = function () {
        const sel = document.getElementById('ai-sub-engine');
        const vivo = _xgSubVivoReady && sel && sel.value === 'vivo';
        const langSel = document.getElementById('ai-sub-source-lang');
        if (langSel) {
            for (let i = 0; i < langSel.options.length; i++) {
                const opt = langSel.options[i];
                opt.disabled = vivo && !_xgSubVivoAllows(opt.value);
            }
            if (vivo && langSel.value && !_xgSubVivoAllows(langSel.value)) {
                langSel.value = ''; // vivo 不支持当前语言时回落到自动检测
            }
        }
        const hint = document.getElementById('ai-sub-engine-hint');
        if (hint) {
            hint.textContent = vivo
                ? ((typeof VivoCaps !== 'undefined') ? VivoCaps.hint() : '')
                : '';
        }
    };
    window.confirmAISubtitleRequest = async function () {
        const sel = document.getElementById('ai-sub-source-lang');
        const sourceLang = sel ? sel.value : '';
        ;
        window.hideAISubtitleDialog();
        await window.requestSubtitle(sourceLang);
    };
    function pollSubtitleProgress(taskId) {
        if (!taskId)
            return;
        currentSubtitleTaskId = taskId;
        const progressText = document.getElementById('subtitle-progress-text');
        const progressFill = document.getElementById('subtitle-progress-fill');
        const progressArea = document.getElementById('subtitle-progress-area');
        if (subtitlePollingTimer)
            clearInterval(subtitlePollingTimer);
        subtitlePollingTimer = setInterval(async () => {
            try {
                const resp = await fetch('/api/video/subtitle/progress', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ task_id: taskId })
                });
                const data = await resp.json();
                if (data.error) {
                    clearInterval(subtitlePollingTimer);
                    subtitlePollingTimer = null;
                    if (progressText)
                        progressText.textContent = '错误：' + data.error;
                    return;
                }
                const progress = data.progress || 0;
                if (progressFill)
                    progressFill.style.width = progress + '%';
                if (data.status === 'completed') {
                    clearInterval(subtitlePollingTimer);
                    subtitlePollingTimer = null;
                    if (progressFill)
                        progressFill.style.width = '100%';
                    if (progressText)
                        progressText.textContent = '字幕生成完成';
                    if (data.subtitles && data.subtitles.length) {
                        renderSubtitleList(data.subtitles);
                    }
                    showToast('字幕生成完成');
                    setTimeout(() => { if (progressArea)
                        progressArea.style.display = 'none'; ; window.refreshSubtitleStatus(); }, 2000);
                }
                else if (data.status === 'failed') {
                    clearInterval(subtitlePollingTimer);
                    subtitlePollingTimer = null;
                    if (progressText)
                        progressText.textContent = '生成失败：' + (data.error || '未知错误');
                }
                else if (data.status === 'cancelled') {
                    clearInterval(subtitlePollingTimer);
                    subtitlePollingTimer = null;
                    if (progressText)
                        progressText.textContent = '已取消';
                    setTimeout(() => { if (progressArea)
                        progressArea.style.display = 'none'; }, 2000);
                }
                else {
                    let msg = '生成中... ' + Math.round(progress) + '%';
                    if (data.detail)
                        msg += ' (' + data.detail + ')';
                    if (progressText)
                        progressText.textContent = msg;
                }
            }
            catch (err) {
                if (progressText)
                    progressText.textContent = '轮询失败：' + err.message + '（重试中）';
            }
        }, 2000);
    }
    ;
    window.cancelAISubtitleTask = async function () {
        if (!currentSubtitleTaskId)
            return;
        try {
            await fetch('/api/video/subtitle/cancel', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ task_id: currentSubtitleTaskId })
            });
            stopSubtitlePolling();
            const progressArea = document.getElementById('subtitle-progress-area');
            const progressText = document.getElementById('subtitle-progress-text');
            if (progressText)
                progressText.textContent = '已取消';
            setTimeout(() => { if (progressArea)
                progressArea.style.display = 'none'; }, 2000);
            showToast('已取消字幕生成任务');
        }
        catch (e) {
            showToast('取消失败');
        }
    };
    window.pickLocalSubtitleFile = function () {
        const input = document.getElementById('local-subtitle-input');
        if (input)
            input.click();
    };
    window.onLocalSubtitlePicked = function (event) {
        const file = event.target.files[0];
        event.target.value = '';
        if (!file)
            return;
        const label = '本地: ' + file.name;
        // ASS/SSA/SUB/SMI 先转成 VTT 再交给浏览器原生 <track>（仅原生支持 WebVTT）
        const ext = (file.name.split('.').pop() || '').toLowerCase();
        if (['ass', 'ssa', 'sub', 'smi'].indexOf(ext) >= 0) {
            const reader = new FileReader();
            reader.onload = function () {
                try {
                    const vtt = window.convertSubtitleToVtt(String(reader.result), ext);
                    const url = URL.createObjectURL(new Blob([vtt], { type: 'text/vtt' }));
                    ;
                    window.loadSpecificSubtitle(label, url);
                }
                catch (e) {
                    showToast('字幕转换失败');
                }
            };
            reader.onerror = function () { showToast('读取字幕文件失败'); };
            reader.readAsText(file);
            ;
            window.closeSubtitleMenu();
            return;
        }
        const url = URL.createObjectURL(file);
        ;
        window.loadSpecificSubtitle(label, url);
        ;
        window.closeSubtitleMenu();
    };
    window.showOnlineSubtitleSearch = function () {
        document.getElementById('online-subtitle-search-area').style.display = 'block';
        const input = document.getElementById('online-sub-input');
        if (input && !input.value && currentVideoName) {
            input.value = currentVideoName.replace(/\.[^.]+$/, '');
        }
        if (input)
            input.focus();
    };
    window.hideOnlineSubtitleSearch = function () {
        document.getElementById('online-subtitle-search-area').style.display = 'none';
        document.getElementById('online-sub-result').innerHTML = '';
        document.getElementById('online-sub-status').textContent = '';
        _onlineSubtitles = [];
    };
    window.doOnlineSubtitleSearch = async function () {
        const input = document.getElementById('online-sub-input');
        const btn = document.getElementById('online-sub-search-btn');
        const resultEl = document.getElementById('online-sub-result');
        const statusEl = document.getElementById('online-sub-status');
        let keyword = input ? input.value.trim() : '';
        if (!keyword && currentVideoName) {
            keyword = currentVideoName.replace(/\.[^.]+$/, '');
        }
        if (!keyword) {
            showToast('请输入搜索关键词');
            return;
        }
        btn.disabled = true;
        btn.textContent = '搜索中...';
        resultEl.innerHTML = '<div style="padding:20px;text-align:center;color:var(--text3);font-size:12px;">正在搜索...</div>';
        statusEl.textContent = '';
        try {
            const resp = await fetch('/api/subtitle/search', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ keyword: keyword, video_path: currentVideoPath })
            });
            const data = await resp.json();
            btn.disabled = false;
            btn.textContent = '搜索';
            if (data.success === false) {
                resultEl.innerHTML = '<div style="padding:20px;text-align:center;color:var(--danger);font-size:12px;">' + escapeHtml(data.error || '搜索失败') + '</div>';
                statusEl.textContent = data.error || '搜索失败';
                if (data.disabled)
                    statusEl.textContent = '联网搜索字幕功能已关闭，请在管理后台开启';
                return;
            }
            const subs = data.subtitles || [];
            _onlineSubtitles = subs;
            if (subs.length === 0) {
                resultEl.innerHTML = '<div style="padding:20px;text-align:center;color:var(--text3);font-size:12px;">未找到匹配字幕</div>';
                statusEl.textContent = '未找到字幕';
                return;
            }
            statusEl.textContent = '找到 ' + subs.length + ' 个字幕，点击下载并加载';
            ;
            window.renderOnlineSubtitleResults();
        }
        catch (err) {
            btn.disabled = false;
            btn.textContent = '搜索';
            resultEl.innerHTML = '<div style="padding:20px;text-align:center;color:var(--danger);font-size:12px;">网络错误：' + escapeHtml(err.message) + '</div>';
            statusEl.textContent = '网络错误';
        }
    };
    window.renderOnlineSubtitleResults = function () {
        const list = document.getElementById('online-sub-result');
        if (!list)
            return;
        let html = '';
        for (let i = 0; i < _onlineSubtitles.length; i++) {
            const s = _onlineSubtitles[i];
            const langs = (s.languages || []).join(' / ') || '未知';
            const extTag = '<span style="font-size:10px;padding:2px 6px;background:var(--bg);border-radius:4px;color:var(--text2);">' + (s.ext || 'srt').toUpperCase() + '</span>';
            let srcTag = '<span style="font-size:10px;padding:2px 6px;background:var(--bg);border-radius:4px;color:var(--text2);">迅雷</span>';
            if (s.source === 'avsubtitles')
                srcTag = '<span style="font-size:10px;padding:2px 6px;background:rgba(91,156,245,0.15);border-radius:4px;color:var(--accent);">AVSub</span>';
            else if (s.source === 'opensubtitles')
                srcTag = '<span style="font-size:10px;padding:2px 6px;background:rgba(46,204,113,0.15);border-radius:4px;color:#2ecc71;">OSub</span>';
            else if (s.source === 'shooter')
                srcTag = '<span style="font-size:10px;padding:2px 6px;background:rgba(155,89,182,0.15);border-radius:4px;color:#9b59b6;">射手</span>';
            html += '<div class="sub-menu-item" onclick="downloadOnlineSubtitle(' + i + ')">' +
                '<div style="display:flex;flex-direction:column;gap:4px;width:100%;">' +
                '<div style="font-size:13px;color:var(--text);overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">' + escapeHtml(s.name || '未命名') + '</div>' +
                '<div style="display:flex;gap:6px;align-items:center;font-size:11px;color:var(--text3);">' +
                '<span style="display:inline-flex;align-items:center;gap:3px;"><span class="xg-ui-icon sm" style="width:12px;height:12px;"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="10"/><line x1="2" y1="12" x2="22" y2="12"/><path d="M12 2a15.3 15.3 0 0 1 4 10 15.3 15.3 0 0 1-4 10 15.3 15.3 0 0 1-4-10 15.3 15.3 0 0 1 4-10z"/></svg></span>' + escapeHtml(langs) + '</span>' + extTag + srcTag +
                '</div></div></div>';
        }
        list.innerHTML = html;
    };
    window.downloadOnlineSubtitle = async function (index) {
        const sub = _onlineSubtitles[index];
        if (!sub)
            return;
        const statusEl = document.getElementById('online-sub-status');
        statusEl.textContent = '正在下载: ' + (sub.name || '字幕');
        try {
            const resp = await fetch('/api/subtitle/download', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    url: sub.url,
                    video_path: currentVideoPath,
                    name: sub.name,
                    ext: sub.ext,
                    languages: sub.languages
                })
            });
            const data = await resp.json();
            if (data.success && data.url) {
                const label = ((sub.languages && sub.languages.length) ? sub.languages.join('/') + ' - ' : '') + '在线字幕';
                ;
                window.loadSpecificSubtitle(label, data.url);
                statusEl.textContent = '字幕下载并加载成功';
                setTimeout(window.refreshSubtitleStatus, 500);
                setTimeout(window.closeSubtitleMenu, 1500);
            }
            else {
                statusEl.textContent = '下载失败：' + (data.error || '未知错误');
            }
        }
        catch (err) {
            statusEl.textContent = '网络错误：' + err.message;
        }
    };
    window.disableSubtitles = function () {
        currentSubtitleLabel = '';
        const player = XgPlayerHelper.getPlayer();
        if (player) {
            try {
                const vidEl = player.video || (player.el && player.el().querySelector('video'));
                if (vidEl) {
                    vidEl.querySelectorAll('track[data-custom="1"]').forEach(t => {
                        t.mode = 'disabled';
                        t.remove();
                    });
                }
                if (player.tracks) {
                    player.tracks.forEach(t => { if (t.kind === 'subtitles')
                        t.mode = 'disabled'; });
                }
            }
            catch (e) { }
        }
        showToast('已关闭字幕');
        ;
        window.closeSubtitleMenu();
    };
    // ===== 字幕样式设置（带 localStorage 记忆） =====
    function loadSubtitleStyle() {
        try {
            const saved = localStorage.getItem(SUBTITLE_STYLE_KEY);
            if (!saved)
                return null;
            return JSON.parse(saved);
        }
        catch (e) {
            return null;
        }
    }
    function saveSubtitleStyle(style) {
        try {
            localStorage.setItem(SUBTITLE_STYLE_KEY, JSON.stringify(style));
        }
        catch (e) { }
    }
    function normalizePosition(pos) {
        // 兼容旧版 top/middle/bottom 字符串
        if (pos === 'top')
            return '8';
        if (pos === 'middle')
            return '50';
        if (pos === 'bottom')
            return '92';
        return pos;
    }
    ;
    window.applySubtitleStyle = function () {
        const style = {
            size: document.getElementById('sub-style-size').value,
            font: document.getElementById('sub-style-font').value,
            position: document.getElementById('sub-style-position').value,
            bg: document.getElementById('sub-style-bg').value,
            color: document.getElementById('sub-style-color').value,
            stroke: document.getElementById('sub-style-stroke').value
        };
        saveSubtitleStyle(style);
        injectSubtitleStyleCSS(style);
        // 实时更新数值显示
        const sizeVal = document.getElementById('sub-style-size-val');
        if (sizeVal)
            sizeVal.textContent = style.size + 'px';
        const posVal = document.getElementById('sub-style-position-val');
        if (posVal) {
            const v = parseInt(style.position);
            if (v <= 10)
                posVal.textContent = '顶部';
            else if (v >= 85)
                posVal.textContent = '底部';
            else
                posVal.textContent = v + '%';
        }
        const bgVal = document.getElementById('sub-style-bg-val');
        if (bgVal)
            bgVal.textContent = style.bg + '%';
    };
    function injectSubtitleStyleCSS(style) {
        let styleEl = document.getElementById('xg-subtitle-style-el');
        if (!styleEl) {
            styleEl = document.createElement('style');
            styleEl.id = 'xg-subtitle-style-el';
            document.head.appendChild(styleEl);
        }
        const bgAlpha = parseInt(style.bg) / 100;
        const strokeParts = style.stroke.split(' ');
        const strokeWidth = strokeParts[0] || '0';
        const strokeColor = strokeParts[1] || 'black';
        const textShadow = style.stroke === 'none' ? 'none' : `0 0 2px ${strokeColor}, 0 0 2px ${strokeColor}`;
        // 位置：0-100 数字百分比，兼容旧版 top/middle/bottom
        const posNorm = normalizePosition(style.position);
        const posVal = parseInt(posNorm);
        let topCss, bottomCss, transformCss;
        if (posVal <= 10) {
            topCss = posVal + '%';
            bottomCss = 'auto';
            transformCss = 'none';
        }
        else if (posVal >= 85) {
            topCss = 'auto';
            bottomCss = (100 - posVal) + '%';
            transformCss = 'none';
        }
        else {
            topCss = posVal + '%';
            bottomCss = 'auto';
            transformCss = 'translateY(-50%)';
        }
        const css = `
        #xg-player video::cue,
        .xgplayer video::cue {
            font-size: ${style.size}px !important;
            font-family: ${style.font} !important;
            color: ${style.color} !important;
            background: rgba(0,0,0,${bgAlpha}) !important;
            -webkit-text-stroke: ${strokeWidth} ${strokeColor} !important;
            text-shadow: ${textShadow} !important;
            line-height: 1.4 !important;
        }
        #xg-player video::-webkit-media-text-track-container,
        .xgplayer video::-webkit-media-text-track-container {
            top: ${topCss} !important;
            bottom: ${bottomCss} !important;
            transform: ${transformCss} !important;
            position: absolute !important;
        }
        #xg-player video::-webkit-media-text-track-display,
        .xgplayer video::-webkit-media-text-track-display {
            font-size: ${style.size}px !important;
            font-family: ${style.font} !important;
        }
    `;
        styleEl.textContent = css;
    }
    ;
    window.resetSubtitleStyle = function () {
        const def = {
            size: '18', font: 'inherit', position: '92',
            bg: '50', color: '#ffffff', stroke: '1px black'
        };
        document.getElementById('sub-style-size').value = def.size;
        document.getElementById('sub-style-font').value = def.font;
        document.getElementById('sub-style-position').value = def.position;
        document.getElementById('sub-style-bg').value = def.bg;
        document.getElementById('sub-style-color').value = def.color;
        document.getElementById('sub-style-stroke').value = def.stroke;
        ;
        window.applySubtitleStyle();
        showToast('字幕样式已重置');
    };
    window.initSubtitleStyleControls = function () {
        const saved = loadSubtitleStyle();
        if (saved) {
            // 兼容旧版 position 值
            if (saved.position)
                saved.position = normalizePosition(saved.position);
            if (saved.size)
                document.getElementById('sub-style-size').value = saved.size;
            if (saved.font)
                document.getElementById('sub-style-font').value = saved.font;
            if (saved.position)
                document.getElementById('sub-style-position').value = saved.position;
            if (saved.bg !== undefined)
                document.getElementById('sub-style-bg').value = saved.bg;
            if (saved.color)
                document.getElementById('sub-style-color').value = saved.color;
            if (saved.stroke)
                document.getElementById('sub-style-stroke').value = saved.stroke;
            const sizeVal = document.getElementById('sub-style-size-val');
            if (sizeVal)
                sizeVal.textContent = saved.size + 'px';
            const posVal = document.getElementById('sub-style-position-val');
            if (posVal) {
                const v = parseInt(saved.position);
                if (v <= 10)
                    posVal.textContent = '顶部';
                else if (v >= 85)
                    posVal.textContent = '底部';
                else
                    posVal.textContent = v + '%';
            }
            const bgVal = document.getElementById('sub-style-bg-val');
            if (bgVal)
                bgVal.textContent = saved.bg + '%';
            injectSubtitleStyleCSS(saved);
        }
        else {
            ;
            window.applySubtitleStyle();
        }
    };
    // ===== 画质切换 =====
    // 移动端变体控制（与 PC 一致：码率滑块 + 自定义 kbps + 帧率四档）
    let currentBitrate = '';
    let currentFps = '';
    let currentQuality = '';
    let bitrateDebounceTimer = null;
    // 源视频码率（kbps）：原画档默认显示/使用源码率（后端 metadata.bitrate）
    function getSourceBitrateKb() {
        try {
            const m = (window.WebRTCPlayer && WebRTCPlayer.getMetadata) ? WebRTCPlayer.getMetadata() : null;
            if (m && m.bitrate > 0)
                return Math.round(m.bitrate / 1000);
        }
        catch (e) { /* 忽略 */ }
        return 3000;
    }
    function mobileVariantHtml() {
        const bitrateKb = currentBitrate ? parseInt(currentBitrate, 10) : getSourceBitrateKb();
        const fpsOptions = [0, 60, 30, 24, 15];
        const fpsLabels = { 0: '自动', 60: '60', 30: '30', 24: '24', 15: '15' };
        return '<div style="padding:10px 14px;border-bottom:1px solid var(--border-solid,#2a2f3d);">' +
            '<div style="display:flex;align-items:center;gap:8px;margin-bottom:8px;">' +
            '<span style="font-size:12px;color:var(--text2);flex-shrink:0;">码率</span>' +
            '<input type="range" min="500" max="100000" step="500" value="' + bitrateKb + '" style="flex:1;min-width:0;height:4px;" ' +
            'oninput="document.getElementById(\'mp-bitrate-value\').textContent=this.value+\'k\';setBitrate(this.value)">' +
            '<span style="font-size:11px;color:var(--text);width:56px;text-align:right;" id="mp-bitrate-value">' + bitrateKb + 'k</span>' +
            '</div>' +
            '<div style="display:flex;align-items:center;gap:8px;margin-bottom:8px;">' +
            '<span style="font-size:12px;color:var(--text2);flex-shrink:0;">自定义</span>' +
            '<input type="number" id="mp-bitrate-input" min="100" max="500000" step="100" placeholder="kbps，任意大小" ' +
            'onchange="applyBitrateInput(this.value)" ' +
            'style="flex:1;min-width:0;padding:4px 6px;background:rgba(255,255,255,0.06);border:1px solid rgba(255,255,255,0.15);border-radius:4px;color:var(--text);font-size:12px;">' +
            '<span style="font-size:10px;color:var(--text3);flex-shrink:0;">kbps</span>' +
            '</div>' +
            '<div style="display:flex;align-items:center;gap:8px;">' +
            '<span style="font-size:12px;color:var(--text2);flex-shrink:0;">帧率</span>' +
            '<div style="display:flex;gap:4px;flex-wrap:wrap;">' +
            fpsOptions.map(function (f) {
                const active = (currentFps ? currentFps : 0) === f;
                return '<span data-fps="' + f + '" onclick="setFps(' + f + ')" ' +
                    'style="padding:3px 8px;border-radius:4px;font-size:11px;cursor:pointer;' +
                    (active ? 'background:var(--accent);color:#fff;' : 'background:rgba(255,255,255,0.06);color:var(--text2);') + '">' +
                    fpsLabels[f] + '</span>';
            }).join('') +
            '</div>' +
            '</div>' +
            '</div>';
    }
    function setBitrate(value) {
        currentBitrate = parseInt(value, 10) ? parseInt(value, 10) + 'k' : '';
        clearTimeout(bitrateDebounceTimer);
        bitrateDebounceTimer = setTimeout(function () {
            if (currentQuality)
                window.switchQuality(currentQuality);
        }, 500);
    }
    ;
    window.setFps = function (fps) {
        currentFps = fps || '';
        document.querySelectorAll('#quality-menu-list [data-fps]').forEach(function (btn) {
            const active = (currentFps ? currentFps : 0) === parseInt(btn.getAttribute('data-fps'), 10);
            btn.style.background = active ? 'var(--accent)' : 'rgba(255,255,255,0.06)';
            btn.style.color = active ? '#fff' : 'var(--text2)';
        });
        if (currentQuality)
            window.switchQuality(currentQuality);
    };
    window.applyBitrateInput = function (value) {
        const v = parseInt(value, 10);
        if (!v || v < 100)
            return;
        setBitrate(v);
        const slider = document.querySelector('#quality-menu-list input[type="range"]');
        if (slider)
            slider.value = v;
        const val = document.getElementById('mp-bitrate-value');
        if (val)
            val.textContent = v + 'k';
        const input = document.getElementById('mp-bitrate-input');
        if (input)
            input.value = v;
    };
    function buildVariant(quality) {
        let v = quality;
        if (currentBitrate)
            v += '_' + currentBitrate;
        if (currentFps)
            v += '_' + currentFps + 'fps';
        return v;
    }
    ;
    window.renderQualityMenu = async function () {
        const list = document.getElementById('quality-menu-list');
        const hint = document.getElementById('quality-menu-hint');
        if (!list)
            return;
        // WebRTC 帧级直推：变体控制（码率/自定义/帧率）+ 档位，与 PC 画质按钮一致。
        // isWebRTC() 状态在异步建连时可能滞后，用 WebRTCPlayer.isRunning() 兜底
        const _isWrtc = (window.XgPlayerHelper && XgPlayerHelper.isWebRTC()) ||
            (window.WebRTCPlayer && typeof WebRTCPlayer.isRunning === 'function' && WebRTCPlayer.isRunning());
        if (_isWrtc) {
            const names = ['原画', '4K', '1080p', '高清', '标清'];
            list.innerHTML = mobileVariantHtml() + names.map(q => {
                const active = (currentQuality === q);
                return '<div class="sub-menu-item' + (active ? ' active' : '') + '" onclick="switchQuality(\'' + q + '\')"><span>' + q + '</span></div>';
            }).join('');
            hint.style.display = 'none';
            return;
        }
        // 非 WebRTC（raw）模式：HLS 已停用，无在线画质切换
        list.innerHTML = '<div class="sub-menu-item disabled"><span>当前为原始文件流播放，不支持在线画质切换</span></div>';
        hint.style.display = 'none';
    };
    window.switchQuality = async function (quality) {
        ;
        window.closeQualityMenu();
        currentQuality = quality;
        showToast('切换画质：' + quality + (currentBitrate ? ' ' + currentBitrate : ''));
        try {
            await XgPlayerHelper.switchQuality(buildVariant(quality));
            showToast('已切换到 ' + quality);
        }
        catch (e) {
            showToast('切换失败');
        }
    };
    window.toggleFavorite = async function () {
        const result = await XgPlayerHelper.toggleFavorite(currentVideoPath);
        if (result && result.success !== false) {
            isFavorite = !isFavorite;
            updateFavoriteUI();
            showToast(isFavorite ? '已收藏' : '已取消收藏');
        }
        else {
            showToast((result && result.error) || '操作失败');
        }
    };
    function updateFavoriteUI() {
        const btn = document.getElementById('favorite-btn');
        const actionBtn = document.getElementById('action-favorite');
        const menuText = document.getElementById('menu-favorite-text');
        if (btn)
            btn.classList.toggle('active', isFavorite);
        if (actionBtn)
            actionBtn.classList.toggle('active', isFavorite);
        if (menuText)
            menuText.textContent = isFavorite ? '取消收藏' : '收藏';
    }
    ;
    window.checkFavoriteStatus = async function () {
        const result = await XgPlayerHelper.checkFavorite(currentVideoPath);
        isFavorite = !!result.favorited;
        updateFavoriteUI();
    };
    window.toggleQualityMenu = function () {
        const modal = document.getElementById('quality-menu-modal');
        if (modal.classList.contains('show')) {
            ;
            window.closeQualityMenu();
            return;
        }
        ;
        window.renderQualityMenu();
        modal.classList.add('show');
    };
    window.closeQualityMenu = function (e) {
        if (e && e.target.id !== 'quality-menu-modal' && !e.target.classList.contains('modal-close'))
            return;
        document.getElementById('quality-menu-modal').classList.remove('show');
    };
    window.toggleSubtitleMenu = function () {
        const modal = document.getElementById('subtitle-menu-modal');
        if (modal.classList.contains('show')) {
            ;
            window.closeSubtitleMenu();
            return;
        }
        ;
        window.refreshSubtitleStatus();
        // 确保字幕样式控件已初始化
        if (!document.getElementById('xg-subtitle-style-el')) {
            ;
            window.initSubtitleStyleControls();
        }
        modal.classList.add('show');
        const mask = document.getElementById('subtitle-popover-mask');
        if (mask)
            mask.classList.add('show');
    };
    window.closeSubtitleMenu = function (e) {
        document.getElementById('subtitle-menu-modal').classList.remove('show');
        const mask = document.getElementById('subtitle-popover-mask');
        if (mask)
            mask.classList.remove('show');
    };
    window.toggleMenu = function () {
        const modal = document.getElementById('menu-modal');
        if (modal.classList.contains('show')) {
            ;
            window.closeMenu();
            return;
        }
        modal.classList.add('show');
    };
    window.closeMenu = function (e) {
        if (e && e.target.id !== 'menu-modal' && !e.target.classList.contains('modal-close'))
            return;
        document.getElementById('menu-modal').classList.remove('show');
    };
    window.toggleFullscreen = function () {
        const player = XgPlayerHelper.getPlayer();
        if (!player)
            return;
        try {
            if (player.fullscreen) {
                player.exitFullscreen();
                // 退出全屏时重置缩放/平移
                ;
                window.resetFsTransform();
            }
            else {
                player.getFullscreen();
            }
        }
        catch (e) {
            // 降级：使用容器原生全屏 API
            const el = document.getElementById('xg-player');
            if (document.fullscreenElement) {
                document.exitFullscreen();
                ;
                window.resetFsTransform();
            }
            else if (el.requestFullscreen) {
                el.requestFullscreen();
            }
        }
    };
    window.showGestureHint = function (text) {
        const el = document.getElementById('gesture-hint');
        if (!el)
            return;
        el.textContent = text;
        el.classList.add('show');
        if (gestureHintTimer)
            clearTimeout(gestureHintTimer);
        gestureHintTimer = setTimeout(window.hideGestureHint, 1500);
    };
    window.hideGestureHint = function () {
        const el = document.getElementById('gesture-hint');
        if (el)
            el.classList.remove('show');
    };
    window.setupTouchGestures = function () {
        const video = document.querySelector('#xg-player video');
        if (!video) {
            // video 元素尚未渲染，稍后重试
            setTimeout(window.setupTouchGestures, 800);
            return;
        }
        // 拖动结束时 xgplayer 会把 touchend 判成点击 → 顺手切了播放/暂停。
        // 在容器捕获阶段吞掉这一下 click（比逐个改 xgplayer 配置可靠）。
        const clickGuardHost = document.getElementById('video-wrap') || video;
        if (!clickGuardHost._gestureGuardBound) {
            clickGuardHost._gestureGuardBound = true;
            clickGuardHost.addEventListener('click', function (e) {
                if (suppressNextClick) {
                    suppressNextClick = false;
                    e.stopPropagation();
                    e.preventDefault();
                }
            }, true);
        }
        // 单指 / 双指起点
        video.addEventListener('touchstart', function (e) {
            const player = XgPlayerHelper.getPlayer();
            if (!player)
                return;
            if (e.touches.length === 1) {
                const now = Date.now();
                const tapX = e.touches[0].clientX;
                // 双击快进/快退（移动端标准交互）：左侧 -10s、右侧 +10s、中间保留原行为
                if (now - lastTapAt < 320 && Math.abs(tapX - lastTapX) < 50) {
                    const zone = doubleTapSeekZone(tapX, video);
                    if (zone !== 0) {
                        e.preventDefault();
                        if (longPressTimer) {
                            clearTimeout(longPressTimer);
                            longPressTimer = null;
                        }
                        seekByDoubleTap(player, video, zone);
                        lastTapAt = 0;
                        return;
                    }
                }
                lastTapAt = now;
                lastTapX = tapX;
                touchStartX = e.touches[0].clientX;
                touchStartY = e.touches[0].clientY;
                touchStartCurrentTime = player.currentTime || 0;
                isSeeking = false;
                touchMoved = false;
                isLongPress = false;
                // 长按 600ms：快进 30s。
                // 注意：原本这里做的是"2 倍速"，但 WebRTC 播放的是 MediaStream，
                // 浏览器对实时流**忽略 playbackRate**（实测设 2x 后内容推进仍为 1x），
                // 于是只在屏上弹了个"2x 快进中"的假提示。改成真实的单次快进。
                originalRate = player.playbackRate || 1;
                longPressTimer = setTimeout(() => {
                    if (!touchMoved) {
                        isLongPress = true;
                        longPressTimer = null;
                        const dur = player.duration || 0;
                        if (dur > 0) {
                            const target = Math.min(dur - 0.5, (player.currentTime || 0) + LONG_PRESS_SEEK_STEP);
                            player.currentTime = target;
                            ;
                            window.showGestureHint('快进 ' + LONG_PRESS_SEEK_STEP + 's');
                        }
                    }
                }, 600);
            }
            else if (e.touches.length === 2) {
                // 双指：取消长按，启动 pinch
                clearTimeout(longPressTimer);
                startPinch(e);
            }
        }, { passive: false });
        video.addEventListener('touchmove', function (e) {
            const player = XgPlayerHelper.getPlayer();
            if (!player)
                return;
            if (e.touches.length === 1 && !isPinching) {
                const dx = e.touches[0].clientX - touchStartX;
                const dy = e.touches[0].clientY - touchStartY;
                // 检测是否产生移动（阈值取 6px：更小的位移也会被 xgplayer 判成"点击"，
                // 需要标记为移动以便 touchend 时吞掉那次 click）
                if (Math.abs(dx) > 6 || Math.abs(dy) > 6) {
                    touchMoved = true;
                    if (longPressTimer) {
                        clearTimeout(longPressTimer);
                        longPressTimer = null;
                    }
                }
                if (isLongPress)
                    return;
                // 水平拖动调整进度（灵敏度系数 0.4）
                if (Math.abs(dx) > 10 && Math.abs(dx) > Math.abs(dy)) {
                    e.preventDefault();
                    isSeeking = true;
                    const duration = player.duration || 0;
                    if (duration > 0) {
                        const width = video.offsetWidth || 300;
                        // dx * 0.4 * (duration / width)：拖动距离映射到进度变化
                        const seekDelta = dx * 0.4 * (duration / width);
                        const newTime = Math.max(0, Math.min(duration, touchStartCurrentTime + seekDelta));
                        player.currentTime = newTime;
                        ;
                        window.showGestureHint('进度: ' + formatTime(newTime));
                    }
                }
            }
            else if (e.touches.length === 2) {
                e.preventDefault();
                handlePinch(e);
            }
        }, { passive: false });
        video.addEventListener('touchend', function (e) {
            const player = XgPlayerHelper.getPlayer();
            clearTimeout(longPressTimer);
            longPressTimer = null;
            // 有过拖动（含被 xgplayer 误判为点击的小幅拖动）→ 吞掉随后的 click
            if (touchMoved) {
                suppressNextClick = true;
                setTimeout(function () { suppressNextClick = false; }, 400);
            }
            // 长按快进/拖动结束后收起提示并复位倍速（倍速仅在非 WebRTC 播放时有意义）
            if (isLongPress && player) {
                try {
                    player.playbackRate = originalRate;
                }
                catch (e) { }
                ;
                window.hideGestureHint();
            }
            if (isSeeking) {
                ;
                window.hideGestureHint();
            }
            isLongPress = false;
            isSeeking = false;
            // 双指结束
            if (isPinching || isPanning) {
                endPinch();
            }
        });
        video.addEventListener('touchcancel', function () {
            clearTimeout(longPressTimer);
            if (isLongPress && XgPlayerHelper.getPlayer()) {
                XgPlayerHelper.getPlayer().playbackRate = originalRate;
            }
            isLongPress = false;
            isSeeking = false;
            endPinch();
            ;
            window.hideGestureHint();
        });
    };
    // ===== 双击两侧快进/快退（移动端标准交互） =====
    var DOUBLE_TAP_SEEK_STEP = 10; // 双击两侧：±10 秒
    var LONG_PRESS_SEEK_STEP = 30; // 长按：+30 秒（WebRTC 实时流不支持倍速，改用单次快进）
    /** 返回 -1（左侧，后退）/ 1（右侧，前进）/ 0（中间，不处理，交回 xgplayer 切全屏）。 */
    function doubleTapSeekZone(clientX, videoEl) {
        const rect = videoEl.getBoundingClientRect();
        const w = rect.width || videoEl.offsetWidth || window.innerWidth || 1;
        const rel = clientX - rect.left;
        if (rel < w / 3)
            return -1;
        if (rel > w * 2 / 3)
            return 1;
        return 0;
    }
    function seekByDoubleTap(player, videoEl, direction) {
        const duration = player.duration || 0;
        if (duration <= 0)
            return;
        const cur = player.currentTime || 0;
        const target = Math.max(0, Math.min(duration - 0.5, cur + direction * DOUBLE_TAP_SEEK_STEP));
        player.currentTime = target; // 经 helper 的 currentTime 劫持 → 转发为 WebRTC 会话内 seek
        ;
        window.showGestureHint((direction > 0 ? '快进 ' : '快退 ') + DOUBLE_TAP_SEEK_STEP + 's');
    }
    // ===== 双指缩放与拖动（仅全屏时生效，跟手） =====
    function startPinch(e) {
        // 仅在全屏时启用，避免影响页面正常滚动
        const player = XgPlayerHelper.getPlayer();
        const isFs = player && (player.fullscreen || document.fullscreenElement);
        if (!isFs)
            return;
        isPinching = true;
        const t0 = e.touches[0];
        const t1 = e.touches[1];
        pinchStartDist = pinchDistance(t0, t1);
        pinchStartScale = fsScale;
        // 双指中点作为平移起点
        panStartX = (t0.clientX + t1.clientX) / 2;
        panStartY = (t0.clientY + t1.clientY) / 2;
        panStartTx = fsTx;
        panStartTy = fsTy;
        // 缩放原点设为双指初始中点（屏幕坐标），让缩放围绕这个点
        pinchOriginX = panStartX;
        pinchOriginY = panStartY;
    }
    function handlePinch(e) {
        if (!isPinching)
            return;
        const t0 = e.touches[0];
        const t1 = e.touches[1];
        const dist = pinchDistance(t0, t1);
        if (pinchStartDist <= 0)
            return;
        // 缩放
        const scale = pinchStartScale * (dist / pinchStartDist);
        fsScale = Math.max(1, Math.min(4, scale));
        // 双指中点变化作为平移量（跟手）
        const cx = (t0.clientX + t1.clientX) / 2;
        const cy = (t0.clientY + t1.clientY) / 2;
        fsTx = panStartTx + (cx - panStartX);
        fsTy = panStartTy + (cy - panStartY);
        applyFsTransform(pinchOriginX, pinchOriginY);
        ;
        window.showGestureHint(`缩放: ${fsScale.toFixed(1)}x  位置: ${Math.round(fsTx)},${Math.round(fsTy)}`);
    }
    function endPinch() {
        isPinching = false;
        isPanning = false;
        if (fsScale !== 1) {
            setTimeout(window.hideGestureHint, 500);
        }
    }
    function pinchDistance(t0, t1) {
        const dx = t0.clientX - t1.clientX;
        const dy = t0.clientY - t1.clientY;
        return Math.sqrt(dx * dx + dy * dy);
    }
    function applyFsTransform(originX, originY) {
        const video = document.querySelector('#xg-player video');
        if (!video)
            return;
        const rect = video.getBoundingClientRect();
        // 默认中心
        if (originX === undefined)
            originX = rect.left + rect.width / 2;
        if (originY === undefined)
            originY = rect.top + rect.height / 2;
        // 把屏幕坐标转换为相对于 video 元素的本地坐标
        const localX = originX - rect.left;
        const localY = originY - rect.top;
        const px = (localX / rect.width) * 100;
        const py = (localY / rect.height) * 100;
        video.style.transformOrigin = px + '% ' + py + '%';
        video.style.transform = `translate(${fsTx}px, ${fsTy}px) scale(${fsScale})`;
    }
    ;
    window.resetFsTransform = function () {
        fsScale = 1;
        fsTx = 0;
        fsTy = 0;
        const video = document.querySelector('#xg-player video');
        if (video) {
            video.style.transform = '';
            video.style.transformOrigin = '';
        }
    };
    // ===== 滤镜/音效菜单（覆盖 filter.js 默认实现，适配移动端 modal-overlay） =====
    // 切换滤镜标签页（覆盖 filter.js 默认实现，操作移动端 .mp-filter-pane）
    window.switchFilterTab = function (tabName) {
        document.querySelectorAll('.mp-filter-tab').forEach(function (btn) {
            btn.classList.toggle('active', btn.dataset.tab === tabName);
        });
        document.querySelectorAll('.mp-filter-pane').forEach(function (pane) {
            pane.classList.toggle('active', pane.id === 'tab-' + tabName);
        });
    };
    // 打开/关闭滤镜菜单
    window.toggleFilterMenu = function () {
        const modal = document.getElementById('filter-menu-modal');
        if (!modal)
            return;
        if (modal.classList.contains('show')) {
            closeFilterMenu();
            return;
        }
        // 同步 UI 到当前设置
        if (window.FilterModule) {
            const settings = FilterModule.getFilterSettings();
            if (settings && FilterModule.updateFilterUI)
                FilterModule.updateFilterUI(settings);
            if (FilterModule.renderPresetsList)
                FilterModule.renderPresetsList();
            // 初始化滑块事件（首次打开）
            if (!modal.dataset.inited) {
                if (FilterModule.initFilterModule)
                    FilterModule.initFilterModule();
                modal.dataset.inited = '1';
            }
        }
        modal.classList.add('show');
        const mask = document.getElementById('filter-popover-mask');
        if (mask)
            mask.classList.add('show');
        const btn = document.getElementById('tool-btn-filter');
        if (btn)
            btn.classList.add('active');
    };
    window.closeFilterMenu = function (e) {
        const modal = document.getElementById('filter-menu-modal');
        if (modal)
            modal.classList.remove('show');
        const mask = document.getElementById('filter-popover-mask');
        if (mask)
            mask.classList.remove('show');
        const btn = document.getElementById('tool-btn-filter');
        if (btn)
            btn.classList.remove('active');
    };
    // ===== 音效引擎初始化与菜单 =====
    function initAudioFX() {
        if (audioFX)
            return;
        if (!window.AudioFXEngine)
            return;
        audioFX = new AudioFXEngine({ storageKey: 'mobile_xg_audio_fx' });
        audioFX.init();
        audioFX.load();
    }
    // 懒接入：每次操作都尝试接入（与音乐播放器一致）
    // 关键修复：检测 video 元素变化（切换视频/画质时 xgplayer 会创建新 video 元素）
    function ensureAudioAttached() {
        if (!audioFX)
            initAudioFX();
        if (!audioFX) {
            console.warn('[视频音效] AudioFXEngine 未加载');
            return;
        }
        const player = XgPlayerHelper.getPlayer();
        if (!player) {
            console.warn('[视频音效] 播放器实例不存在');
            return;
        }
        let videoEl = null;
        try {
            videoEl = player.video || document.querySelector('#xg-player video');
        }
        catch (e) {
            console.warn('[视频音效] 获取 video 元素失败:', e);
        }
        if (!videoEl) {
            console.warn('[视频音效] video 元素不存在');
            return;
        }
        // 关键：检测 video 元素是否变化（切换视频/画质后 xgplayer 会创建新 video 元素）
        if (audioFXAttached && audioFX.attached && audioFX.mediaEl === videoEl)
            return;
        // 元素变化清理：用引擎自带 _detachSource 统一清理（含看护定时器/事件监听/节点图）
        try {
            if (audioFX.mediaEl && audioFX.mediaEl !== videoEl) {
                audioFXAttached = false;
                audioFX._detachSource();
            }
        }
        catch (e) { }
        if (audioFX.ctx && audioFX.ctx.state === 'suspended') {
            audioFX.ctx.resume().catch(function (err) {
                console.warn('[视频音效] AudioContext resume 失败:', err);
            });
        }
        const getter = function () {
            try {
                return player.volume || 1;
            }
            catch (e) {
                return 1;
            }
        };
        const attachResult = audioFX.attach(videoEl, getter, function (success) {
            audioFXAttached = success;
            if (success) {
                console.log('[视频音效] 接入成功');
                const canvas = document.getElementById('fx-visualizer');
                if (canvas && audioFX.bindVisualizer)
                    audioFX.bindVisualizer(canvas);
                try {
                    audioFX.update();
                }
                catch (e) { }
            }
            else {
                console.warn('[视频音效] 接入失败，下次操作时重试');
            }
        });
        if (attachResult === true) {
            audioFXAttached = true;
        }
    }
    window.toggleAudioMenu = function () {
        const modal = document.getElementById('vfx-modal');
        if (!modal)
            return;
        if (modal.style.display === 'flex') {
            closeAudioMenu();
            return;
        }
        modal.style.display = 'flex';
        ensureAudioAttached();
        buildMobileFxUI();
    };
    window.closeAudioMenu = function () {
        const modal = document.getElementById('vfx-modal');
        if (modal)
            modal.style.display = 'none';
    };
    function buildMobileFxUI() {
        if (!audioFX)
            return;
        const geqEl = document.getElementById('fx-geq');
        if (!geqEl)
            return;
        // 同步主滑块当前值
        const effects = audioFX.effects || {};
        const sliderKeys = ['bass', 'vocal', 'treble', 'balance'];
        sliderKeys.forEach(function (key) {
            const slider = document.getElementById('fx-' + key);
            const valEl = document.getElementById('fx-' + key + '-val');
            const v = effects[key] !== undefined ? effects[key] : 0;
            if (slider)
                slider.value = v;
            if (valEl)
                valEl.textContent = key === 'balance' ? v : v + '%';
        });
        // 同步混响湿度
        const wetPct = Math.round((audioFX.wetGain || 0) * 100);
        const wetSlider = document.getElementById('fx-wet');
        const wetVal = document.getElementById('fx-wet-val');
        if (wetSlider)
            wetSlider.value = wetPct;
        if (wetVal)
            wetVal.textContent = wetPct + '%';
        // 构建十段 GEQ
        const freqs = AudioFXEngine.GEQ_BANDS;
        let html = '';
        for (var i = 0; i < freqs.length; i++) {
            var f = freqs[i];
            var label = f >= 1000 ? (f / 1000) + 'k' : f;
            var v = audioFX.geq[i] || 0;
            html += '<div style="text-align:center;">';
            html += '<div style="font-size:9px;color:var(--accent);margin-bottom:2px;" id="fx-geq-' + i + '-val">' + (v > 0 ? '+' : '') + v.toFixed(1) + '</div>';
            html += '<input type="range" min="-12" max="12" value="' + v + '" step="0.5" oninput="updateFxGEQ(' + i + ', this.value)" style="width:100%;height:50px;writing-mode:vertical-lr;direction:rtl;accent-color:var(--accent);">';
            html += '<div style="font-size:9px;color:var(--text3);margin-top:2px;">' + label + '</div>';
            html += '</div>';
        }
        geqEl.innerHTML = html;
        const canvas = document.getElementById('fx-visualizer');
        if (canvas && audioFX.bindVisualizer) {
            audioFX.bindVisualizer(canvas);
        }
    }
    window.applyAudioPreset = function (name) {
        ensureAudioAttached();
        if (audioFX && audioFX.applyPreset) {
            audioFX.applyPreset(name);
            buildMobileFxUI();
        }
    };
    window.updateFxParam = function (key, value) {
        ensureAudioAttached();
        if (audioFX && audioFX.setEffect) {
            audioFX.setEffect(key, parseFloat(value));
            const valEl = document.getElementById('fx-' + key + '-val');
            if (valEl) {
                if (key === 'balance')
                    valEl.textContent = value;
                else
                    valEl.textContent = value + '%';
            }
        }
    };
    window.updateFxGEQ = function (idx, value) {
        ensureAudioAttached();
        if (audioFX && audioFX.setGEQBand) {
            audioFX.setGEQBand(idx, parseFloat(value));
            const valEl = document.getElementById('fx-geq-' + idx + '-val');
            if (valEl) {
                const v = parseFloat(value);
                valEl.textContent = (v > 0 ? '+' : '') + v.toFixed(1);
            }
        }
    };
    window.setFxReverb = function (preset, wet) {
        ensureAudioAttached();
        if (audioFX && audioFX.setReverb) {
            audioFX.setReverb(preset, wet);
            const wetSlider = document.getElementById('fx-wet');
            const wetVal = document.getElementById('fx-wet-val');
            const pct = Math.round(wet * 100);
            if (wetSlider)
                wetSlider.value = pct;
            if (wetVal)
                wetVal.textContent = pct + '%';
        }
    };
    window.updateFxWet = function (value) {
        ensureAudioAttached();
        if (audioFX && audioFX.setReverb) {
            const wet = parseInt(value) / 100;
            audioFX.setReverb(audioFX.reverbPreset || 'none', wet);
            const valEl = document.getElementById('fx-wet-val');
            if (valEl)
                valEl.textContent = value + '%';
        }
    };
    window.resetAudioFx = function () {
        ensureAudioAttached();
        if (audioFX) {
            audioFX.applyPreset('none');
            audioFX.setGEQ([0, 0, 0, 0, 0, 0, 0, 0, 0, 0]);
            buildMobileFxUI();
        }
    };
    window.toggleFxBypass = function () {
        ensureAudioAttached();
        if (audioFX && audioFX.toggleBypass) {
            const bypassed = audioFX.toggleBypass();
            const btn = document.getElementById('fx-bypass-btn');
            if (btn) {
                btn.textContent = bypassed ? '恢复' : 'A/B 对比';
                btn.style.background = bypassed ? 'var(--accent)' : '';
                btn.style.color = bypassed ? '#fff' : '';
                btn.style.borderColor = bypassed ? 'var(--accent)' : '';
            }
        }
    };
    // 启动引导逻辑已迁移至 init.js（统一处理两种播放器页面的初始化）
    // ===== 外部源选集切换（最小重播：只重建播放器与书签，不重跑整页取数，避免重复 setInterval/手势绑定）=====
    async function reloadSourcePlayer(newRef, title) {
        if (!newRef)
            return;
        currentVideoPath = newRef;
        if (title)
            currentVideoName = title;
        var elName = document.getElementById('player-name');
        if (elName)
            elName.textContent = currentVideoName;
        var elTitle = document.getElementById('video-title');
        if (elTitle)
            elTitle.textContent = currentVideoName;
        try {
            XgPlayerHelper.destroyPlayer();
        }
        catch (e) { }
        var options = {
            videoName: currentVideoName, startTime: 0,
            enableHistory: true, autoplay: true, ignores: ['cssFullscreen'],
            onEnded: function () {
                try {
                    if (typeof showToast === 'function')
                        showToast('播放结束');
                }
                catch (e) { }
                try {
                    handleVideoEnded();
                }
                catch (e) { }
            }
        };
        var player = await XgPlayerHelper.initPlayer('xg-player', currentVideoPath, options);
        if (!player)
            return;
        var container = document.getElementById('xg-player');
        if (container) {
            var ld = container.querySelector('.player-loading');
            if (ld)
                ld.remove();
        }
        XgPlayerHelper.setBookmarkRenderer(updateBookmarkActiveState);
        try {
            await XgPlayerHelper.loadBookmarks(currentVideoPath);
            videoBookmarks = XgPlayerHelper.getBookmarks();
            renderBookmarkList();
            ;
            window.renderBookmarkMarkers();
        }
        catch (e) { }
        ;
        window.adjustVerticalLayout();
    }
    // ===== 外部源选集栏挂载（由 init.js 在 currentVideoPath 设好之后调用）=====
    ;
    window.mountSourceEpisodes = function () {
        if (!window.SourceEpisodes)
            return;
        var barEl = document.getElementById('src-ep-bar');
        if (!barEl)
            return;
        var bar = SourceEpisodes.create();
        bar.mount({
            ref: currentVideoPath || '',
            barEl: barEl,
            popupEl: document.getElementById('src-ep-popup'),
            openBtn: document.getElementById('src-ep-expand'),
            mobile: true,
            onSelect: function (vid, title) {
                var p = SourceEpisodes.parseRef(currentVideoPath || '');
                reloadSourcePlayer('src://' + p.pluginId + '/' + p.itemId + '#' + vid, title);
            }
        });
    };
})();
