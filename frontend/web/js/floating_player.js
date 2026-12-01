/* === 资源版本（P3 资产版本机制）：继承本脚本自身的 ?v= ===
 * 模板用 {{ asset('/js/floating_player.js') }} 注入该值，其内容哈希已涵盖本 loader 及其全部依赖
 * （见 backend/core/base/assets.py 的 BUNDLES），故动态注入的子资源直接复用它即可，
 * 无需再手写版本串，也不会出现"loader 换版但子资源没换"的缓存不一致。 */
var __AV = (function () {
    var FB = '20260728';
    try {
        var el = document.currentScript;
        if (!el && document.scripts) {
            var ss = document.scripts, i;
            for (i = ss.length - 1; i >= 0; i--) {
                if (ss[i].src && ss[i].src.indexOf('/js/floating_player.js') >= 0) { el = ss[i]; break; }
            }
        }
        var v = el && new URL(el.src, location.href).searchParams.get('v');
        return v || FB;
    } catch (e) { return FB; }
})();

(function (global) {
    'use strict';

    var STORAGE_KEY = 'floating_player_state';
    var container = null;
    var videoEl = null;
    var controlsEl = null;
    var progressBar = null;
    var progressPlayed = null;
    var progressBuffered = null;
    var progressThumb = null;
    var timeInfoEl = null;
    var centerPlayBtn = null;
    var isShowing = false;
    var isDragging = false;
    var dragStartY = 0;
    var dragStartTop = 0;
    var currentState = null;
    var controlsTimer = null;
    var isProgressDragging = false;
    var isSeekingByDrag = false;

    // 音效引擎实例（懒加载）
    var fpAudioFX = null;
    var fpAudioAttached = false;
    // 字幕样式注入标记
    var fpSubtitleStyleInjected = false;
    // 当前字幕标签
    var fpCurrentSubtitleLabel = '';

    // 播放队列自动隐藏定时器
    var queueAutoHideTimer = null;
    var QUEUE_AUTO_HIDE_DELAY = 6000;

    var SNAP_THRESHOLD = 60;
    var SNAP_DURATION = 280;
    var CONTROLS_HIDE_DELAY = 3000;

    function FloatingPlayer() {}

    FloatingPlayer.saveState = function (state) {
        try { localStorage.setItem(STORAGE_KEY, JSON.stringify(state)); } catch (e) {}
    };

    FloatingPlayer.getState = function () {
        try {
            var s = localStorage.getItem(STORAGE_KEY);
            return s ? JSON.parse(s) : null;
        } catch (e) { return null; }
    };

    FloatingPlayer.clearState = function () {
        try { localStorage.removeItem(STORAGE_KEY); } catch (e) {}
    };

    FloatingPlayer.hasActive = function () {
        var s = FloatingPlayer.getState();
        return s && s.active === true && s.videoPath;
    };

    function createContainer() {
        if (container) return container;

        container = document.createElement('div');
        container.id = 'floating-player';
        container.className = 'fp-hidden';

        // 拖动条
        var bar = document.createElement('div');
        bar.className = 'fp-drag-bar';
        var barLine = document.createElement('div');
        barLine.className = 'fp-drag-line';
        bar.appendChild(barLine);

        // 视频区域
        var videoWrap = document.createElement('div');
        videoWrap.className = 'fp-video-wrap';

        videoEl = document.createElement('video');
        videoEl.className = 'fp-video';
        videoEl.setAttribute('playsinline', '');
        videoEl.setAttribute('webkit-playsinline', '');
        videoEl.setAttribute('x5-playsinline', '');
        videoEl.controls = false;
        videoWrap.appendChild(videoEl);

        // 控件层
        controlsEl = document.createElement('div');
        controlsEl.className = 'fp-controls';

        // 顶部渐变
        var topGrad = document.createElement('div');
        topGrad.className = 'fp-top-gradient';
        controlsEl.appendChild(topGrad);

        // 左侧工具按钮
        var leftTools = document.createElement('div');
        leftTools.className = 'fp-left-tools';
        leftTools.appendChild(createToolBtn('subtitle', '字幕', '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="6" width="18" height="14" rx="2"/><path d="M7 13h4M13 13h4M7 16h2M11 16h6"/></svg>', openSubtitlePanel));
        leftTools.appendChild(createToolBtn('filter', '滤镜', '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="13.5" cy="6.5" r=".5" fill="currentColor"/><circle cx="17.5" cy="10.5" r=".5" fill="currentColor"/><circle cx="8.5" cy="7.5" r=".5" fill="currentColor"/><circle cx="6.5" cy="12.5" r=".5" fill="currentColor"/><path d="M12 2C6.5 2 2 6.5 2 12s4.5 10 10 10c.926 0 1.648-.746 1.648-1.688 0-.437-.18-.835-.437-1.125-.29-.289-.438-.652-.438-1.125a1.64 1.64 0 0 1 1.668-1.668h1.996c3.051 0 5.555-2.503 5.555-5.554C21.965 6.012 17.461 2 12 2z"/></svg>', openFilterPanel));
        leftTools.appendChild(createToolBtn('audio', '音效', '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polygon points="11 5 6 9 2 9 2 15 6 15 11 19 11 5"/><path d="M19.07 4.93a10 10 0 0 1 0 14.14"/><path d="M15.54 8.46a5 5 0 0 1 0 7.07"/></svg>', openAudioPanel));
        leftTools.appendChild(createToolBtn('queue', '播放队列', '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><line x1="8" y1="6" x2="21" y2="6"/><line x1="8" y1="12" x2="21" y2="12"/><line x1="8" y1="18" x2="21" y2="18"/><line x1="3" y1="6" x2="3.01" y2="6"/><line x1="3" y1="12" x2="3.01" y2="12"/><line x1="3" y1="18" x2="3.01" y2="18"/></svg>', openQueuePanel));
        controlsEl.appendChild(leftTools);

        // 右上角关闭按钮
        var closeBtn = document.createElement('button');
        closeBtn.className = 'fp-close-btn';
        closeBtn.title = '关闭浮窗';
        closeBtn.innerHTML = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><line x1="18" y1="6" x2="6" y2="18"/><line x1="6" y1="6" x2="18" y2="18"/></svg>';
        closeBtn.addEventListener('click', function (e) {
            e.stopPropagation();
            FloatingPlayer.close();
        });
        controlsEl.appendChild(closeBtn);

        // 中央播放按钮
        centerPlayBtn = document.createElement('button');
        centerPlayBtn.className = 'fp-center-play';
        centerPlayBtn.innerHTML = '<img src="/icons/ic_play.svg" alt="" class="icon-lg">';
        centerPlayBtn.addEventListener('click', function (e) {
            e.stopPropagation();
            togglePlay();
            showControls();
        });
        controlsEl.appendChild(centerPlayBtn);

        // 底部区域（进度条 + 标题 + 返回按钮）
        var bottomArea = document.createElement('div');
        bottomArea.className = 'fp-bottom-area';

        progressBar = document.createElement('div');
        progressBar.className = 'fp-progress-bar';
        progressBuffered = document.createElement('div');
        progressBuffered.className = 'fp-progress-buffered';
        progressPlayed = document.createElement('div');
        progressPlayed.className = 'fp-progress-played';
        progressThumb = document.createElement('div');
        progressThumb.className = 'fp-progress-thumb';
        progressBar.appendChild(progressBuffered);
        progressBar.appendChild(progressPlayed);
        progressBar.appendChild(progressThumb);
        progressBar.addEventListener('touchstart', handleProgressTouchStart, { passive: false });
        progressBar.addEventListener('touchmove', handleProgressTouchMove, { passive: false });
        progressBar.addEventListener('touchend', handleProgressTouchEnd);
        progressBar.addEventListener('click', handleProgressClick);
        bottomArea.appendChild(progressBar);

        var titleBar = document.createElement('div');
        titleBar.className = 'fp-title-bar';
        var titleText = document.createElement('span');
        titleText.className = 'fp-title';
        titleText.id = 'fp-title';
        titleText.textContent = '';
        timeInfoEl = document.createElement('div');
        timeInfoEl.className = 'fp-time-info';
        timeInfoEl.textContent = '00:00 / 00:00';
        titleBar.appendChild(titleText);
        titleBar.appendChild(timeInfoEl);
        bottomArea.appendChild(titleBar);
        controlsEl.appendChild(bottomArea);

        // 右下角返回播放器按钮
        var expandBtn = document.createElement('button');
        expandBtn.className = 'fp-expand-btn';
        expandBtn.innerHTML = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M15 3h6v6M9 21H3v-6M21 3l-7 7M3 21l7-7"/></svg>';
        expandBtn.addEventListener('click', function (e) {
            e.stopPropagation();
            FloatingPlayer.expand();
        });
        controlsEl.appendChild(expandBtn);

        videoWrap.appendChild(controlsEl);
        container.appendChild(bar);
        container.appendChild(videoWrap);

        // 拖动事件（顶部横条）
        container.addEventListener('touchstart', handleDragStart, { passive: false });
        container.addEventListener('touchmove', handleDragMove, { passive: false });
        container.addEventListener('touchend', handleDragEnd);

        // 视频点击：只切换控件显隐，不返回播放器
        videoWrap.addEventListener('click', function (e) {
            if (e.target === videoEl || e.target === controlsEl || e.target.classList.contains('fp-top-gradient') || e.target.classList.contains('fp-bottom-area')) {
                toggleControls();
            }
        });

        // 视频事件
        videoEl.addEventListener('play', updatePlayBtn);
        videoEl.addEventListener('pause', updatePlayBtn);
        videoEl.addEventListener('timeupdate', updateProgress);
        videoEl.addEventListener('progress', updateBuffered);
        videoEl.addEventListener('loadedmetadata', updateProgress);

        document.body.appendChild(container);
        return container;
    }

    function createToolBtn(id, title, svgHtml, onClick) {
        var btn = document.createElement('button');
        btn.className = 'fp-tool-btn';
        btn.id = 'fp-tool-' + id;
        btn.title = title;
        btn.innerHTML = svgHtml;
        btn.addEventListener('click', function (e) {
            e.stopPropagation();
            onClick();
            showControls();
        });
        return btn;
    }

    // ===== 拖动移动悬浮窗 =====
    function handleDragStart(e) {
        var bar = container.querySelector('.fp-drag-bar');
        if (!bar.contains(e.target)) return;
        e.preventDefault();
        isDragging = true;
        dragStartY = e.touches[0].clientY;
        var rect = container.getBoundingClientRect();
        dragStartTop = rect.top;
        container.style.bottom = 'auto';
        container.style.top = dragStartTop + 'px';
        container.style.transition = 'none';
    }

    function handleDragMove(e) {
        if (!isDragging) return;
        e.preventDefault();
        var deltaY = e.touches[0].clientY - dragStartY;
        var newTop = dragStartTop + deltaY;
        var maxTop = window.innerHeight - container.offsetHeight;
        newTop = Math.max(0, Math.min(maxTop, newTop));
        container.style.top = newTop + 'px';
    }

    function handleDragEnd() {
        if (!isDragging) return;
        isDragging = false;
        container.style.transition = 'top ' + SNAP_DURATION + 'ms ease, bottom ' + SNAP_DURATION + 'ms ease';
        var rect = container.getBoundingClientRect();
        var currentTop = rect.top;
        var currentBottom = window.innerHeight - rect.bottom;

        if (currentTop <= SNAP_THRESHOLD) {
            container.style.top = '0px';
        } else if (currentBottom <= SNAP_THRESHOLD) {
            container.style.top = 'auto';
            container.style.bottom = '0px';
        }
        setTimeout(function () {
            if (container) container.style.transition = '';
        }, SNAP_DURATION + 20);
    }

    // ===== 控件自动隐藏 =====
    function showControls() {
        if (!controlsEl) return;
        controlsEl.classList.remove('fp-controls-hidden');
        clearTimeout(controlsTimer);
        controlsTimer = setTimeout(hideControls, CONTROLS_HIDE_DELAY);
    }

    function hideControls() {
        if (!controlsEl) return;
        if (videoEl && !videoEl.paused) {
            controlsEl.classList.add('fp-controls-hidden');
        }
    }

    function toggleControls() {
        if (!controlsEl) return;
        if (controlsEl.classList.contains('fp-controls-hidden')) {
            showControls();
        } else {
            if (videoEl && !videoEl.paused) {
                controlsEl.classList.add('fp-controls-hidden');
                clearTimeout(controlsTimer);
            } else {
                showControls();
            }
        }
    }

    // ===== 进度条拖动 =====
    function handleProgressTouchStart(e) {
        if (!videoEl || !videoEl.duration) return;
        e.preventDefault();
        e.stopPropagation();
        isProgressDragging = true;
        progressBar.classList.add('fp-dragging');
        var touch = e.touches[0];
        seekToTouch(touch);
    }

    function handleProgressTouchMove(e) {
        if (!isProgressDragging) return;
        e.preventDefault();
        e.stopPropagation();
        var touch = e.touches[0];
        seekToTouch(touch);
    }

    function handleProgressTouchEnd(e) {
        if (!isProgressDragging) return;
        isProgressDragging = false;
        progressBar.classList.remove('fp-dragging');
        showControls();
    }

    function handleProgressClick(e) {
        if (!videoEl || !videoEl.duration) return;
        if (isSeekingByDrag) { isSeekingByDrag = false; return; }
        e.stopPropagation();
        var rect = progressBar.getBoundingClientRect();
        var ratio = (e.clientX - rect.left) / rect.width;
        ratio = Math.max(0, Math.min(1, ratio));
        videoEl.currentTime = ratio * videoEl.duration;
        showControls();
    }

    function seekToTouch(touch) {
        var rect = progressBar.getBoundingClientRect();
        var ratio = (touch.clientX - rect.left) / rect.width;
        ratio = Math.max(0, Math.min(1, ratio));
        videoEl.currentTime = ratio * videoEl.duration;
        isSeekingByDrag = true;
    }

    function updateProgress() {
        if (!videoEl || !progressBar) return;
        var duration = videoEl.duration || 0;
        var current = videoEl.currentTime || 0;
        var ratio = duration > 0 ? (current / duration) : 0;
        progressPlayed.style.width = (ratio * 100) + '%';
        progressThumb.style.left = (ratio * 100) + '%';
        if (timeInfoEl) {
            timeInfoEl.textContent = formatTime(current) + ' / ' + formatTime(duration);
        }
        // 同步状态到 localStorage
        if (currentState && !isProgressDragging) {
            currentState.currentTime = current;
            currentState.playing = !videoEl.paused;
            FloatingPlayer.saveState(currentState);
        }
    }

    function updateBuffered() {
        if (!videoEl || !progressBuffered) return;
        var duration = videoEl.duration;
        if (!duration || !videoEl.buffered || videoEl.buffered.length === 0) return;
        var bufferedEnd = videoEl.buffered.end(videoEl.buffered.length - 1);
        var ratio = bufferedEnd / duration;
        progressBuffered.style.width = (ratio * 100) + '%';
    }

    function formatTime(sec) {
        if (!sec || isNaN(sec)) return '00:00';
        var m = Math.floor(sec / 60);
        var s = Math.floor(sec % 60);
        return (m < 10 ? '0' : '') + m + ':' + (s < 10 ? '0' : '') + s;
    }

    // ===== 播放控制 =====
    function togglePlay() {
        if (!videoEl) return;
        if (videoEl.paused) {
            videoEl.play().catch(function () {});
        } else {
            videoEl.pause();
        }
    }

    function updatePlayBtn() {
        if (!centerPlayBtn || !videoEl) return;
        centerPlayBtn.innerHTML = videoEl.paused ? '<img src="/icons/ic_play.svg" alt="" class="icon-lg">' : '<img src="/icons/ic_pause.svg" alt="" class="icon-lg">';
        if (videoEl.paused) {
            showControls();
        } else {
            clearTimeout(controlsTimer);
            controlsTimer = setTimeout(hideControls, CONTROLS_HIDE_DELAY);
        }
    }

    // ===== 显示/隐藏 =====
    FloatingPlayer.show = function (state) {
        currentState = state || FloatingPlayer.getState();
        if (!currentState || !currentState.videoPath) return;

        createContainer();

        var titleEl = document.getElementById('fp-title');
        if (titleEl && currentState.videoName) {
            titleEl.textContent = currentState.videoName;
        }

        if (videoEl.src !== currentState.url) {
            videoEl.src = currentState.url;
            videoEl.currentTime = currentState.currentTime || 0;
        }

        container.style.top = 'auto';
        container.style.bottom = '0px';
        container.classList.remove('fp-hidden');
        container.classList.add('fp-visible');
        isShowing = true;

        if (currentState.playing) {
            videoEl.play().catch(function () {});
        }

        updatePlayBtn();
        showControls();
        document.body.classList.add('has-floating-player');

        // 按需加载滤镜和音效模块（非播放器页面未全局加载）
        loadDepsIfNeeded();
        // 注入字幕样式（兼容浮窗 video 元素）
        injectSubtitleStyleForFloat();
    };

    FloatingPlayer.hide = function () {
        if (!container) return;
        container.classList.remove('fp-visible');
        container.classList.add('fp-hidden');
        isShowing = false;
        document.body.classList.remove('has-floating-player');
        if (videoEl) videoEl.pause();
        clearTimeout(controlsTimer);
    };

    FloatingPlayer.close = function () {
        FloatingPlayer.hide();
        FloatingPlayer.clearState();
        currentState = null;
    };

    FloatingPlayer.expand = function () {
        if (!currentState || !currentState.videoPath) return;
        if (videoEl) {
            currentState.currentTime = videoEl.currentTime;
            currentState.playing = !videoEl.paused;
            FloatingPlayer.saveState(currentState);
        }
        location.href = '/player?video=' + encodeURIComponent(currentState.videoPath) + '&device=mobile&floating=1';
    };

    FloatingPlayer.init = function () {
        // 播放器页面不显示浮窗（避免覆盖播放器界面）
        // 移动端播放器通过 URL 参数 floating=1 由 restoreFromFloating 处理状态恢复
        var path = window.location.pathname;
        if (path.indexOf('/player') === 0) {
            // 播放器页面：清除残留的浮窗状态，避免在其他页面误显示
            if (FloatingPlayer.hasActive()) {
                var params = new URLSearchParams(window.location.search);
                // 仅当不是从浮窗返回的场景（floating=1）时才清除
                // floating=1 由 player_mobile_xg.html 的 restoreFromFloating 处理
                if (params.get('floating') !== '1') {
                    FloatingPlayer.clearState();
                }
            }
            return;
        }
        if (FloatingPlayer.hasActive()) {
            setTimeout(function () { FloatingPlayer.show(); }, 300);
        }
    };

    FloatingPlayer.enterFloatingMode = function (playerState) {
        FloatingPlayer.saveState(playerState);
        if (history.length > 1) {
            history.back();
        } else {
            location.href = '/video?device=mobile';
        }
    };

    FloatingPlayer.restoreToPlayer = function () {
        var state = FloatingPlayer.getState();
        FloatingPlayer.clearState();
        return state;
    };

    // ===== 字幕功能 =====
    function injectSubtitleStyleForFloat() {
        if (fpSubtitleStyleInjected) return;
        fpSubtitleStyleInjected = true;
        // 在字幕样式表末尾追加浮窗 video 的选择器
        var styleEl = document.getElementById('xg-subtitle-style-el');
        if (!styleEl) return;
        // 已有样式通过 #xg-player video::cue 和 .xgplayer video::cue 控制
        // 追加 #floating-player video::cue
        var css = styleEl.textContent;
        if (css.indexOf('#floating-player') === -1) {
            // 简单追加浮窗选择器到每个规则
            var extra = css.replace(/#xg-player video/g, '#xg-player video, #floating-player video');
            styleEl.textContent = css + '\n' + extra.replace(/#xg-player video::cue/g, '#floating-player video::cue');
        }
    }

    function openSubtitlePanel() {
        if (!currentState || !currentState.videoPath) return;
        showPanel('字幕', '<div class="fp-empty-hint">加载中...</div>');
        fetch('/api/video/subtitle/status', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ video_path: currentState.videoPath })
        }).then(function (r) { return r.json(); }).then(function (data) {
            renderSubtitleList(data);
        }).catch(function () {
            showPanel('字幕', '<div class="fp-empty-hint">加载失败</div>');
        });
    }

    function renderSubtitleList(data) {
        var subs = data.subtitles || data.available || [];
        var html = '';
        if (subs.length === 0) {
            html = '<div class="fp-empty-hint">暂无可用字幕</div>';
        } else {
            html += '<div class="fp-list-item" data-url="" data-label="关闭字幕"><span>关闭字幕</span>';
            if (!fpCurrentSubtitleLabel) html += '<span class="fp-list-item-check"><img src="/icons/ic_check.svg" alt="" class="icon-sm"></span>';
            html += '</div>';
            subs.forEach(function (s) {
                var isActive = (s.label === fpCurrentSubtitleLabel);
                html += '<div class="fp-list-item' + (isActive ? ' active' : '') + '" data-url="' + (s.url || '') + '" data-label="' + escapeAttr(s.label || s.filename || '') + '">';
                html += '<span>' + escapeHtml(s.label || s.filename || '字幕') + '</span>';
                if (isActive) html += '<span class="fp-list-item-check"><img src="/icons/ic_check.svg" alt="" class="icon-sm"></span>';
                html += '</div>';
            });
        }
        showPanel('字幕', html);
        var body = document.querySelector('.fp-panel-body');
        if (body) {
            body.querySelectorAll('.fp-list-item').forEach(function (item) {
                item.addEventListener('click', function () {
                    var url = this.getAttribute('data-url');
                    var label = this.getAttribute('data-label');
                    if (url) {
                        loadSubtitle(url, label);
                    } else {
                        disableSubtitle();
                    }
                    closePanel();
                });
            });
        }
    }

    function loadSubtitle(url, label) {
        if (!videoEl) return;
        videoEl.querySelectorAll('track[data-custom="1"]').forEach(function (t) {
            t.mode = 'disabled';
            t.remove();
        });
        var track = document.createElement('track');
        track.kind = 'subtitles';
        track.label = label;
        track.srclang = 'zh';
        track.src = url;
        track.default = true;
        track.setAttribute('data-custom', '1');
        track.mode = 'showing';
        videoEl.appendChild(track);
        fpCurrentSubtitleLabel = label;
        // 某些浏览器需要手动设置 mode
        setTimeout(function () {
            if (track.track) track.track.mode = 'showing';
        }, 100);
    }

    function disableSubtitle() {
        if (!videoEl) return;
        videoEl.querySelectorAll('track[data-custom="1"]').forEach(function (t) {
            t.mode = 'disabled';
            t.remove();
        });
        fpCurrentSubtitleLabel = '';
    }

    // ===== 滤镜功能 =====
    function openFilterPanel() {
        var presets = [];
        if (global.FilterModule && typeof FilterModule.getAllPresets === 'function') {
            presets = FilterModule.getAllPresets() || [];
        }
        // 优先使用共享的「分组折叠 + 搜索」预设浏览器组件
        if (window.FilterPresetExplorer) {
            showPanel('滤镜', window.FilterPresetExplorer.buildHtml(presets, { showOff: true }));
            var body = document.querySelector('.fp-panel-body');
            if (body) {
                window.FilterPresetExplorer.wire(body, function (id) {
                    applyFilterPreset(id);
                    closePanel();
                });
            }
            return;
        }
        // 降级：无组件时平铺列表
        var html = '';
        html += '<div class="fp-list-item" data-preset="off"><span>关闭滤镜</span></div>';
        presets.forEach(function (p) {
            html += '<div class="fp-list-item" data-preset="' + escapeAttr(p.id || p.name || '') + '">';
            html += '<span>' + escapeHtml(p.name || p.id || '预设') + '</span>';
            html += '</div>';
        });
        showPanel('滤镜', html);
        var body2 = document.querySelector('.fp-panel-body');
        if (body2) {
            body2.querySelectorAll('.fp-list-item').forEach(function (item) {
                item.addEventListener('click', function () {
                    var preset = this.getAttribute('data-preset');
                    applyFilterPreset(preset);
                    closePanel();
                });
            });
        }
    }

    function applyFilterPreset(presetId) {
        if (!global.FilterModule) return;
        if (presetId === 'off') {
            var off = FilterModule.getFilterSettings();
            off.enabled = false;
            FilterModule.saveFilterSettings(off);
            FilterModule.applyFilter(off);
            return;
        }
        // 确保 video 元素就绪后再应用
        FilterModule.applyPreset(presetId);
        // 延迟触发 enableFilter，确保 WebGL 绑定到浮窗 video
        setTimeout(function () {
            var settings = FilterModule.getFilterSettings();
            if (settings.enabled) {
                FilterModule.applyFilter(settings);
            }
        }, 200);
    }

    // ===== 播放队列功能 =====

    // 全量分页拉取所有视频（API 单页上限 200）
    function fetchAllVideos() {
        var all = [];
        var page = 1;
        var perPage = 200;
        function fetchPage() {
            return fetch('/api/video/list?sort_by=name&sort_order=asc&page=' + page + '&per_page=' + perPage, {
                method: 'GET',
                headers: { 'Content-Type': 'application/json' }
            }).then(function (r) { return r.json(); }).then(function (data) {
                var list = (data && data.videos) || [];
                all = all.concat(list);
                // 不足一页或已拉取超过 2000 个（安全上限）则停止
                if (list.length < perPage || all.length >= 2000) {
                    return all;
                }
                page++;
                return fetchPage();
            });
        }
        return fetchPage();
    }

    function openQueuePanel() {
        showPanel('播放队列', '<div class="fp-empty-hint">加载中...</div>');
        // 优先使用已保存的队列数据
        if (currentState && currentState.queue && currentState.queue.length) {
            renderQueuePanel(currentState.queue, currentState.queueIndex || 0);
            return;
        }
        // 队列数据缺失时全量拉取视频列表
        fetchAllVideos().then(function (list) {
            if (!list || !list.length) {
                showPanel('播放队列', '<div class="fp-empty-hint">队列为空</div>');
                return;
            }
            var queue = list.map(function (v) {
                return { path: v.path, name: v.title || v.name || v.path };
            });
            var curIdx = -1;
            if (currentState && currentState.videoPath) {
                for (var i = 0; i < queue.length; i++) {
                    if (queue[i].path === currentState.videoPath) { curIdx = i; break; }
                }
            }
            if (currentState) {
                currentState.queue = queue;
                currentState.queueIndex = curIdx >= 0 ? curIdx : 0;
                FloatingPlayer.saveState(currentState);
            }
            renderQueuePanel(queue, currentState ? currentState.queueIndex : 0);
        }).catch(function () {
            showPanel('播放队列', '<div class="fp-empty-hint">加载失败，请重试</div>');
        });
    }

    function renderQueuePanel(queue, currentIndex) {
        if (!queue || !queue.length) {
            showPanel('播放队列', '<div class="fp-empty-hint">队列为空</div>');
            return;
        }
        var html = '';
        html += '<div class="fp-queue-meta">共 ' + queue.length + ' 个视频' +
            (currentIndex >= 0 ? '，当前第 ' + (currentIndex + 1) + ' 个' : '') + '</div>';
        html += '<ul class="fp-queue-list">';
        queue.forEach(function (item, idx) {
            var isActive = (idx === currentIndex);
            html += '<li class="fp-queue-item' + (isActive ? ' active' : '') + '" data-index="' + idx + '">';
            html += '<span class="fp-queue-index">' + (idx + 1) + '</span>';
            html += '<span class="fp-queue-title">' + escapeHtml(item.name || item.path || '') + '</span>';
            if (isActive) {
                html += '<span class="fp-queue-playing"><img src="/icons/ic_play.svg" alt="" class="icon-sm"></span>';
            }
            html += '</li>';
        });
        html += '</ul>';
        html += '<div class="fp-queue-hint">点击列表项切换视频，面板无操作 ' + (QUEUE_AUTO_HIDE_DELAY / 1000) + ' 秒后自动隐藏</div>';
        showPanel('播放队列', html, 'fp-queue-panel');
        bindQueueItemClicks(queue);
        startQueueAutoHide();
    }

    function bindQueueItemClicks(queue) {
        var body = document.querySelector('.fp-panel-body');
        if (!body) return;
        body.querySelectorAll('.fp-queue-item').forEach(function (item) {
            item.addEventListener('click', function () {
                var idx = parseInt(this.getAttribute('data-index'), 10);
                if (isNaN(idx) || idx < 0 || idx >= queue.length) return;
                switchQueueItem(idx);
            });
        });
        // 用户交互时重置自动隐藏计时
        body.addEventListener('touchstart', resetQueueAutoHide, { passive: true });
        body.addEventListener('click', resetQueueAutoHide);
    }

    function switchQueueItem(idx) {
        if (!currentState || !currentState.queue || !currentState.queue[idx]) return;
        var item = currentState.queue[idx];
        var wasPlaying = videoEl && !videoEl.paused;
        // 构造新的播放 URL（与 player_mobile_xg.html 保持一致：直接走 raw 流）
        var newUrl = '/api/video/raw?path=' + encodeURIComponent(item.path);
        currentState.videoPath = item.path;
        currentState.videoName = item.name || item.path.split('/').pop() || '';
        currentState.url = newUrl;
        currentState.currentTime = 0;
        currentState.queueIndex = idx;
        FloatingPlayer.saveState(currentState);

        if (videoEl) {
            videoEl.src = newUrl;
            videoEl.currentTime = 0;
            if (wasPlaying || currentState.playing) {
                videoEl.play().catch(function () {});
            }
        }
        var titleEl = document.getElementById('fp-title');
        if (titleEl) titleEl.textContent = currentState.videoName;
        // 关闭字幕（避免错误覆盖新视频）
        disableSubtitle();
        // 刷新队列面板高亮
        renderQueuePanel(currentState.queue, idx);
    }

    function startQueueAutoHide() {
        clearTimeout(queueAutoHideTimer);
        queueAutoHideTimer = setTimeout(function () {
            // 仅当面板仍在显示且视频正在播放时自动隐藏
            var panel = document.getElementById('fp-panel');
            if (panel && panel.classList.contains('show')) {
                if (videoEl && !videoEl.paused) {
                    closePanel();
                }
            }
        }, QUEUE_AUTO_HIDE_DELAY);
    }

    function resetQueueAutoHide() {
        if (document.getElementById('fp-panel')) {
            startQueueAutoHide();
        }
    }

    // ===== 音效功能 =====
    function ensureAudioFX() {
        if (fpAudioFX) return fpAudioFX;
        if (!global.AudioFXEngine) return null;
        fpAudioFX = new AudioFXEngine({ storageKey: 'float_audio_fx' });
        fpAudioFX.init();
        fpAudioFX.load();
        return fpAudioFX;
    }

    function ensureAudioAttached() {
        var fx = ensureAudioFX();
        if (!fx || !videoEl) return;
        if (fpAudioAttached && fx.attached && fx.mediaEl === videoEl) return;
        if (fx.ctx && fx.ctx.state === 'suspended') {
            fx.ctx.resume().catch(function () {});
        }
        fx.attach(videoEl, function () { return videoEl.volume; }, function (success) {
            fpAudioAttached = success;
            if (success) {
                try { fx.update(); } catch (e) {}
            }
        });
    }

    function openAudioPanel() {
        ensureAudioAttached();
        var presets = [
            { id: 'none', name: '原始' },
            { id: 'vocal', name: '人声' },
            { id: 'bass', name: '低音' },
            { id: 'clear', name: '清晰' },
            { id: 'movie', name: '电影' },
            { id: 'night', name: '夜间' },
            { id: 'hall', name: '音乐厅' }
        ];
        var html = '';
        presets.forEach(function (p) {
            html += '<div class="fp-list-item" data-preset="' + p.id + '"><span>' + p.name + '</span></div>';
        });
        // 追加 EQ 滑块
        html += '<div style="height:8px"></div>';
        html += '<div class="fp-slider-row"><div class="fp-slider-label"><span>低音</span><span class="fp-slider-value" id="fp-eq-bass-val">0</span></div>';
        html += '<input type="range" class="fp-slider" id="fp-eq-bass" min="-100" max="100" value="0"></div>';
        html += '<div class="fp-slider-row"><div class="fp-slider-label"><span>人声</span><span class="fp-slider-value" id="fp-eq-vocal-val">0</span></div>';
        html += '<input type="range" class="fp-slider" id="fp-eq-vocal" min="-100" max="100" value="0"></div>';
        html += '<div class="fp-slider-row"><div class="fp-slider-label"><span>高音</span><span class="fp-slider-value" id="fp-eq-treble-val">0</span></div>';
        html += '<input type="range" class="fp-slider" id="fp-eq-treble" min="-100" max="100" value="0"></div>';
        showPanel('音效', html);

        // 绑定预设点击
        var body = document.querySelector('.fp-panel-body');
        if (body) {
            body.querySelectorAll('.fp-list-item').forEach(function (item) {
                item.addEventListener('click', function () {
                    var preset = this.getAttribute('data-preset');
                    ensureAudioAttached();
                    if (fpAudioFX) {
                        fpAudioFX.applyPreset(preset);
                        fpAudioFX.update();
                        // 更新滑块值
                        var settings = fpAudioFX.effects;
                        updateAudioSlider('bass', settings.bass);
                        updateAudioSlider('vocal', settings.vocal);
                        updateAudioSlider('treble', settings.treble);
                    }
                    // 高亮当前预设
                    body.querySelectorAll('.fp-list-item').forEach(function (i) { i.classList.remove('active'); });
                    this.classList.add('active');
                });
            });
            // 绑定 EQ 滑块
            ['bass', 'vocal', 'treble'].forEach(function (type) {
                var slider = document.getElementById('fp-eq-' + type);
                var valEl = document.getElementById('fp-eq-' + type + '-val');
                if (slider) {
                    slider.addEventListener('input', function () {
                        var val = parseInt(this.value);
                        if (valEl) valEl.textContent = val;
                        ensureAudioAttached();
                        if (fpAudioFX) {
                            fpAudioFX.setEffect(type, val);
                        }
                    });
                }
            });
        }
    }

    function updateAudioSlider(type, val) {
        var slider = document.getElementById('fp-eq-' + type);
        var valEl = document.getElementById('fp-eq-' + type + '-val');
        if (slider) slider.value = val;
        if (valEl) valEl.textContent = val;
    }

    // ===== 面板控制 =====
    function showPanel(title, bodyHtml, extraClass) {
        closePanel();
        var mask = document.createElement('div');
        mask.className = 'fp-panel-mask';
        mask.id = 'fp-panel-mask';
        mask.addEventListener('click', closePanel);

        var panel = document.createElement('div');
        panel.className = 'fp-panel' + (extraClass ? ' ' + extraClass : '');
        panel.id = 'fp-panel';
        panel.innerHTML =
            '<div class="fp-panel-header">' +
                '<span class="fp-panel-title">' + escapeHtml(title) + '</span>' +
                '<button class="fp-panel-close" id="fp-panel-close"><img src="/icons/ic_close.svg" alt="" class="icon-sm"></button>' +
            '</div>' +
            '<div class="fp-panel-body">' + bodyHtml + '</div>';

        document.body.appendChild(mask);
        document.body.appendChild(panel);
        document.getElementById('fp-panel-close').addEventListener('click', closePanel);

        // 触发动画
        setTimeout(function () {
            mask.classList.add('show');
            panel.classList.add('show');
        }, 10);
    }

    function closePanel() {
        clearTimeout(queueAutoHideTimer);
        var mask = document.getElementById('fp-panel-mask');
        var panel = document.getElementById('fp-panel');
        if (mask) mask.remove();
        if (panel) panel.remove();
    }

    // ===== 按需加载依赖模块 =====
    var depsLoading = false;
    var depsLoaded = false;
    function loadDepsIfNeeded() {
        if (depsLoaded || depsLoading) return;
        // 检查是否已加载
        var hasFilter = !!global.FilterModule;
        var hasAudio = !!global.AudioFXEngine;
        if (hasFilter && hasAudio) {
            depsLoaded = true;
            return;
        }
        depsLoading = true;

        // 并行加载的脚本（无顺序依赖）
        var parallelScripts = [];
        if (!hasFilter) {
            parallelScripts.push('/js/filter_presets_data.js?v=' + __AV + '');
        }
        if (!hasAudio) {
            parallelScripts.push('/js/audio_fx.js?v=' + __AV + '');
        }

        // 滤镜子模块必须顺序加载：runtime → apply → ui → presets → advanced
        // 注意：advanced 提供曲线/LUT 纹理上传（applyPresetCurve/applyBuiltinLut），
        // 缺少它时人物预设里的曲线/LUT 无法生效。
        var filterSubmodules = (!hasFilter) ? ['runtime', 'apply', 'ui', 'presets', 'advanced'] : [];
        var totalSteps = parallelScripts.length + filterSubmodules.length;
        var completed = 0;

        function onStepDone() {
            completed++;
            if (completed === totalSteps) {
                depsLoading = false;
                depsLoaded = true;
                // 滤镜模块加载后初始化
                if (global.FilterModule && typeof FilterModule.initFilterModule === 'function') {
                    try { FilterModule.initFilterModule(); } catch (e) {}
                }
            }
        }

        // 并行加载（presets_data、audio）
        parallelScripts.forEach(function (src) {
            var s = document.createElement('script');
            s.src = src;
            s.onload = onStepDone;
            s.onerror = function () {
                depsLoading = false;
                console.warn('[浮窗] 依赖加载失败:', src);
            };
            document.head.appendChild(s);
        });

        // 顺序加载滤镜子模块（拆分自原 filter.js 单文件）
        var subIdx = 0;
        function loadNextSubmodule() {
            if (subIdx >= filterSubmodules.length) return;
            var name = filterSubmodules[subIdx];
            var s = document.createElement('script');
            s.src = '/js/filter/' + name + '.js?v=' + __AV + '';
            s.onload = function () {
                subIdx++;
                loadNextSubmodule();
                onStepDone();
            };
            s.onerror = function () {
                depsLoading = false;
                console.warn('[浮窗] 滤镜子模块加载失败:', name);
            };
            document.head.appendChild(s);
        }
        loadNextSubmodule();
    }

    // ===== 工具函数 =====
    function escapeHtml(str) {
        if (!str) return '';
        return String(str).replace(/[&<>"']/g, function (c) {
            return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
        });
    }

    function escapeAttr(str) {
        return escapeHtml(str);
    }

    global.FloatingPlayer = FloatingPlayer;

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', FloatingPlayer.init);
    } else {
        FloatingPlayer.init();
    }

})(window);
