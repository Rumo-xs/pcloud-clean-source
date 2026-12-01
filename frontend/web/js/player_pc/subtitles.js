/* subtitles.js - 字幕管理（字幕选择/样式调整/搜索） */
/* 拆分自 player_pc_inline.js */
function getSubtitleSettings() {
    try {
        var saved = localStorage.getItem('subtitleSettings');
        if (saved)
            return Object.assign({}, DEFAULT_SUBTITLE_SETTINGS, JSON.parse(saved));
    }
    catch (e) { }
    return Object.assign({}, DEFAULT_SUBTITLE_SETTINGS);
}
function saveSubtitleSettings(settings) {
    try {
        localStorage.setItem('subtitleSettings', JSON.stringify(settings));
    }
    catch (e) { }
}
function hexToRgb(hex) {
    var result = /^#?([a-f\d]{2})([a-f\d]{2})([a-f\d]{2})$/i.exec(hex);
    return result ? { r: parseInt(result[1], 16), g: parseInt(result[2], 16), b: parseInt(result[3], 16) } : { r: 0, g: 0, b: 0 };
}
function applySubtitleSettings() {
    var settings = getSubtitleSettings();
    var styleEl = document.getElementById('subtitle-dynamic-style');
    if (!styleEl)
        return;
    var bgRgb = hexToRgb(settings.bgColor);
    var bgAlpha = settings.bgOpacity / 100;
    var bgWithAlpha = 'rgba(' + bgRgb.r + ', ' + bgRgb.g + ', ' + bgRgb.b + ', ' + bgAlpha + ')';
    var textShadow = 'none';
    if (settings.textShadow === 'small') {
        textShadow = '0 0 1px #000, 0 0 2px #000';
    }
    else if (settings.textShadow === 'medium') {
        textShadow = '0 0 2px #000, 0 0 4px #000, 1px 1px 2px #000';
    }
    else if (settings.textShadow === 'large') {
        textShadow = '0 0 3px #000, 0 0 6px #000, 2px 2px 4px #000, -1px -1px 2px #000';
    }
    var bottomPad = settings.position;
    var css = '';
    css += '#video-container video::cue,\n#my-video::cue,\nvideo::cue {\n';
    css += '    font-family: ' + settings.fontFamily + ' !important;\n';
    css += '    font-size: ' + settings.fontSize + 'px !important;\n';
    css += '    color: ' + settings.textColor + ' !important;\n';
    css += '    background-color: ' + bgWithAlpha + ' !important;\n';
    css += '    background: ' + bgWithAlpha + ' !important;\n';
    css += '    font-weight: ' + settings.fontWeight + ' !important;\n';
    css += '    text-shadow: ' + textShadow + ' !important;\n';
    css += '    line-height: 1.4 !important;\n';
    css += '    padding: 2px 6px !important;\n';
    css += '    border-radius: 4px !important;\n';
    css += '    opacity: 1 !important;\n';
    css += '}\n';
    css += '#video-container video::-webkit-media-text-track-container,\nvideo::-webkit-media-text-track-container {\n';
    css += '    bottom: ' + bottomPad + '% !important;\n';
    css += '    top: auto !important;\n';
    css += '    transform: none !important;\n';
    css += '}\n';
    css += '#video-container video::-webkit-media-text-track-display {\n';
    css += '    bottom: 0 !important;\n';
    css += '    top: auto !important;\n';
    css += '    transform: none !important;\n';
    css += '}\n';
    css += '.video-js .vjs-text-track-display,\n#video-container .vjs-text-track-display {\n';
    css += '    bottom: ' + bottomPad + '% !important;\n';
    css += '    top: auto !important;\n';
    css += '    height: auto !important;\n';
    css += '    pointer-events: none !important;\n';
    css += '}\n';
    css += '.video-js .vjs-text-track-cue,\n.video-js .vjs-text-track-cue div,\n#video-container .vjs-text-track-cue {\n';
    css += '    font-family: ' + settings.fontFamily + ' !important;\n';
    css += '    font-size: ' + settings.fontSize + 'px !important;\n';
    css += '    color: ' + settings.textColor + ' !important;\n';
    css += '    background-color: ' + bgWithAlpha + ' !important;\n';
    css += '    background: ' + bgWithAlpha + ' !important;\n';
    css += '    font-weight: ' + settings.fontWeight + ' !important;\n';
    css += '    text-shadow: ' + textShadow + ' !important;\n';
    css += '    padding: 2px 6px !important;\n';
    css += '    border-radius: 4px !important;\n';
    css += '}\n';
    css += 'video::cue(c.chinese) { font-size: 1.8em !important; font-weight: bold !important; line-height: 1.2 !important; }\n';
    css += 'video::cue(c.original) { font-size: 0.6em !important; font-weight: normal !important; line-height: 1.2 !important; opacity: 0.85 !important; }\n';
    css += '.video-js .vjs-text-track-cue div c.chinese,\n#video-container .vjs-text-track-cue div c.chinese { font-size: 1.8em !important; font-weight: bold !important; line-height: 1.2 !important; display: block !important; }\n';
    css += '.video-js .vjs-text-track-cue div c.original,\n#video-container .vjs-text-track-cue div c.original { font-size: 0.6em !important; font-weight: normal !important; line-height: 1.2 !important; opacity: 0.85 !important; display: block !important; }\n';
    styleEl.textContent = css;
    var trackDisplays = document.querySelectorAll('#video-container .vjs-text-track-display');
    trackDisplays.forEach(function (el) {
        try {
            el.style.setProperty('bottom', bottomPad + '%', 'important');
            el.style.setProperty('top', 'auto', 'important');
            el.style.pointerEvents = 'none';
        }
        catch (e) { }
    });
}
function openSubtitleSettings() {
    var modal = document.getElementById('subtitle-menu-modal');
    if (modal) {
        modal.style.display = 'none';
        modal.classList.remove('control-bar-mode');
        modal.style.background = '';
        modal.style.backdropFilter = '';
        modal.style.webkitBackdropFilter = '';
        modal.style.pointerEvents = '';
        var panel = modal.querySelector('.modal-panel');
        if (panel) {
            panel.style.bottom = '';
            panel.style.right = '';
            panel.style.pointerEvents = '';
        }
    }
    var settings = getSubtitleSettings();
    document.getElementById('sub-font-size').value = settings.fontSize;
    document.getElementById('sub-font-size-val').textContent = settings.fontSize + 'px';
    document.getElementById('sub-font-family').value = settings.fontFamily;
    document.getElementById('sub-position').value = settings.position;
    document.getElementById('sub-position-val').textContent = settings.position + '%';
    document.getElementById('sub-text-color').value = settings.textColor;
    document.getElementById('sub-text-color-val').textContent = settings.textColor;
    document.getElementById('sub-bg-color').value = settings.bgColor;
    document.getElementById('sub-bg-color-val').textContent = settings.bgColor;
    document.getElementById('sub-bg-opacity').value = settings.bgOpacity;
    document.getElementById('sub-bg-opacity-val').textContent = settings.bgOpacity + '%';
    document.getElementById('sub-font-weight').value = settings.fontWeight;
    document.getElementById('sub-text-shadow').value = settings.textShadow;
    document.getElementById('subtitle-settings-modal').style.display = 'flex';
}
function closeSubtitleSettings(e) {
    if (e && e.target.id !== 'subtitle-settings-modal')
        return;
    document.getElementById('subtitle-settings-modal').style.display = 'none';
}
function updateSubtitleSetting(key, value) {
    var settings = getSubtitleSettings();
    settings[key] = value;
    saveSubtitleSettings(settings);
    applySubtitleSettings();
    var valEl = document.getElementById('sub-' + key.replace(/([A-Z])/g, '-$1').toLowerCase() + '-val');
    if (valEl) {
        if (key === 'fontSize')
            valEl.textContent = value + 'px';
        else if (key === 'position')
            valEl.textContent = value + '%';
        else if (key === 'bgOpacity')
            valEl.textContent = value + '%';
        else
            valEl.textContent = value;
    }
}
function resetSubtitleSettings() {
    saveSubtitleSettings(DEFAULT_SUBTITLE_SETTINGS);
    applySubtitleSettings();
    var s = DEFAULT_SUBTITLE_SETTINGS;
    document.getElementById('sub-font-size').value = s.fontSize;
    document.getElementById('sub-font-size-val').textContent = s.fontSize + 'px';
    document.getElementById('sub-font-family').value = s.fontFamily;
    document.getElementById('sub-position').value = s.position;
    document.getElementById('sub-position-val').textContent = s.position + '%';
    document.getElementById('sub-text-color').value = s.textColor;
    document.getElementById('sub-text-color-val').textContent = s.textColor;
    document.getElementById('sub-bg-color').value = s.bgColor;
    document.getElementById('sub-bg-color-val').textContent = s.bgColor;
    document.getElementById('sub-bg-opacity').value = s.bgOpacity;
    document.getElementById('sub-bg-opacity-val').textContent = s.bgOpacity + '%';
    document.getElementById('sub-font-weight').value = s.fontWeight;
    document.getElementById('sub-text-shadow').value = s.textShadow;
}
applySubtitleSettings();
function disableSubtitles() {
    activeSubtitleLabel = null;
    currentSubtitleUrl = null;
    var player = window._playerInstance;
    if (player && player.remoteTextTracks) {
        try {
            var tracks = player.remoteTextTracks();
            for (var i = tracks.length - 1; i >= 0; i--) {
                player.removeRemoteTextTrack(tracks[i]);
            }
        }
        catch (e) { }
    }
    closeSubtitleMenu();
}
function loadSpecificSubtitle(label, url) {
    activeSubtitleLabel = label;
    currentSubtitleUrl = url;
    var player = window._playerInstance;
    if (!player)
        return;
    try {
        // 移除旧的远程字幕轨道
        var prev = player.remoteTextTracks ? player.remoteTextTracks() : [];
        for (var i = prev.length - 1; i >= 0; i--) {
            player.removeRemoteTextTrack(prev[i]);
        }
        var srclang = 'zh';
        if (label.indexOf('原版') >= 0)
            srclang = 'ja';
        // 通过 Video.js API 添加字幕
        player.addRemoteTextTrack({
            kind: 'subtitles',
            label: label,
            srclang: srclang,
            src: url,
            default: true
        }, true);
        // 确保字幕轨道激活
        setTimeout(function () {
            try {
                var tracks = player.textTracks();
                for (var i = 0; i < tracks.length; i++) {
                    tracks[i].mode = (tracks[i].label === label) ? 'showing' : 'hidden';
                }
                console.log('字幕轨道已激活:', label, '轨道数:', tracks.length);
            }
            catch (e) {
                console.warn('激活字幕轨道失败:', e);
            }
        }, 600);
    }
    catch (e) {
        console.error('加载字幕失败:', e);
    }
    closeSubtitleMenu();
}
let _subtitlePollTimer = null;
function toggleSubtitleMenu() {
    var modal = document.getElementById('subtitle-menu-modal');
    if (!modal)
        return;
    if (modal.style.display === 'flex') {
        closeSubtitleMenu();
        return;
    }
    var mainView = document.getElementById('subtitle-menu-main');
    var onlineView = document.getElementById('subtitle-menu-online');
    var filesView = document.getElementById('subtitle-menu-files');
    var title = document.getElementById('subtitle-menu-title');
    if (mainView)
        mainView.style.display = 'block';
    if (onlineView)
        onlineView.style.display = 'none';
    if (filesView)
        filesView.style.display = 'none';
    if (title)
        title.textContent = '字幕';
    var dyn = document.getElementById('subtitle-menu-dynamic');
    if (availableSubtitles.length > 0) {
        var order = ['原版字幕', '中文翻译', '双语字幕'];
        var sorted = availableSubtitles.slice().sort(function (a, b) {
            var ai = order.indexOf(a.label);
            var bi = order.indexOf(b.label);
            return (ai < 0 ? 99 : ai) - (bi < 0 ? 99 : bi);
        });
        dyn.innerHTML = sorted.map(function (sub) {
            return '<div class="sub-menu-item' + (activeSubtitleLabel === sub.label ? ' active' : '') + '" onclick="loadSpecificSubtitle(\'' + sub.label + '\', \'' + sub.url + '\')">' + sub.label + '</div>';
        }).join('');
    }
    else {
        dyn.innerHTML = '<div class="sub-menu-item" style="opacity:0.5;cursor:default;">暂无字幕</div>';
    }
    updateSubtitleMenuProgress();
    modal.style.display = 'flex';
}
function updateSubtitleMenuProgress() {
    var progEl = document.getElementById('subtitle-menu-progress');
    var genBtn = document.getElementById('subtitle-menu-generate-btn');
    if (!progEl || !genBtn)
        return;
    if (subtitleTaskId) {
        progEl.style.display = 'block';
        genBtn.style.display = 'none';
        startSubtitleMenuPolling();
    }
    else {
        progEl.style.display = 'none';
        genBtn.style.display = '';
        stopSubtitleMenuPolling();
    }
}
function startSubtitleMenuPolling() {
    stopSubtitleMenuPolling();
    if (!subtitleTaskId)
        return;
    function poll() {
        fetch('/api/video/subtitle/progress', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ task_id: subtitleTaskId })
        }).then(function (r) { return r.json(); }).then(function (data) {
            var bar = document.getElementById('subtitle-menu-bar');
            var pct = document.getElementById('subtitle-menu-pct');
            var statusEl = document.getElementById('subtitle-menu-status');
            var detailEl = document.getElementById('subtitle-menu-detail');
            var progress = data.progress || 0;
            if (bar)
                bar.style.width = progress + '%';
            if (pct)
                pct.textContent = Math.round(progress) + '%';
            var statusText = '处理中...';
            if (data.status === 'queued')
                statusText = '排队中...';
            else if (data.status === 'running')
                statusText = '生成中...';
            else if (data.status === 'completed')
                statusText = '已完成';
            else if (data.status === 'failed')
                statusText = '失败';
            else if (data.status === 'cancelled')
                statusText = '已取消';
            if (statusEl)
                statusEl.textContent = statusText;
            if (detailEl)
                detailEl.textContent = data.detail || '';
            if (data.status === 'completed') {
                stopSubtitleMenuPolling();
                setTimeout(function () {
                    subtitleTaskId = null;
                    updateSubtitleMenuProgress();
                    checkSubtitleStatus();
                }, 2000);
            }
            else if (data.status === 'failed' || data.status === 'cancelled') {
                stopSubtitleMenuPolling();
                subtitleTaskId = null;
                setTimeout(updateSubtitleMenuProgress, 1000);
            }
        }).catch(function () { });
    }
    poll();
    _subtitlePollTimer = setInterval(poll, 1000);
}
function stopSubtitleMenuPolling() {
    if (_subtitlePollTimer) {
        clearInterval(_subtitlePollTimer);
        _subtitlePollTimer = null;
    }
}
function cancelSubtitleTaskFromMenu() {
    if (subtitleTaskId) {
        fetch('/api/video/subtitle/cancel', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ task_id: subtitleTaskId })
        }).catch(function () { });
    }
}
function closeSubtitleMenu(e) {
    if (e && e.target.id !== 'subtitle-menu-modal' && !e.target.classList.contains('modal-close'))
        return;
    document.getElementById('subtitle-menu-modal').style.display = 'none';
    stopSubtitleMenuPolling();
}
function requestSubtitle() {
    document.getElementById('subtitle-menu-modal').style.display = 'none';
    initSubLangEngineUI();
    document.getElementById('subtitle-lang-modal').style.display = 'flex';
}
function closeSubtitleLangModal(e) {
    if (e && e.target.id !== 'subtitle-lang-modal' && !e.target.classList.contains('modal-close'))
        return;
    document.getElementById('subtitle-lang-modal').style.display = 'none';
}
// ===== 播放器字幕弹窗：识别引擎选择（vivo 插件可选） =====
// 插件可用性与源语种能力统一由 VivoCaps 提供（后端 /api/plugin/status 下发，
// 跟随插件版本自动更新）；插件缺失时入口保持隐藏，行为同旧版。
var _subLangVivoReady = false;
// 能力模块未引入时视为“未知能力” → 不禁用任何语言，避免误伤
function _subVivoAllows(lang) {
    return (typeof VivoCaps !== 'undefined') ? VivoCaps.allows(lang) : true;
}
function initSubLangEngineUI() {
    if (_subLangVivoReady)
        return;
    if (typeof VivoCaps === 'undefined')
        return;
    VivoCaps.load(function (caps) {
        if (!caps)
            return; // 未检测到插件：保持隐藏，行为同旧版
        _subLangVivoReady = true;
        var wrap = document.getElementById('sub-lang-engine-wrap');
        if (wrap)
            wrap.style.display = 'block';
        onSubLangEngineChange();
    });
}
function onSubLangEngineChange() {
    var sel = document.getElementById('sub-lang-engine');
    var vivo = _subLangVivoReady && sel && sel.value === 'vivo';
    // vivo 下禁用插件不支持的语言选项（如越南语/阿拉伯语），并加灰提示
    document.querySelectorAll('#subtitle-lang-modal .lang-option').forEach(function (lb) {
        var input = lb.querySelector('input[name="source_lang"]');
        if (!input)
            return;
        var blocked = vivo && !_subVivoAllows(input.value);
        input.disabled = blocked;
        lb.style.opacity = blocked ? '0.4' : '';
        lb.style.pointerEvents = blocked ? 'none' : '';
    });
    if (vivo) {
        var checked = document.querySelector('#subtitle-lang-modal input[name="source_lang"]:checked');
        if (checked && !_subVivoAllows(checked.value)) {
            var auto = document.querySelector('#subtitle-lang-modal input[name="source_lang"][value=""]');
            if (auto)
                auto.checked = true;
        }
    }
    var hint = document.getElementById('sub-lang-engine-hint');
    if (hint) {
        hint.textContent = vivo
            ? ((typeof VivoCaps !== 'undefined') ? VivoCaps.hint() : '')
            : '';
    }
}
function confirmSubtitleLang() {
    var radios = document.querySelectorAll('input[name="source_lang"]');
    var sourceLang = '';
    radios.forEach(function (r) { if (r.checked)
        sourceLang = r.value; });
    closeSubtitleLangModal();
    var payload = { video_path: currentVideoPath, source_lang: sourceLang };
    // 识别引擎：vivo 仅在插件可用且被选中时携带
    var engSel = document.getElementById('sub-lang-engine');
    if (_subLangVivoReady && engSel && engSel.value === 'vivo')
        payload.provider = 'vivo';
    fetch('/api/video/subtitle/request', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload)
    }).then(function (r) { return r.json(); }).then(function (data) {
        if (data.success) {
            subtitleTaskId = data.task_id;
            toggleSubtitleMenu();
        }
        else {
            showAlert(data.error || '请求失败');
        }
    }).catch(function () {
        showAlert('网络错误');
    });
}
function showSubtitleProgress(taskId) {
    var modal = document.getElementById('subtitle-progress-modal');
    if (!modal)
        return;
    modal.style.display = 'flex';
    function poll() {
        fetch('/api/video/subtitle/progress', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ task_id: taskId })
        }).then(function (r) { return r.json(); }).then(function (data) {
            var pbar = document.getElementById('subtitle-pbar');
            var pinfo = document.getElementById('subtitle-pinfo');
            var pdetail = document.getElementById('subtitle-pdetail');
            var logBox = document.getElementById('subtitle-log-box');
            if (pbar)
                pbar.style.width = (data.progress || 0) + '%';
            if (pinfo)
                pinfo.textContent = data.status || '处理中...';
            if (pdetail)
                pdetail.textContent = data.detail || '';
            // 更新日志区域
            if (logBox && data.logs && data.logs.length > 0) {
                var wasAtBottom = logBox.scrollHeight - logBox.scrollTop - logBox.clientHeight < 30;
                logBox.innerHTML = data.logs.map(function (l) {
                    var color = '#aaa';
                    if (l.indexOf('完成') >= 0 || l.indexOf('成功') >= 0)
                        color = '#4caf50';
                    else if (l.indexOf('失败') >= 0 || l.indexOf('错误') >= 0 || l.indexOf('异常') >= 0)
                        color = '#f85149';
                    else if (l.indexOf('进度') >= 0)
                        color = '#5b9cf5';
                    else if (l.indexOf('翻译') >= 0)
                        color = '#ffa500';
                    return '<div style="color:' + color + ';">' + l + '</div>';
                }).join('');
                // 自动滚动到底部
                if (wasAtBottom) {
                    logBox.scrollTop = logBox.scrollHeight;
                }
            }
            if (data.status === 'completed') {
                clearInterval(pollTimer);
                if (pinfo)
                    pinfo.innerHTML = '<img src="/icons/ic_success.svg" alt="" class="icon-sm"> 字幕生成完成！';
                if (pdetail)
                    pdetail.textContent = '';
                setTimeout(function () {
                    modal.style.display = 'none';
                    checkSubtitleStatus();
                }, 2000);
            }
            else if (data.status === 'failed') {
                clearInterval(pollTimer);
                if (pinfo)
                    pinfo.innerHTML = '<img src="/icons/ic_error.svg" alt="" class="icon-sm"> 生成失败';
                if (pdetail)
                    pdetail.textContent = data.error || '未知错误';
            }
            else if (data.status === 'cancelled') {
                clearInterval(pollTimer);
                if (pinfo)
                    pinfo.textContent = '已取消';
            }
        }).catch(function () {
            setTimeout(poll, 1000);
        });
    }
    var pollTimer = setInterval(poll, 1000);
    poll();
}
function closeSubtitleProgress(e) {
    if (e && e.target.id !== 'subtitle-progress-modal' && !e.target.classList.contains('modal-close'))
        return;
    document.getElementById('subtitle-progress-modal').style.display = 'none';
}
function cancelSubtitleTask() {
    if (subtitleTaskId) {
        fetch('/api/video/subtitle/cancel', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ task_id: subtitleTaskId })
        }).catch(function () { });
    }
    document.getElementById('subtitle-progress-modal').style.display = 'none';
}
// ===== 联网字幕搜索功能 =====
let _onlineSubtitles = [];
var _onlineSubtitleEnabled = true;
// 检查联网搜索字幕功能是否开启
function checkOnlineSubtitleStatus() {
    fetch('/api/subtitle/status').then(function (r) { return r.json(); }).then(function (data) {
        _onlineSubtitleEnabled = data.online_subtitle_enabled !== false;
        updateOnlineSubtitleVisibility();
    }).catch(function () {
        // 请求失败时默认显示
        _onlineSubtitleEnabled = true;
        updateOnlineSubtitleVisibility();
    });
}
function updateOnlineSubtitleVisibility() {
    var display = _onlineSubtitleEnabled ? '' : 'none';
    // 右侧面板的联网找字幕区域
    var section = document.getElementById('online-subtitle-section');
    if (section)
        section.style.display = display;
    // 字幕菜单中的联网搜索入口
    var menuItems = document.querySelectorAll('[onclick="showOnlineSubtitleView()"]');
    menuItems.forEach(function (el) { el.style.display = display; });
}
function openOnlineSubtitleSearch() {
    if (!_onlineSubtitleEnabled)
        return;
    toggleSubtitleMenu();
    setTimeout(function () { showOnlineSubtitleView(); }, 100);
}
function showOnlineSubtitleView() {
    if (!_onlineSubtitleEnabled)
        return;
    var mainView = document.getElementById('subtitle-menu-main');
    var onlineView = document.getElementById('subtitle-menu-online');
    var title = document.getElementById('subtitle-menu-title');
    if (!mainView || !onlineView)
        return;
    mainView.style.display = 'none';
    onlineView.style.display = 'block';
    if (title)
        title.innerHTML = '<img src="/icons/ic_search.svg" alt="" class="icon-sm"> 联网搜索字幕';
    var input = document.getElementById('online-sub-search-input');
    if (input && currentVideoPath) {
        var name = currentVideoPath.split('/').pop();
        input.value = name.replace(/\.[^.]+$/, '');
    }
    document.getElementById('online-sub-result').innerHTML = '<div style="padding:32px;text-align:center;color:var(--text3);font-size:13px;">点击"搜索"按钮查找在线字幕</div>';
    document.getElementById('online-sub-status').textContent = '';
}
function backToSubtitleMainMenu() {
    var mainView = document.getElementById('subtitle-menu-main');
    var onlineView = document.getElementById('subtitle-menu-online');
    var filesView = document.getElementById('subtitle-menu-files');
    var title = document.getElementById('subtitle-menu-title');
    if (!mainView)
        return;
    mainView.style.display = 'block';
    if (onlineView)
        onlineView.style.display = 'none';
    if (filesView)
        filesView.style.display = 'none';
    if (title)
        title.textContent = '字幕';
}
function showSubtitleFileListView() {
    var mainView = document.getElementById('subtitle-menu-main');
    var filesView = document.getElementById('subtitle-menu-files');
    var title = document.getElementById('subtitle-menu-title');
    if (!mainView || !filesView)
        return;
    mainView.style.display = 'none';
    filesView.style.display = 'block';
    if (title)
        title.innerHTML = '<img src="/icons/ic_folder.svg" alt="" class="icon-sm"> 选择字幕文件';
    loadSubtitleFileList();
}
var _availableSubtitleFiles = [];
function loadSubtitleFileList() {
    var listEl = document.getElementById('subtitle-file-list');
    if (!listEl)
        return;
    listEl.innerHTML = '<div style="padding:32px;text-align:center;color:var(--text3);font-size:13px;">加载中...</div>';
    fetch('/api/video/subtitle/list', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ video_path: currentVideoPath })
    }).then(function (r) { return r.json(); }).then(function (data) {
        var files = data.files || [];
        _availableSubtitleFiles = files;
        renderSubtitleFileList(files);
    }).catch(function (err) {
        listEl.innerHTML = '<div style="padding:32px;text-align:center;color:var(--danger);font-size:13px;">加载失败</div>';
    });
}
function renderSubtitleFileList(files) {
    var listEl = document.getElementById('subtitle-file-list');
    if (!listEl)
        return;
    if (!files || files.length === 0) {
        listEl.innerHTML = '<div style="padding:32px;text-align:center;color:var(--text3);font-size:13px;">该视频暂无字幕文件</div>';
        return;
    }
    var html = '';
    for (var i = 0; i < files.length; i++) {
        var f = files[i];
        var isActive = activeSubtitleLabel === f.filename ||
            activeSubtitleLabel === f.rel_path ||
            (currentSubtitleUrl && currentSubtitleUrl.indexOf(f.filename) >= 0);
        var ext = (f.ext || f.filename.split('.').pop()).toUpperCase();
        var sizeStr = formatFileSize(f.size);
        html += '<div class="sub-menu-item' + (isActive ? ' active' : '') + '" onclick="selectSubtitleFile(' + i + ')">' +
            '<span style="flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">' + f.filename + '</span>' +
            '<span style="font-size:11px;color:var(--text3);margin-left:8px;white-space:nowrap;">' + ext + ' · ' + sizeStr + '</span>' +
            '</div>';
    }
    listEl.innerHTML = html;
}
function formatFileSize(bytes) {
    if (!bytes || bytes === 0)
        return '0B';
    if (bytes < 1024)
        return bytes + 'B';
    if (bytes < 1048576)
        return (bytes / 1024).toFixed(1) + 'KB';
    return (bytes / 1048576).toFixed(1) + 'MB';
}
function selectSubtitleFile(index) {
    var f = _availableSubtitleFiles[index];
    if (!f || !f.url)
        return;
    loadSpecificSubtitle(f.filename, f.url);
    closeSubtitleMenu();
}
function searchOnlineSubtitles() {
    var input = document.getElementById('online-sub-search-input');
    var keyword = input ? input.value.trim() : '';
    if (!keyword && currentVideoPath) {
        keyword = currentVideoPath.split('/').pop().replace(/\.[^.]+$/, '');
    }
    if (!keyword) {
        showAlert('请输入搜索关键词');
        return;
    }
    var btn = document.getElementById('online-sub-search-btn');
    var resultEl = document.getElementById('online-sub-result');
    var statusEl = document.getElementById('online-sub-status');
    btn.disabled = true;
    btn.textContent = '搜索中...';
    resultEl.innerHTML = '<div style="padding:32px;text-align:center;color:var(--text3);font-size:13px;">正在搜索...</div>';
    statusEl.textContent = '';
    fetch('/api/subtitle/search', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ keyword: keyword, video_path: currentVideoPath })
    }).then(function (r) { return r.json(); }).then(function (data) {
        btn.disabled = false;
        btn.textContent = '搜索';
        if (data.success && data.subtitles && data.subtitles.length > 0) {
            _onlineSubtitles = data.subtitles;
            renderOnlineSubtitleResults();
            statusEl.textContent = '找到 ' + data.count + ' 个字幕';
        }
        else {
            _onlineSubtitles = [];
            resultEl.innerHTML = '<div style="padding:32px;text-align:center;color:var(--text3);font-size:13px;">未找到字幕</div>';
            statusEl.textContent = '未找到匹配的字幕';
        }
    }).catch(function (err) {
        btn.disabled = false;
        btn.textContent = '搜索';
        resultEl.innerHTML = '<div style="padding:32px;text-align:center;color:var(--danger);font-size:13px;">搜索失败</div>';
        statusEl.textContent = '网络错误';
    });
}
function renderOnlineSubtitleResults() {
    var list = document.getElementById('online-sub-result');
    if (!list)
        return;
    var html = '';
    for (var i = 0; i < _onlineSubtitles.length; i++) {
        var s = _onlineSubtitles[i];
        var langs = (s.languages || []).join(' / ');
        var mtTag = s.mt ? '<span style="padding:2px 6px;background:rgba(255,180,0,0.15);color:#ffb400;border-radius:4px;font-size:11px;margin-left:6px;">机翻</span>' : '';
        var extTag = '<span style="padding:2px 6px;background:var(--glass);border-radius:4px;font-size:11px;color:var(--text2);margin-left:6px;">' + (s.ext || 'srt').toUpperCase() + '</span>';
        var srcTag = '';
        if (s.source === 'avsubtitles') {
            srcTag = '<span style="padding:2px 6px;background:rgba(91,156,245,0.15);color:var(--accent);border-radius:4px;font-size:11px;margin-left:6px;">AVSub</span>';
        }
        else if (s.source === 'opensubtitles') {
            srcTag = '<span style="padding:2px 6px;background:rgba(46,204,113,0.15);color:#2ecc71;border-radius:4px;font-size:11px;margin-left:6px;">OSub</span>';
        }
        else if (s.source === 'shooter') {
            srcTag = '<span style="padding:2px 6px;background:rgba(155,89,182,0.15);color:#9b59b6;border-radius:4px;font-size:11px;margin-left:6px;">射手</span>';
        }
        else {
            srcTag = '<span style="padding:2px 6px;background:rgba(255,159,67,0.15);color:#ff9f43;border-radius:4px;font-size:11px;margin-left:6px;">迅雷</span>';
        }
        html += '<div style="padding:10px 12px;border:1px solid var(--border);border-radius:8px;margin-bottom:8px;cursor:pointer;transition:all 0.2s;" onmouseover="this.style.borderColor=\'var(--primary)\'" onmouseout="this.style.borderColor=\'var(--border)\'" onclick="downloadAndLoadOnlineSubtitle(' + i + ')">' +
            '<div style="display:flex;justify-content:space-between;align-items:start;gap:8px;">' +
            '<div style="flex:1;min-width:0;">' +
            '<div style="font-size:13px;font-weight:500;color:var(--text);word-break:break-all;">' + (s.name || '') + '</div>' +
            '<div style="font-size:11px;color:var(--text3);margin-top:4px;display:flex;align-items:center;flex-wrap:wrap;gap:4px;">' +
            '<span><img src="/icons/ic_globe.svg" alt="" class="icon-sm"> ' + (langs || '未知') + '</span>' +
            extTag + mtTag + srcTag +
            '</div>' +
            '</div>' +
            '<div style="font-size:12px;color:var(--primary);font-weight:500;white-space:nowrap;display:flex;align-items:center;gap:4px;">下载<img src="/icons/ic_download.svg" alt="" class="icon-sm"></div>' +
            '</div></div>';
    }
    list.innerHTML = html;
}
function downloadAndLoadOnlineSubtitle(index) {
    var sub = _onlineSubtitles[index];
    if (!sub)
        return;
    var statusEl = document.getElementById('online-sub-status');
    statusEl.textContent = '正在下载: ' + (sub.name || '字幕');
    fetch('/api/subtitle/download', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
            url: sub.url,
            video_path: currentVideoPath,
            name: sub.name,
            ext: sub.ext,
            languages: sub.languages
        })
    })
        .then(function (r) { return r.json(); })
        .then(function (data) {
        if (data.success && data.url) {
            var label = (sub.languages && sub.languages.length ? sub.languages.join('/') + ' - ' : '') + '在线字幕';
            loadSpecificSubtitle(label, data.url);
            closeSubtitleMenu();
            showAlert('字幕已下载并加载');
            checkSubtitleStatus();
        }
        else {
            statusEl.textContent = '下载失败: ' + (data.error || '未知错误');
            showAlert(data.error || '下载失败');
        }
    })
        .catch(function (err) {
        showAlert('下载失败: ' + (err.message || '网络错误'));
    });
}
