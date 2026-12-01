/* transition.js - 页面过渡动画 + 滑动效果 + 音效/控件显隐 */
/* 职责：音效引擎接入与 UI、xgplayer 顶部/底部控件自动隐藏（跟随控件过渡） */
/* 来源：从 player_swipe_inline.js 和 player_swipe_xg_inline.js 抽取 */
/* 注意：保留全局作用域，因 HTML 中 onclick 等内联事件需访问全局函数 */

// ====================================================================
// 音效系统（与 player_mobile.html 统一的 WebAudio 音效）
// 来自 player_swipe_inline.js
// ====================================================================
function initMfx() {
    if (mfx) return;
    mfx = new AudioFXEngine({ storageKey: MFX_KEY });
    mfx.init();
    mfx.load();
}

function findMfxVideoEl() {
    var vidEl = null;
    if (window._playerInstance && window._playerInstance.tech_ && window._playerInstance.tech_.el_) {
        vidEl = window._playerInstance.tech_.el();
    } else if (window._playerInstance && window._playerInstance.el_) {
        try { vidEl = window._playerInstance.el().querySelector('video'); } catch(e) {}
    }
    if (!vidEl) vidEl = document.querySelector('.video-js video') || document.querySelector('video');
    return vidEl;
}

function attachMfx() {
    if (!mfx) initMfx();
    if (mfxAttached) return;
    var vidEl = findMfxVideoEl();
    if (!vidEl) return;
    var getter = function() {
        try {
            if (window._playerInstance && typeof window._playerInstance.volume === 'function') {
                return window._playerInstance.volume();
            }
        } catch(e) {}
        return 1;
    };
    // attach 异步接入（resume 落定后完成），同步 false ≠ 最终失败——
    // 绑定频谱等收尾统一放 onDone 回调（2026-09-29 缺陷 D 修复）
    mfx.attach(vidEl, getter, function(ok) {
        mfxAttached = ok;
        if (ok) {
            var canvas = document.getElementById('mfx-visualizer');
            if (canvas) mfx.bindVisualizer(canvas);
            try { mfx.update(); } catch (e) {}
        } else {
            console.warn('刷视频音效暂未接入（下次手势内重试）');
        }
    });
    mfxAttached = mfx.attached;
}

// UI 操作函数
function mfxSetEffect(type, value) {
    if (!mfx) initMfx();
    mfx.setEffect(type, value);
    var valEl = document.getElementById('mfx-' + type + '-val');
    if (valEl) valEl.textContent = type === 'balance' ? value : value + '%';
    // 拖滑块自动接入音效
    if (!mfxAttached) attachMfx();
}

function mfxApplyPreset(name) {
    if (!mfx) initMfx();
    if (!mfxAttached) attachMfx();
    mfx.applyPreset(name);
    mfxSyncUI();
}

function mfxSetReverb(preset, wet) {
    if (!mfx) initMfx();
    if (!mfxAttached) attachMfx();
    mfx.setReverb(preset, wet);
    var wetEl = document.getElementById('mfx-wet');
    var wetVal = document.getElementById('mfx-wet-val');
    if (wetEl) wetEl.value = Math.round(wet * 100);
    if (wetVal) wetVal.textContent = Math.round(wet * 100) + '%';
}

function mfxSetWet(value) {
    if (!mfx) return;
    var wet = parseInt(value) / 100;
    mfx.setReverb(mfx.reverbPreset, wet);
    var wetVal = document.getElementById('mfx-wet-val');
    if (wetVal) wetVal.textContent = value + '%';
}

function mfxToggleBypass() {
    if (!mfx) return;
    var bypassed = mfx.toggleBypass();
    var btn = document.getElementById('mfx-bypass-btn');
    if (btn) {
        btn.textContent = bypassed ? '恢复' : 'A/B 对比';
        btn.style.background = bypassed ? 'var(--accent)' : '';
        btn.style.color = bypassed ? '#fff' : '';
    }
}

function mfxSetGEQ(idx, value) {
    if (!mfx) return;
    mfx.setGEQBand(idx, parseFloat(value));
    var vl = document.getElementById('mfx-geq-' + idx + '-val');
    if (vl) {
        var v = parseFloat(value);
        vl.textContent = (v > 0 ? '+' : '') + v;
    }
}

function mfxSyncUI() {
    if (!mfx) return;
    ['bass','vocal','treble','balance'].forEach(function(t) {
        var sl = document.getElementById('mfx-' + t);
        var vl = document.getElementById('mfx-' + t + '-val');
        if (sl) sl.value = mfx.effects[t] || 0;
        if (vl) vl.textContent = t === 'balance' ? (mfx.effects[t] || 0) : (mfx.effects[t] || 0) + '%';
    });
    mfx.geq.forEach(function(v, i) {
        var sl = document.getElementById('mfx-geq-' + i);
        var vl = document.getElementById('mfx-geq-' + i + '-val');
        if (sl) sl.value = v;
        if (vl) vl.textContent = (v > 0 ? '+' : '') + v;
    });
    var wetEl = document.getElementById('mfx-wet');
    var wetVal = document.getElementById('mfx-wet-val');
    if (wetEl) wetEl.value = Math.round(mfx.wetGain * 100);
    if (wetVal) wetVal.textContent = Math.round(mfx.wetGain * 100) + '%';
    var btn = document.getElementById('mfx-bypass-btn');
    if (btn) {
        btn.textContent = mfx.bypassed ? '恢复' : 'A/B 对比';
        btn.style.background = mfx.bypassed ? 'var(--accent)' : '';
        btn.style.color = mfx.bypassed ? '#fff' : '';
    }
}

function buildMfxGEQSliders() {
    var container = document.getElementById('mfx-geq-container');
    if (!container) return;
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
    if (!modal) return;
    if (modal.classList.contains('show')) {
        closeAudioEffectMenu();
        return;
    }
    modal.classList.add('show');
    if (!mfx) initMfx();
    if (mfx.ctx && mfx.ctx.state === 'suspended') mfx.ctx.resume().catch(function(){});
    // 打开音效菜单时，如果还没接入播放器，自动尝试接入（用户点击按钮属于有效手势）
    if (!mfxAttached && typeof attachMfx === 'function') attachMfx();
    if (!document.getElementById('mfx-geq-0')) buildMfxGEQSliders();
    mfxSyncUI();
}

function closeAudioEffectMenu(e) {
    if (e && e.target.id !== 'audio-effect-modal' && !e.target.classList.contains('modal-close')) return;
    document.getElementById('audio-effect-modal').classList.remove('show');
}

// 兼容旧调用
function toggleAudioEffectEnabled() {}
function disableAudioEffect() {}
function applyAudioEffect() { if (!mfxAttached) attachMfx(); }

// 视频切换后重新绑定音效
function rebindAudioEffectAfterVideoSwitch() {
    if (mfx && mfxAttached) {
        mfxAttached = false;
        mfx.attached = false;
        mfx.source = null;
        mfx.mediaEl = null;
        setTimeout(function() { attachMfx(); }, 500);
    }
}

// ====================================================================
// xgplayer 顶部/底部按钮自动隐藏（跟随 xgplayer 控件）
// 来自 player_swipe_xg_inline.js
// ====================================================================
function showSwipeControls() {
    const topBar = document.querySelector('.swipe-top-bar');
    const bottomBar = document.querySelector('.swipe-bottom-bar');
    if (topBar) topBar.classList.remove('auto-hidden');
    if (bottomBar) bottomBar.classList.remove('auto-hidden');
    clearTimeout(swipeHideTimer);
    swipeHideTimer = setTimeout(hideSwipeControls, 3000);
}
function hideSwipeControls() {
    const topBar = document.querySelector('.swipe-top-bar');
    const bottomBar = document.querySelector('.swipe-bottom-bar');
    if (topBar) topBar.classList.add('auto-hidden');
    if (bottomBar) bottomBar.classList.add('auto-hidden');
}
