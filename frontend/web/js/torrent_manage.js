/**
 * 种子管理前端
 * 检索用户目录内的 .torrent 文件，以表格形式展示，支持分页与模糊搜索
 */
var TorrentCSRF = '';
var _torrentTbl = {
    page: 1,
    size: 50,
    loadTimer: null,
    total: 0,
    totalPages: 1
};
var _torrentFileSearch = {
    page: 1,
    size: 50,
    searchTimer: null,
    total: 0,
    totalPages: 1
};
var _torrentAllFiles = {
    page: 1,
    size: 50,
    total: 0,
    totalPages: 1
};
var _torrentParseTimer = null;

function torrentGetCSRF() {
    if (TorrentCSRF) return TorrentCSRF;
    var meta = document.querySelector('meta[name="csrf-token"]');
    return meta ? meta.content : '';
}

function torrentEnsureCSRF() {
    if (TorrentCSRF) return Promise.resolve(TorrentCSRF);
    return fetch('/api/auth/csrf_token').then(function(r) { return r.json(); }).then(function(d) {
        TorrentCSRF = d.csrf_token || '';
        return TorrentCSRF;
    });
}

function torrentApi(url, options) {
    options = options || {};
    options.headers = options.headers || {};
    if (options.qs && typeof options.qs === 'object') {
        var q = Object.keys(options.qs).map(function(k) {
            var v = options.qs[k];
            if (v == null || v === '') return '';
            return encodeURIComponent(k) + '=' + encodeURIComponent(String(v));
        }).filter(Boolean).join('&');
        if (q) url += (url.indexOf('?') >= 0 ? '&' : '?') + q;
    }
    return torrentEnsureCSRF().then(function(token) {
        options.headers['X-CSRF-Token'] = token;
        if (options.body && typeof options.body === 'object' && !(options.body instanceof FormData)) {
            options.headers['Content-Type'] = 'application/json';
            options.body = JSON.stringify(options.body);
        }
        return fetch(url, options).then(function(r) {
            if (r.status === 401) { location.href = '/login'; throw new Error('未登录'); }
            return r.json();
        });
    });
}

function torrentShowToast(msg, type) {
    if (typeof auroraToast === 'function') { auroraToast(msg, type); return; }
    if (typeof showToast === 'function') { showToast(msg, type); return; }
    var el = document.createElement('div');
    el.style.cssText = 'position:fixed;top:20px;right:20px;padding:12px 20px;border-radius:8px;font-size:13px;z-index:10000;color:#fff;';
    el.style.background = type === 'error' ? '#e5535b' : '#43e97b';
    el.textContent = msg;
    document.body.appendChild(el);
    setTimeout(function() { el.remove(); }, 3000);
}

function torrentEscapeHTML(s) {
    if (s == null) return '';
    return String(s).replace(/[&<>"']/g, function(c) {
        return ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'})[c];
    });
}

function torrentFormatBytes(b) {
    if (b == null || b === '' || isNaN(b)) return '-';
    b = Number(b);
    if (b < 1024) return b + ' B';
    if (b < 1024 * 1024) return (b / 1024).toFixed(1) + ' KB';
    if (b < 1024 * 1024 * 1024) return (b / 1024 / 1024).toFixed(1) + ' MB';
    return (b / 1024 / 1024 / 1024).toFixed(2) + ' GB';
}

function switchTorrentSubtab(name) {
    document.querySelectorAll('#tab-torrent .guaxiao-subnav-item').forEach(function(item) {
        item.classList.toggle('active', item.dataset.subtab === name);
    });
    document.querySelectorAll('#tab-torrent .guaxiao-subtab').forEach(function(tab) {
        tab.style.display = tab.id === 'torrent-subtab-' + name ? '' : 'none';
    });
    if (name === 'table') loadTorrentTable(false);
    if (name === 'all_files') loadAllTorrentFiles(false);
}

function scanTorrents() {
    torrentApi('/api/torrent/scan', { method: 'POST' }).then(function(data) {
        if (data.success) {
            torrentShowToast(data.message || '扫描完成');
            switchTorrentSubtab('table');
            loadTorrentTable(true);
        } else {
            torrentShowToast('扫描失败: ' + (data.error || '未知错误'), 'error');
        }
    }).catch(function(e) {
        torrentShowToast('扫描请求失败: ' + e.message, 'error');
    });
}

function scheduleLoadTorrentTable() {
    if (_torrentTbl.loadTimer) clearTimeout(_torrentTbl.loadTimer);
    _torrentTbl.loadTimer = setTimeout(function() {
        loadTorrentTable(true);
    }, 300);
}

function loadTorrentTable(reset) {
    if (reset) _torrentTbl.page = 1;
    var container = document.getElementById('torrent-table-container');
    var summary = document.getElementById('tr-tbl-summary');
    var pager = document.getElementById('torrent-table-pager');
    var keyword = document.getElementById('tr-tbl-search').value.trim();

    if (container) {
        container.innerHTML = '<div style="padding:20px;text-align:center;color:var(--text3);font-size:12px">加载中...</div>';
    }

    torrentApi('/api/torrent/list', {
        method: 'GET',
        qs: {
            keyword: keyword,
            page: _torrentTbl.page,
            per_page: _torrentTbl.size
        }
    }).then(function(data) {
        if (!data.success) {
            if (container) container.innerHTML = '<div style="padding:20px;text-align:center;color:#e5535b;font-size:12px">加载失败: ' + torrentEscapeHTML(data.error || '未知错误') + '</div>';
            return;
        }

        var list = data.torrents || [];
        _torrentTbl.total = data.total || 0;
        _torrentTbl.totalPages = data.total_pages || 1;

        // 汇总
        var totalSize = 0;
        list.forEach(function(t) { totalSize += t.size || 0; });
        if (summary) {
            summary.innerHTML = '<span>共 <b style="color:var(--text)">' + _torrentTbl.total + '</b> 条</span>' +
                '<span>总大小 <b style="color:var(--text)">' + torrentFormatBytes(totalSize) + '</b></span>';
        }

        // 表格
        var html = '<table id="torrent-main-table" class="gx-spreadsheet" style="border-collapse:collapse;width:100%;min-width:600px;table-layout:fixed;">' +
            '<thead style="position:sticky;top:0;z-index:5;">' +
            '<tr>' +
            '<th class="tr-resizable" data-col="index" style="padding:8px 10px;text-align:left;background:var(--bg3);border-bottom:1px solid var(--border);width:60px;">序号</th>' +
            '<th class="tr-resizable" data-col="name" style="padding:8px 10px;text-align:left;background:var(--bg3);border-bottom:1px solid var(--border);width:260px;">种子名</th>' +
            '<th class="tr-resizable" data-col="path" style="padding:8px 10px;text-align:left;background:var(--bg3);border-bottom:1px solid var(--border);width:320px;">路径</th>' +
            '<th class="tr-resizable" data-col="size" style="padding:8px 10px;text-align:left;background:var(--bg3);border-bottom:1px solid var(--border);width:90px;">大小</th>' +
            '<th class="tr-resizable" data-col="action" style="padding:8px 10px;text-align:left;background:var(--bg3);border-bottom:1px solid var(--border);width:150px;">操作</th>' +
            '</tr></thead><tbody>';

        if (list.length === 0) {
            html += '<tr><td colspan="5" style="padding:32px;text-align:center;color:var(--text3);font-size:12px;">暂无种子文件</td></tr>';
        } else {
            list.forEach(function(t) {
                var downloadUrl = '/api/torrent/file/' + encodeURIComponent(t.id);
                html += '<tr style="border-bottom:1px solid var(--border);">' +
                    '<td style="padding:8px 10px;font-size:13px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;" title="' + t.index + '">' + t.index + '</td>' +
                    '<td style="padding:8px 10px;font-size:13px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;" title="' + torrentEscapeHTML(t.name) + '">' +
                    '<a href="' + downloadUrl + '" target="_blank" style="color:var(--accent);text-decoration:none;" ' +
                    'title="点击下载/打开种子">' + torrentEscapeHTML(t.name) + '</a></td>' +
                    '<td style="padding:8px 10px;font-size:12px;color:var(--text2);overflow:hidden;text-overflow:ellipsis;white-space:nowrap;" title="' + torrentEscapeHTML(t.path) + '">' + torrentEscapeHTML(t.path) + '</td>' +
                    '<td style="padding:8px 10px;font-size:12px;color:var(--text2);white-space:nowrap;">' + torrentFormatBytes(t.size) + '</td>' +
                    '<td style="padding:8px 10px;font-size:12px;white-space:nowrap;">' +
                    '<a href="' + downloadUrl + '" target="_blank" class="btn btn-sm btn-primary" style="text-decoration:none;">打开</a>' +
                    '<button class="btn btn-sm btn-secondary" style="margin-left:4px;" onclick="showTorrentFiles(\'' + encodeURIComponent(t.id) + '\')">文件列表</button>' +
                    '</td></tr>';
            });
        }
        html += '</tbody></table>';
        if (container) container.innerHTML = html;

        // 初始化列宽拖动
        initTorrentTableResize();

        // 分页
        renderTorrentPager(pager);
    }).catch(function(e) {
        if (container) container.innerHTML = '<div style="padding:20px;text-align:center;color:#e5535b;font-size:12px">加载失败: ' + torrentEscapeHTML(e.message) + '</div>';
    });
}

function renderTorrentPager(pager) {
    if (!pager) return;
    if (_torrentTbl.totalPages <= 1) {
        pager.innerHTML = '<span>第 ' + _torrentTbl.page + ' / ' + _torrentTbl.totalPages + ' 页</span>';
        return;
    }
    var html = '<button class="btn btn-sm btn-ghost" onclick="changeTorrentPage(-100)">«</button>' +
        '<button class="btn btn-sm btn-ghost" onclick="changeTorrentPage(-1)">‹ 上一页</button>' +
        '<span style="min-width:60px;text-align:center;font-weight:600;">' + _torrentTbl.page + ' / ' + _torrentTbl.totalPages + '</span>' +
        '<button class="btn btn-sm btn-ghost" onclick="changeTorrentPage(1)">下一页 ›</button>' +
        '<button class="btn btn-sm btn-ghost" onclick="changeTorrentPage(100)">»</button>' +
        '<select onchange="setTorrentPageSize(this.value)" style="padding:4px 6px;border:1px solid var(--border);border-radius:4px;background:var(--bg);color:var(--text);font-size:12px;margin-left:6px;">' +
        '<option value="50"' + (_torrentTbl.size === 50 ? ' selected' : '') + '>50条/页</option>' +
        '<option value="100"' + (_torrentTbl.size === 100 ? ' selected' : '') + '>100条/页</option>' +
        '<option value="200"' + (_torrentTbl.size === 200 ? ' selected' : '') + '>200条/页</option>' +
        '</select>';
    pager.innerHTML = html;
}

function changeTorrentPage(delta) {
    var newPage = _torrentTbl.page + delta;
    if (newPage < 1) newPage = 1;
    if (newPage > _torrentTbl.totalPages) newPage = _torrentTbl.totalPages;
    if (newPage === _torrentTbl.page) return;
    _torrentTbl.page = newPage;
    loadTorrentTable(false);
}

function setTorrentPageSize(size) {
    _torrentTbl.size = parseInt(size, 10) || 50;
    _torrentTbl.page = 1;
    loadTorrentTable(false);
}

function openTorrent(torrentId) {
    window.open('/api/torrent/file/' + encodeURIComponent(torrentId), '_blank');
}


// ================= 批量解析与文件搜索 =================

function parseAllTorrents() {
    torrentApi('/api/torrent/parse_all', { method: 'POST' }).then(function(data) {
        if (data.success) {
            torrentShowToast(data.message || '已开始解析');
            showTorrentParseProgress(true);
            startTorrentParsePolling();
        } else {
            torrentShowToast('解析启动失败: ' + (data.error || '未知错误'), 'error');
        }
    }).catch(function(e) {
        torrentShowToast('解析请求失败: ' + e.message, 'error');
    });
}

function showTorrentParseProgress(visible, inFilesTab) {
    var id = inFilesTab ? 'tr-file-search-progress' : 'torrent-parse-progress';
    var el = document.getElementById(id);
    if (el) el.style.display = visible ? 'block' : 'none';
}

function startTorrentParsePolling() {
    if (_torrentParseTimer) clearInterval(_torrentParseTimer);
    _torrentParseTimer = setInterval(function() {
        updateTorrentParseProgress();
    }, 1000);
}

function stopTorrentParsePolling() {
    if (_torrentParseTimer) {
        clearInterval(_torrentParseTimer);
        _torrentParseTimer = null;
    }
}

function updateTorrentParseProgress() {
    torrentApi('/api/torrent/parse_progress', { method: 'GET' }).then(function(data) {
        if (!data.success) return;

        var status = data.status || 'idle';
        var total = data.total || 0;
        var done = data.done || 0;
        var pct = total > 0 ? Math.round(done * 100 / total) : 0;
        var msg = data.message || '';

        var bars = ['tr-parse-bar', 'tr-file-parse-bar'];
        var counts = ['tr-parse-count', 'tr-file-parse-count'];
        var statuses = ['tr-parse-status', 'tr-file-parse-status'];

        bars.forEach(function(id) {
            var el = document.getElementById(id);
            if (el) el.style.width = pct + '%';
        });
        counts.forEach(function(id) {
            var el = document.getElementById(id);
            if (el) el.textContent = done + ' / ' + total;
        });
        statuses.forEach(function(id) {
            var el = document.getElementById(id);
            if (el) el.textContent = msg;
        });

        if (status === 'done' || status === 'error' || status === 'idle') {
            stopTorrentParsePolling();
            if (status === 'done') {
                torrentShowToast(msg || '解析完成');
                // 如果当前在文件搜索页且有关键词，自动刷新
                var keyword = document.getElementById('tr-file-search').value.trim();
                if (keyword) searchTorrentFiles(true);
            } else if (status === 'error') {
                torrentShowToast(msg || '解析失败', 'error');
            }
        }
    }).catch(function() {
        // 忽略轮询错误
    });
}

function scheduleSearchTorrentFiles() {
    if (_torrentFileSearch.searchTimer) clearTimeout(_torrentFileSearch.searchTimer);
    _torrentFileSearch.searchTimer = setTimeout(function() {
        searchTorrentFiles(true);
    }, 300);
}

function searchTorrentFiles(reset) {
    if (reset) _torrentFileSearch.page = 1;
    var container = document.getElementById('torrent-files-container');
    var summary = document.getElementById('tr-file-summary');
    var pager = document.getElementById('torrent-files-pager');
    var keyword = document.getElementById('tr-file-search').value.trim();

    if (!keyword) {
        if (container) container.innerHTML = '<div style="padding:20px;text-align:center;color:var(--text3);font-size:12px">输入关键词搜索种子内的文件</div>';
        if (summary) summary.innerHTML = '<span>共 <b style="color:var(--text)">0</b> 条</span>';
        if (pager) pager.innerHTML = '';
        return;
    }

    if (container) container.innerHTML = '<div style="padding:20px;text-align:center;color:var(--text3);font-size:12px">搜索中...</div>';

    torrentApi('/api/torrent/search_files', {
        method: 'GET',
        qs: {
            keyword: keyword,
            page: _torrentFileSearch.page,
            per_page: _torrentFileSearch.size
        }
    }).then(function(data) {
        if (!data.success) {
            if (container) container.innerHTML = '<div style="padding:20px;text-align:center;color:#e5535b;font-size:12px">搜索失败: ' + torrentEscapeHTML(data.error || '未知错误') + '</div>';
            return;
        }

        var list = data.files || [];
        _torrentFileSearch.total = data.total || 0;
        _torrentFileSearch.totalPages = data.total_pages || 1;

        if (summary) {
            summary.innerHTML = '<span>共 <b style="color:var(--text)">' + _torrentFileSearch.total + '</b> 条</span>';
        }

        var html = '<table class="gx-spreadsheet" style="border-collapse:collapse;width:100%;min-width:700px;">' +
            '<thead style="position:sticky;top:0;z-index:5;">' +
            '<tr>' +
            '<th style="padding:8px 10px;text-align:left;background:var(--bg3);border-bottom:1px solid var(--border);min-width:60px;">序号</th>' +
            '<th style="padding:8px 10px;text-align:left;background:var(--bg3);border-bottom:1px solid var(--border);min-width:300px;">文件名</th>' +
            '<th style="padding:8px 10px;text-align:left;background:var(--bg3);border-bottom:1px solid var(--border);min-width:80px;">大小</th>' +
            '<th style="padding:8px 10px;text-align:left;background:var(--bg3);border-bottom:1px solid var(--border);min-width:240px;">所属种子</th>' +
            '<th style="padding:8px 10px;text-align:left;background:var(--bg3);border-bottom:1px solid var(--border);min-width:100px;">操作</th>' +
            '</tr></thead><tbody>';

        if (list.length === 0) {
            html += '<tr><td colspan="5" style="padding:32px;text-align:center;color:var(--text3);font-size:12px;">未找到匹配文件</td></tr>';
        } else {
            list.forEach(function(f) {
                var downloadUrl = '/api/torrent/file/' + encodeURIComponent(f.torrent_path);
                html += '<tr style="border-bottom:1px solid var(--border);">' +
                    '<td style="padding:8px 10px;font-size:13px;">' + f.index + '</td>' +
                    '<td style="padding:8px 10px;font-size:13px;word-break:break-all;">' + torrentEscapeHTML(f.file_name) + '</td>' +
                    '<td style="padding:8px 10px;font-size:12px;color:var(--text2);white-space:nowrap;">' + torrentFormatBytes(f.file_size) + '</td>' +
                    '<td style="padding:8px 10px;font-size:12px;color:var(--text2);word-break:break-all;" title="' + torrentEscapeHTML(f.torrent_path) + '">' + torrentEscapeHTML(f.torrent_name || f.torrent_path) + '</td>' +
                    '<td style="padding:8px 10px;font-size:12px;">' +
                    '<a href="' + downloadUrl + '" target="_blank" class="btn btn-sm btn-primary" style="text-decoration:none;">打开种子</a>' +
                    '</td></tr>';
            });
        }
        html += '</tbody></table>';
        if (container) container.innerHTML = html;

        renderTorrentFilePager(pager);
    }).catch(function(e) {
        if (container) container.innerHTML = '<div style="padding:20px;text-align:center;color:#e5535b;font-size:12px">搜索失败: ' + torrentEscapeHTML(e.message) + '</div>';
    });
}

function renderTorrentFilePager(pager) {
    if (!pager) return;
    if (_torrentFileSearch.totalPages <= 1) {
        pager.innerHTML = '<span>第 ' + _torrentFileSearch.page + ' / ' + _torrentFileSearch.totalPages + ' 页</span>';
        return;
    }
    var html = '<button class="btn btn-sm btn-ghost" onclick="changeTorrentFilePage(-100)">«</button>' +
        '<button class="btn btn-sm btn-ghost" onclick="changeTorrentFilePage(-1)">‹ 上一页</button>' +
        '<span style="min-width:60px;text-align:center;font-weight:600;">' + _torrentFileSearch.page + ' / ' + _torrentFileSearch.totalPages + '</span>' +
        '<button class="btn btn-sm btn-ghost" onclick="changeTorrentFilePage(1)">下一页 ›</button>' +
        '<button class="btn btn-sm btn-ghost" onclick="changeTorrentFilePage(100)">»</button>' +
        '<select onchange="setTorrentFilePageSize(this.value)" style="padding:4px 6px;border:1px solid var(--border);border-radius:4px;background:var(--bg);color:var(--text);font-size:12px;margin-left:6px;">' +
        '<option value="50"' + (_torrentFileSearch.size === 50 ? ' selected' : '') + '>50条/页</option>' +
        '<option value="100"' + (_torrentFileSearch.size === 100 ? ' selected' : '') + '>100条/页</option>' +
        '<option value="200"' + (_torrentFileSearch.size === 200 ? ' selected' : '') + '>200条/页</option>' +
        '</select>';
    pager.innerHTML = html;
}

function changeTorrentFilePage(delta) {
    var newPage = _torrentFileSearch.page + delta;
    if (newPage < 1) newPage = 1;
    if (newPage > _torrentFileSearch.totalPages) newPage = _torrentFileSearch.totalPages;
    if (newPage === _torrentFileSearch.page) return;
    _torrentFileSearch.page = newPage;
    searchTorrentFiles(false);
}

function setTorrentFilePageSize(size) {
    _torrentFileSearch.size = parseInt(size, 10) || 50;
    _torrentFileSearch.page = 1;
    searchTorrentFiles(false);
}

// ================= 列宽拖动 =================

function initTorrentTableResize() {
    var table = document.getElementById('torrent-main-table');
    if (!table) return;
    var ths = table.querySelectorAll('th.tr-resizable');
    ths.forEach(function(th) {
        // 移除旧的 resizer
        var old = th.querySelector('.tr-resizer');
        if (old) old.remove();

        var resizer = document.createElement('div');
        resizer.className = 'tr-resizer';
        resizer.style.cssText = 'position:absolute;right:0;top:0;bottom:0;width:5px;cursor:col-resize;z-index:10;background:transparent;';
        th.style.position = 'relative';
        th.appendChild(resizer);

        resizer.addEventListener('mousedown', function(e) {
            e.preventDefault();
            var startX = e.pageX;
            var startWidth = th.offsetWidth;

            function onMouseMove(ev) {
                var newWidth = startWidth + (ev.pageX - startX);
                if (newWidth < 40) newWidth = 40;
                th.style.width = newWidth + 'px';
            }

            function onMouseUp() {
                document.removeEventListener('mousemove', onMouseMove);
                document.removeEventListener('mouseup', onMouseUp);
                document.body.style.cursor = '';
            }

            document.body.style.cursor = 'col-resize';
            document.addEventListener('mousemove', onMouseMove);
            document.addEventListener('mouseup', onMouseUp);
        });
    });
}


// ================= 种子内部文件弹窗（表二） =================

var _torrentFilesDialog = {
    page: 1,
    size: 50,
    torrentPath: '',
    torrentName: '',
    total: 0,
    totalPages: 1
};

function showTorrentFiles(encodedTorrentId) {
    var torrentId = decodeURIComponent(encodedTorrentId);
    _torrentFilesDialog.torrentPath = torrentId;
    _torrentFilesDialog.page = 1;

    var dialog = document.getElementById('torrent-files-dialog');
    if (dialog) dialog.style.display = 'flex';

    loadTorrentFilesDialog();
}

function closeTorrentFilesDialog(event) {
    if (event && event.stopPropagation) event.stopPropagation();
    var dialog = document.getElementById('torrent-files-dialog');
    if (dialog) dialog.style.display = 'none';
}

function loadTorrentFilesDialog() {
    var container = document.getElementById('tr-files-dialog-container');
    var pager = document.getElementById('tr-files-dialog-pager');
    var nameEl = document.getElementById('tr-files-torrent-name');

    if (container) container.innerHTML = '<div style="padding:20px;text-align:center;color:var(--text3);font-size:12px">加载中...</div>';

    torrentApi('/api/torrent/files', {
        method: 'GET',
        qs: {
            torrent_path: _torrentFilesDialog.torrentPath,
            page: _torrentFilesDialog.page,
            per_page: _torrentFilesDialog.size
        }
    }).then(function(data) {
        if (!data.success) {
            if (container) container.innerHTML = '<div style="padding:20px;text-align:center;color:#e5535b;font-size:12px">加载失败: ' + torrentEscapeHTML(data.error || '未知错误') + '</div>';
            return;
        }

        _torrentFilesDialog.torrentName = data.torrent_name || data.torrent_path || '-';
        _torrentFilesDialog.total = data.total || 0;
        _torrentFilesDialog.totalPages = data.total_pages || 1;

        if (nameEl) nameEl.textContent = _torrentFilesDialog.torrentName + '（共 ' + (data.file_count || 0) + ' 个文件，' + torrentFormatBytes(data.total_size) + '）';

        var list = data.files || [];
        var html = '<table class="gx-spreadsheet" style="border-collapse:collapse;width:100%;min-width:500px;table-layout:fixed;">' +
            '<thead style="position:sticky;top:0;z-index:5;">' +
            '<tr>' +
            '<th style="padding:8px 10px;text-align:left;background:var(--bg3);border-bottom:1px solid var(--border);width:60px;">序号</th>' +
            '<th style="padding:8px 10px;text-align:left;background:var(--bg3);border-bottom:1px solid var(--border);width:auto;">文件名</th>' +
            '<th style="padding:8px 10px;text-align:left;background:var(--bg3);border-bottom:1px solid var(--border);width:100px;">大小</th>' +
            '</tr></thead><tbody>';

        if (list.length === 0) {
            html += '<tr><td colspan="3" style="padding:32px;text-align:center;color:var(--text3);font-size:12px;">该种子没有文件记录</td></tr>';
        } else {
            list.forEach(function(f) {
                html += '<tr style="border-bottom:1px solid var(--border);" title="所属种子：' + torrentEscapeHTML(_torrentFilesDialog.torrentName) + '">' +
                    '<td style="padding:8px 10px;font-size:13px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">' + f.index + '</td>' +
                    '<td style="padding:8px 10px;font-size:13px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;" title="' + torrentEscapeHTML(f.file_name) + '">' + torrentEscapeHTML(f.file_name) + '</td>' +
                    '<td style="padding:8px 10px;font-size:12px;color:var(--text2);white-space:nowrap;">' + torrentFormatBytes(f.file_size) + '</td>' +
                    '</tr>';
            });
        }
        html += '</tbody></table>';
        if (container) container.innerHTML = html;

        renderTorrentFilesDialogPager(pager);
    }).catch(function(e) {
        if (container) container.innerHTML = '<div style="padding:20px;text-align:center;color:#e5535b;font-size:12px">加载失败: ' + torrentEscapeHTML(e.message) + '</div>';
    });
}

function renderTorrentFilesDialogPager(pager) {
    if (!pager) return;
    if (_torrentFilesDialog.totalPages <= 1) {
        pager.innerHTML = '<span>第 ' + _torrentFilesDialog.page + ' / ' + _torrentFilesDialog.totalPages + ' 页</span>';
        return;
    }
    pager.innerHTML = '<button class="btn btn-sm btn-ghost" onclick="changeTorrentFilesDialogPage(-100)">«</button>' +
        '<button class="btn btn-sm btn-ghost" onclick="changeTorrentFilesDialogPage(-1)">‹ 上一页</button>' +
        '<span style="min-width:60px;text-align:center;font-weight:600;">' + _torrentFilesDialog.page + ' / ' + _torrentFilesDialog.totalPages + '</span>' +
        '<button class="btn btn-sm btn-ghost" onclick="changeTorrentFilesDialogPage(1)">下一页 ›</button>' +
        '<button class="btn btn-sm btn-ghost" onclick="changeTorrentFilesDialogPage(100)">»</button>' +
        '<select onchange="setTorrentFilesDialogPageSize(this.value)" style="padding:4px 6px;border:1px solid var(--border);border-radius:4px;background:var(--bg);color:var(--text);font-size:12px;margin-left:6px;">' +
        '<option value="50"' + (_torrentFilesDialog.size === 50 ? ' selected' : '') + '>50条/页</option>' +
        '<option value="100"' + (_torrentFilesDialog.size === 100 ? ' selected' : '') + '>100条/页</option>' +
        '<option value="200"' + (_torrentFilesDialog.size === 200 ? ' selected' : '') + '>200条/页</option>' +
        '</select>';
}

function changeTorrentFilesDialogPage(delta) {
    var newPage = _torrentFilesDialog.page + delta;
    if (newPage < 1) newPage = 1;
    if (newPage > _torrentFilesDialog.totalPages) newPage = _torrentFilesDialog.totalPages;
    if (newPage === _torrentFilesDialog.page) return;
    _torrentFilesDialog.page = newPage;
    loadTorrentFilesDialog();
}

function setTorrentFilesDialogPageSize(size) {
    _torrentFilesDialog.size = parseInt(size, 10) || 50;
    _torrentFilesDialog.page = 1;
    loadTorrentFilesDialog();
}


// ================= 全部文件（表二：所有种子文件名去重汇总） =================

function loadAllTorrentFiles(reset) {
    if (reset) _torrentAllFiles.page = 1;
    var container = document.getElementById('torrent-all-files-container');
    var summary = document.getElementById('tr-all-files-summary');
    var pager = document.getElementById('torrent-all-files-pager');
    var typeSelect = document.getElementById('tr-all-files-type');
    var fileType = typeSelect ? typeSelect.value : 'all';

    if (container) {
        container.innerHTML = '<div style="padding:20px;text-align:center;color:var(--text3);font-size:12px">加载中...</div>';
    }

    var qs = {
        page: _torrentAllFiles.page,
        per_page: _torrentAllFiles.size
    };
    if (fileType && fileType !== 'all') qs.type = fileType;

    torrentApi('/api/torrent/all_files', {
        method: 'GET',
        qs: qs
    }).then(function(data) {
        if (!data.success) {
            if (container) container.innerHTML = '<div style="padding:20px;text-align:center;color:#e5535b;font-size:12px">加载失败: ' + torrentEscapeHTML(data.error || '未知错误') + '</div>';
            return;
        }

        var list = data.files || [];
        _torrentAllFiles.total = data.total || 0;
        _torrentAllFiles.totalPages = data.total_pages || 1;

        if (summary) {
            summary.innerHTML = '<span>共 <b style="color:var(--text)">' + _torrentAllFiles.total + '</b> 条（已去重）</span>';
        }

        var html = '<table class="gx-spreadsheet" style="border-collapse:collapse;width:100%;min-width:700px;table-layout:fixed;">' +
            '<thead style="position:sticky;top:0;z-index:5;">' +
            '<tr>' +
            '<th style="padding:8px 10px;text-align:left;background:var(--bg3);border-bottom:1px solid var(--border);width:60px;">序号</th>' +
            '<th style="padding:8px 10px;text-align:left;background:var(--bg3);border-bottom:1px solid var(--border);width:auto;">文件名</th>' +
            '<th style="padding:8px 10px;text-align:left;background:var(--bg3);border-bottom:1px solid var(--border);width:100px;">大小</th>' +
            '<th style="padding:8px 10px;text-align:left;background:var(--bg3);border-bottom:1px solid var(--border);width:240px;">所属种子</th>' +
            '<th style="padding:8px 10px;text-align:left;background:var(--bg3);border-bottom:1px solid var(--border);width:100px;">操作</th>' +
            '</tr></thead><tbody>';

        if (list.length === 0) {
            html += '<tr><td colspan="5" style="padding:32px;text-align:center;color:var(--text3);font-size:12px;">未找到文件记录</td></tr>';
        } else {
            list.forEach(function(f) {
                var downloadUrl = '/api/torrent/file/' + encodeURIComponent(f.torrent_path);
                html += '<tr style="border-bottom:1px solid var(--border);" title="种子路径: ' + torrentEscapeHTML(f.torrent_path) + '">' +
                    '<td style="padding:8px 10px;font-size:13px;">' + f.index + '</td>' +
                    '<td style="padding:8px 10px;font-size:13px;word-break:break-all;">' +
                    '<a href="' + downloadUrl + '" target="_blank" style="color:var(--accent);text-decoration:none;" ' +
                    'title="点击打开种子">' + torrentEscapeHTML(f.file_name) + '</a></td>' +
                    '<td style="padding:8px 10px;font-size:12px;color:var(--text2);white-space:nowrap;">' + torrentFormatBytes(f.file_size) + '</td>' +
                    '<td style="padding:8px 10px;font-size:12px;color:var(--text2);word-break:break-all;" title="' + torrentEscapeHTML(f.torrent_path) + '">' + torrentEscapeHTML(f.torrent_name || f.torrent_path) + '</td>' +
                    '<td style="padding:8px 10px;font-size:12px;">' +
                    '<a href="' + downloadUrl + '" target="_blank" class="btn btn-sm btn-primary" style="text-decoration:none;">打开种子</a>' +
                    '</td></tr>';
            });
        }
        html += '</tbody></table>';
        if (container) container.innerHTML = html;

        renderAllTorrentFilesPager(pager);
    }).catch(function(e) {
        if (container) container.innerHTML = '<div style="padding:20px;text-align:center;color:#e5535b;font-size:12px">加载失败: ' + torrentEscapeHTML(e.message) + '</div>';
    });
}

function renderAllTorrentFilesPager(pager) {
    if (!pager) return;
    if (_torrentAllFiles.totalPages <= 1) {
        pager.innerHTML = '<span>第 ' + _torrentAllFiles.page + ' / ' + _torrentAllFiles.totalPages + ' 页</span>';
        return;
    }
    var html = '<button class="btn btn-sm btn-ghost" onclick="changeAllTorrentFilesPage(-100)">«</button>' +
        '<button class="btn btn-sm btn-ghost" onclick="changeAllTorrentFilesPage(-1)">‹ 上一页</button>' +
        '<span style="min-width:60px;text-align:center;font-weight:600;">' + _torrentAllFiles.page + ' / ' + _torrentAllFiles.totalPages + '</span>' +
        '<button class="btn btn-sm btn-ghost" onclick="changeAllTorrentFilesPage(1)">下一页 ›</button>' +
        '<button class="btn btn-sm btn-ghost" onclick="changeAllTorrentFilesPage(100)">»</button>' +
        '<select onchange="setAllTorrentFilesPageSize(this.value)" style="padding:4px 6px;border:1px solid var(--border);border-radius:4px;background:var(--bg);color:var(--text);font-size:12px;margin-left:6px;">' +
        '<option value="50"' + (_torrentAllFiles.size === 50 ? ' selected' : '') + '>50条/页</option>' +
        '<option value="100"' + (_torrentAllFiles.size === 100 ? ' selected' : '') + '>100条/页</option>' +
        '<option value="200"' + (_torrentAllFiles.size === 200 ? ' selected' : '') + '>200条/页</option>' +
        '</select>';
    pager.innerHTML = html;
}

function changeAllTorrentFilesPage(delta) {
    var newPage = _torrentAllFiles.page + delta;
    if (newPage < 1) newPage = 1;
    if (newPage > _torrentAllFiles.totalPages) newPage = _torrentAllFiles.totalPages;
    if (newPage === _torrentAllFiles.page) return;
    _torrentAllFiles.page = newPage;
    loadAllTorrentFiles(false);
}

function setAllTorrentFilesPageSize(size) {
    _torrentAllFiles.size = parseInt(size, 10) || 50;
    _torrentAllFiles.page = 1;
    loadAllTorrentFiles(false);
}

// ================= Excel 导出 =================

function exportTorrentTable1() {
    var url = '/api/torrent/export_table1';
    var a = document.createElement('a');
    a.href = url;
    a.target = '_blank';
    a.download = 'torrent_list.xlsx';
    document.body.appendChild(a);
    a.click();
    a.remove();
    torrentShowToast('正在导出表一 Excel');
}

function exportTorrentTable2() {
    if (!_torrentFilesDialog.torrentPath) {
        torrentShowToast('未选择种子', 'error');
        return;
    }
    var url = '/api/torrent/export_table2?torrent_path=' + encodeURIComponent(_torrentFilesDialog.torrentPath);
    var a = document.createElement('a');
    a.href = url;
    a.target = '_blank';
    a.download = 'torrent_files.xlsx';
    document.body.appendChild(a);
    a.click();
    a.remove();
    torrentShowToast('正在导出表二 Excel');
}

function exportTorrentTable2All() {
    var typeSelect = document.getElementById('tr-all-files-type');
    var fileType = typeSelect ? typeSelect.value : 'all';
    var url = '/api/torrent/export_table2_all';
    if (fileType && fileType !== 'all') url += '?type=' + encodeURIComponent(fileType);
    var a = document.createElement('a');
    a.href = url;
    a.target = '_blank';
    a.download = 'torrent_all_files.xlsx';
    document.body.appendChild(a);
    a.click();
    a.remove();
    var typeLabel = typeSelect ? typeSelect.options[typeSelect.selectedIndex].text : '全部';
    torrentShowToast('正在导出 ' + typeLabel + ' 文件 Excel');
}


// 暴露到全局
window.switchTorrentSubtab = switchTorrentSubtab;
window.scanTorrents = scanTorrents;
window.loadTorrentTable = loadTorrentTable;
window.scheduleLoadTorrentTable = scheduleLoadTorrentTable;
window.changeTorrentPage = changeTorrentPage;
window.setTorrentPageSize = setTorrentPageSize;
window.openTorrent = openTorrent;
window.parseAllTorrents = parseAllTorrents;
window.scheduleSearchTorrentFiles = scheduleSearchTorrentFiles;
window.searchTorrentFiles = searchTorrentFiles;
window.changeTorrentFilePage = changeTorrentFilePage;
window.setTorrentFilePageSize = setTorrentFilePageSize;
window.showTorrentFiles = showTorrentFiles;
window.closeTorrentFilesDialog = closeTorrentFilesDialog;
window.changeTorrentFilesDialogPage = changeTorrentFilesDialogPage;
window.setTorrentFilesDialogPageSize = setTorrentFilesDialogPageSize;
window.exportTorrentTable1 = exportTorrentTable1;
window.exportTorrentTable2 = exportTorrentTable2;
window.loadAllTorrentFiles = loadAllTorrentFiles;
window.changeAllTorrentFilesPage = changeAllTorrentFilesPage;
window.setAllTorrentFilesPageSize = setAllTorrentFilesPageSize;
window.exportTorrentTable2All = exportTorrentTable2All;
