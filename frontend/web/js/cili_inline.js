/* === 资源版本（P3 资产版本机制）：继承本脚本自身的 ?v= ===
 * 模板用 {{ asset('/js/cili_inline.js') }} 注入该值，其内容哈希已涵盖本 loader 及其全部依赖
 * （见 backend/core/base/assets.py 的 BUNDLES），故动态注入的子资源直接复用它即可，
 * 无需再手写版本串，也不会出现"loader 换版但子资源没换"的缓存不一致。 */
var __AV = (function () {
    var FB = '20260726';
    try {
        var el = document.currentScript;
        if (!el && document.scripts) {
            var ss = document.scripts, i;
            for (i = ss.length - 1; i >= 0; i--) {
                if (ss[i].src && ss[i].src.indexOf('/js/cili_inline.js') >= 0) { el = ss[i]; break; }
            }
        }
        var v = el && new URL(el.src, location.href).searchParams.get('v');
        return v || FB;
    } catch (e) { return FB; }
})();

/* cili_inline.js - 从 cili.html 抽取的内联 JS */
/* 抽取时间: 2026-08-04 */
/* 原内联 JS 行数: 1088 行 */
/* 注意：保留全局作用域，因 HTML 中 onclick 等内联事件需访问全局函数 */

// showToast 已统一由 utils.js 提供，此处不再重复定义。

var _ciliTasks = [];
var _ciliFilter = '';
var _ciliRefreshTimer = null;
var _ciliSelectedTorrent = null;
var _ciliCurrentTab = 'magnet';
var _securityCache = {};
var _resolvedSource = null;
var _resolvedFiles = [];
var _stuckTaskFirstSeen = {};

document.addEventListener('DOMContentLoaded', function() {
    checkCiliServiceState();
    refreshCiliTasks();
    startCiliAutoRefresh();
    initTorrentDrop();
});

function startCiliAutoRefresh() {
    if (_ciliRefreshTimer) clearInterval(_ciliRefreshTimer);
    _ciliRefreshTimer = setInterval(function() {
        refreshCiliTasks();
    }, 3000);
}

function stopCiliAutoRefresh() {
    if (_ciliRefreshTimer) {
        clearInterval(_ciliRefreshTimer);
        _ciliRefreshTimer = null;
    }
}

function checkCiliServiceState() {
    fetch('/api/gopeed/config')
        .then(function(r) { return r.json(); })
        .then(function(data) {
            updateCiliServiceUI(data);
        })
        .catch(function() {
            updateCiliServiceUI({ ok: false });
        });
}

function updateCiliServiceUI(data) {
    var badge = document.getElementById('cili-service-badge');
    var dot = document.getElementById('cili-status-dot');
    var text = document.getElementById('cili-status-text');
    var btnToggle = document.getElementById('btn-service-toggle');
    var btnAdd = document.getElementById('btn-add-task');

    var running = data.ok || data.status === 'running' || data.connected === true || data.running === true;
    if (running) {
        badge.className = 'cili-service-badge running';
        dot.className = 'cili-status-dot running';
        text.textContent = '运行中';
        if (btnToggle) btnToggle.textContent = '停止服务';
        if (btnAdd) btnAdd.disabled = false;
    } else {
        badge.className = 'cili-service-badge stopped';
        dot.className = 'cili-status-dot stopped';
        text.textContent = '未启动';
        if (btnToggle) btnToggle.textContent = '启动服务';
        if (btnAdd) btnAdd.disabled = true;
    }
}

function toggleCiliService() {
    var text = document.getElementById('btn-service-toggle').textContent;
    if (text === '启动服务') {
        fetch('/api/gopeed/service/start', { method: 'POST' })
            .then(function(r) { return r.json(); })
            .then(function(data) {
                if (data.ok) {
                    showToast('服务已启动');
                    checkCiliServiceState();
                } else {
                    showToast('启动失败: ' + (data.error || '未知错误'));
                }
            })
            .catch(function(e) {
                showToast('启动失败: ' + e.message);
            });
    } else {
        fetch('/api/gopeed/service/stop', { method: 'POST' })
            .then(function(r) { return r.json(); })
            .then(function(data) {
                if (data.ok) {
                    showToast('服务已停止');
                    checkCiliServiceState();
                } else {
                    showToast('停止失败: ' + (data.error || '未知错误'));
                }
            })
            .catch(function(e) {
                showToast('停止失败: ' + e.message);
            });
    }
}

function showCiliAddBox() {
    var box = document.getElementById('cili-add-box');
    if (box) box.style.display = 'block';
    var input = document.getElementById('cili-magnet-input');
    if (input) input.focus();
}

function hideCiliAddBox() {
    var box = document.getElementById('cili-add-box');
    if (box) box.style.display = 'none';
    var input = document.getElementById('cili-magnet-input');
    if (input) input.value = '';
    _resolvedSource = null;
    _resolvedFiles = [];
    _ciliSelectedTorrent = null;
    var panel = document.getElementById('cili-files-panel');
    if (panel) { panel.style.display = 'none'; panel.innerHTML = ''; }
    var progressEl = document.getElementById('cili-upload-progress');
    if (progressEl) progressEl.textContent = '';
}

function addCiliTask() {
    var input = document.getElementById('cili-magnet-input');
    var source = (input ? input.value : '').trim();
    if (!source) { showToast('请输入磁力链接'); return; }
    if (!source.startsWith('magnet:')) { showToast('无效的磁力链接'); return; }
    resolveMagnet();
}

function resolveMagnet() {
    var input = document.getElementById('cili-magnet-input');
    var source = (input ? input.value : '').trim();
    if (!source) { showToast('请输入磁力链接'); return; }
    if (!source.startsWith('magnet:')) { showToast('无效的磁力链接'); return; }

    showResolveLoading(true);
    fetch('/api/gopeed/resolve', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ source: source })
    })
    .then(function(r) { return r.json(); })
    .then(function(data) {
        if (data.ok && data.files) {
            _resolvedSource = data.source;
            _resolvedFiles = data.files;
            renderFileList(data.files, data.name, data.size);
        } else {
            showToast('解析失败: ' + (data.error || '未知错误'));
            hideResolveLoading();
        }
    })
    .catch(function(e) {
        showToast('解析失败: ' + e.message);
        hideResolveLoading();
    });
}

function resolveTorrent() {
    if (!_ciliSelectedTorrent) { showToast('请先选择种子文件'); return; }

    var file = _ciliSelectedTorrent;
    var formData = new FormData();
    formData.append('file', file);

    var progressEl = document.getElementById('cili-upload-progress');
    if (progressEl) progressEl.textContent = '正在解析种子...';

    showResolveLoading();
    var xhr = new XMLHttpRequest();
    xhr.open('POST', '/api/gopeed/resolve');
    xhr.onload = function() {
        try {
            var data = JSON.parse(xhr.responseText);
            if (data.ok && data.files) {
                _resolvedSource = data.source;
                _resolvedFiles = data.files;
                renderFileList(data.files, data.name, data.size);
                if (progressEl) progressEl.textContent = '';
            } else {
                showToast('解析失败: ' + (data.error || '未知错误'));
                if (progressEl) progressEl.textContent = '解析失败';
                hideResolveLoading();
            }
        } catch (e) {
            showToast('解析失败: ' + e.message);
            if (progressEl) progressEl.textContent = '解析失败';
            hideResolveLoading();
        }
    };
    xhr.onerror = function() {
        showToast('解析失败: 网络错误');
        if (progressEl) progressEl.textContent = '解析失败';
        hideResolveLoading();
    };
    xhr.send(formData);
}

function showResolveLoading(isMagnet) {
    var panel = document.getElementById('cili-files-panel');
    panel.style.display = 'block';
    var msg = isMagnet
        ? '正在连接网络获取磁力链接元数据，可能需要 30-120 秒...'
        : '正在解析种子内容...';
    panel.innerHTML = '<div class="cili-resolve-loading"><span class="spinner"></span>' + msg + '</div>';
}

function hideResolveLoading() {
    var panel = document.getElementById('cili-files-panel');
    panel.style.display = 'none';
    panel.innerHTML = '';
}

var _videoExts = ['.mp4', '.mkv', '.avi', '.mov', '.webm', '.flv', '.ts', '.wmv', '.m4v'];
var _ignoreNames = /padding_file|_____padding/;

function getFileIcon(name) {
    var ext = name.substring(name.lastIndexOf('.')).toLowerCase();
    if (_videoExts.indexOf(ext) > -1) return '<i class="fas fa-film" style="color:var(--accent);"></i>';
    if (ext === '.jpg' || ext === '.jpeg' || ext === '.png' || ext === '.bmp' || ext === '.gif') return '<i class="fas fa-image" style="color:var(--warning);"></i>';
    if (ext === '.mp3' || ext === '.flac' || ext === '.wav' || ext === '.aac') return '<i class="fas fa-music" style="color:var(--success);"></i>';
    if (ext === '.txt' || ext === '.mht') return '<i class="fas fa-file-alt" style="color:var(--text3);"></i>';
    if (ext === '.apk') return '<i class="fab fa-android" style="color:var(--success);"></i>';
    return '<i class="fas fa-file" style="color:var(--text3);"></i>';
}

function isVideo(name) {
    var ext = name.substring(name.lastIndexOf('.')).toLowerCase();
    return _videoExts.indexOf(ext) > -1;
}

function renderFileList(files, name, totalSize) {
    var panel = document.getElementById('cili-files-panel');

    var hasVideo = files.some(function(f) {
        var fname = f.path ? f.path + '/' + f.name : f.name;
        return isVideo(f.name) && !_ignoreNames.test(fname);
    });

    var html = '';
    html += '<div class="cili-files-header">';
    html += '  <span>选择下载文件（共 ' + files.length + ' 个文件，' + formatFileSize(totalSize) + '）</span>';
    html += '  <label><input type="checkbox" id="cili-select-all" onchange="toggleSelectAll(this)" checked> 全选</label>';
    html += '</div>';
    html += '<div class="cili-files-list">';

    files.forEach(function(f, i) {
        var fullName = f.path ? f.path + '/' + f.name : f.name;
        var ignored = _ignoreNames.test(f.name);
        var checked = ignored ? '' : 'checked';
        var style = ignored ? 'opacity:0.4;' : '';
        html += '<div class="cili-file-item" style="' + style + '" onclick="toggleFileCheck(' + i + ', event)">';
        html += '  <input type="checkbox" class="cili-file-check" data-idx="' + i + '" ' + checked + ' onclick="event.stopPropagation();">';
        html += '  <div class="cili-file-icon">' + getFileIcon(f.name) + '</div>';
        html += '  <div class="cili-file-info">';
        html += '    <div class="cili-file-name" title="' + escapeHtml(fullName) + '">' + escapeHtml(fullName) + '</div>';
        html += '    <div class="cili-file-size">' + formatFileSize(f.size) + (ignored ? ' (填充文件)' : '') + '</div>';
        html += '  </div>';
        html += '</div>';
    });

    html += '</div>';

    if (hasVideo) {
        html += '<div class="cili-files-options">';
        html += '  <div style="color:var(--text3);font-size:12px;"><i class="fas fa-info-circle" style="color:var(--accent);"></i> 下载完成后可点击播放按钮启动边下边播</div>';
        html += '</div>';
    }

    html += '<div class="cili-files-actions">';
    html += '  <button class="btn btn-secondary" onclick="hideCiliAddBox()">取消</button>';
    html += '  <button class="btn btn-primary" onclick="startDownload()"><img src="/icons/ic_download.svg" alt="" class="icon-sm"> 开始下载</button>';
    html += '</div>';

    panel.innerHTML = html;
    panel.style.display = 'block';
}

function toggleFileCheck(idx, e) {
    var cb = document.querySelector('.cili-file-check[data-idx="' + idx + '"]');
    if (cb) {
        cb.checked = !cb.checked;
        updateSelectAllState();
    }
}

function toggleSelectAll(checkbox) {
    document.querySelectorAll('.cili-file-check').forEach(function(cb) {
        var item = cb.closest('.cili-file-item');
        if (item && item.style.opacity === '0.4') return;
        cb.checked = checkbox.checked;
    });
}

function updateSelectAllState() {
    var all = document.getElementById('cili-select-all');
    if (!all) return;
    var checks = document.querySelectorAll('.cili-file-check');
    var allChecked = true;
    checks.forEach(function(cb) {
        var item = cb.closest('.cili-file-item');
        if (item && item.style.opacity === '0.4') return;
        if (!cb.checked) allChecked = false;
    });
    all.checked = allChecked;
}

function startDownload() {
    if (!_resolvedSource) { showToast('请先解析种子'); return; }

    var selectedIndices = [];
    document.querySelectorAll('.cili-file-check').forEach(function(cb) {
        if (cb.checked) {
            selectedIndices.push(parseInt(cb.dataset.idx));
        }
    });

    if (selectedIndices.length === 0) { showToast('请至少选择一个文件'); return; }

    fetch('/api/gopeed/download', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
            source: _resolvedSource,
            selectFiles: selectedIndices
        })
    })
    .then(function(r) { return r.json(); })
    .then(function(data) {
        if (data.ok || data.success || data.id) {
            showToast('任务已添加');
            hideCiliAddBox();
            refreshCiliTasks();
            setTimeout(function() { refreshCiliTasks(); }, 2000);
        } else {
            showToast('下载失败: ' + (data.error || '未知错误'));
        }
    })
    .catch(function(e) {
        showToast('下载失败: ' + e.message);
    });
}

function refreshCiliTasks() {
    fetch('/api/gopeed/tasks')
        .then(function(r) { return r.json(); })
        .then(function(data) {
            if (data.error) {
                renderCiliTasks([]);
                return;
            }
            var tasks = data.tasks || data.list || data.data || [];
            _ciliTasks = tasks;
            renderCiliTasks(tasks);
            updateCiliServiceUI(data);
        })
        .catch(function() {
            renderCiliTasks([]);
        });
}

function renderCiliTasks(tasks) {
    var container = document.getElementById('cili-task-list');
    if (!container) return;

    var filtered = tasks;
    if (_ciliFilter) {
        filtered = tasks.filter(function(t) {
            return (t.status || '').toLowerCase() === _ciliFilter.toLowerCase();
        });
    }

    if (!filtered || filtered.length === 0) {
        container.innerHTML = ''
            + '<div class="cili-empty">'
            + '  <div><img src="/icons/ic_download.svg" alt=""></div>'
            + '  <div class="cili-empty-text">' + (_ciliFilter ? '没有符合条件的任务' : '暂无下载任务') + '</div>'
            + '  <div class="cili-empty-hint">' + (_ciliFilter ? '尝试切换其他筛选条件' : '点击「新建任务」添加磁力链接开始下载') + '</div>'
            + '</div>';
        return;
    }

    var html = '';
    var stuckIds = detectStuckTasks(filtered);

    filtered.forEach(function(t) {
        var status = (t.status || 'ready').toLowerCase();
        var isStuck = !!stuckIds[t.id];
        var displayStatus = isStuck ? 'stuck' : status;
        var progressObj = t.progress || {};
        var downloaded = parseFloat(progressObj.downloaded || 0);
        var total = parseFloat((t.meta && t.meta.res && t.meta.res.size) || 0);
        var progress = total > 0 ? (downloaded / total) * 100 : 0;
        if (displayStatus === 'done') progress = 100;
        var progressClass = displayStatus === 'done' ? 'done' : (displayStatus === 'error' ? 'error' : (displayStatus === 'stuck' ? 'error' : (displayStatus === 'pause' ? 'pause' : '')));
        var speedText = t.speed_text || formatSpeed(progressObj.speed || 0);
        var sizeText = t.size_text || formatDownloadSize(downloaded, total);
        var name = t.name || (t.meta && t.meta.res && t.meta.res.name) || (t.meta && t.meta.req && t.meta.req.name) || t.source || '未知任务';
        if (isStuck && (name === 'unknown' || !name)) name = '种子解析失败（将自动清理）';
        if (name.length > 80) name = name.substring(0, 80) + '...';
        var taskId = t.id || '';
        var filePath = t.path || (t.meta && t.meta.opts && t.meta.opts.path) || t.dir || t.save_path || '';

        html += '<div class="cili-task' + (isStuck ? ' stuck' : '') + '">';
        html += '  <div class="cili-task-icon"><img src="/icons/ic_file.svg" alt=""></div>';
        html += '  <div class="cili-task-info">';
        html += '    <div class="cili-task-name" title="' + escapeHtml(name) + '">' + escapeHtml(name) + '</div>';
        html += '    <div class="cili-task-meta">';
        html += '      <span style="display:flex;align-items:center;gap:4px;"><span class="cili-status-dot ' + displayStatus + '"></span>' + formatCiliStatus(displayStatus) + '</span>';
        if (speedText && !isStuck) html += '      <span>' + speedText + '</span>';
        if (sizeText) html += '      <span>' + sizeText + '</span>';
        html += '    </div>';
        if (isStuck) html += '    <div class="cili-stuck-hint"><i class="fas fa-exclamation-triangle"></i> 种子文件解析失败，系统将自动清理</div>';
        html += '  </div>';
        if (status === 'done' && filePath) {
            html += '  <div class="cili-task-security" data-security-path="' + escapeHtml(filePath) + '" data-security-id="' + escapeHtml(taskId) + '"><i class="fas fa-clock" style="color:var(--text3);"></i></div>';
        } else if (status === 'done') {
            html += '  <div class="cili-task-security" title="无文件路径"><i class="fas fa-question-circle" style="color:var(--text3);"></i></div>';
        } else {
            html += '  <div class="cili-task-security"></div>';
        }
        html += '  <div class="cili-task-progress-wrap">';
        html += '    <div class="cili-progress-bar"><div class="cili-progress-fill ' + progressClass + '" style="width:' + progress + '%"></div></div>';
        html += '    <div class="cili-progress-text">' + progress.toFixed(1) + '%</div>';
        html += '  </div>';
        html += '  <div class="cili-task-actions">';
        if (!isStuck && status === 'running') {
            html += '    <button class="btn btn-sm btn-secondary" onclick="pauseCiliTask(\'' + taskId + '\')" title="暂停"><img src="/icons/ic_pause.svg" alt="" class="icon-sm"></button>';
        } else if (!isStuck && (status === 'pause' || status === 'ready')) {
            html += '    <button class="btn btn-sm btn-secondary" onclick="resumeCiliTask(\'' + taskId + '\')" title="恢复"><img src="/icons/ic_play.svg" alt="" class="icon-sm"></button>';
        }
        if (status === 'done') {
            html += '    <button class="btn btn-sm btn-ghost" onclick="openCiliInFileManager(\'' + escapeHtml(filePath) + '\')" title="在文件管理中打开"><img src="/icons/ic_folder.svg" alt="" class="icon-sm"></button>';
        }
        if (!isStuck && (status === 'running' || status === 'pause')) {
            html += '    <button class="btn btn-sm btn-primary" onclick="streamTask(\'' + taskId + '\', \'' + escapeHtml(name) + '\')" title="边下边播"><img src="/icons/ic_play.svg" alt="" class="icon-sm"></button>';
        }
        html += '    <button class="btn btn-sm btn-danger" onclick="deleteCiliTask(\'' + taskId + '\')" title="删除"><img src="/icons/ic_delete.svg" alt="" class="icon-sm"></button>';
        html += '  </div>';
        html += '</div>';
    });

    container.innerHTML = html;

    // fetch security status for done tasks
    container.querySelectorAll('.cili-task-security[data-security-path]').forEach(function(el) {
        var path = el.dataset.securityPath;
        if (!path) return;
        if (_securityCache[path] !== undefined) {
            updateSecurityIcon(el, _securityCache[path]);
            return;
        }
        fetch('/api/security/status?path=' + encodeURIComponent(path))
            .then(function(r) { return r.json(); })
            .then(function(data) {
                var status = data.status || data.result || data.state || 'unknown';
                _securityCache[path] = status;
                updateSecurityIcon(el, status);
            })
            .catch(function() {
                _securityCache[path] = 'unknown';
                updateSecurityIcon(el, 'unknown');
            });
    });
}

function updateSecurityIcon(el, status) {
    var s = (status || '').toLowerCase();
    if (s === 'safe' || s === 'clean' || s === 'secure') {
        el.innerHTML = '<i class="fas fa-shield-alt" style="color:var(--success);" title="安全"></i>';
    } else if (s === 'threat' || s === 'danger' || s === 'infected' || s === 'unsafe' || s === 'malicious') {
        el.innerHTML = '<i class="fas fa-exclamation-triangle" style="color:var(--danger);" title="威胁"></i>';
    } else if (s === 'scanning' || s === 'pending') {
        el.innerHTML = '<i class="fas fa-clock" style="color:var(--text3);" title="扫描中"></i>';
    } else {
        el.innerHTML = '<i class="fas fa-clock" style="color:var(--text3);" title="待扫描"></i>';
    }
}

function filterCiliTasks(btn, filter) {
    _ciliFilter = filter;
    document.querySelectorAll('.cili-filter-btn').forEach(function(el) {
        el.classList.toggle('active', el.dataset.filter === filter);
    });
    renderCiliTasks(_ciliTasks);
}

function pauseCiliTask(id) {
    fetch('/api/gopeed/pause', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ id: id })
    })
    .then(function(r) { return r.json(); })
    .then(function(data) {
        if (data.ok || data.success) {
            showToast('任务已暂停');
            refreshCiliTasks();
        } else {
            showToast('操作失败: ' + (data.error || '未知错误'));
        }
    })
    .catch(function(e) {
        showToast('操作失败: ' + e.message);
    });
}

function resumeCiliTask(id) {
    fetch('/api/gopeed/resume', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ id: id })
    })
    .then(function(r) { return r.json(); })
    .then(function(data) {
        if (data.ok || data.success) {
            showToast('任务已恢复');
            refreshCiliTasks();
        } else {
            showToast('操作失败: ' + (data.error || '未知错误'));
        }
    })
    .catch(function(e) {
        showToast('操作失败: ' + e.message);
    });
}

function deleteCiliTask(id) {
    if (!confirm('确定要删除此任务吗？')) return;
    fetch('/api/gopeed/delete', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ id: id, remove_files: false })
    })
    .then(function(r) { return r.json(); })
    .then(function(data) {
        if (data.ok || data.success) {
            showToast('任务已删除');
            refreshCiliTasks();
        } else {
            showToast('删除失败: ' + (data.error || '未知错误'));
        }
    })
    .catch(function(e) {
        showToast('删除失败: ' + e.message);
    });
}

function clearCiliCompleted() {
    if (!confirm('确定要清除所有已完成的任务吗？')) return;
    var completed = _ciliTasks.filter(function(t) {
        return (t.status || '').toLowerCase() === 'done';
    });
    var count = completed.length;
    if (count === 0) {
        showToast('没有已完成的任务');
        return;
    }
    var deleted = 0;
    completed.forEach(function(t) {
        fetch('/api/gopeed/delete', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ id: t.id, remove_files: false })
        })
        .then(function() {
            deleted++;
            if (deleted >= count) {
                showToast('已清除 ' + count + ' 个任务');
                refreshCiliTasks();
            }
        })
        .catch(function() {
            deleted++;
            if (deleted >= count) {
                showToast('已清除 ' + count + ' 个任务');
                refreshCiliTasks();
            }
        });
    });
}

function openCiliInFileManager(path) {
    if (!path) {
        showToast('文件路径未知');
        return;
    }
    var dir = path;
    if (dir.indexOf('.') > -1 || dir.indexOf('/') > -1) {
        var lastSlash = dir.lastIndexOf('\\');
        if (lastSlash === -1) lastSlash = dir.lastIndexOf('/');
        if (lastSlash > -1) dir = dir.substring(0, lastSlash);
    }
    window.open('/file?path=' + encodeURIComponent(dir), '_blank');
}

function streamTask(taskId, name) {
    // 动态加载 xgplayer（仅首次）
    var loadScript = function(src, cb) {
        if (document.querySelector('script[src="' + src + '"]')) { cb && cb(); return; }
        var s = document.createElement('script');
        s.src = src; s.onload = cb;
        document.head.appendChild(s);
    };
    var loadCss = function(href) {
        if (document.querySelector('link[href="' + href + '"]')) return;
        var l = document.createElement('link');
        l.rel = 'stylesheet'; l.href = href;
        document.head.appendChild(l);
    };

    loadCss('/lib/xgplayer.min.css?v=' + __AV + '');
    loadScript('/lib/xgplayer.min.js?v=' + __AV + '', function() {
        loadScript('/lib/xgplayer-hls.min.js?v=' + __AV + '', function() {
            _startDlStream(taskId, name);
        });
    });

    // 显示加载中
    var overlay = document.createElement('div');
    overlay.id = 'stream-overlay';
    overlay.style.cssText = 'position:fixed;top:0;left:0;width:100%;height:100%;background:rgba(0,0,0,0.95);z-index:99998;display:flex;flex-direction:column;align-items:center;justify-content:center;';
    overlay.innerHTML = '<div style="color:#fff;font-size:14px;">正在启动边下边播...</div>';
    document.body.appendChild(overlay);
}

function _startDlStream(taskId, name) {
    var overlay = document.getElementById('stream-overlay');
    if (!overlay) return;

    fetch('/api/dl_stream/' + taskId + '/start', { method: 'POST' })
        .then(function(r) { return r.json(); })
        .then(function(data) {
            if (data.error) {
                overlay.innerHTML = '<div style="color:#f85149;font-size:14px;">' + data.error + '</div>' +
                    '<button onclick="document.getElementById(\'stream-overlay\').remove()" style="margin-top:12px;padding:6px 16px;background:rgba(255,255,255,0.1);color:#fff;border:1px solid rgba(255,255,255,0.2);border-radius:6px;cursor:pointer;">关闭</button>';
                return;
            }
            _renderStreamPlayer(taskId, name, data);
        })
        .catch(function(err) {
            overlay.innerHTML = '<div style="color:#f85149;font-size:14px;">启动失败: ' + err.message + '</div>';
        });
}

function _renderStreamPlayer(taskId, name, sessionData) {
    var overlay = document.getElementById('stream-overlay');
    var sessionId = sessionData.session_id;
    var m3u8Url = sessionData.m3u8_url;
    var isTranscode = sessionData.transcode;

    overlay.innerHTML = '';

    // 顶部标题栏
    var header = document.createElement('div');
    header.style.cssText = 'position:absolute;top:0;left:0;right:0;padding:16px 24px;display:flex;justify-content:space-between;align-items:center;z-index:99999;background:linear-gradient(to bottom,rgba(0,0,0,0.7),transparent);';
    var titleEl = document.createElement('div');
    titleEl.style.cssText = 'color:#fff;font-size:14px;max-width:70%;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;';
    titleEl.textContent = name + (isTranscode ? ' [转码]' : ' [重封装]');
    var closeBtn = document.createElement('button');
    closeBtn.innerHTML = '<img src="/icons/ic_close.svg" alt="" class="icon-sm"> 关闭';
    closeBtn.style.cssText = 'background:rgba(255,255,255,0.1);color:#fff;border:1px solid rgba(255,255,255,0.2);padding:8px 16px;border-radius:6px;cursor:pointer;font-size:14px;';
    closeBtn.onclick = function() { _closeStream(taskId, sessionId); };
    header.appendChild(titleEl);
    header.appendChild(closeBtn);
    overlay.appendChild(header);

    // 播放器容器
    var playerWrap = document.createElement('div');
    playerWrap.id = 'dl-stream-player';
    playerWrap.style.cssText = 'width:90%;max-width:1280px;aspect-ratio:16/9;background:#000;border-radius:8px;overflow:hidden;';
    overlay.appendChild(playerWrap);

    // 状态提示
    var hint = document.createElement('div');
    hint.id = 'dl-stream-hint';
    hint.style.cssText = 'color:rgba(255,255,255,0.7);font-size:12px;margin-top:8px;text-align:center;min-height:18px;';
    overlay.appendChild(hint);

    // 进度信息
    var progressInfo = document.createElement('div');
    progressInfo.id = 'dl-stream-progress';
    progressInfo.style.cssText = 'color:rgba(255,255,255,0.5);font-size:11px;margin-top:4px;text-align:center;';
    overlay.appendChild(progressInfo);

    // 等待面板（含取消按钮）
    var waitPanel = document.createElement('div');
    waitPanel.id = 'dl-stream-wait';
    waitPanel.style.cssText = 'margin-top:12px;display:none;align-items:center;justify-content:center;gap:12px;';
    waitPanel.innerHTML = '<button id="dl-stream-cancel-wait" style="background:rgba(248,81,73,0.2);color:#f85149;border:1px solid rgba(248,81,73,0.4);padding:6px 14px;border-radius:6px;cursor:pointer;font-size:12px;">取消等待</button>';
    overlay.appendChild(waitPanel);

    // 初始化 xgplayer
    var player = new Player({
        id: 'dl-stream-player',
        isLive: false,
        autoplay: true,
        playsinline: true,
        screenShot: true,
        pip: true,
        lang: 'zh-cn',
        playbackRate: [0.5, 1, 1.25, 1.5, 2],
        plugins: typeof HlsPlayer !== 'undefined' ? [HlsPlayer] : [],
        url: m3u8Url,
        hls: {
            config: {
                liveSyncDurationCount: 2,
                maxBufferLength: 30,
                maxMaxBufferLength: 60
            }
        }
    });

    // 进度轮询
    var progressTimer = setInterval(function() {
        if (!document.getElementById('stream-overlay')) {
            clearInterval(progressTimer);
            return;
        }
        fetch('/api/dl_stream/' + taskId + '/progress')
            .then(function(r) { return r.json(); })
            .then(function(p) {
                var pct = Math.round((p.progress_percent || 0) * 100);
                var speed = formatSpeed(p.download_speed);
                var sizeText = formatFileSize(p.downloaded_bytes || 0) + ' / ' + formatFileSize(p.total_bytes || 0);
                progressInfo.textContent = '下载进度: ' + pct + '% | ' + sizeText + (speed ? ' | ' + speed : '') + (p.is_complete ? ' | 已完成' : '');
            })
            .catch(function() {});
    }, 2000);

    // ========== Seek 协同（修复版） ==========
    // 协同流程：
    // 1. seeking 事件触发（防抖 300ms，避免连续拖动产生大量请求）
    // 2. 调用 /seek_check 检查目标位置是否已下载
    // 3. 若 can_seek=true，调用 /seek 重启 FFmpeg，前端 player.reload() 加载新 m3u8
    // 4. 若 can_seek=false，显示等待提示 + 取消按钮，每 3 秒轮询
    //    当 can_seek 变为 true 时，自动调用 /seek 并 reload

    var seekDebounceTimer = null;       // 防抖定时器
    var seekCheckTimer = null;          // 等待轮询定时器
    var seekAbortController = null;     // 取消未完成的 seek_check 请求
    var isSeeking = false;              // 标记是否正在执行 seek 操作（避免重入）
    var pendingSeekTime = -1;           // 等待中的目标时间

    function clearSeekTimers() {
        if (seekDebounceTimer) { clearTimeout(seekDebounceTimer); seekDebounceTimer = null; }
        if (seekCheckTimer) { clearInterval(seekCheckTimer); seekCheckTimer = null; }
        if (seekAbortController) {
            try { seekAbortController.abort(); } catch(e) {}
            seekAbortController = null;
        }
    }

    function hideWaitPanel() {
        waitPanel.style.display = 'none';
        hint.textContent = '';
        hint.style.color = 'rgba(255,255,255,0.7)';
    }

    function showWaitPanel(message) {
        hint.textContent = message;
        hint.style.color = '#fbbf24';
        waitPanel.style.display = 'flex';
    }

    // 执行真正的 seek：调用后端 /seek 重启 FFmpeg
    function executeSeek(seekTime) {
        if (isSeeking) return;
        isSeeking = true;
        hint.textContent = '正在跳转...';
        hint.style.color = 'rgba(255,255,255,0.7)';
        waitPanel.style.display = 'none';

        fetch('/api/dl_stream/' + taskId + '/seek', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ time: seekTime })
        })
        .then(function(r) { return r.json(); })
        .then(function(data) {
            if (data.success) {
                // 后端已重启 FFmpeg 并清空旧 segment，前端重新加载 m3u8
                hint.textContent = '';
                // 由于 FFmpeg 使用 -ss seekTime 进行了 input seeking，
                // 生成的 HLS segments 时间戳从 0 开始（对应原视频的 seekTime 位置），
                // 所以前端 player 从 0 播放即可，无需设置 currentTime
                try {
                    // 优先使用 xgplayer 的 src 方法切换 URL
                    if (typeof player.src === 'function') {
                        player.src(data.m3u8_url);
                    } else if (typeof player.reload === 'function') {
                        player.reload(data.m3u8_url);
                    } else {
                        // 兜底：直接修改 video 元素的 src（不推荐，可能丢失插件状态）
                        var video = document.querySelector('#dl-stream-player video');
                        if (video) video.src = data.m3u8_url;
                    }
                } catch(e) {
                    console.debug('player reload 异常: ' + e);
                }
            } else {
                hint.textContent = '跳转失败：' + (data.error || '未知错误');
                hint.style.color = '#f85149';
            }
        })
        .catch(function(err) {
            hint.textContent = '跳转请求失败：' + err.message;
            hint.style.color = '#f85149';
        })
        .finally(function() {
            isSeeking = false;
        });
    }

    // 检查 seek 位置是否已下载
    function checkSeekAndAct(seekTime) {
        clearSeekTimers();
        pendingSeekTime = seekTime;
        hint.textContent = '检测中...';
        hint.style.color = 'rgba(255,255,255,0.7)';

        seekAbortController = (typeof AbortController !== 'undefined') ? new AbortController() : null;
        fetch('/api/dl_stream/' + taskId + '/seek_check', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ time: seekTime }),
            signal: seekAbortController ? seekAbortController.signal : undefined
        })
        .then(function(r) { return r.json(); })
        .then(function(data) {
            if (pendingSeekTime !== seekTime) return;  // 已被新的 seek 取消

            if (data.can_seek) {
                // 已下载，直接执行 seek（重启 FFmpeg + reload）
                executeSeek(seekTime);
            } else {
                // 未下载，显示等待提示 + 取消按钮，启动轮询
                var msg = data.message || '该区域尚未下载';
                if (data.estimated_wait > 0) {
                    msg += '，预计还需 ' + data.estimated_wait + ' 秒';
                }
                showWaitPanel(msg);

                // 启动轮询
                seekCheckTimer = setInterval(function() {
                    if (pendingSeekTime !== seekTime) {
                        clearInterval(seekCheckTimer);
                        seekCheckTimer = null;
                        return;
                    }
                    fetch('/api/dl_stream/' + taskId + '/seek_check', {
                        method: 'POST',
                        headers: { 'Content-Type': 'application/json' },
                        body: JSON.stringify({ time: seekTime })
                    })
                    .then(function(r) { return r.json(); })
                    .then(function(d) {
                        if (pendingSeekTime !== seekTime) return;
                        if (d.can_seek) {
                            clearInterval(seekCheckTimer);
                            seekCheckTimer = null;
                            // 自动执行 seek
                            executeSeek(seekTime);
                        } else {
                            var m = d.message || '等待下载...';
                            if (d.estimated_wait > 0) {
                                m += '，预计还需 ' + d.estimated_wait + ' 秒';
                            }
                            hint.textContent = m;
                        }
                    })
                    .catch(function() {});
                }, 3000);
            }
        })
        .catch(function(err) {
            if (err && err.name === 'AbortError') return;  // 主动取消
            hint.textContent = '';
        });
    }

    // 取消等待按钮
    document.getElementById('dl-stream-cancel-wait').onclick = function() {
        clearSeekTimers();
        pendingSeekTime = -1;
        hideWaitPanel();
        // 回到播放位置（可选：保持当前下载进度对应的播放位置）
        try { player.currentTime = 0; } catch(e) {}
    };

    // seeking 事件（300ms 防抖）
    player.on('seeking', function() {
        var currentTime = player.currentTime;
        if (seekDebounceTimer) clearTimeout(seekDebounceTimer);
        // 立即清除旧的轮询和未完成请求
        if (seekCheckTimer) { clearInterval(seekCheckTimer); seekCheckTimer = null; }
        if (seekAbortController) {
            try { seekAbortController.abort(); } catch(e) {}
            seekAbortController = null;
        }
        seekDebounceTimer = setTimeout(function() {
            checkSeekAndAct(currentTime);
        }, 300);
    });

    player.on('waiting', function() {
        if (!hint.textContent || hint.textContent.indexOf('检测') < 0) {
            if (!isSeeking) hint.textContent = '缓冲中...（边下边播模式）';
        }
    });

    player.on('playing', function() {
        if (hint.textContent && (hint.textContent.indexOf('缓冲') >= 0 || hint.textContent.indexOf('检测') >= 0 || hint.textContent.indexOf('跳转') >= 0)) {
            hint.textContent = '';
        }
    });

    // 存储引用便于清理
    overlay._player = player;
    overlay._progressTimer = progressTimer;
    overlay._clearSeekTimers = clearSeekTimers;
    overlay._sessionId = sessionId;
    overlay._taskId = taskId;

    // 点击空白关闭
    overlay.onclick = function(e) {
        if (e.target === overlay) _closeStream(taskId, sessionId);
    };
}

function _closeStream(taskId, sessionId) {
    var overlay = document.getElementById('stream-overlay');
    if (overlay) {
        if (overlay._progressTimer) clearInterval(overlay._progressTimer);
        if (overlay._clearSeekTimers) overlay._clearSeekTimers();
        if (overlay._player) {
            try { overlay._player.destroy(); } catch(e) {}
        }
        overlay.remove();
    }
    // 通知后端停止会话
    fetch('/api/dl_stream/' + sessionId + '/stop', { method: 'POST' }).catch(function() {});
}

function formatCiliStatus(status) {
    var map = {
        'ready': '等待中',
        'running': '下载中',
        'pause': '已暂停',
        'done': '已完成',
        'error': '错误',
        'stuck': '解析失败'
    };
    return map[status] || status;
}

function isTaskStuck(task) {
    var status = (task.status || '').toLowerCase();
    if (status !== 'wait' && status !== 'idle' && status !== 'ready') return false;
    if (task.isCreated) return false;
    var meta = task.meta || {};
    if (meta.res) return false;
    var name = task.name || '';
    var progress = task.progress || {};
    var downloaded = parseFloat(progress.downloaded || 0);
    return downloaded === 0 && (name === 'unknown' || !name);
}

function detectStuckTasks(tasks) {
    var now = Date.now();
    var stuckIds = {};
    var existingIds = {};

    tasks.forEach(function(t) {
        var id = t.id;
        if (!id) return;
        existingIds[id] = true;

        if (isTaskStuck(t)) {
            if (!_stuckTaskFirstSeen[id]) {
                _stuckTaskFirstSeen[id] = now;
            } else if (now - _stuckTaskFirstSeen[id] >= 15000) {
                stuckIds[id] = true;
            }
        } else {
            if (_stuckTaskFirstSeen[id]) {
                delete _stuckTaskFirstSeen[id];
            }
        }
    });

    Object.keys(_stuckTaskFirstSeen).forEach(function(id) {
        if (!existingIds[id]) delete _stuckTaskFirstSeen[id];
    });

    return stuckIds;
}

function formatSpeed(bytesPerSec) {
    var bps = parseFloat(bytesPerSec);
    if (!bps || bps <= 0) return '';
    if (bps < 1024) return bps.toFixed(0) + ' B/s';
    if (bps < 1024 * 1024) return (bps / 1024).toFixed(1) + ' KB/s';
    return (bps / (1024 * 1024)).toFixed(2) + ' MB/s';
}

function formatDownloadSize(downloaded, total) {
    var d = parseFloat(downloaded);
    var t = parseFloat(total);
    if (isNaN(t) || t <= 0) return '';
    return formatFileSize(isNaN(d) ? 0 : d) + ' / ' + formatFileSize(t);
}

function formatFileSize(bytes) {
    var b = parseFloat(bytes);
    if (isNaN(b) || b < 0) return '0 B';
    if (b < 1024) return b.toFixed(0) + ' B';
    if (b < 1024 * 1024) return (b / 1024).toFixed(1) + ' KB';
    if (b < 1024 * 1024 * 1024) return (b / (1024 * 1024)).toFixed(2) + ' MB';
    return (b / (1024 * 1024 * 1024)).toFixed(2) + ' GB';
}

function escapeHtml(str) {
    if (!str) return '';
    return str.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
}

// ===== 种子文件上传 =====
function switchCiliAddTab(tab) {
    _ciliCurrentTab = tab;
    document.getElementById('tab-magnet').classList.toggle('active', tab === 'magnet');
    document.getElementById('tab-torrent').classList.toggle('active', tab === 'torrent');
    document.getElementById('cili-magnet-panel').style.display = tab === 'magnet' ? 'block' : 'none';
    document.getElementById('cili-torrent-panel').style.display = tab === 'torrent' ? 'block' : 'none';
    if (tab === 'magnet') {
        document.getElementById('cili-magnet-input').focus();
    }
}

function initTorrentDrop() {
    var box = document.getElementById('cili-upload-box');
    if (!box) return;
    box.addEventListener('dragover', function(e) {
        e.preventDefault();
        this.classList.add('dragover');
    });
    box.addEventListener('dragleave', function(e) {
        e.preventDefault();
        this.classList.remove('dragover');
    });
    box.addEventListener('drop', function(e) {
        e.preventDefault();
        this.classList.remove('dragover');
        var files = e.dataTransfer.files;
        if (files && files.length > 0) {
            handleTorrentFileObj(files[0]);
        }
    });
}

function handleTorrentFile(input) {
    if (input.files && input.files.length > 0) {
        handleTorrentFileObj(input.files[0]);
    }
}

function handleTorrentFileObj(file) {
    if (!file.name.toLowerCase().endsWith('.torrent')) {
        showToast('仅支持 .torrent 种子文件');
        return;
    }
    _ciliSelectedTorrent = file;
    document.getElementById('cili-upload-progress').textContent = '已选择: ' + file.name + ' (' + formatFileSize(file.size) + ')';
}

function uploadTorrentFile() {
    resolveTorrent();
}
