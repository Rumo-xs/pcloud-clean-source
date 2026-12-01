/* ===== 外部影视源专用副本（复刻自宿主 frontend/web/js/player_mobile/controls.js）
 * 版本：20260918-source-1    差异：取参额外接受 ?u=src://<plugin>/<item>[#<vid>]
 * 宿主原件不动；宿主演进时按本版本号对账（见 CODE_MEMORY）。
 */
/* controls.js - 播放控制（播放/暂停/手势/音量/全屏等） */
/* 职责：播放器初始化、HLS/流式/原生播放、画质切换、触摸手势、全屏缩放、音效引擎、书签渲染、自动连播 */
/* 来源：从 player_mobile_inline.js 抽取 */
/* 注意：保留全局作用域，因 HTML 中 onclick 等内联事件需访问全局函数 */
// ===== 布局调整 =====
function adjustPlayerLayout() {
    var playerSection = document.getElementById('player-section');
    var content = document.querySelector('.mp-content');
    if (playerSection && content) {
        var playerHeight = playerSection.offsetHeight;
        content.style.marginTop = playerHeight + 'px';
    }
}
// ===== 播放器初始化 =====
async function initPlayer() {
    var container = document.getElementById('video-container');
    if (!currentVideoPath) {
        container.innerHTML = '<div class="player-error">未指定视频</div>';
        return;
    }
    if (typeof videojs === 'undefined') {
        container.innerHTML = '<div class="player-error">播放器组件加载失败，请刷新页面重试</div>';
        console.error('videojs is not defined');
        return;
    }
    try {
        var controller = new AbortController();
        var timeoutId = setTimeout(function () { controller.abort(); }, 15000);
        var res = await fetch('/api/video/hls_play', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ video_path: currentVideoPath, caps: (window.ClientCaps ? ClientCaps.get() : null) }),
            signal: controller.signal
        });
        clearTimeout(timeoutId);
        var data;
        try {
            data = await res.json();
        }
        catch (jsonErr) {
            showRawPlayer(container, '/api/video/raw?path=' + encodeURIComponent(currentVideoPath));
            return;
        }
        if (!res.ok || !data.success) {
            if (data && (data.type === 'unsupported_codec' || data.codec)) {
                var msg = data.error || ('当前视频编码为 ' + (data.codec || '未知') + '，浏览器无法原生播放，请先转码。');
                msg += '\n是否前往“转码任务”？';
                if (confirm(msg)) {
                    window.location.href = (data.transcode_url || '/settings/video-mgr?tab=transcode-jobs&open_transcode=1') +
                        '&video_path=' + encodeURIComponent(currentVideoPath);
                }
                return;
            }
            if (data && data.url) {
                console.warn('hls_play 返回错误，使用回退URL:', data.error);
                showRawPlayer(container, data.url);
                return;
            }
            showRawPlayer(container, '/api/video/raw?path=' + encodeURIComponent(currentVideoPath));
            return;
        }
        var qualities = data.qualities || {};
        availableQualities = Object.keys(qualities).filter(function (q) { return qualities[q] && qualities[q].ready; });
        // HLS 已停用：后端只可能返回 raw，其余类型一律回退 raw 原始文件流播放
        showRawPlayer(container, data.url || '/api/video/raw?path=' + encodeURIComponent(currentVideoPath));
    }
    catch (err) {
        console.warn('hls_play 请求失败，降级到直连播放:', err.message);
        showRawPlayer(container, '/api/video/raw?path=' + encodeURIComponent(currentVideoPath));
    }
    setTimeout(adjustPlayerLayout, 100);
}
// HLS 已全面停用（2026-08-30 起仅 WebRTC + raw）。
// 以下 HLS 相关函数已停用并整体注释，无调用方：
//   showStreamingPlayer / showGo2rtcPlayer / showHlsPlayer / tryTranscodeFallback / buildHlsUrl / startPolling / createFastHlsConfig
// function showStreamingPlayer(container, token, videoId, startTime) { ...（已停用） }
// function showGo2rtcPlayer(container, url, videoPath) { ...（已停用） }
// function tryTranscodeFallback(container) { ...（已停用） }
// function showHlsPlayer(container, url, quality, startTime) { ...（已停用） }
// function buildHlsUrl(quality) { ...（已停用） }
// function startPolling() { ...（已停用） }
// function createFastHlsConfig(options) { ...（已停用） }
// ===== 断点续播 =====
function waitForPlayerAndResume() {
    var player = window._playerInstance;
    if (!player) {
        setTimeout(waitForPlayerAndResume, 300);
        return;
    }
    var tryResume = function () {
        try {
            if (player.readyState() >= 2 && player.duration() > 0) {
                player.currentTime(_resumePosition);
                player.play();
                showResumePrompt();
                startProgressReport();
                adjustVideoLayout();
                return true;
            }
        }
        catch (e) { }
        return false;
    };
    if (!tryResume()) {
        player.on('loadedmetadata', function () {
            tryResume();
            adjustVideoLayout();
        });
        setTimeout(function () { if (!_resumePromptShown)
            tryResume(); }, 3000);
    }
}
function adjustVideoLayout() {
    var player = window._playerInstance;
    if (!player)
        return;
    try {
        var video = player.tech().el();
        if (video && video.videoWidth && video.videoHeight) {
            var aspectRatio = video.videoWidth / video.videoHeight;
            var wrap = document.querySelector('.mp-video-wrap');
            if (wrap) {
                if (aspectRatio < 1) {
                    wrap.classList.add('vertical-video');
                }
                else {
                    wrap.classList.remove('vertical-video');
                }
            }
            // 切换竖屏/横屏后，播放器高度变化，需同步更新内容区 margin-top，否则内容被遮挡无法下滑
            setTimeout(adjustPlayerLayout, 50);
            setTimeout(adjustPlayerLayout, 300);
        }
    }
    catch (e) { }
}
function showResumePrompt() {
    if (_resumePromptShown)
        return;
    _resumePromptShown = true;
    var container = document.querySelector('.video-wrap') || document.querySelector('.video-container');
    if (!container)
        return;
    var bar = document.createElement('div');
    bar.id = 'resume-prompt';
    bar.style.cssText = 'position:absolute;bottom:40px;left:8px;z-index:20;display:flex;align-items:center;gap:6px;padding:5px 10px;background:rgba(0,0,0,0.8);border-radius:5px;font-size:12px;color:#eef2f8;transition:opacity 0.4s;';
    var posMin = Math.floor(_resumePosition / 60);
    var posSec = Math.floor(_resumePosition % 60);
    bar.innerHTML = '<span>已从 ' + posMin + ':' + String(posSec).padStart(2, '0') + ' 继续</span>' +
        '<button onclick="restartFromBeginning()" style="padding:2px 8px;background:var(--accent);color:#fff;border:none;border-radius:3px;font-size:11px;cursor:pointer;">从头播放</button>' +
        '<button onclick="dismissResumePrompt()" style="padding:2px 6px;background:transparent;color:var(--text2);border:1px solid var(--border-solid);border-radius:3px;font-size:11px;cursor:pointer;">关闭</button>';
    container.appendChild(bar);
    setTimeout(function () {
        if (bar.parentElement) {
            bar.style.opacity = '0';
            setTimeout(function () { if (bar.parentElement)
                bar.remove(); }, 400);
        }
    }, 6000);
}
function restartFromBeginning() {
    try {
        var p = window._playerInstance;
        if (p)
            p.currentTime(0);
    }
    catch (e) { }
    dismissResumePrompt();
}
function dismissResumePrompt() {
    var bar = document.getElementById('resume-prompt');
    if (bar) {
        bar.style.opacity = '0';
        setTimeout(function () { if (bar.parentElement)
            bar.remove(); }, 400);
    }
}
function startProgressReport() {
    if (_progressReportTimer)
        clearInterval(_progressReportTimer);
    _progressReportTimer = setInterval(function () {
        try {
            var p = window._playerInstance;
            if (p && !p.paused())
                reportPlaybackProgress(p.currentTime());
        }
        catch (e) { }
    }, 15000);
}
function showSeekLoading() {
    var el = document.getElementById('seek-loading');
    if (el)
        el.classList.add('show');
}
function hideSeekLoading() {
    var el = document.getElementById('seek-loading');
    if (el)
        el.classList.remove('show');
}
// ===== 音效引擎（基于 audio_fx.js）=====
function initMfx() {
    if (mfx)
        return;
    mfx = new AudioFXEngine({ storageKey: MFX_KEY });
    mfx.init();
    mfx.load();
}
function findMfxVideoEl() {
    var vidEl = null;
    if (window._playerInstance && window._playerInstance.tech_ && window._playerInstance.tech_.el_) {
        vidEl = window._playerInstance.tech_.el();
    }
    else if (window._playerInstance && window._playerInstance.el_) {
        try {
            vidEl = window._playerInstance.el().querySelector('video');
        }
        catch (e) { }
    }
    if (!vidEl)
        vidEl = document.querySelector('.video-js video') || document.querySelector('video');
    return vidEl;
}
function attachMfx() {
    if (!mfx)
        initMfx();
    if (mfxAttached)
        return;
    var vidEl = findMfxVideoEl();
    if (!vidEl)
        return;
    var getter = function () {
        try {
            if (window._playerInstance && typeof window._playerInstance.volume === 'function') {
                return window._playerInstance.volume();
            }
        }
        catch (e) { }
        return 1;
    };
    // attach 异步接入（resume 落定后完成），同步 false ≠ 最终失败——
    // 绑定频谱等收尾统一放 onDone 回调（2026-09-29 缺陷 D 修复）
    mfx.attach(vidEl, getter, function (ok) {
        mfxAttached = ok;
        if (ok) {
            var canvas = document.getElementById('mfx-visualizer');
            if (canvas)
                mfx.bindVisualizer(canvas);
            try {
                mfx.update();
            }
            catch (e) { }
        }
        else {
            console.warn('移动端音效暂未接入（下次手势内重试）');
        }
    });
    mfxAttached = mfx.attached;
}
// UI 操作函数
function mfxSetEffect(type, value) {
    if (!mfx)
        initMfx();
    mfx.setEffect(type, value);
    var valEl = document.getElementById('mfx-' + type + '-val');
    if (valEl)
        valEl.textContent = type === 'balance' ? value : value + '%';
    // 拖滑块自动接入音效
    if (!mfxAttached)
        attachMfx();
}
function mfxApplyPreset(name) {
    if (!mfx)
        initMfx();
    if (!mfxAttached)
        attachMfx();
    mfx.applyPreset(name);
    mfxSyncUI();
}
function mfxSetReverb(preset, wet) {
    if (!mfx)
        initMfx();
    if (!mfxAttached)
        attachMfx();
    mfx.setReverb(preset, wet);
    var wetEl = document.getElementById('mfx-wet');
    var wetVal = document.getElementById('mfx-wet-val');
    if (wetEl)
        wetEl.value = Math.round(wet * 100);
    if (wetVal)
        wetVal.textContent = Math.round(wet * 100) + '%';
}
function mfxSetWet(value) {
    if (!mfx)
        return;
    var wet = parseInt(value) / 100;
    mfx.setReverb(mfx.reverbPreset, wet);
    var wetVal = document.getElementById('mfx-wet-val');
    if (wetVal)
        wetVal.textContent = value + '%';
}
function mfxToggleBypass() {
    if (!mfx)
        return;
    var bypassed = mfx.toggleBypass();
    var btn = document.getElementById('mfx-bypass-btn');
    if (btn) {
        btn.textContent = bypassed ? '恢复' : 'A/B 对比';
        btn.style.background = bypassed ? 'var(--accent)' : '';
        btn.style.color = bypassed ? '#fff' : '';
    }
}
function mfxSetGEQ(idx, value) {
    if (!mfx)
        return;
    mfx.setGEQBand(idx, parseFloat(value));
    var vl = document.getElementById('mfx-geq-' + idx + '-val');
    if (vl) {
        var v = parseFloat(value);
        vl.textContent = (v > 0 ? '+' : '') + v;
    }
}
function mfxSyncUI() {
    if (!mfx)
        return;
    ['bass', 'vocal', 'treble', 'balance'].forEach(function (t) {
        var sl = document.getElementById('mfx-' + t);
        var vl = document.getElementById('mfx-' + t + '-val');
        if (sl)
            sl.value = mfx.effects[t] || 0;
        if (vl)
            vl.textContent = t === 'balance' ? (mfx.effects[t] || 0) : (mfx.effects[t] || 0) + '%';
    });
    mfx.geq.forEach(function (v, i) {
        var sl = document.getElementById('mfx-geq-' + i);
        var vl = document.getElementById('mfx-geq-' + i + '-val');
        if (sl)
            sl.value = v;
        if (vl)
            vl.textContent = (v > 0 ? '+' : '') + v;
    });
    var wetEl = document.getElementById('mfx-wet');
    var wetVal = document.getElementById('mfx-wet-val');
    if (wetEl)
        wetEl.value = Math.round(mfx.wetGain * 100);
    if (wetVal)
        wetVal.textContent = Math.round(mfx.wetGain * 100) + '%';
    var btn = document.getElementById('mfx-bypass-btn');
    if (btn) {
        btn.textContent = mfx.bypassed ? '恢复' : 'A/B 对比';
        btn.style.background = mfx.bypassed ? 'var(--accent)' : '';
        btn.style.color = mfx.bypassed ? '#fff' : '';
    }
}
function buildMfxGEQSliders() {
    var container = document.getElementById('mfx-geq-container');
    if (!container)
        return;
    var freqs = AudioFXEngine.GEQ_BANDS;
    var html = '';
    for (var i = 0; i < freqs.length; i++) {
        var f = freqs[i];
        var label = f >= 1000 ? (f / 1000) + 'k' : f;
        html += '<div style="text-align:center;">';
        html += '<div style="font-size:9px;color:var(--text3);margin-bottom:1px;" id="mfx-geq-' + i + '-val">0</div>';
        html += '<input type="range" id="mfx-geq-' + i + '" min="-12" max="12" value="0" step="0.5" style="width:100%;height:60px;writing-mode:vertical-lr;direction:rtl;" oninput="mfxSetGEQ(' + i + ', this.value)">';
        html += '<div style="font-size:9px;color:var(--text3);margin-top:1px;">' + label + '</div>';
        html += '</div>';
    }
    container.innerHTML = html;
}
function toggleAudioEffectMenu() {
    var modal = document.getElementById('audio-effect-modal');
    if (!modal)
        return;
    if (modal.classList.contains('show')) {
        closeAudioEffectMenu();
        return;
    }
    modal.classList.add('show');
    if (!mfx)
        initMfx();
    if (mfx.ctx && mfx.ctx.state === 'suspended')
        mfx.ctx.resume().catch(function () { });
    // 打开音效菜单时，如果还没接入播放器，自动尝试接入（用户点击按钮属于有效手势）
    if (!mfxAttached && typeof attachMfx === 'function')
        attachMfx();
    if (!document.getElementById('mfx-geq-0'))
        buildMfxGEQSliders();
    mfxSyncUI();
}
function closeAudioEffectMenu(e) {
    if (e && e.target.id !== 'audio-effect-modal' && !e.target.classList.contains('modal-close'))
        return;
    document.getElementById('audio-effect-modal').classList.remove('show');
}
// 兼容旧调用
function toggleAudioEffectEnabled() { }
function disableAudioEffect() { }
function applyAudioEffect() { if (!mfxAttached)
    attachMfx(); }
// 视频切换后重新绑定音效
function rebindAudioEffectAfterVideoSwitch() {
    if (mfx && mfxAttached) {
        mfxAttached = false;
        mfx.attached = false;
        mfx.source = null;
        mfx.mediaEl = null;
        setTimeout(function () { attachMfx(); }, 500);
    }
}
// ===== 原始文件播放器 =====
function showRawPlayer(container, url) {
    if (typeof videojs === 'undefined') {
        container.innerHTML = '<div class="player-error">播放器组件加载失败，请刷新页面重试</div>';
        return;
    }
    var ext = 'mp4';
    var pathMatch = url.match(/path=([^&]+)/);
    if (pathMatch) {
        var filePath = decodeURIComponent(pathMatch[1]);
        var parts = filePath.split('.');
        if (parts.length > 1) {
            ext = parts[parts.length - 1].toLowerCase();
        }
    }
    var typeMap = {
        'mp4': 'video/mp4',
        'mkv': 'video/x-matroska',
        'avi': 'video/x-msvideo',
        'mov': 'video/quicktime',
        'flv': 'video/x-flv',
        'wmv': 'video/x-ms-wmv',
        'webm': 'video/webm',
        'm4v': 'video/x-m4v',
        'ts': 'video/mp2t',
        'mpg': 'video/mpeg',
        'mpeg': 'video/mpeg',
        '3gp': 'video/3gpp',
        'f4v': 'video/x-f4v',
        'm2ts': 'video/mp2t',
        'mts': 'video/mp2t',
    };
    var mimeType = typeMap[ext] || 'video/mp4';
    container.innerHTML = '<div class="video-wrap"><video id="my-video" class="video-js vjs-big-play-centered" controls autoplay playsinline style="width:100%;height:100%;background:#000;"><source src="' + url + '" type="' + mimeType + '"></video></div>';
    if (window._playerInstance) {
        try {
            window._playerInstance.dispose();
        }
        catch (e) { }
    }
    window._playerInstance = videojs('my-video', {
        responsive: false,
        fluid: false,
        fill: true,
        controlBar: { pictureInPictureToggle: false },
        html5: { nativeAudioTracks: true, nativeVideoTracks: true }
    });
    var _transcodeTried = false;
    window._playerInstance.on('error', function () {
        // HLS 已停用（无实时转码通道），解码失败直接提示
        console.warn('原生播放失败（HLS 已停用，无转码通道）');
    });
    var videoEl = container.querySelector('video');
    if (videoEl) {
        videoEl.addEventListener('error', function () {
            console.warn('video 元素加载失败（HLS 已停用，无转码通道）');
        });
    }
    _resumePromptShown = false;
    queryAndResumePosition();
    startProgressReport();
}
// HLS 已停用：tryTranscodeFallback / showHlsPlayer / buildHlsUrl / startPolling 已整体注释（无调用方）
// function tryTranscodeFallback(container) { ...（已停用） }
// function showHlsPlayer(container, url, quality, startTime) { ...（已停用） }
// function buildHlsUrl(quality) { ...（已停用） }
// function startPolling() { ...（已停用） }
// ===== 画质切换 =====
function toggleQualityMenu() {
    var modal = document.getElementById('quality-menu-modal');
    if (!modal)
        return;
    if (modal.classList.contains('show')) {
        closeQualityMenu();
        return;
    }
    renderQualityMenu();
    modal.classList.add('show');
}
function goToSwipeMode() {
    window.location.href = '/player/swipe';
}
function closeQualityMenu(e) {
    if (e && e.target.id !== 'quality-menu-modal' && !e.target.classList.contains('modal-close'))
        return;
    document.getElementById('quality-menu-modal').classList.remove('show');
}
function renderQualityMenu() {
    var list = document.getElementById('quality-menu-list');
    var hint = document.getElementById('quality-menu-hint');
    if (!list)
        return;
    // HLS 已停用：raw/WebRTC 模式不支持在线画质切换
    list.innerHTML = '<div class="sub-menu-item" style="opacity:0.5;cursor:default;">当前播放模式不支持在线画质切换</div>';
    if (hint)
        hint.style.display = 'none';
}
function switchQuality(quality) {
    // HLS 已停用：raw/WebRTC 模式不支持在线画质切换，直接关闭菜单
    closeQualityMenu();
}
// ===== 互动按钮 =====
function toggleLike() {
    var el = document.getElementById('action-like');
    el.classList.toggle('active');
    var countEl = document.getElementById('video-like-count');
    var count = parseInt(countEl.textContent) || 0;
    countEl.textContent = el.classList.contains('active') ? count + 1 : count - 1;
}
function toggleDislike() {
    var el = document.getElementById('action-dislike');
    el.classList.toggle('active');
}
function toggleCollect() {
    var el = document.getElementById('action-collect');
    el.classList.toggle('active');
    var countEl = document.getElementById('video-collect-count');
    var count = parseInt(countEl.textContent) || 0;
    countEl.textContent = el.classList.contains('active') ? count + 1 : count - 1;
}
function shareVideo() {
    navigator.clipboard.writeText(window.location.href).then(function () {
        showAlert('链接已复制');
    }).catch(function () {
        showAlert('复制失败，请手动复制');
    });
}
// ===== 触摸手势 =====
function getVideoEl() {
    var player = window._playerInstance;
    if (!player)
        return null;
    try {
        if (player.tech_ && player.tech_.el)
            return player.tech_.el();
        if (player.el) {
            var el = player.el();
            if (el)
                return el.querySelector('video');
        }
    }
    catch (e) { }
    return null;
}
function getVideoContainer() {
    var player = window._playerInstance;
    if (!player)
        return null;
    try {
        if (player.el)
            return player.el();
    }
    catch (e) { }
    return null;
}
function setupTouchGestures() {
    var container = getVideoContainer();
    if (!container) {
        setTimeout(setupTouchGestures, 1000);
        return;
    }
    container.addEventListener('touchstart', function (e) {
        if (e.touches.length !== 1)
            return;
        var touch = e.touches[0];
        touchStartX = touch.clientX;
        touchStartY = touch.clientY;
        touchStartTime = Date.now();
        touchMoved = false;
        isLongPress = false;
        isDragging = false;
        var video = getVideoEl();
        if (video) {
            touchStartCurrentTime = video.currentTime;
        }
        var player = window._playerInstance;
        if (player) {
            longPressOriginalRate = player.playbackRate() || 1;
        }
        longPressTimer = setTimeout(function () {
            if (!touchMoved) {
                isLongPress = true;
                var p = window._playerInstance;
                if (p) {
                    p.playbackRate(2);
                    showGestureHint('2x 快进中');
                }
            }
        }, 600);
    }, { passive: true });
    container.addEventListener('touchmove', function (e) {
        if (e.touches.length !== 1)
            return;
        var touch = e.touches[0];
        var dx = touch.clientX - touchStartX;
        var dy = touch.clientY - touchStartY;
        if (Math.abs(dx) > 10 || Math.abs(dy) > 10) {
            touchMoved = true;
            if (longPressTimer) {
                clearTimeout(longPressTimer);
                longPressTimer = null;
            }
        }
        if (isLongPress)
            return;
        // 水平拖动调整进度
        if (Math.abs(dx) > 10 && Math.abs(dx) > Math.abs(dy)) {
            if (!isDragging) {
                isDragging = true;
            }
            e.preventDefault();
            var video = getVideoEl();
            var player = window._playerInstance;
            if (video && player) {
                var duration = video.duration || player.duration() || 0;
                if (duration > 0) {
                    var containerWidth = container.offsetWidth || 300;
                    // 灵敏度系数 0.4：拖动距离映射到更小的进度变化，更跟手
                    var ratio = (dx / containerWidth) * 0.4;
                    var newTime = touchStartCurrentTime + ratio * duration;
                    newTime = Math.max(0, Math.min(duration, newTime));
                    video.currentTime = newTime;
                    var pct = Math.round(newTime / duration * 100);
                    showGestureHint('进度: ' + pct + '%');
                }
            }
        }
    }, { passive: false });
    container.addEventListener('touchend', function (e) {
        if (longPressTimer) {
            clearTimeout(longPressTimer);
            longPressTimer = null;
        }
        if (isLongPress) {
            var player = window._playerInstance;
            if (player) {
                player.playbackRate(longPressOriginalRate);
            }
            hideGestureHint();
        }
        if (isDragging) {
            hideGestureHint();
        }
        isLongPress = false;
        isDragging = false;
    }, { passive: true });
}
function showGestureHint(text) {
    if (!gestureHintEl) {
        gestureHintEl = document.createElement('div');
        gestureHintEl.style.cssText = 'position:absolute;top:50%;left:50%;transform:translate(-50%,-50%);background:rgba(0,0,0,0.7);color:#fff;padding:8px 16px;border-radius:8px;font-size:14px;z-index:9999;pointer-events:none;transition:opacity 0.3s;';
        var container = getVideoContainer();
        if (container) {
            container.style.position = container.style.position || 'relative';
            container.appendChild(gestureHintEl);
        }
    }
    gestureHintEl.textContent = text;
    gestureHintEl.style.opacity = '1';
    if (gestureHintTimer)
        clearTimeout(gestureHintTimer);
    gestureHintTimer = setTimeout(function () {
        hideGestureHint();
    }, 1500);
}
function hideGestureHint() {
    if (gestureHintEl) {
        gestureHintEl.style.opacity = '0';
    }
}
// ===== 全屏双指缩放与拖动 =====
// 仅在全屏模式下启用，避免影响页面正常滚动
function fsGetVideoEl() {
    return getVideoEl();
}
function fsApplyTransform() {
    var video = fsGetVideoEl();
    if (!video)
        return;
    video.style.transformOrigin = 'center center';
    video.style.transform = 'translate(' + fsTx + 'px, ' + fsTy + 'px) scale(' + fsScale + ')';
}
function fsLoadStored() {
    try {
        var raw = localStorage.getItem(FS_STORAGE_KEY);
        if (raw) {
            var obj = JSON.parse(raw);
            fsScale = typeof obj.scale === 'number' ? obj.scale : 1.0;
            fsTx = typeof obj.tx === 'number' ? obj.tx : 0;
            fsTy = typeof obj.ty === 'number' ? obj.ty : 0;
        }
    }
    catch (e) { }
}
function fsSaveStored() {
    try {
        localStorage.setItem(FS_STORAGE_KEY, JSON.stringify({ scale: fsScale, tx: fsTx, ty: fsTy }));
    }
    catch (e) { }
}
function fsResetTransform() {
    fsScale = 1.0;
    fsTx = 0;
    fsTy = 0;
    fsApplyTransform();
    fsSaveStored();
}
function fsGetDistance(t1, t2) {
    var dx = t1.clientX - t2.clientX;
    var dy = t1.clientY - t2.clientY;
    return Math.sqrt(dx * dx + dy * dy);
}
function fsClamp(val, min, max) {
    return Math.max(min, Math.min(max, val));
}
function fsConstrainPosition() {
    var video = fsGetVideoEl();
    if (!video)
        return;
    var rect = video.getBoundingClientRect();
    if (fsScale <= 1.01) {
        fsTx = 0;
        fsTy = 0;
    }
    else {
        var maxTx = Math.abs((rect.width * fsScale - window.innerWidth) / 2);
        var maxTy = Math.abs((rect.height * fsScale - window.innerHeight) / 2);
        fsTx = fsClamp(fsTx, -maxTx, maxTx);
        fsTy = fsClamp(fsTy, -maxTy, maxTy);
    }
}
function fsIsFullscreen() {
    return !!(document.fullscreenElement || document.webkitFullscreenElement || document.webkitCurrentFullScreenElement);
}
function setupFullscreenGestures() {
    var container = getVideoContainer();
    if (!container) {
        setTimeout(setupFullscreenGestures, 1500);
        return;
    }
    container.addEventListener('touchstart', function (e) {
        if (!fsIsFullscreen())
            return;
        if (e.touches.length === 2) {
            fsIsPinching = true;
            fsIsPanning = false;
            e.preventDefault();
            fsPinchStartDist = fsGetDistance(e.touches[0], e.touches[1]);
            fsPinchStartScale = fsScale;
            fsPinchStartCenterX = (e.touches[0].clientX + e.touches[1].clientX) / 2;
            fsPinchStartCenterY = (e.touches[0].clientY + e.touches[1].clientY) / 2;
            fsPinchStartTx = fsTx;
            fsPinchStartTy = fsTy;
        }
        else if (e.touches.length === 1 && fsScale > 1.01) {
            // 放大后单指拖动移动视频
            fsIsPanning = true;
            fsPanStartX = e.touches[0].clientX;
            fsPanStartY = e.touches[0].clientY;
            fsPanStartTx = fsTx;
            fsPanStartTy = fsTy;
        }
    }, { passive: false });
    container.addEventListener('touchmove', function (e) {
        if (!fsIsFullscreen())
            return;
        if (fsIsPinching && e.touches.length === 2) {
            e.preventDefault();
            var curDist = fsGetDistance(e.touches[0], e.touches[1]);
            var curCenterX = (e.touches[0].clientX + e.touches[1].clientX) / 2;
            var curCenterY = (e.touches[0].clientY + e.touches[1].clientY) / 2;
            if (fsPinchStartDist > 0) {
                var delta = curDist / fsPinchStartDist;
                fsScale = fsClamp(fsPinchStartScale * delta, 1.0, 4.0);
            }
            // 双指拖动同时移动视频位置
            var dx = curCenterX - fsPinchStartCenterX;
            var dy = curCenterY - fsPinchStartCenterY;
            fsTx = fsPinchStartTx + dx;
            fsTy = fsPinchStartTy + dy;
            fsConstrainPosition();
            fsApplyTransform();
        }
        else if (fsIsPanning && e.touches.length === 1) {
            e.preventDefault();
            var pdx = e.touches[0].clientX - fsPanStartX;
            var pdy = e.touches[0].clientY - fsPanStartY;
            fsTx = fsPanStartTx + pdx;
            fsTy = fsPanStartTy + pdy;
            fsConstrainPosition();
            fsApplyTransform();
        }
    }, { passive: false });
    container.addEventListener('touchend', function (e) {
        if (!fsIsFullscreen())
            return;
        if (fsIsPinching && e.touches.length < 2) {
            fsIsPinching = false;
            fsConstrainPosition();
            fsApplyTransform();
            fsSaveStored();
        }
        if (fsIsPanning && e.touches.length === 0) {
            fsIsPanning = false;
            fsConstrainPosition();
            fsApplyTransform();
            fsSaveStored();
        }
    }, { passive: false });
    // 退出全屏时重置变换，避免下次进入时位置错乱
    document.addEventListener('fullscreenchange', onFsChange);
    document.addEventListener('webkitfullscreenchange', onFsChange);
    function onFsChange() {
        if (!fsIsFullscreen()) {
            fsScale = 1.0;
            fsTx = 0;
            fsTy = 0;
            fsApplyTransform();
            fsSaveStored();
        }
        else {
            // 进入全屏时恢复上次保存的变换
            fsLoadStored();
            fsApplyTransform();
        }
    }
}
// ===== 视频书签渲染 =====
function renderBookmarks() {
    var container = document.getElementById('bookmark-list');
    if (!container)
        return;
    if (!videoBookmarks.length) {
        container.innerHTML = '<div class="mp-bookmark-empty">暂无书签</div>';
        return;
    }
    var currentTime = 0;
    try {
        if (window._playerInstance)
            currentTime = window._playerInstance.currentTime() || 0;
    }
    catch (e) { }
    container.innerHTML = videoBookmarks.map(function (bm, idx) {
        var nextBm = videoBookmarks[idx + 1];
        var isActive = currentTime >= bm.time && (!nextBm || currentTime < nextBm.time);
        return '<div class="mp-bookmark-item ' + (isActive ? 'active' : '') + '" onclick="jumpToBookmark(' + bm.time + ')">' +
            '<span class="mp-bookmark-time">' + formatBookmarkTime(bm.time) + '</span>' +
            '<span class="mp-bookmark-name">' + (bm.title || '未命名章节') + '</span>' +
            '<span class="mp-bookmark-delete" onclick="event.stopPropagation();deleteBookmark(\'' + bm.id + '\')">✕</span>' +
            '</div>';
    }).join('');
}
function renderBookmarkMarkers() {
    var progressHolder = document.querySelector('.vjs-progress-holder');
    if (!progressHolder) {
        setTimeout(renderBookmarkMarkers, 500);
        return;
    }
    var existing = progressHolder.querySelectorAll('.vjs-bookmark-marker');
    existing.forEach(function (el) { el.remove(); });
    var duration = 0;
    try {
        if (window._playerInstance)
            duration = window._playerInstance.duration() || 0;
    }
    catch (e) { }
    if (duration <= 0)
        return;
    videoBookmarks.forEach(function (bm) {
        var percentage = (bm.time / duration) * 100;
        var marker = document.createElement('div');
        marker.className = 'vjs-bookmark-marker';
        marker.style.left = percentage + '%';
        marker.setAttribute('data-time', bm.time);
        marker.setAttribute('data-id', bm.id);
        marker.title = (bm.title || '未命名章节') + ' - ' + formatBookmarkTime(bm.time);
        var tooltip = document.createElement('div');
        tooltip.className = 'vjs-bookmark-tooltip';
        tooltip.textContent = (bm.title || '未命名章节') + ' - ' + formatBookmarkTime(bm.time);
        marker.appendChild(tooltip);
        marker.addEventListener('click', function (e) {
            e.stopPropagation();
            jumpToBookmark(bm.time);
        });
        progressHolder.appendChild(marker);
    });
}
function showCreateBookmarkInput() {
    document.getElementById('add-bookmark-row').style.display = 'flex';
    var input = document.getElementById('bookmark-title-input');
    input.value = '';
    input.focus();
}
function hideCreateBookmarkInput() {
    document.getElementById('add-bookmark-row').style.display = 'none';
}
function jumpToBookmark(time) {
    try {
        var player = window._playerInstance;
        if (player) {
            player.currentTime(time);
            player.play();
        }
    }
    catch (e) { }
}
function updateActiveBookmark() {
    try {
        var player = window._playerInstance;
        if (!player)
            return;
        var currentTime = player.currentTime() || 0;
        var markers = document.querySelectorAll('.vjs-bookmark-marker');
        markers.forEach(function (marker) {
            marker.classList.remove('active');
        });
        for (var i = videoBookmarks.length - 1; i >= 0; i--) {
            if (currentTime >= videoBookmarks[i].time) {
                var activeMarker = document.querySelector('.vjs-bookmark-marker[data-id="' + videoBookmarks[i].id + '"]');
                if (activeMarker)
                    activeMarker.classList.add('active');
                break;
            }
        }
        renderBookmarks();
    }
    catch (e) { }
}
function bindBookmarkEvents() {
    var player = window._playerInstance;
    if (!player) {
        setTimeout(bindBookmarkEvents, 500);
        return;
    }
    if (_bookmarkEventsBound) {
        player.off('timeupdate', updateActiveBookmark);
        player.off('loadedmetadata', renderBookmarkMarkers);
    }
    player.on('timeupdate', updateActiveBookmark);
    player.on('loadedmetadata', renderBookmarkMarkers);
    _bookmarkEventsBound = true;
    renderBookmarkMarkers();
}
function reinitBookmarks() {
    _bookmarkEventsBound = false;
    bindBookmarkEvents();
}
// ===== 系列内视频自动连播 =====
function getNextVideo() {
    if (currentSeriesId && currentSeriesVideos.length > 0) {
        var idx = currentSeriesVideos.indexOf(currentVideoPath);
        if (idx >= 0 && idx < currentSeriesVideos.length - 1) {
            var nextPath = currentSeriesVideos[idx + 1];
            var nextName = decodeURIComponent(nextPath.split('/').pop());
            return { path: nextPath, name: nextName };
        }
    }
    // 回退：非系列内播放（从视频库直接进入）时，接着播列表里的下一个（与 PC 端一致）
    if (typeof allVideos !== 'undefined' && allVideos.length > 0) {
        for (var i = 0; i < allVideos.length - 1; i++) {
            if (allVideos[i] && allVideos[i].path === currentVideoPath) {
                var nv = allVideos[i + 1];
                return { path: nv.path, name: nv.name || nv.title || nv.path.split('/').pop() };
            }
        }
    }
    return null;
}
// 取当前播放器实例（手机端 xg 页走 XgPlayerHelper，videojs 页才有 window._playerInstance）
function _getAutoPlayPlayer() {
    try {
        if (typeof XgPlayerHelper !== 'undefined' && XgPlayerHelper.getPlayer) {
            var p = XgPlayerHelper.getPlayer();
            if (p)
                return p;
        }
    }
    catch (e) { }
    return window._playerInstance || null;
}
function showAutoPlayOverlay(nextVideo) {
    if (!nextVideo)
        return;
    autoPlayNextVideo = nextVideo;
    autoPlayCountdown = 5;
    // 手机端模板没有 #video-container（PC 端才有），依次兜底到实际存在的容器，
    // 否则原实现会直接 return，浮层永远不出现。
    var container = document.getElementById('video-container') ||
        document.getElementById('video-wrap') ||
        document.getElementById('player-section');
    if (!container)
        return;
    var existing = document.getElementById('auto-play-overlay');
    if (existing)
        existing.remove();
    var overlay = document.createElement('div');
    overlay.className = 'player-auto-play-overlay';
    overlay.id = 'auto-play-overlay';
    overlay.innerHTML = '<div class="player-auto-play-content">' +
        '<div class="player-auto-play-icon">▶️</div>' +
        '<div class="player-auto-play-title">' + (nextVideo.name || '下一集') + '</div>' +
        '<div style="font-size:13px;color:var(--text3);">即将播放</div>' +
        '<div class="player-auto-play-countdown" id="auto-play-countdown">5</div>' +
        '<div class="player-auto-play-buttons">' +
        '<button class="player-auto-play-btn player-auto-play-btn-cancel" onclick="cancelAutoPlay()">取消</button>' +
        '<button class="player-auto-play-btn player-auto-play-btn-skip" onclick="skipToNextVideo()">立即播放</button>' +
        '</div>' +
        '</div>';
    container.appendChild(overlay);
    autoPlayTimer = setInterval(function () {
        autoPlayCountdown--;
        var countdownEl = document.getElementById('auto-play-countdown');
        if (countdownEl)
            countdownEl.textContent = autoPlayCountdown;
        if (autoPlayCountdown <= 0) {
            clearInterval(autoPlayTimer);
            autoPlayTimer = null;
            skipToNextVideo();
        }
    }, 1000);
}
function cancelAutoPlay() {
    if (autoPlayTimer) {
        clearInterval(autoPlayTimer);
        autoPlayTimer = null;
    }
    autoPlayNextVideo = null;
    var overlay = document.getElementById('auto-play-overlay');
    if (overlay && overlay.parentElement) {
        overlay.remove();
    }
}
function skipToNextVideo() {
    cancelAutoPlay();
    if (!autoPlayNextVideo)
        return;
    if (autoPlayNextVideo.path === currentVideoPath) {
        try {
            var player = _getAutoPlayPlayer();
            if (player) {
                if (typeof player.currentTime === 'function')
                    player.currentTime(0); // videojs
                else
                    player.currentTime = 0; // xgplayer
                if (player.play)
                    player.play();
            }
        }
        catch (e) { }
        return;
    }
    var url = '/player?video=' + encodeURIComponent(autoPlayNextVideo.path) + '&device=mobile';
    if (currentSeriesId && currentSeriesVideos.length > 0) {
        var nextIdx = currentSeriesVideos.indexOf(autoPlayNextVideo.path);
        url += '&series=' + currentSeriesId + '&series_videos=' + encodeURIComponent(currentSeriesVideos.join(',')) + '&index=' + nextIdx;
    }
    location.href = url;
}
function bindAutoPlayEvents() {
    var player = _getAutoPlayPlayer();
    if (!player) {
        setTimeout(bindAutoPlayEvents, 500);
        return;
    }
    // 幂等：重复绑定会让"播完"弹两次浮层
    if (_autoPlayBoundPlayer === player)
        return;
    _autoPlayBoundPlayer = player;
    try {
        if (player.off)
            player.off('ended', handleVideoEnded);
        player.on('ended', handleVideoEnded);
    }
    catch (e) { }
}
function handleVideoEnded() {
    var nextVideo = getNextVideo();
    if (nextVideo) {
        showAutoPlayOverlay(nextVideo);
    }
}
