/* controls.js - 播放控制（播放/暂停/快进/音量/全屏等） */
/* 拆分自 player_pc_inline.js */
// ===== 顶部栏自动隐藏逻辑 =====
// 播放中且鼠标静止 2.5 秒后隐藏顶部栏；鼠标移动/暂停/打开弹窗时显示
function setupTopBarAutoHide() {
    var topBar = document.querySelector('.bilibili-player-top-bar');
    var playerSection = document.getElementById('player-section');
    if (!topBar || !playerSection)
        return;
    var hideTimer = null;
    var HIDE_DELAY = 2500; // 鼠标静止后隐藏延迟（毫秒）
    function isModalOpen() {
        // 任一弹窗打开时强制保持顶部栏可见
        var selectors = [
            '#quality-menu', '#subtitle-menu', '#filter-modal',
            '#audio-effects-modal', '#player-tag-edit-modal', '#custom-dialog',
            '#more-presets-overlay'
        ];
        for (var i = 0; i < selectors.length; i++) {
            var el = document.querySelector(selectors[i]);
            if (!el)
                continue;
            var style = window.getComputedStyle(el);
            if (style.display !== 'none' && style.visibility !== 'hidden' && el.classList.contains('active'))
                return true;
            if (el.style.display === 'flex' || el.style.display === 'block')
                return true;
        }
        return false;
    }
    function isPlaying() {
        try {
            var p = window._playerInstance;
            return p && !p.paused() && p.readyState() >= 3;
        }
        catch (e) {
            return false;
        }
    }
    function showTopBar() {
        topBar.classList.remove('auto-hidden');
    }
    function hideTopBar() {
        // 弹窗打开时不隐藏
        if (isModalOpen())
            return;
        // 非播放状态不隐藏
        if (!isPlaying())
            return;
        topBar.classList.add('auto-hidden');
    }
    function scheduleHide() {
        showTopBar();
        if (hideTimer)
            clearTimeout(hideTimer);
        hideTimer = setTimeout(hideTopBar, HIDE_DELAY);
    }
    // 鼠标在播放区域移动：显示并重新计时
    playerSection.addEventListener('mousemove', function (e) {
        // 鼠标在顶部栏内移动时保持显示但不重置计时（让 hover 伪类接管）
        if (e.target.closest('.bilibili-player-top-bar'))
            return;
        scheduleHide();
    });
    // 鼠标进入顶部栏：保持显示
    topBar.addEventListener('mouseenter', function () {
        if (hideTimer) {
            clearTimeout(hideTimer);
            hideTimer = null;
        }
        showTopBar();
    });
    // 鼠标离开顶部栏：重新计时
    topBar.addEventListener('mouseleave', function () {
        scheduleHide();
    });
    // 播放器事件：播放时启动隐藏计时，暂停/结束/等待时显示
    function bindPlayerEvents() {
        var p = window._playerInstance;
        if (!p) {
            setTimeout(bindPlayerEvents, 500);
            return;
        }
        p.on('play', scheduleHide);
        p.on('pause', showTopBar);
        p.on('ended', showTopBar);
        p.on('waiting', showTopBar);
        p.on('useractive', scheduleHide);
        p.on('userinactive', hideTopBar);
    }
    bindPlayerEvents();
    // 键盘操作时显示
    document.addEventListener('keydown', function (e) {
        if (e.target.tagName === 'INPUT' || e.target.tagName === 'TEXTAREA')
            return;
        showTopBar();
        if (hideTimer)
            clearTimeout(hideTimer);
        hideTimer = setTimeout(hideTopBar, HIDE_DELAY);
    });
}
setupTopBarAutoHide();
function toggleQualityMenu() {
    var modal = document.getElementById('quality-menu-modal');
    if (!modal)
        return;
    if (modal.style.display === 'flex') {
        closeQualityMenu();
        return;
    }
    renderQualityMenu();
    modal.style.display = 'flex';
}
function closeQualityMenu(e) {
    if (e && e.target.id !== 'quality-menu-modal' && !e.target.classList.contains('modal-close'))
        return;
    document.getElementById('quality-menu-modal').style.display = 'none';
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
// ===== 音效引擎（基于 audio_fx.js）=====
var audioFX = null; // AudioFXEngine 实例
var audioFXAttached = false; // 是否已接入媒体元素
function initAudioEffects() {
    if (audioFX)
        return;
    audioFX = new AudioFXEngine({ storageKey: 'pc_audio_fx' });
    audioFX.init();
    audioFX.load(); // 加载持久化设置
}
// 接入 videojs 播放器
function attachAudioEffects(player) {
    if (!player || !audioFX)
        return;
    if (audioFXAttached)
        return;
    var video = null;
    try {
        if (player.tech_ && player.tech_.el)
            video = player.tech_.el();
        if (!video && player.el) {
            var el = player.el();
            if (el)
                video = el.querySelector('video');
        }
    }
    catch (e) {
        console.warn('获取video元素失败:', e);
    }
    if (!video)
        return;
    // volumeGetter 适配 videojs
    var getter = function () {
        try {
            if (typeof player.volume === 'function')
                return player.volume();
            if (player.volume_ !== undefined)
                return player.volume_;
        }
        catch (e) { }
        return 1;
    };
    // attach 在 ctx 未解锁时会异步进行（resume 落定后才真正接入），同步返回值
    // 只代表"此刻是否已接入"，不代表最终结果 —— 此前把同步 false 当最终失败，
    // 直接 return 跳过 visualizer 绑定，且再无重试 ⇒ 频谱不亮/音效"看起来失效"。
    // 统一改用 onDone 回调接手成功后的绑定（2026-09-29 缺陷 D 修复）。
    audioFX.attach(video, getter, function (ok) {
        audioFXAttached = ok;
        if (ok) {
            var canvas = document.getElementById('fx-visualizer');
            if (canvas)
                audioFX.bindVisualizer(canvas);
            try {
                audioFX.update();
            }
            catch (e) { }
        }
        else {
            console.warn('PC端音效暂未接入（将在下次手势/播放时重试）');
        }
    });
    audioFXAttached = audioFX.attached; // 同步近似值，仅供 UI 即时显示
    player.on('play', function () {
        if (audioFX.ctx && audioFX.ctx.state === 'suspended') {
            audioFX.ctx.resume().then(function () {
                // 解锁后仍未接入（此前被 autoplay 策略中断）→ 补一次接入
                if (!audioFX.attached)
                    attachAudioEffects(player);
            }).catch(function () { });
        }
        else if (!audioFX.attached) {
            attachAudioEffects(player);
        }
    });
}
// UI 操作函数
function fxSetEffect(type, value) {
    if (!audioFX)
        return;
    audioFX.setEffect(type, value);
    var valEl = document.getElementById('fx-' + type + '-val');
    if (valEl)
        valEl.textContent = type === 'balance' ? value : value + '%';
}
function fxApplyPreset(name) {
    if (!audioFX)
        return;
    audioFX.applyPreset(name);
    syncFxUI();
}
function fxSetReverb(preset, wet) {
    if (!audioFX)
        return;
    audioFX.setReverb(preset, wet);
    var wetEl = document.getElementById('fx-wet');
    var wetVal = document.getElementById('fx-wet-val');
    if (wetEl)
        wetEl.value = Math.round(wet * 100);
    if (wetVal)
        wetVal.textContent = Math.round(wet * 100) + '%';
}
function fxSetWet(value) {
    if (!audioFX)
        return;
    var wet = parseInt(value) / 100;
    audioFX.setReverb(audioFX.reverbPreset, wet);
    var wetVal = document.getElementById('fx-wet-val');
    if (wetVal)
        wetVal.textContent = value + '%';
}
function toggleFxBypass() {
    if (!audioFX)
        return;
    var bypassed = audioFX.toggleBypass();
    var btn = document.getElementById('fx-bypass-btn');
    if (btn) {
        btn.textContent = bypassed ? '恢复处理' : 'A/B 对比';
        btn.style.background = bypassed ? 'var(--accent,#5b9cf5)' : '';
        btn.style.color = bypassed ? '#fff' : '';
    }
}
function fxReset() {
    if (!audioFX)
        return;
    audioFX.applyPreset('none');
    audioFX.geq = new Array(10).fill(0);
    audioFX._updateGEQ();
    audioFX._save();
    syncFxUI();
}
// 同步 UI 显示
function syncFxUI() {
    if (!audioFX)
        return;
    ['bass', 'vocal', 'treble', 'balance'].forEach(function (t) {
        var sl = document.getElementById('fx-' + t);
        var vl = document.getElementById('fx-' + t + '-val');
        if (sl)
            sl.value = audioFX.effects[t] || 0;
        if (vl)
            vl.textContent = t === 'balance' ? (audioFX.effects[t] || 0) : (audioFX.effects[t] || 0) + '%';
    });
    // GEQ
    audioFX.geq.forEach(function (v, i) {
        var sl = document.getElementById('fx-geq-' + i);
        var vl = document.getElementById('fx-geq-' + i + '-val');
        if (sl)
            sl.value = v;
        if (vl)
            vl.textContent = (v > 0 ? '+' : '') + v;
    });
    // 混响
    var wetEl = document.getElementById('fx-wet');
    var wetVal = document.getElementById('fx-wet-val');
    if (wetEl)
        wetEl.value = Math.round(audioFX.wetGain * 100);
    if (wetVal)
        wetVal.textContent = Math.round(audioFX.wetGain * 100) + '%';
    // bypass
    var btn = document.getElementById('fx-bypass-btn');
    if (btn) {
        btn.textContent = audioFX.bypassed ? '恢复处理' : 'A/B 对比';
        btn.style.background = audioFX.bypassed ? 'var(--accent,#5b9cf5)' : '';
        btn.style.color = audioFX.bypassed ? '#fff' : '';
    }
}
// 构建十段 GEQ 滑块
function buildGEQSliders() {
    var container = document.getElementById('fx-geq-container');
    if (!container)
        return;
    var freqs = AudioFXEngine.GEQ_BANDS;
    var html = '';
    for (var i = 0; i < freqs.length; i++) {
        var f = freqs[i];
        var label = f >= 1000 ? (f / 1000) + 'k' : f;
        html += '<div style="text-align:center;">';
        html += '<div style="font-size:10px;color:var(--text3);margin-bottom:2px;" id="fx-geq-' + i + '-val">0</div>';
        html += '<input type="range" id="fx-geq-' + i + '" min="-12" max="12" value="0" step="0.5" style="width:100%;writing-mode:vertical-lr;direction:rtl;height:80px;" oninput="fxSetGEQ(' + i + ', this.value)">';
        html += '<div style="font-size:10px;color:var(--text3);margin-top:2px;">' + label + '</div>';
        html += '</div>';
    }
    container.innerHTML = html;
}
function fxSetGEQ(idx, value) {
    if (!audioFX)
        return;
    audioFX.setGEQBand(idx, parseFloat(value));
    var vl = document.getElementById('fx-geq-' + idx + '-val');
    if (vl) {
        var v = parseFloat(value);
        vl.textContent = (v > 0 ? '+' : '') + v;
    }
}
function toggleAudioEffectsMenu() {
    var modal = document.getElementById('audio-effects-modal');
    if (!modal)
        return;
    if (modal.style.display === 'flex') {
        closeAudioEffectsMenu();
        return;
    }
    modal.style.display = 'flex';
    if (!audioFX)
        initAudioEffects();
    if (audioFX.ctx && audioFX.ctx.state === 'suspended')
        audioFX.ctx.resume().catch(function () { });
    // 打开音效菜单时，如果还没接入播放器，自动尝试接入（用户点击按钮属于有效手势）
    if (!audioFXAttached && window._playerInstance) {
        attachAudioEffects(window._playerInstance);
    }
    if (!document.getElementById('fx-geq-0'))
        buildGEQSliders();
    syncFxUI();
}
function closeAudioEffectsMenu(e) {
    if (e && e.target.id !== 'audio-effects-modal' && !e.target.classList.contains('modal-close'))
        return;
    document.getElementById('audio-effects-modal').style.display = 'none';
}
// ===== 键盘快捷键 =====
var keyHoldTimer = null;
var keyHoldInterval = null;
var keyDownTime = 0;
document.addEventListener('keydown', function (e) {
    // 输入框聚焦时不响应
    var tag = e.target.tagName;
    if (tag === 'INPUT' || tag === 'TEXTAREA' || e.target.isContentEditable)
        return;
    var player = window._playerInstance;
    if (!player)
        return;
    // 防止重复触发
    if (e.repeat)
        return;
    switch (e.key) {
        case 'ArrowRight':
            e.preventDefault();
            if (keyHoldTimer)
                return;
            keyDownTime = Date.now();
            keyHoldTimer = setTimeout(function () {
                // 长按：连续快进
                keyHoldInterval = setInterval(function () {
                    player.currentTime(player.currentTime() + 3);
                }, 200);
            }, 500);
            break;
        case 'ArrowLeft':
            e.preventDefault();
            if (keyHoldTimer)
                return;
            keyDownTime = Date.now();
            keyHoldTimer = setTimeout(function () {
                // 长按：连续快退
                keyHoldInterval = setInterval(function () {
                    player.currentTime(Math.max(0, player.currentTime() - 3));
                }, 200);
            }, 500);
            break;
        case ' ':
            e.preventDefault();
            if (player.paused())
                player.play();
            else
                player.pause();
            break;
        case 'ArrowUp':
            e.preventDefault();
            player.volume(Math.min(1, player.volume() + 0.1));
            break;
        case 'ArrowDown':
            e.preventDefault();
            player.volume(Math.max(0, player.volume() - 0.1));
            break;
        case 'f':
        case 'F':
            e.preventDefault();
            if (player.isFullscreen())
                player.exitFullscreen();
            else
                player.requestFullscreen();
            break;
        case 'm':
        case 'M':
            e.preventDefault();
            player.muted(!player.muted());
            break;
    }
});
document.addEventListener('keyup', function (e) {
    var player = window._playerInstance;
    if (!player)
        return;
    if (e.key === 'ArrowRight' || e.key === 'ArrowLeft') {
        if (keyHoldTimer) {
            clearTimeout(keyHoldTimer);
            keyHoldTimer = null;
            // 短按：快进/快退5秒
            if (Date.now() - keyDownTime < 500) {
                if (e.key === 'ArrowRight') {
                    player.currentTime(player.currentTime() + 5);
                }
                else {
                    player.currentTime(Math.max(0, player.currentTime() - 5));
                }
            }
        }
        if (keyHoldInterval) {
            clearInterval(keyHoldInterval);
            keyHoldInterval = null;
        }
    }
});
