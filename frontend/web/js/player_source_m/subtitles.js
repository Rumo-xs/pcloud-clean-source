/* ===== 外部影视源专用副本（复刻自宿主 frontend/web/js/player_mobile/subtitles.js）
 * 版本：20260918-source-1    差异：取参额外接受 ?u=src://<plugin>/<item>[#<vid>]
 * 宿主原件不动；宿主演进时按本版本号对账（见 CODE_MEMORY）。
 */
/* subtitles.js - 字幕管理 */
/* 职责：字幕样式设置、字幕加载/切换、字幕菜单、字幕任务进度、联网字幕搜索 */
/* 来源：从 player_mobile_inline.js 抽取 */
/* 注意：保留全局作用域，因 HTML 中 onclick 等内联事件需访问全局函数 */
// ===== 字幕样式设置（videojs 版本） =====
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
        modal.classList.remove('show');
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
    document.getElementById('subtitle-settings-modal').classList.add('show');
}
function closeSubtitleSettings(e) {
    if (e && e.target.id !== 'subtitle-settings-modal')
        return;
    document.getElementById('subtitle-settings-modal').classList.remove('show');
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
// ===== 字幕加载与切换 =====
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
    if (player && player.addRemoteTextTrack) {
        try {
            var prev = player.remoteTextTracks ? player.remoteTextTracks() : [];
            for (var i = prev.length - 1; i >= 0; i--) {
                player.removeRemoteTextTrack(prev[i]);
            }
        }
        catch (e) { }
        var srclang = 'zh';
        if (label.indexOf('原版') >= 0)
            srclang = 'ja';
        player.addRemoteTextTrack({ kind: 'subtitles', label: label, srclang: srclang, src: url, default: true }, false);
        setTimeout(function () {
            try {
                var tracks = player.textTracks();
                for (var i = 0; i < tracks.length; i++) {
                    tracks[i].mode = (tracks[i].label === label) ? 'showing' : 'hidden';
                }
            }
            catch (e) {
                console.warn('激活字幕轨道失败:', e);
            }
        }, 600);
    }
    closeSubtitleMenu();
}
// ===== 字幕菜单 =====
function toggleSubtitleMenu() {
    var modal = document.getElementById('subtitle-menu-modal');
    if (!modal)
        return;
    if (modal.classList.contains('show')) {
        closeSubtitleMenu();
        return;
    }
    // 重置为主视图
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
    modal.classList.add('show');
}
function closeSubtitleMenu(e) {
    if (e && e.target.id !== 'subtitle-menu-modal' && !e.target.classList.contains('modal-close'))
        return;
    document.getElementById('subtitle-menu-modal').classList.remove('show');
}
function requestSubtitle() {
    document.getElementById('subtitle-menu-modal').classList.remove('show');
    initSubLangEngineUI();
    document.getElementById('subtitle-lang-modal').classList.add('show');
}
function closeSubtitleLangModal(e) {
    if (e && e.target.id !== 'subtitle-lang-modal' && !e.target.classList.contains('modal-close'))
        return;
    document.getElementById('subtitle-lang-modal').classList.remove('show');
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
// ===== 字幕任务进度（菜单内嵌） =====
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
                setTimeout(function () {
                    subtitleTaskId = null;
                    updateSubtitleMenuProgress();
                }, 3000);
            }
        }).catch(function () { });
    }
    _subtitleMenuPollTimer = setInterval(poll, 1000);
    poll();
}
function stopSubtitleMenuPolling() {
    if (_subtitleMenuPollTimer) {
        clearInterval(_subtitleMenuPollTimer);
        _subtitleMenuPollTimer = null;
    }
}
// ===== 字幕任务进度弹窗 =====
function showSubtitleProgress(taskId) {
    var modal = document.getElementById('subtitle-progress-modal');
    if (!modal)
        return;
    modal.classList.add('show');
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
                if (wasAtBottom) {
                    logBox.scrollTop = logBox.scrollHeight;
                }
            }
            if (data.status === 'completed') {
                clearInterval(pollTimer);
                if (pinfo)
                    pinfo.textContent = '✅ 字幕生成完成！';
                if (pdetail)
                    pdetail.textContent = '';
                setTimeout(function () {
                    modal.classList.remove('show');
                    checkSubtitleStatus();
                }, 2000);
            }
            else if (data.status === 'failed') {
                clearInterval(pollTimer);
                if (pinfo)
                    pinfo.textContent = '❌ 生成失败';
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
    document.getElementById('subtitle-progress-modal').classList.remove('show');
}
// ===== 联网字幕搜索 =====
function checkOnlineSubtitleStatus() {
    fetch('/api/subtitle/status').then(function (r) { return r.json(); }).then(function (data) {
        _onlineSubtitleEnabled = data.online_subtitle_enabled !== false;
        updateOnlineSubtitleVisibility();
    }).catch(function () {
        _onlineSubtitleEnabled = true;
        updateOnlineSubtitleVisibility();
    });
}
function updateOnlineSubtitleVisibility() {
    var display = _onlineSubtitleEnabled ? '' : 'none';
    var menuItems = document.querySelectorAll('[onclick="showOnlineSubtitleView()"]');
    menuItems.forEach(function (el) { el.style.display = display; });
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
        title.textContent = '🔍 联网搜索字幕';
    var input = document.getElementById('online-sub-search-input');
    if (input && currentVideoPath) {
        var name = currentVideoPath.split('/').pop();
        input.value = decodeURIComponent(name.replace(/\.[^.]+$/, ''));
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
        title.textContent = '📁 选择字幕文件';
    loadSubtitleFileList();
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
function selectSubtitleFile(index) {
    var f = _availableSubtitleFiles[index];
    if (!f || !f.url)
        return;
    loadSpecificSubtitle(f.filename, f.url);
    closeSubtitleMenu();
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
        html += '<div style="padding:10px 12px;border:1px solid var(--border);border-radius:8px;margin-bottom:8px;cursor:pointer;transition:all 0.2s;" onclick="downloadAndLoadOnlineSubtitle(' + i + ')">' +
            '<div style="display:flex;justify-content:space-between;align-items:start;gap:8px;">' +
            '<div style="flex:1;min-width:0;">' +
            '<div style="font-size:13px;font-weight:500;color:var(--text);word-break:break-all;">' + (s.name || '') + '</div>' +
            '<div style="font-size:11px;color:var(--text3);margin-top:4px;display:flex;align-items:center;flex-wrap:wrap;gap:4px;">' +
            '<span>🌐 ' + (langs || '未知') + '</span>' +
            extTag + mtTag + srcTag +
            '</div>' +
            '</div>' +
            '<div style="font-size:12px;color:var(--accent);font-weight:500;white-space:nowrap;">下载↓</div>' +
            '</div></div>';
    }
    list.innerHTML = html;
}
