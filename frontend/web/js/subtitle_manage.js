// ========== 字幕任务管理 ==========
var _subListData = { with_subtitles: [], without_subtitles: [] };
var _subSelectedIds = new Set();
var _subActionContext = { vid_id: '', video_name: '', task_id: null, pollTimer: null };
// 提示词预设缓存（避免重复请求）
var _subPromptCache = { loaded: false, prompts: [], subtitle_default: '', global_default: '' };
// 外部应用插件（vivo 语音转写）可用状态：仅在检测到插件时才显示“vivo 识别引擎”入口
var _subVivoReady = false;

// vivo 可用源语种由 VivoCaps 提供（后端能力矩阵，随插件升级自动更新；
// 新增俄/法/德/西/泰等语种时前端零改动）。模块未引入 → 按“未知能力”不禁用。
function _subVivoAllowsLang(lang) {
    return (typeof VivoCaps !== 'undefined') ? VivoCaps.allows(lang) : true;
}

function _subEscapeAttr(str) {
    if (str == null) return '';
    return String(str).replace(/&/g, '&amp;').replace(/'/g, '&#39;').replace(/"/g, '&quot;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
}

function _subEscapeHtml(str) {
    if (str == null) return '';
    return String(str).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
}

function switchSubtab(subtab) {
    document.querySelectorAll('.guaxiao-subnav-item').forEach(function(el) {
        if (el.dataset.subtab && el.dataset.subtab.indexOf('sub-') === 0) {
            el.classList.toggle('active', el.dataset.subtab === subtab);
        }
    });
    var hasEl = document.getElementById('subtab-has');
    var noneEl = document.getElementById('subtab-none');
    var tasksEl = document.getElementById('subtab-tasks');
    if (hasEl) hasEl.style.display = subtab === 'sub-has' ? 'block' : 'none';
    if (noneEl) noneEl.style.display = subtab === 'sub-none' ? 'block' : 'none';
    if (tasksEl) tasksEl.style.display = subtab === 'sub-tasks' ? 'block' : 'none';

    // 切换到任务列表时自动加载并启动轮询；离开时停止轮询
    if (subtab === 'sub-tasks') {
        loadSubTaskList();
        // 自动勾选启动轮询（首次进入）
        var autoCb = document.getElementById('sub-tasks-auto-refresh');
        if (autoCb && !autoCb.checked) {
            autoCb.checked = true;
            startSubTaskAutoRefresh();
        } else if (autoCb && autoCb.checked) {
            startSubTaskAutoRefresh();
        }
    } else {
        stopSubTaskAutoRefresh();
    }
}

function loadSubtitleList() {
    var hasList = document.getElementById('sub-has-list');
    var noneList = document.getElementById('sub-none-list');
    if (hasList) hasList.innerHTML = '<div style="padding:20px;text-align:center;color:var(--text3);font-size:13px">加载中...</div>';
    if (noneList) noneList.innerHTML = '<div style="padding:20px;text-align:center;color:var(--text3);font-size:13px">加载中...</div>';

    // 同时加载批量操作栏的提示词预设下拉框
    loadSubPromptPresets('sub-batch-prompt');

    fetch('/api/subtitle/manage/list')
        .then(function(r) { return r.json(); })
        .then(function(data) {
            if (!data.success) {
                if (hasList) hasList.innerHTML = '<div style="padding:20px;text-align:center;color:var(--danger);font-size:13px">加载失败: ' + _subEscapeHtml(data.error || '') + '</div>';
                if (noneList) noneList.innerHTML = '<div style="padding:20px;text-align:center;color:var(--text3);font-size:13px">加载失败</div>';
                return;
            }
            _subListData = data;
            _subSelectedIds.clear();
            updateSubSelectedCount();

            var hasBadge = document.getElementById('sub-has-badge');
            var noneBadge = document.getElementById('sub-none-badge');
            if (hasBadge) { hasBadge.textContent = data.with_count || 0; hasBadge.style.display = (data.with_count || 0) > 0 ? '' : 'none'; }
            if (noneBadge) { noneBadge.textContent = data.without_count || 0; noneBadge.style.display = (data.without_count || 0) > 0 ? '' : 'none'; }

            renderSubHasList(data.with_subtitles || []);
            renderSubNoneList(data.without_subtitles || []);
        })
        .catch(function(err) {
            if (hasList) hasList.innerHTML = '<div style="padding:20px;text-align:center;color:var(--danger);font-size:13px">加载异常: ' + _subEscapeHtml(String(err)) + '</div>';
            if (noneList) noneList.innerHTML = '<div style="padding:20px;text-align:center;color:var(--text3);font-size:13px">加载异常</div>';
        });
}

function _sourceLabel(source) {
    switch (source) {
        case 'ai_generated': return 'AI生成';
        case 'downloaded': return '联网下载';
        default: return '未知';
    }
}

function _sourceColor(source) {
    switch (source) {
        case 'ai_generated': return 'color:#4f9dff';
        case 'downloaded': return 'color:#50c878';
        default: return 'color:var(--text3)';
    }
}

function renderSubHasList(list) {
    var container = document.getElementById('sub-has-list');
    if (!container) return;
    if (!list.length) {
        container.innerHTML = '<div style="padding:20px;text-align:center;color:var(--text3);font-size:13px">暂无已有字幕</div>';
        return;
    }
    var html = '<table style="width:100%;border-collapse:collapse;font-size:13px"><thead><tr style="background:var(--bg3);position:sticky;top:0">' +
        '<th style="padding:8px 10px;text-align:left;border-bottom:1px solid var(--border);min-width:120px">视频名</th>' +
        '<th style="padding:8px 10px;text-align:left;border-bottom:1px solid var(--border)">字幕文件名</th>' +
        '<th style="padding:8px 10px;text-align:left;border-bottom:1px solid var(--border);width:90px">类型</th>' +
        '<th style="padding:8px 10px;text-align:left;border-bottom:1px solid var(--border);width:100px">来源</th>' +
        '<th style="padding:8px 10px;text-align:center;border-bottom:1px solid var(--border);width:120px">操作</th>' +
        '</tr></thead><tbody>';
    list.forEach(function(item, idx) {
        var subRows = (item.subtitles || []).map(function(s) {
            return '<div style="padding:3px 0;border-bottom:1px dashed var(--border);word-break:break-all">' +
                _subEscapeHtml(s.filename || '') + '</div>';
        }).join('');
        var typeRows = (item.subtitles || []).map(function(s) {
            return '<div style="padding:3px 0;border-bottom:1px dashed var(--border)">' + _subEscapeHtml((s.type || '').toUpperCase()) + '</div>';
        }).join('');
        var sourceRows = (item.subtitles || []).map(function(s) {
            return '<div style="padding:3px 0;border-bottom:1px dashed var(--border);' + _sourceColor(s.source) + '">' + _sourceLabel(s.source) + '</div>';
        }).join('');
        html += '<tr data-row-idx="' + idx + '" style="border-bottom:1px solid var(--border)">' +
            '<td style="padding:8px 10px;vertical-align:top;word-break:break-all" class="sub-has-row-clickable">' + _subEscapeHtml(item.video_name || '') +
            (item.subtitle_count ? '<div style="font-size:11px;color:var(--text3);margin-top:4px">' + item.subtitle_count + ' 个字幕</div>' : '') + '</td>' +
            '<td style="padding:8px 10px;vertical-align:top" class="sub-has-row-clickable">' + subRows + '</td>' +
            '<td style="padding:8px 10px;vertical-align:top" class="sub-has-row-clickable">' + typeRows + '</td>' +
            '<td style="padding:8px 10px;vertical-align:top" class="sub-has-row-clickable">' + sourceRows + '</td>' +
            '<td style="padding:8px 10px;text-align:center">' +
            '<button class="btn btn-sm btn-primary sub-has-action-btn" data-idx="' + idx + '" style="margin-bottom:4px"><img src="/icons/ic_plus.svg" alt="" class="icon-sm"> 追加字幕</button>' +
            '<button class="btn btn-sm btn-secondary sub-has-export-btn" data-idx="' + idx + '" data-vid-id="' + _subEscapeAttr(item.vid_id || '') + '"><img src="/icons/ic_upload.svg" alt="" class="icon-sm"> 导出</button>' +
            '</td>' +
            '</tr>';
    });
    html += '</tbody></table>';
    container.innerHTML = html;

    _subActionContext._hasList = list;

    container.querySelectorAll('.sub-has-row-clickable').forEach(function(td) {
        td.addEventListener('click', function() {
            var tr = this.closest('tr');
            var idx = tr ? parseInt(tr.getAttribute('data-row-idx'), 10) : -1;
            var item = _subActionContext._hasList[idx];
            if (item) openSubActionModal(item.vid_id || '', item.video_name || '');
        });
    });
    container.querySelectorAll('.sub-has-action-btn').forEach(function(btn) {
        btn.addEventListener('click', function(e) {
            e.stopPropagation();
            var idx = parseInt(this.getAttribute('data-idx'), 10);
            var item = _subActionContext._hasList[idx];
            if (item) openSubActionModal(item.vid_id || '', item.video_name || '');
        });
    });
    // 导出按钮事件
    container.querySelectorAll('.sub-has-export-btn').forEach(function(btn) {
        btn.addEventListener('click', function(e) {
            e.stopPropagation();
            var idx = parseInt(this.getAttribute('data-idx'), 10);
            var item = _subActionContext._hasList[idx];
            if (item) openSubExportDialog(item.vid_id || '', item.video_name || '');
        });
    });
}

function openSubExportDialog(vidId, videoName) {
    /* 弹出字幕导出对话框 */
    var overlay = document.createElement('div');
    overlay.className = 'modal-overlay';
    overlay.innerHTML = '<div class="modal" style="max-width:520px">' +
        '<div class="modal-header"><h3>导出字幕</h3><button class="modal-close" onclick="this.closest(\'.modal-overlay\').remove()">&times;</button></div>' +
        '<div class="modal-body">' +
        '<div style="margin-bottom:12px;font-size:13px;color:var(--text2)">' +
        '视频: <b>' + _subEscapeHtml(videoName || '') + '</b></div>' +
        '<div class="setting-row" style="padding:0;margin-bottom:16px">' +
        '<div class="setting-info"><div class="setting-name">目标目录</div>' +
        '<div class="setting-desc">输入本地文件系统的绝对路径（仅服务器本地生效）</div></div>' +
        '<div class="setting-control"><input type="text" id="sub-export-target-dir" placeholder="例如: D:\\exports\\subtitles" style="width:100%;padding:8px 12px;border:1px solid var(--border);border-radius:6px;background:var(--bg);color:var(--text);font-size:13px"></div>' +
        '</div>' +
        '<div id="sub-export-result" style="display:none;margin-bottom:12px;max-height:200px;overflow-y:auto;font-size:12px"></div>' +
        '</div>' +
        '<div class="modal-footer" style="justify-content:flex-end">' +
        '<button class="btn btn-ghost" onclick="this.closest(\'.modal-overlay\').remove()">取消</button>' +
        '<button class="btn btn-primary" onclick="doExportSubtitle(\'' + _subEscapeAttr(vidId) + '\', \'' + _subEscapeAttr(videoName) + '\')">开始导出</button>' +
        '</div></div>';
    document.body.appendChild(overlay);
}

function doExportSubtitle(vidId, videoName) {
    var targetDir = document.getElementById('sub-export-target-dir');
    if (!targetDir || !targetDir.value.trim()) {
        alert('请输入目标目录路径');
        return;
    }
    var dir = targetDir.value.trim();
    var resultDiv = document.getElementById('sub-export-result');
    if (resultDiv) {
        resultDiv.style.display = 'block';
        resultDiv.innerHTML = '<div style="padding:8px;color:var(--text3)">导出中...</div>';
    }

    fetch('/api/video/subtitle/export', {
        method: 'POST',
        headers: {'Content-Type': 'application/json', 'X-CSRF-Token': window._csrfToken || ''},
        body: JSON.stringify({video_path: vidId, target_dir: dir, filenames: []})
    })
    .then(function(r) { return r.json(); })
    .then(function(data) {
        if (!data.success) {
            if (resultDiv) resultDiv.innerHTML = '<div style="padding:8px;color:var(--danger)">导出失败: ' + _subEscapeHtml(data.error || '') + '</div>';
            return;
        }
        var html = '<div style="padding:8px;color:var(--success)">导出成功!</div>';
        if (data.exported && data.exported.length) {
            html += '<div style="margin-top:6px;padding:6px 8px;background:var(--bg3);border-radius:6px">';
            data.exported.forEach(function(e) {
                html += '<div style="padding:4px 0;font-size:12px;color:var(--text);word-break:break-all">✓ ' + _subEscapeHtml(e.filename) + '</div>';
            });
            html += '</div>';
        }
        if (data.errors && data.errors.length) {
            html += '<div style="margin-top:6px;padding:6px 8px;background:var(--bg3);border-radius:6px">';
            data.errors.forEach(function(e) {
                html += '<div style="padding:4px 0;font-size:12px;color:var(--danger);word-break:break-all">✗ ' + _subEscapeHtml(e.filename) + ': ' + _subEscapeHtml(e.error) + '</div>';
            });
            html += '</div>';
        }
        if (resultDiv) resultDiv.innerHTML = html;
    })
    .catch(function(err) {
        if (resultDiv) resultDiv.innerHTML = '<div style="padding:8px;color:var(--danger)">导出异常: ' + _subEscapeHtml(String(err)) + '</div>';
    });
}


function renderSubNoneList(list) {
    var container = document.getElementById('sub-none-list');
    if (!container) return;
    if (!list.length) {
        container.innerHTML = '<div style="padding:20px;text-align:center;color:var(--text3);font-size:13px">所有视频都已有字幕</div>';
        return;
    }
    var html = '<table style="width:100%;border-collapse:collapse;font-size:13px"><thead><tr style="background:var(--bg3);position:sticky;top:0">' +
        '<th style="padding:8px 10px;text-align:left;border-bottom:1px solid var(--border);width:36px"><input type="checkbox" onclick="toggleSelectAllSub(this)" id="sub-select-all"></th>' +
        '<th style="padding:8px 10px;text-align:left;border-bottom:1px solid var(--border);min-width:120px">视频名</th>' +
        '<th style="padding:8px 10px;text-align:left;border-bottom:1px solid var(--border)">视频文件名</th>' +
        '<th style="padding:8px 10px;text-align:center;border-bottom:1px solid var(--border);width:120px">操作</th>' +
        '</tr></thead><tbody>';
    list.forEach(function(item, idx) {
        var id = item.vid_id || '';
        html += '<tr data-row-idx="' + idx + '" style="border-bottom:1px solid var(--border);cursor:pointer">' +
            '<td style="padding:8px 10px;text-align:center" onclick="event.stopPropagation()"><input type="checkbox" class="sub-item-cb" data-vid-id="' + _subEscapeAttr(id) + '" onchange="toggleSubItem(this)"></td>' +
            '<td style="padding:8px 10px;vertical-align:top;word-break:break-all" class="sub-row-clickable">' + _subEscapeHtml(item.video_name || '') + '</td>' +
            '<td style="padding:8px 10px;vertical-align:top;color:var(--text3);word-break:break-all" class="sub-row-clickable">' + _subEscapeHtml(item.video_file || '') + '</td>' +
            '<td style="padding:8px 10px;text-align:center"><button class="btn btn-sm btn-primary sub-action-btn" data-idx="' + idx + '"><img src="/icons/ic_plus.svg" alt="" class="icon-sm"> 添加字幕</button></td>' +
            '</tr>';
    });
    html += '</tbody></table>';
    container.innerHTML = html;

    _subActionContext._noneList = list;

    container.querySelectorAll('.sub-row-clickable').forEach(function(td) {
        td.addEventListener('click', function() {
            var tr = this.closest('tr');
            var idx = tr ? parseInt(tr.getAttribute('data-row-idx'), 10) : -1;
            var item = _subActionContext._noneList[idx];
            if (item) openSubActionModal(item.vid_id || '', item.video_name || '');
        });
    });
    container.querySelectorAll('.sub-action-btn').forEach(function(btn) {
        btn.addEventListener('click', function(e) {
            e.stopPropagation();
            var idx = parseInt(this.getAttribute('data-idx'), 10);
            var item = _subActionContext._noneList[idx];
            if (item) openSubActionModal(item.vid_id || '', item.video_name || '');
        });
    });
}

function toggleSubItem(checkbox) {
    var vidId = checkbox.getAttribute('data-vid-id');
    if (!vidId) return;
    if (checkbox.checked) {
        _subSelectedIds.add(vidId);
    } else {
        _subSelectedIds.delete(vidId);
    }
    updateSubSelectedCount();
    var allCb = document.getElementById('sub-select-all');
    if (allCb) {
        var allCbs = document.querySelectorAll('.sub-item-cb');
        var allChecked = true;
        for (var i = 0; i < allCbs.length; i++) {
            if (!allCbs[i].checked) { allChecked = false; break; }
        }
        allCb.checked = allChecked && allCbs.length > 0;
    }
}

function toggleSelectAllSub(checkbox) {
    var checked = checkbox.checked;
    document.querySelectorAll('.sub-item-cb').forEach(function(cb) {
        cb.checked = checked;
        var vidId = cb.getAttribute('data-vid-id');
        if (checked) {
            _subSelectedIds.add(vidId);
        } else {
            _subSelectedIds.delete(vidId);
        }
    });
    updateSubSelectedCount();
}

function updateSubSelectedCount() {
    var el = document.getElementById('sub-selected-count');
    if (el) el.textContent = '已选 ' + _subSelectedIds.size + ' 个';
}

function filterSubList(type) {
    var input = document.getElementById('sub-' + type + '-search');
    var keyword = (input ? input.value : '').toLowerCase().trim();
    var list = type === 'has' ? _subListData.with_subtitles : _subListData.without_subtitles;
    if (!keyword) {
        if (type === 'has') renderSubHasList(list);
        else renderSubNoneList(list);
        return;
    }
    var filtered = list.filter(function(item) {
        return (item.video_name || '').toLowerCase().indexOf(keyword) >= 0 ||
               (item.video_file || '').toLowerCase().indexOf(keyword) >= 0;
    });
    if (type === 'has') renderSubHasList(filtered);
    else renderSubNoneList(filtered);
}

function _subShowToast(msg, type) {
    if (typeof showToast === 'function') {
        try { showToast(msg, type); return; } catch (e) {}
    }
    if (typeof auroraToast === 'function') {
        try { auroraToast(msg, type); return; } catch (e) {}
    }
    alert(msg);
}

// 加载翻译提示词预设列表并填充下拉框
// targetSel: 要填充的 <select> 元素或 ID
// force: 是否强制刷新缓存
function loadSubPromptPresets(targetSel, force) {
    var sel = typeof targetSel === 'string' ? document.getElementById(targetSel) : targetSel;
    if (!sel) return;
    // 保留第一个默认 option
    var defaultOpt = sel.querySelector('option');
    var defaultLabel = defaultOpt ? defaultOpt.textContent : '使用默认预设';

    function renderOptions() {
        sel.innerHTML = '';
        var defOpt = document.createElement('option');
        defOpt.value = '';
        defOpt.textContent = defaultLabel;
        sel.appendChild(defOpt);
        var list = _subPromptCache.prompts || [];
        list.forEach(function(p) {
            var opt = document.createElement('option');
            opt.value = p.name || '';
            var label = p.name || '';
            // 标记分类默认预设
            if (p.name && p.name === _subPromptCache.subtitle_default) {
                label += '（分类默认）';
            } else if (p.name && p.name === _subPromptCache.global_default) {
                label += '（全局默认）';
            }
            opt.textContent = label;
            sel.appendChild(opt);
        });
    }

    if (_subPromptCache.loaded && !force) {
        renderOptions();
        return;
    }

    fetch('/api/subtitle/manage/prompts?category=subtitle')
        .then(function(r) { return r.json(); })
        .then(function(data) {
            if (!data.success) { renderOptions(); return; }
            _subPromptCache.loaded = true;
            _subPromptCache.prompts = data.prompts || [];
            _subPromptCache.subtitle_default = data.subtitle_default || '';
            _subPromptCache.global_default = data.global_default || '';
            renderOptions();
        })
        .catch(function() { renderOptions(); });
}

function batchGenerateSubtitles() {
    if (_subSelectedIds.size === 0) {
        _subShowToast('请先勾选要生成字幕的视频', 'warning');
        return;
    }
    var lang = document.getElementById('sub-lang-select');
    var langVal = lang ? lang.value : '';
    var conc = document.getElementById('sub-max-concurrent');
    var concVal = conc ? parseInt(conc.value, 10) : 2;
    var promptSel = document.getElementById('sub-batch-prompt');
    var promptName = promptSel ? promptSel.value.trim() : '';

    // 收集批量任务模式
    var modeCbs = document.querySelectorAll('.sub-batch-mode-cb');
    var taskModes = [];
    modeCbs.forEach(function(cb) {
        if (cb.checked) taskModes.push(cb.value);
    });
    if (!taskModes.length) {
        _subShowToast('请至少选择一项任务模式', 'warning');
        return;
    }

    var videos = [];
    _subSelectedIds.forEach(function(vidId) {
        videos.push({ vid_id: vidId, source_lang: langVal || null });
    });

    var modeText = taskModes.map(function(m) {
        if (m === 'asr') return '识别';
        if (m === 'translate') return '翻译';
        if (m === 't2s') return '繁转简';
        return m;
    }).join('+');

    var confirmMsg = '确认为选中的 ' + videos.length + ' 个视频批量AI生成字幕？\n并发数: ' + concVal + '\n任务模式: ' + modeText + (langVal ? '\n指定语言: ' + langVal : '\n语言: 自动检测');
    if (promptName) confirmMsg += '\n翻译提示词: ' + promptName;

    // 识别提供方：检测到 vivo 插件时才可能为 vivo
    var providerVal = 'local';
    var providerSel = document.getElementById('sub-batch-provider');
    if (providerSel && _subVivoReady) providerVal = providerSel.value || 'local';
    if (providerVal === 'vivo') confirmMsg += '\n识别引擎: vivo 语音转写（插件）';

    if (!confirm(confirmMsg)) {
        return;
    }

    var btn = (typeof event !== 'undefined' && event) ? event.target.closest('button') : null;
    var origText = btn ? btn.innerHTML : '';
    if (btn) { btn.disabled = true; btn.innerHTML = '提交中...'; }

    var payload = { videos: videos, max_concurrent: concVal, task_modes: taskModes };
    if (promptName) payload.prompt_name = promptName;
    if (providerVal === 'vivo') payload.provider = 'vivo';

    fetch('/api/subtitle/manage/batch_generate', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload)
    }).then(function(r) { return r.json(); }).then(function(data) {
        if (btn) { btn.disabled = false; btn.innerHTML = origText; }
        if (data.success) {
            var msg = '批量提交完成：成功 ' + (data.submitted_count || 0) + ' 个';
            if (data.failed_count > 0) msg += '，失败 ' + data.failed_count + ' 个';
            _subShowToast(msg, data.failed_count > 0 ? 'warning' : 'success');
        } else {
            _subShowToast('批量生成失败: ' + (data.error || ''), 'error');
        }
    }).catch(function(err) {
        if (btn) { btn.disabled = false; btn.innerHTML = origText; }
        _subShowToast('请求异常: ' + err, 'error');
    });
}

function batchSearchSubtitles() {
    if (_subSelectedIds.size === 0) {
        _subShowToast('请先勾选要搜索字幕的视频', 'warning');
        return;
    }
    if (_subSelectedIds.size > 10) {
        if (!confirm('选中了 ' + _subSelectedIds.size + ' 个视频，批量联网搜索可能会较慢，是否继续？')) return;
    }
    var ids = Array.from(_subSelectedIds);
    var done = 0, success = 0, failed = 0;
    var btn = (typeof event !== 'undefined' && event) ? event.target.closest('button') : null;
    var origText = btn ? btn.innerHTML : '';
    if (btn) { btn.disabled = true; btn.innerHTML = '搜索中 0/' + ids.length; }

    function next() {
        if (done >= ids.length) {
            if (btn) { btn.disabled = false; btn.innerHTML = origText; }
            var msg = '批量搜索完成：成功 ' + success + ' 个';
            if (failed > 0) msg += '，失败 ' + failed + ' 个';
            _subShowToast(msg, failed > 0 ? 'warning' : 'success');
            loadSubtitleList();
            return;
        }
        var vidId = ids[done];
        done++;
        if (btn) btn.innerHTML = '搜索中 ' + done + '/' + ids.length;
        fetch('/api/subtitle/manage/search', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ vid_id: vidId })
        }).then(function(r) { return r.json(); }).then(function(data) {
            if (data.success && data.subtitles && data.subtitles.length > 0) {
                var sub = data.subtitles[0];
                return fetch('/api/subtitle/manage/download', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({
                        vid_id: vidId,
                        url: sub.url,
                        name: sub.name,
                        ext: sub.ext || 'srt',
                        languages: sub.languages || []
                    })
                }).then(function(r2) { return r2.json(); }).then(function(d2) {
                    if (d2.success) success++;
                    else failed++;
                });
            } else {
                failed++;
            }
        }).catch(function() { failed++; }).then(function() { next(); });
    }
    next();
}

function openSubActionModal(vidId, videoName) {
    if (!vidId) return;
    _subActionContext.vid_id = vidId;
    _subActionContext.video_name = videoName || '';
    _subActionContext.task_id = null;
    if (_subActionContext.pollTimer) { clearInterval(_subActionContext.pollTimer); _subActionContext.pollTimer = null; }

    var titleEl = document.getElementById('sub-action-title');
    if (titleEl) titleEl.textContent = '字幕操作 - ' + videoName;
    var keywordInput = document.getElementById('sub-search-keyword');
    if (keywordInput) keywordInput.value = '';
    var resultsEl = document.getElementById('sub-search-results');
    if (resultsEl) resultsEl.innerHTML = '<div style="padding:20px;text-align:center;color:var(--text3);font-size:13px">输入关键词后点击搜索</div>';
    var progEl = document.getElementById('sub-gen-progress');
    if (progEl) { progEl.style.display = 'none'; progEl.textContent = ''; }
    var langSel = document.getElementById('sub-gen-lang');
    if (langSel) langSel.value = '';
    var promptSel = document.getElementById('sub-gen-prompt');
    if (promptSel) promptSel.value = '';

    // 重置任务模式复选框为默认（识别+翻译勾选，繁转简不勾选）
    document.querySelectorAll('.sub-gen-mode-cb').forEach(function(cb) {
        cb.checked = (cb.value === 'asr' || cb.value === 'translate');
    });

    // 重置识别提供方为本地引擎（vivo 入口仅在插件可用时可见）
    var pvSel = document.getElementById('sub-gen-provider');
    if (pvSel) pvSel.value = 'local';
    _subApplyLangOptions(langSel, false);
    _subRenderProviderHint('gen');

    // 加载提示词预设到单视频弹窗下拉框
    loadSubPromptPresets('sub-gen-prompt');

    switchSubActionTab('search');

    var modal = document.getElementById('subtitle-action-modal');
    if (modal) modal.style.display = 'flex';
}

function closeSubActionModal(e) {
    if (e && e.target !== e.currentTarget) return;
    var modal = document.getElementById('subtitle-action-modal');
    if (modal) modal.style.display = 'none';
    if (_subActionContext.pollTimer) { clearInterval(_subActionContext.pollTimer); _subActionContext.pollTimer = null; }
}

function switchSubActionTab(tab) {
    var searchPanel = document.getElementById('sub-action-search');
    var genPanel = document.getElementById('sub-action-generate');
    var searchBtn = document.getElementById('sub-tab-search');
    var genBtn = document.getElementById('sub-tab-generate');
    if (searchPanel) searchPanel.style.display = tab === 'search' ? 'flex' : 'none';
    if (genPanel) genPanel.style.display = tab === 'generate' ? 'flex' : 'none';
    if (searchBtn) { searchBtn.className = 'btn btn-sm ' + (tab === 'search' ? 'btn-primary' : 'btn-secondary'); }
    if (genBtn) { genBtn.className = 'btn btn-sm ' + (tab === 'generate' ? 'btn-primary' : 'btn-secondary'); }
}

function doSubSearch() {
    if (!_subActionContext.vid_id) return;
    var keywordInput = document.getElementById('sub-search-keyword');
    var keyword = keywordInput ? keywordInput.value.trim() : '';
    var resultsEl = document.getElementById('sub-search-results');
    if (resultsEl) resultsEl.innerHTML = '<div style="padding:20px;text-align:center;color:var(--text3);font-size:13px">搜索中...</div>';

    fetch('/api/subtitle/manage/search', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ vid_id: _subActionContext.vid_id, keyword: keyword })
    }).then(function(r) { return r.json(); }).then(function(data) {
        if (!data.success) {
            if (resultsEl) resultsEl.innerHTML = '<div style="padding:20px;text-align:center;color:var(--danger);font-size:13px">' + _subEscapeHtml(data.error || '搜索失败') + '</div>';
            return;
        }
        var subs = data.subtitles || [];
        if (!subs.length) {
            if (resultsEl) resultsEl.innerHTML = '<div style="padding:20px;text-align:center;color:var(--text3);font-size:13px">未找到匹配字幕</div>';
            return;
        }
        var html = '';
        subs.forEach(function(s, idx) {
            var langStr = (s.languages && s.languages.length) ? s.languages.join(' / ') : '';
            var ext = (s.ext || 'srt').toUpperCase();
            html += '<div style="padding:8px 10px;border-bottom:1px solid var(--border);cursor:pointer" onclick="downloadSubFromSearch(' + idx + ')">' +
                '<div style="font-size:13px;color:var(--text);word-break:break-all">' + _subEscapeHtml(s.name || '字幕') + '</div>' +
                '<div style="font-size:11px;color:var(--text3);margin-top:4px;display:flex;gap:12px">' +
                '<span>来源: ' + _subEscapeHtml(s.source || '') + '</span>' +
                (langStr ? '<span>语言: ' + _subEscapeHtml(langStr) + '</span>' : '') +
                '<span>格式: ' + ext + '</span>' +
                (s.score ? '<span>评分: ' + s.score + '</span>' : '') +
                '</div>' +
                '<div style="font-size:11px;color:var(--accent);margin-top:4px">点击下载</div>' +
                '</div>';
        });
        if (resultsEl) resultsEl.innerHTML = html;
        _subActionContext._searchResults = subs;
    }).catch(function(err) {
        if (resultsEl) resultsEl.innerHTML = '<div style="padding:20px;text-align:center;color:var(--danger);font-size:13px">请求异常: ' + _subEscapeHtml(String(err)) + '</div>';
    });
}

function downloadSubFromSearch(idx) {
    var subs = _subActionContext._searchResults || [];
    var sub = subs[idx];
    if (!sub || !_subActionContext.vid_id) return;

    fetch('/api/subtitle/manage/download', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
            vid_id: _subActionContext.vid_id,
            url: sub.url,
            name: sub.name,
            ext: sub.ext || 'srt',
            languages: sub.languages || []
        })
    }).then(function(r) { return r.json(); }).then(function(data) {
        if (data.success) {
            _subShowToast('字幕下载成功: ' + data.filename, 'success');
            closeSubActionModal();
            loadSubtitleList();
        } else {
            _subShowToast('下载失败: ' + (data.error || ''), 'error');
        }
    }).catch(function(err) {
        _subShowToast('请求异常: ' + err, 'error');
    });
}

function doSubGenerate() {
    if (!_subActionContext.vid_id) return;
    var langSel = document.getElementById('sub-gen-lang');
    var sourceLang = langSel ? langSel.value : '';
    var promptSel = document.getElementById('sub-gen-prompt');
    var promptName = promptSel ? promptSel.value.trim() : '';

    // 收集任务模式
    var modeCbs = document.querySelectorAll('.sub-gen-mode-cb');
    var taskModes = [];
    modeCbs.forEach(function(cb) {
        if (cb.checked) taskModes.push(cb.value);
    });
    if (!taskModes.length) {
        _subShowToast('请至少选择一项任务模式', 'warning');
        return;
    }

    var btn = (typeof event !== 'undefined' && event) ? event.target.closest('button') : null;
    var origText = btn ? btn.innerHTML : '';
    if (btn) { btn.disabled = true; btn.innerHTML = '提交中...'; }

    var payload = {
        vid_id: _subActionContext.vid_id,
        source_lang: sourceLang || null,
        task_modes: taskModes
    };
    if (promptName) payload.prompt_name = promptName;

    // 识别提供方：vivo 插件可用时才允许携带
    var pvSel = document.getElementById('sub-gen-provider');
    if (pvSel && pvSel.value === 'vivo' && _subVivoReady) payload.provider = 'vivo';

    fetch('/api/subtitle/manage/generate', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload)
    }).then(function(r) { return r.json(); }).then(function(data) {
        if (btn) { btn.disabled = false; btn.innerHTML = origText; }
        if (data.success) {
            _subActionContext.task_id = data.task_id;
            var progEl = document.getElementById('sub-gen-progress');
            if (progEl) { progEl.style.display = 'block'; progEl.textContent = '任务已提交，排队中... (task_id: ' + data.task_id + ')'; }
            _subShowToast('字幕生成任务已提交', 'success');
            pollSubGenerateProgress();
        } else {
            _subShowToast('生成失败: ' + (data.error || ''), 'error');
        }
    }).catch(function(err) {
        if (btn) { btn.disabled = false; btn.innerHTML = origText; }
        _subShowToast('请求异常: ' + err, 'error');
    });
}

function pollSubGenerateProgress() {
    if (!_subActionContext.task_id) return;
    if (_subActionContext.pollTimer) clearInterval(_subActionContext.pollTimer);
    _subActionContext.pollTimer = setInterval(function() {
        if (!_subActionContext.task_id) {
            clearInterval(_subActionContext.pollTimer);
            _subActionContext.pollTimer = null;
            return;
        }
        fetch('/api/subtitle/manage/task_status?task_id=' + encodeURIComponent(_subActionContext.task_id))
            .then(function(r) { return r.json(); })
            .then(function(data) {
                if (!data.success) return;
                var progEl = document.getElementById('sub-gen-progress');
                var status = data.status || 'unknown';
                var progress = Math.round((data.progress || 0) * 100);
                var msg = '';
                if (status === 'queued') msg = '排队中...';
                else if (status === 'running') msg = '生成中... ' + progress + '%';
                else if (status === 'done' || status === 'completed') {
                    msg = '生成完成';
                    if (progEl) { progEl.style.display = 'block'; progEl.textContent = msg; }
                    clearInterval(_subActionContext.pollTimer);
                    _subActionContext.pollTimer = null;
                    _subShowToast('字幕生成完成', 'success');
                    setTimeout(function() { closeSubActionModal(); loadSubtitleList(); }, 1500);
                    return;
                } else if (status === 'error' || status === 'failed') {
                    msg = '生成失败: ' + (data.error || '未知原因');
                    if (progEl) { progEl.style.display = 'block'; progEl.textContent = msg; progEl.style.color = 'var(--danger)'; }
                    clearInterval(_subActionContext.pollTimer);
                    _subActionContext.pollTimer = null;
                    return;
                } else if (status === 'cancelled') {
                    msg = '任务已取消';
                    if (progEl) { progEl.style.display = 'block'; progEl.textContent = msg; }
                    clearInterval(_subActionContext.pollTimer);
                    _subActionContext.pollTimer = null;
                    return;
                }
                if (progEl) { progEl.style.display = 'block'; progEl.textContent = msg; }
            })
            .catch(function() { });
    }, 3000);
}

// ===== 外部应用插件：vivo 语音转写识别引擎（可选） =====
// 只有当 /api/plugin/status 检测到插件后才显示“vivo 识别引擎”选项；无插件时本页行为与旧版完全一致。

function _subRenderProviderHint(mode) {
    var hintEl = mode === 'gen'
        ? document.getElementById('sub-gen-provider-hint')
        : null;
    if (!hintEl) return;
    var pvSel = document.getElementById('sub-gen-provider');
    var vivo = pvSel && pvSel.value === 'vivo';
    hintEl.textContent = vivo
        ? ((typeof VivoCaps !== 'undefined') ? 'vivo 引擎：' + VivoCaps.hint() : '')
        : '';
}

function _subApplyLangOptions(sel, vivo) {
    if (!sel) return;
    var opts = sel.options;
    for (var i = 0; i < opts.length; i++) {
        var v = opts[i].value || '';
        opts[i].disabled = vivo && !_subVivoAllowsLang(v);
    }
    if (vivo && sel.value && !_subVivoAllowsLang(sel.value)) {
        sel.value = '';
    }
}

function onSubProviderChange(mode) {
    var pvSel = mode === 'batch'
        ? document.getElementById('sub-batch-provider')
        : document.getElementById('sub-gen-provider');
    var vivo = pvSel && pvSel.value === 'vivo' && _subVivoReady;
    if (mode === 'gen') {
        _subApplyLangOptions(document.getElementById('sub-gen-lang'), vivo);
        _subRenderProviderHint('gen');
    } else {
        _subApplyLangOptions(document.getElementById('sub-lang-select'), vivo);
    }
}

function initSubProviderUI() {
    if (typeof VivoCaps === 'undefined') return Promise.resolve(false);
    return new Promise(function(resolve) {
        VivoCaps.load(function(caps) {
            if (!caps) { resolve(false); return; }   // 未检测到插件：不显示 vivo 入口
            _subVivoReady = true;
            var genWrap = document.getElementById('sub-gen-provider-wrap');
            if (genWrap) genWrap.style.display = 'flex';
            var batchWrap = document.getElementById('sub-batch-provider-wrap');
            if (batchWrap) batchWrap.style.display = 'flex';
            _subRenderProviderHint('gen');
            resolve(true);
        });
    });
}

// 暴露到全局
window.switchSubtab = switchSubtab;
window.loadSubtitleList = loadSubtitleList;
window.filterSubList = filterSubList;
window.toggleSubItem = toggleSubItem;
window.toggleSelectAllSub = toggleSelectAllSub;
window.batchGenerateSubtitles = batchGenerateSubtitles;
window.batchSearchSubtitles = batchSearchSubtitles;
window.openSubActionModal = openSubActionModal;
window.closeSubActionModal = closeSubActionModal;
window.switchSubActionTab = switchSubActionTab;
window.doSubSearch = doSubSearch;
window.downloadSubFromSearch = downloadSubFromSearch;
window.doSubGenerate = doSubGenerate;
window.loadSubPromptPresets = loadSubPromptPresets;
window.onSubProviderChange = onSubProviderChange;
window.initSubProviderUI = initSubProviderUI;
(function() {
    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', initSubProviderUI);
    } else {
        initSubProviderUI();
    }
})();

// ========== 字幕任务列表 ==========
var _subTaskListCache = { tasks: [], stats: {} };
var _subTaskPollTimer = null;
var _subTaskExpandedIds = new Set();  // 用户手动展开/折叠的 task_id 集合

function _subStatusText(status) {
    switch (status) {
        case 'queued': return '排队中';
        case 'running': return '运行中';
        case 'done': return '已完成';
        case 'error': return '失败';
        case 'cancelled': return '已取消';
        default: return status || '未知';
    }
}

function _subStatusColor(status) {
    switch (status) {
        case 'queued': return 'color:var(--text3)';
        case 'running': return 'color:var(--info)';
        case 'done': return 'color:var(--success)';
        case 'error': return 'color:var(--danger)';
        case 'cancelled': return 'color:var(--text3)';
        default: return 'color:var(--text3)';
    }
}

function _subStatusBg(status) {
    switch (status) {
        case 'running': return 'background:rgba(79,157,255,0.08)';
        case 'done': return 'background:rgba(80,200,120,0.06)';
        case 'error': return 'background:rgba(229,57,53,0.06)';
        default: return '';
    }
}

function _subFormatTs(ts) {
    if (!ts) return '';
    try {
        var d = new Date(ts * 1000);
        var hh = String(d.getHours()).padStart(2, '0');
        var mm = String(d.getMinutes()).padStart(2, '0');
        var ss = String(d.getSeconds()).padStart(2, '0');
        return hh + ':' + mm + ':' + ss;
    } catch (e) { return ''; }
}

function _subFormatDuration(sec) {
    if (!sec || sec <= 0) return '0s';
    if (sec < 60) return sec.toFixed(1) + 's';
    var m = Math.floor(sec / 60);
    var s = Math.floor(sec % 60);
    return m + 'm' + String(s).padStart(2, '0') + 's';
}

function loadSubTaskList() {
    var container = document.getElementById('sub-tasks-list');
    var filterSel = document.getElementById('sub-tasks-filter');
    var statusFilter = filterSel ? filterSel.value : '';

    var url = '/api/subtitle/manage/tasks?limit=200';
    if (statusFilter) url += '&status=' + encodeURIComponent(statusFilter);

    // 不显示加载中（避免轮询时闪烁），仅首次显示
    if (container && !_subTaskListCache.tasks.length) {
        container.innerHTML = '<div style="padding:20px;text-align:center;color:var(--text3);font-size:13px">加载中...</div>';
    }

    fetch(url)
        .then(function(r) { return r.json(); })
        .then(function(data) {
            if (!data.success) {
                if (container) container.innerHTML = '<div style="padding:20px;text-align:center;color:var(--danger);font-size:13px">加载失败: ' + _subEscapeHtml(data.error || '') + '</div>';
                return;
            }
            _subTaskListCache.tasks = data.tasks || [];
            _subTaskListCache.stats = data.stats || {};
            renderSubTaskList(_subTaskListCache.tasks, data.stats || {});
        })
        .catch(function(err) {
            if (container) container.innerHTML = '<div style="padding:20px;text-align:center;color:var(--danger);font-size:13px">加载异常: ' + _subEscapeHtml(String(err)) + '</div>';
        });
}

function renderSubTaskList(tasks, stats) {
    var container = document.getElementById('sub-tasks-list');
    if (!container) return;

    // 更新统计信息
    var statsEl = document.getElementById('sub-tasks-stats');
    if (statsEl) {
        var parts = [];
        if (stats.running) parts.push('<span style="color:var(--info)">运行中 ' + stats.running + '</span>');
        if (stats.queued) parts.push('<span style="color:var(--text3)">排队 ' + stats.queued + '</span>');
        if (stats.done) parts.push('<span style="color:var(--success)">完成 ' + stats.done + '</span>');
        if (stats.error) parts.push('<span style="color:var(--danger)">失败 ' + stats.error + '</span>');
        if (stats.cancelled) parts.push('<span style="color:var(--text3)">取消 ' + stats.cancelled + '</span>');
        parts.push('<span>共 ' + (stats.total || 0) + '</span>');
        statsEl.innerHTML = parts.join(' · ');
    }

    // 更新 badge
    var badge = document.getElementById('sub-tasks-badge');
    var activeCount = (stats.running || 0) + (stats.queued || 0);
    if (badge) {
        badge.textContent = activeCount;
        badge.style.display = activeCount > 0 ? '' : 'none';
    }

    if (!tasks.length) {
        container.innerHTML = '<div style="padding:20px;text-align:center;color:var(--text3);font-size:13px">暂无字幕任务</div>';
        return;
    }

    var html = '';
    tasks.forEach(function(t, idx) {
        var status = t.status || 'unknown';
        var progress = Math.round((t.progress || 0) * 100);
        var expanded = _subTaskExpandedIds.has(t.id);
        var logs = t.logs || [];
        var progressColor = status === 'error' ? 'var(--danger)' : (status === 'done' ? 'var(--success)' : 'var(--info)');

        html += '<div class="sub-task-item" data-task-id="' + _subEscapeAttr(t.id) + '" style="border-bottom:1px solid var(--border);padding:12px 14px;' + _subStatusBg(status) + '">';

        // 第一行：视频名 + 状态 + 操作按钮
        html += '<div style="display:flex;align-items:center;gap:8px">';
        html += '<span onclick="toggleSubTaskLogs(\'' + _subEscapeAttr(t.id) + '\')" style="cursor:pointer;flex:1;font-size:13px;font-weight:500;color:var(--text);word-break:break-all" title="点击展开/折叠日志">';
        html += (expanded ? '▼' : '▶') + ' ' + _subEscapeHtml(t.video_name || t.video_path || '未知视频');
        html += '</span>';
        html += '<span style="font-size:12px;font-weight:600;' + _subStatusColor(status) + '">' + _subStatusText(status) + '</span>';
        // 取消按钮（仅 queued/running 显示）
        if (status === 'queued' || status === 'running') {
            html += '<button class="btn btn-sm btn-warning" onclick="cancelSubTask(\'' + _subEscapeAttr(t.id) + '\')" title="取消任务"><img src="/icons/ic_close.svg" alt="" class="icon-sm"> 取消</button>';
        }
        html += '</div>';

        // 第二行：进度条
        if (status === 'running' || status === 'done' || status === 'error') {
            html += '<div style="margin-top:6px;display:flex;align-items:center;gap:8px">';
            html += '<div style="flex:1;height:6px;background:var(--bg3);border-radius:3px;overflow:hidden">';
            html += '<div style="width:' + progress + '%;height:100%;background:' + progressColor + ';transition:width .3s"></div>';
            html += '</div>';
            html += '<span style="font-size:11px;color:var(--text3);min-width:36px;text-align:right">' + progress + '%</span>';
            html += '</div>';
        }

        // 第三行：元数据信息
        var meta = [];
        if (t.created_ts) meta.push('提交: ' + _subFormatTs(t.created_ts));
        if (t.source_lang) meta.push('源语言: ' + _subEscapeHtml(t.source_lang));
        if (t.target_lang) meta.push('目标: ' + _subEscapeHtml(t.target_lang));
        if (t.task_modes && t.task_modes.length) {
            var modeLabels = t.task_modes.map(function(m) {
                if (m === 'asr') return '识别';
                if (m === 'translate') return '翻译';
                if (m === 't2s') return '繁转简';
                return m;
            });
            meta.push('模式: ' + modeLabels.join('+'));
        }
        if (t.device_used && t.device_used !== 'unknown') meta.push('设备: ' + _subEscapeHtml(t.device_used));
        if (t.total_duration > 0) meta.push('时长: ' + _subFormatDuration(t.total_duration));
        if (t.speed > 0) meta.push('速度: ' + t.speed.toFixed(1) + 'x');
        if (t.prompt_name) meta.push('提示词: ' + _subEscapeHtml(t.prompt_name));
        if (meta.length) {
            html += '<div style="margin-top:6px;font-size:11px;color:var(--text3);display:flex;flex-wrap:wrap;gap:10px">' + meta.join(' · ') + '</div>';
        }

        // 错误信息
        if (status === 'error' && t.error) {
            html += '<div style="margin-top:6px;font-size:12px;color:var(--danger);background:rgba(229,57,53,0.08);padding:6px 8px;border-radius:4px;word-break:break-all">错误: ' + _subEscapeHtml(t.error) + '</div>';
        }

        // 日志区域（可折叠）
        if (logs.length) {
            var logDisplay = expanded ? 'block' : 'none';
            html += '<div class="sub-task-logs" style="margin-top:8px;display:' + logDisplay + ';max-height:280px;overflow-y:auto;background:var(--bg);border:1px solid var(--border);border-radius:6px;padding:8px 10px;font-family:Consolas,Monaco,monospace;font-size:11px;line-height:1.7;color:var(--text2);white-space:pre-wrap;word-break:break-all">';
            logs.forEach(function(line) {
                html += _subEscapeHtml(line) + '\n';
            });
            html += '</div>';
        }

        html += '</div>';
    });
    container.innerHTML = html;
}

function toggleSubTaskLogs(taskId) {
    if (!taskId) return;
    if (_subTaskExpandedIds.has(taskId)) {
        _subTaskExpandedIds.delete(taskId);
    } else {
        _subTaskExpandedIds.add(taskId);
    }
    // 仅重渲染当前项的日志显示，避免整体刷新丢失滚动位置
    var item = document.querySelector('.sub-task-item[data-task-id="' + taskId + '"]');
    if (!item) return;
    var logsBox = item.querySelector('.sub-task-logs');
    if (!logsBox) {
        // 没有日志区域，触发整体重渲染（可能刚加载完）
        renderSubTaskList(_subTaskListCache.tasks, _subTaskListCache.stats);
        return;
    }
    var isExpanded = _subTaskExpandedIds.has(taskId);
    logsBox.style.display = isExpanded ? 'block' : 'none';
    // 更新展开标记
    var titleSpan = item.querySelector('span[onclick^="toggleSubTaskLogs"]');
    if (titleSpan) {
        var arrow = isExpanded ? '▼' : '▶';
        titleSpan.innerHTML = titleSpan.innerHTML.replace(/^[▼▶]\s/, arrow + ' ');
    }
}

function cancelSubTask(taskId) {
    if (!taskId) return;
    if (!confirm('确认取消此字幕生成任务？')) return;
    fetch('/api/subtitle/manage/cancel', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ task_id: taskId })
    }).then(function(r) { return r.json(); }).then(function(data) {
        if (data.success) {
            _subShowToast('任务已取消', 'success');
            loadSubTaskList();
        } else {
            _subShowToast('取消失败: ' + (data.error || ''), 'error');
        }
    }).catch(function(err) {
        _subShowToast('请求异常: ' + err, 'error');
    });
}

function clearSubFinishedTasks() {
    if (!confirm('确认清理所有已完成/已取消的任务记录？（失败任务默认保留，便于排查）')) return;
    fetch('/api/subtitle/manage/clear', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ keep_errors: true })
    }).then(function(r) { return r.json(); }).then(function(data) {
        if (data.success) {
            _subShowToast(data.message || ('已清理 ' + data.removed + ' 个任务记录'), 'success');
            _subTaskExpandedIds.clear();
            loadSubTaskList();
        } else {
            _subShowToast('清理失败: ' + (data.error || ''), 'error');
        }
    }).catch(function(err) {
        _subShowToast('请求异常: ' + err, 'error');
    });
}

function toggleSubTaskAutoRefresh(checkbox) {
    if (checkbox.checked) {
        startSubTaskAutoRefresh();
    } else {
        stopSubTaskAutoRefresh();
    }
}

function startSubTaskAutoRefresh() {
    stopSubTaskAutoRefresh();
    _subTaskPollTimer = setInterval(function() {
        // 仅当任务列表 tab 可见时才轮询，避免无意义请求
        var tasksEl = document.getElementById('subtab-tasks');
        if (!tasksEl || tasksEl.style.display === 'none') {
            return;
        }
        loadSubTaskList();
    }, 3000);
}

function stopSubTaskAutoRefresh() {
    if (_subTaskPollTimer) {
        clearInterval(_subTaskPollTimer);
        _subTaskPollTimer = null;
    }
}

// 暴露任务列表相关函数到全局
window.loadSubTaskList = loadSubTaskList;
window.toggleSubTaskLogs = toggleSubTaskLogs;
window.cancelSubTask = cancelSubTask;
window.clearSubFinishedTasks = clearSubFinishedTasks;
window.toggleSubTaskAutoRefresh = toggleSubTaskAutoRefresh;
window.startSubTaskAutoRefresh = startSubTaskAutoRefresh;
window.stopSubTaskAutoRefresh = stopSubTaskAutoRefresh;
