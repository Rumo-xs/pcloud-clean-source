/* series_inline.js - 从 series.html 抽取的内联 JS */
/* 抽取时间: 2026-08-04 */
/* 原内联 JS 行数: 778 行 */
/* 注意：保留全局作用域，因 HTML 中 onclick 等内联事件需访问全局函数 */

(function(){
'use strict';

// 状态
var _seriesState = {
    page: 1,
    perPage: 20,
    totalPages: 1,
    loading: false,
    noMore: false,
    keyword: '',
    list: [],
    currentId: null,
    currentSeries: null,
    currentVideos: []
};

var _createState = {
    dirPath: '',
    dirName: '根目录',
    dirStack: [{path:'', name:'根目录'}],
    videos: [],
    subdirs: [],
    selected: new Set(),
    mode: 'create', // create | edit | add_to_series
    editingId: null,
    recursive: false,
    searchType: 'name',
    searchTimer: null
};

var _mobilePlayState = {
    seriesId: null,
    startIndex: 0
};

// 初始化
function initSeriesPage() {
    loadSeriesList(true);
    setupScrollLoader();
    setupSearch();
}

function setupSearch() {
    var input = document.getElementById('series-search');
    if (!input) return;
    var timer = null;
    input.addEventListener('input', function() {
        if (timer) clearTimeout(timer);
        timer = setTimeout(function() {
            _seriesState.keyword = (input.value || '').trim().toLowerCase();
            loadSeriesList(true);
        }, 300);
    });
}

function setupScrollLoader() {
    var grid = document.getElementById('series-grid');
    if (!grid) return;
    var timer = null;
    window.addEventListener('scroll', function() {
        if (timer) return;
        timer = setTimeout(function() {
            timer = null;
            if (_seriesState.loading || _seriesState.noMore) return;
            var detail = document.getElementById('series-detail');
            if (detail && detail.style.display !== 'none') return;
            var scrollTop = window.scrollY || document.documentElement.scrollTop;
            var winHeight = window.innerHeight;
            var docHeight = document.documentElement.scrollHeight;
            if (scrollTop + winHeight >= docHeight - 200) {
                loadSeriesList(false);
            }
        }, 150);
    });
}

function apiFetch(url, options) {
    options = options || {};
    options.headers = options.headers || {};
    options.headers['X-CSRF-Token'] = getCSRFToken();
    if (options.body && typeof options.body === 'object' && !(options.body instanceof FormData)) {
        options.headers['Content-Type'] = 'application/json';
        options.body = JSON.stringify(options.body);
    }
    return fetch(url, options).then(function(r) {
        if (r.status === 401) { location.href = '/login'; throw new Error('未登录'); }
        return r.json().catch(function() { return {success:false, error:'响应解析失败'}; });
    });
}

function getCSRFToken() {
    var meta = document.querySelector('meta[name="csrf-token"]');
    return meta ? meta.content : '';
}

function formatBytes(b) {
    if (!b || b <= 0) return '-';
    if (b < 1024*1024) return (b/1024).toFixed(1) + ' KB';
    if (b < 1024*1024*1024) return (b/1024/1024).toFixed(1) + ' MB';
    return (b/1024/1024/1024).toFixed(2) + ' GB';
}

function formatDate(ts) {
    if (!ts) return '-';
    try { return new Date(ts*1000).toLocaleDateString('zh-CN'); } catch(e) { return '-'; }
}

function escapeHTML(s) {
    return String(s || '').replace(/[&<>"']/g, function(c) {
        return ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'})[c];
    });
}

function isMobile() {
    return window.innerWidth <= 768 || /Mobile|Android|iPhone/i.test(navigator.userAgent);
}

// 加载系列列表
function loadSeriesList(reset) {
    if (_seriesState.loading) return;
    if (reset) {
        _seriesState.page = 1;
        _seriesState.noMore = false;
        _seriesState.list = [];
    }
    if (_seriesState.noMore) return;

    _seriesState.loading = true;
    var grid = document.getElementById('series-grid');
    if (reset && grid) grid.innerHTML = '<div class="series-loading">加载中...</div>';

    var url = '/api/video/series?page=' + _seriesState.page + '&per_page=' + _seriesState.perPage;
    if (_seriesState.keyword) url += '&keyword=' + encodeURIComponent(_seriesState.keyword);

    apiFetch(url, {method:'GET'}).then(function(d) {
        _seriesState.loading = false;
        if (!d.success) {
            if (reset && grid) grid.innerHTML = '<div class="series-empty-state"><div class="series-empty-text">加载失败: ' + escapeHTML(d.error || '未知错误') + '</div></div>';
            return;
        }
        var items = d.series || [];
        _seriesState.totalPages = d.total_pages || 1;
        if (items.length === 0) {
            _seriesState.noMore = true;
            renderSeriesList();
            return;
        }
        _seriesState.list = _seriesState.list.concat(items);
        _seriesState.page++;
        if (_seriesState.page > _seriesState.totalPages) _seriesState.noMore = true;
        renderSeriesList();
    }).catch(function(e) {
        _seriesState.loading = false;
        if (reset && grid) grid.innerHTML = '<div class="series-empty-state"><div class="series-empty-text">加载失败: ' + escapeHTML(e.message) + '</div></div>';
    });
}

function renderSeriesList() {
    var grid = document.getElementById('series-grid');
    if (!grid) return;

    if (_seriesState.list.length === 0) {
        grid.innerHTML = '<div class="series-empty-state"><div class="series-empty-icon"><img src="/icons/ic_video.svg" alt="" class="icon-xl"></div><div class="series-empty-text">' + (_seriesState.keyword ? '未找到相关系列' : '暂无视频系列，点击右上角创建') + '</div>' +
            (!_seriesState.keyword ? '<button class="series-action-btn" onclick="openCreateSeriesModal()"><img src="/icons/ic_plus.svg" alt="" class="icon-sm"> 创建系列</button>' : '') + '</div>';
        return;
    }

    // 移除旧的"没有更多了"提示，稍后按需重新追加
    var existingNoMore = grid.querySelector('.series-no-more');
    if (existingNoMore) existingNoMore.remove();

    // 计算本次需要追加的新卡片数量（避免全量重绘）
    var existingCards = grid.querySelectorAll('.series-card');
    var startIdx = existingCards.length;
    var fragment = document.createDocumentFragment();
    for (var i = startIdx; i < _seriesState.list.length; i++) {
        var wrapper = document.createElement('div');
        wrapper.innerHTML = buildSeriesCard(_seriesState.list[i]);
        fragment.appendChild(wrapper.firstElementChild);
    }
    grid.appendChild(fragment);

    if (_seriesState.noMore && _seriesState.list.length > 0) {
        var div = document.createElement('div');
        div.className = 'series-no-more';
        div.textContent = '没有更多了';
        grid.appendChild(div);
    }
}

function buildSeriesCard(s) {
    var thumbs = [];
    // 尝试从poster_url获取前三张缩略图，但poster_url是合成后的单张图；这里用视频缩略图
    // 系列列表接口只返回poster_url和count，不返回videos，所以用默认图占位
    // 实际显示使用poster_url作为背景，叠加扇子效果
    var poster = s.poster_url || '/static/default_video.jpg';
    var count = s.video_count || 0;
    var countText = count + ' 视频';
    return '<div class="series-card" onclick="viewSeriesDetail(\'' + s.id + '\')" title="' + escapeHTML(s.name) + '">' +
        '<div class="series-fan-poster single">' +
            '<img src="' + poster + '" alt="" loading="lazy" onerror="this.src=\'/static/default_video.jpg\'">' +
            '<div class="video-count">' + countText + '</div>' +
        '</div>' +
        '<div class="series-card-name">' + escapeHTML(s.name) + '</div>' +
        '<div class="series-card-meta">' + formatDate(s.updated_at || s.created_at) + '</div>' +
    '</div>';
}

// 查看详情
function viewSeriesDetail(seriesId) {
    _seriesState.currentId = seriesId;
    apiFetch('/api/video/series/' + seriesId, {method:'GET'}).then(function(d) {
        if (!d.success || !d.series) {
            showAlert('系列不存在');
            return;
        }
        _seriesState.currentSeries = d.series;
        _seriesState.currentVideos = d.series.videos || [];
        renderSeriesDetail();
    }).catch(function(e) {
        showAlert('加载详情失败: ' + e.message);
    });
}

function renderSeriesDetail() {
    var series = _seriesState.currentSeries;
    var videos = _seriesState.currentVideos;

    document.getElementById('series-grid').style.display = 'none';
    document.getElementById('series-detail').style.display = 'block';
    document.getElementById('series-back-btn').style.display = 'flex';
    document.getElementById('create-series-btn').style.display = 'none';
    document.getElementById('series-page-title').textContent = series.name || '系列详情';

    var poster = series.poster_url || '/static/default_video.jpg';
    document.getElementById('series-info-bar').innerHTML =
        '<div class="series-info-cover"><img src="' + poster + '" alt="" onerror="this.src=\'/static/default_video.jpg\'"></div>' +
        '<div class="series-info-content">' +
            '<div class="series-info-name">' + escapeHTML(series.name || '') + '</div>' +
            '<div class="series-info-desc">' + (series.description ? escapeHTML(series.description) : '<span style="color:var(--sr-text3);">暂无描述</span>') + '</div>' +
            '<div class="series-info-stats">' +
                '<span>' + formatDate(series.created_at) + ' 创建</span>' +
                '<span>' + videos.length + ' 个视频</span>' +
            '</div>' +
            '<div class="series-info-actions">' +
                '<button class="series-action-btn" onclick="playCurrentSeries(0)"><img src="/icons/ic_play.svg" alt="" class="icon-sm"> 播放系列</button>' +
                '<button class="series-action-btn series-action-btn-secondary" onclick="openAddVideoModal()"><img src="/icons/ic_plus.svg" alt="" class="icon-sm"> 添加视频</button>' +
                '<button class="series-action-btn series-action-btn-secondary" onclick="openEditSeriesModal()"><img src="/icons/ic_edit.svg" alt="" class="icon-sm"> 编辑</button>' +
                '<button class="series-action-btn" style="background:var(--sr-danger);" onclick="deleteCurrentSeries()"><img src="/icons/ic_delete.svg" alt="" class="icon-sm"> 删除</button>' +
            '</div>' +
        '</div>';

    document.getElementById('video-count-badge').textContent = videos.length + ' 个视频';

    var listEl = document.getElementById('series-video-list');
    if (videos.length === 0) {
        listEl.innerHTML = '<div style="padding:40px;text-align:center;color:var(--sr-text3);font-size:13px;">暂无视频</div>';
        return;
    }

    listEl.innerHTML = videos.map(function(v, idx) {
        return '<div class="series-video-item" onclick="playCurrentSeries(' + idx + ')">' +
            '<div class="series-video-num">' + (idx + 1) + '</div>' +
            '<div class="series-video-thumb"><img src="' + (v.thumbnail || '/static/default_video.jpg') + '" alt="" loading="lazy" onerror="this.src=\'/static/default_video.jpg\'"></div>' +
            '<div class="series-video-info">' +
                '<div class="series-video-title">' + escapeHTML(v.title || v.name || '') + '</div>' +
            '</div>' +
            '<div class="series-video-actions">' +
                '<button class="series-video-btn" onclick="event.stopPropagation();playCurrentSeries(' + idx + ')"><img src="/icons/ic_play.svg" alt="" class="icon-sm"> 播放</button>' +
                '<button class="series-video-btn delete" onclick="event.stopPropagation();removeVideoFromCurrentSeries(' + idx + ')"><img src="/icons/ic_delete.svg" alt="" class="icon-sm"> 移除</button>' +
            '</div>' +
        '</div>';
    }).join('');
}

function goBackToSeriesList() {
    _seriesState.currentId = null;
    _seriesState.currentSeries = null;
    _seriesState.currentVideos = [];
    document.getElementById('series-grid').style.display = 'grid';
    document.getElementById('series-detail').style.display = 'none';
    document.getElementById('series-back-btn').style.display = 'none';
    document.getElementById('create-series-btn').style.display = 'flex';
    document.getElementById('series-page-title').textContent = '视频系列';
}

// 播放
function playCurrentSeries(startIndex) {
    startIndex = startIndex || 0;
    var seriesId = _seriesState.currentId;
    var videos = _seriesState.currentVideos;
    if (!videos || videos.length === 0) { showAlert('系列中没有视频'); return; }
    if (startIndex < 0 || startIndex >= videos.length) startIndex = 0;

    if (isMobile()) {
        _mobilePlayState.seriesId = seriesId;
        _mobilePlayState.startIndex = startIndex;
        document.getElementById('mobile-play-modal').classList.add('active');
        return;
    }
    navigateToPlayer(seriesId, startIndex, false);
}

function navigateToPlayer(seriesId, startIndex, useSwipe) {
    apiFetch('/api/video/series/' + seriesId, {method:'GET'}).then(function(d) {
        if (!d.success || !d.series) return;
        var videos = d.series.videos || [];
        if (videos.length === 0) return;
        if (startIndex < 0 || startIndex >= videos.length) startIndex = 0;
        var paths = videos.map(function(v) { return v.path; }).join(',');
        var base = useSwipe ? '/player/swipe' : '/player';
        var url = base + '?video=' + encodeURIComponent(videos[startIndex].path) +
            '&series=' + seriesId +
            '&series_videos=' + encodeURIComponent(paths) +
            '&index=' + startIndex +
            '&from_series=1';
        location.href = url;
    });
}

function playMobileSwipe() {
    closeMobilePlayModal();
    navigateToPlayer(_mobilePlayState.seriesId, _mobilePlayState.startIndex, true);
}

function playMobilePlayer() {
    closeMobilePlayModal();
    navigateToPlayer(_mobilePlayState.seriesId, _mobilePlayState.startIndex, false);
}

function closeMobilePlayModal(e) {
    if (e && e.target !== e.currentTarget) return;
    document.getElementById('mobile-play-modal').classList.remove('active');
}

// 创建系列弹窗
function openCreateSeriesModal() {
    _createState.mode = 'create';
    _createState.editingId = null;
    _createState.dirPath = '';
    _createState.dirName = '根目录';
    _createState.dirStack = [{path:'', name:'根目录'}];
    _createState.selected.clear();
    _createState.recursive = false;
    _createState.searchType = 'name';
    document.getElementById('create-series-modal-title').textContent = '创建系列';
    document.getElementById('create-series-submit-btn').textContent = '创建';
    var nameInput = document.getElementById('series-name-input');
    nameInput.value = '';
    nameInput.readOnly = false;
    var descInput = document.getElementById('series-desc-input');
    descInput.value = '';
    descInput.readOnly = false;
    document.getElementById('video-select-search').value = '';
    document.getElementById('search-metadata-type').value = 'name';
    document.getElementById('recursive-search').checked = false;
    document.getElementById('create-series-modal').classList.add('active');
    loadDirectory('');
}

function openEditSeriesModal() {
    if (!_seriesState.currentSeries) return;
    _createState.mode = 'edit';
    _createState.editingId = _seriesState.currentId;
    document.getElementById('create-series-modal-title').textContent = '编辑系列';
    document.getElementById('create-series-submit-btn').textContent = '保存';
    var nameInput = document.getElementById('series-name-input');
    nameInput.value = _seriesState.currentSeries.name || '';
    nameInput.readOnly = false;
    var descInput = document.getElementById('series-desc-input');
    descInput.value = _seriesState.currentSeries.description || '';
    descInput.readOnly = false;
    document.getElementById('create-series-modal').classList.add('active');
}

function closeCreateSeriesModal(e) {
    if (e && e.target !== e.currentTarget) return;
    document.getElementById('create-series-modal').classList.remove('active');
}

function loadDirectory(dirPath, options) {
    options = options || {};
    _createState.loading = true;
    var listEl = document.getElementById('dir-list');
    if (listEl) listEl.innerHTML = '<div style="padding:20px;text-align:center;color:var(--sr-text3);font-size:12px;">加载中...</div>';

    var recursive = document.getElementById('recursive-search').checked;
    var searchType = document.getElementById('search-metadata-type').value || 'name';
    var keyword = (document.getElementById('video-select-search').value || '').trim();
    _createState.recursive = recursive;
    _createState.searchType = searchType;

    var videoUrl = '/api/video/directory_videos?dir=' + encodeURIComponent(dirPath || '') +
        '&recursive=' + (recursive ? '1' : '0') +
        '&search_type=' + encodeURIComponent(searchType);
    if (options.useKeyword && keyword) {
        videoUrl += '&keyword=' + encodeURIComponent(keyword);
    }

    Promise.all([
        apiFetch(videoUrl, {method:'GET'}),
        apiFetch('/api/file/list?dir=' + encodeURIComponent(dirPath || ''), {method:'GET'})
    ]).then(function(results) {
        _createState.loading = false;
        var d = results[0];
        var fileItems = results[1];
        if (!d.success) {
            if (listEl) listEl.innerHTML = '<div style="padding:20px;text-align:center;color:#e5535b;font-size:12px;">' + escapeHTML(d.error || '加载失败') + '</div>';
            return;
        }
        _createState.dirPath = d.dir || '';
        _createState.videos = d.videos || [];
        _createState.subdirs = (Array.isArray(fileItems) ? fileItems : []).filter(function(item) {
            return item && item.type === 'dir';
        });
        // 更新当前目录名：优先使用 dirStack 栈顶，首次加载则用绝对路径目录名
        var stackTop = _createState.dirStack[_createState.dirStack.length - 1];
        if (stackTop && stackTop.path === (d.dir || '')) {
            if (stackTop.name === '根目录' && d.abs_dir) {
                var baseName = d.abs_dir.replace(/[\\/]+$/, '').split(/[\\/]/).pop();
                if (baseName) {
                    stackTop.name = baseName;
                    _createState.dirName = baseName;
                }
            }
        }
        renderDirBreadcrumb();
        renderDirList();
        renderVideoSelectList();
        updateSelectCount();
        // 默认名称使用当前目录名
        var nameInput = document.getElementById('series-name-input');
        if (_createState.mode === 'create' && nameInput && !nameInput.value.trim()) {
            var currentName = _createState.dirName || '';
            if (currentName === '根目录') currentName = '';
            nameInput.value = currentName;
        }
    }).catch(function(e) {
        _createState.loading = false;
        if (listEl) listEl.innerHTML = '<div style="padding:20px;text-align:center;color:#e5535b;font-size:12px;">' + escapeHTML(e.message) + '</div>';
    });
}

function renderDirBreadcrumb() {
    var el = document.getElementById('dir-breadcrumb');
    if (!el) return;
    var html = _createState.dirStack.map(function(item, idx) {
        if (idx === _createState.dirStack.length - 1) {
            return '<span style="color:var(--sr-text);cursor:default;">' + escapeHTML(item.name) + '</span>';
        }
        return '<span onclick="jumpToDir(' + idx + ')">' + escapeHTML(item.name) + '</span>';
    }).join(' <span style="color:var(--sr-text3);">/</span> ');
    el.innerHTML = html || '根目录';
}

function renderDirList() {
    var listEl = document.getElementById('dir-list');
    if (!listEl) return;

    var dirs = _createState.subdirs || [];
    if (dirs.length === 0) {
        listEl.innerHTML = '<div style="padding:20px;text-align:center;color:var(--sr-text3);font-size:12px;">当前目录无子文件夹</div>';
        return;
    }

    listEl.innerHTML = dirs.map(function(dir) {
        var pathJson = JSON.stringify(dir.path || '');
        var nameJson = JSON.stringify(dir.name || '');
        var safeName = escapeHTML(dir.name || '');
        return '<div class="dir-item" onclick=\'enterDirectory(' + pathJson + ', ' + nameJson + ')\'><img src="/icons/ic_folder.svg" alt="" class="icon-sm"> ' + safeName + '</div>';
    }).join('');
}

function enterDirectory(path, name) {
    if (!path) return;
    _createState.dirStack.push({path: path, name: name || path});
    _createState.dirName = name || path;
    loadDirectory(path);
}

function jumpToDir(index) {
    if (index < 0 || index >= _createState.dirStack.length) return;
    _createState.dirStack = _createState.dirStack.slice(0, index + 1);
    var top = _createState.dirStack[_createState.dirStack.length - 1];
    _createState.dirName = top ? top.name : '根目录';
    loadDirectory(top ? top.path : '');
}

function renderVideoSelectList() {
    var el = document.getElementById('video-select-list');
    if (!el) return;
    var keyword = (document.getElementById('video-select-search').value || '').trim().toLowerCase();
    var searchType = document.getElementById('search-metadata-type').value || 'name';
    var videos = _createState.videos;

    // 文件名搜索在前端本地过滤；主演/标签搜索由后端完成
    if (searchType === 'name' && keyword) {
        videos = videos.filter(function(v) {
            return (v.name || '').toLowerCase().includes(keyword);
        });
    }

    if (videos.length === 0) {
        var emptyText = '该目录下没有视频';
        if (searchType === 'actor') emptyText = '未找到匹配主演的视频';
        else if (searchType === 'tag') emptyText = '未找到匹配标签的视频';
        else if (keyword) emptyText = '未找到匹配文件名的视频';
        el.innerHTML = '<div style="padding:30px;text-align:center;color:var(--sr-text3);font-size:12px;">' + emptyText + '</div>';
        return;
    }

    el.innerHTML = videos.map(function(v) {
        var selected = _createState.selected.has(v.path);
        var pathJson = JSON.stringify(v.path || '');
        var metaHtml = '';
        var actors = v.actors || [];
        var tags = v.tags || [];
        if (searchType === 'actor' && actors.length > 0) {
            metaHtml = '<div class="video-select-meta" style="color:var(--sr-accent);font-size:11px;margin-top:2px;">主演: ' + escapeHTML(actors.slice(0, 3).join(', ')) + '</div>';
        } else if (searchType === 'tag' && tags.length > 0) {
            metaHtml = '<div class="video-select-meta" style="color:var(--sr-accent);font-size:11px;margin-top:2px;">标签: ' + escapeHTML(tags.slice(0, 3).join(', ')) + '</div>';
        }
        return '<div class="video-select-item' + (selected ? ' selected' : '') + '" data-path="' + escapeHTML(v.path || '') + '" onclick=\'toggleVideoSelection(' + pathJson + ')\'>' +
            '<input type="checkbox"' + (selected ? ' checked' : '') + ' onclick=\'event.stopPropagation();toggleVideoSelection(' + pathJson + ')\'>' +
            '<div class="video-select-thumb"><img src="' + escapeHTML(v.thumbnail || '/static/default_video.jpg') + '" alt="" loading="lazy" onerror="this.src=\'/static/default_video.jpg\'"></div>' +
            '<div class="video-select-info">' +
                '<div class="video-select-name">' + escapeHTML(v.name || '') + '</div>' +
                '<div class="video-select-size">' + formatBytes(v.size) + '</div>' +
                metaHtml +
            '</div>' +
        '</div>';
    }).join('');
}

function toggleVideoSelection(path) {
    if (_createState.selected.has(path)) {
        _createState.selected.delete(path);
    } else {
        _createState.selected.add(path);
    }
    renderVideoSelectList();
    updateSelectCount();
}

function updateSelectCount() {
    var el = document.getElementById('video-select-count');
    if (!el) return;
    var count = _createState.selected.size;
    el.textContent = '已选择 ' + count + ' 个视频';
}

function toggleSelectAllVideos() {
    var keyword = (document.getElementById('video-select-search').value || '').trim().toLowerCase();
    var searchType = document.getElementById('search-metadata-type').value || 'name';
    var visible = _createState.videos;
    if (searchType === 'name' && keyword) {
        visible = visible.filter(function(v) {
            return (v.name || '').toLowerCase().includes(keyword);
        });
    }
    var allSelected = visible.every(function(v) { return _createState.selected.has(v.path); });
    visible.forEach(function(v) {
        if (allSelected) _createState.selected.delete(v.path);
        else _createState.selected.add(v.path);
    });
    renderVideoSelectList();
    updateSelectCount();
}

function submitCreateSeries() {
    var name = document.getElementById('series-name-input').value.trim();
    var desc = document.getElementById('series-desc-input').value.trim();

    if (_createState.mode === 'create') {
        var paths = Array.from(_createState.selected);
        if (paths.length === 0) { showAlert('请至少选择一个视频'); return; }
        if (!name) { showAlert('请输入系列名称'); return; }

        apiFetch('/api/video/series', {
            method: 'POST',
            body: {name: name, description: desc, video_paths: paths}
        }).then(function(d) {
            if (d.success) {
                closeCreateSeriesModal();
                showAlert('系列创建成功');
                loadSeriesList(true);
            } else {
                showAlert(d.error || '创建失败');
            }
        }).catch(function(e) {
            showAlert('创建失败: ' + e.message);
        });
    } else if (_createState.mode === 'add_to_series') {
        var paths = Array.from(_createState.selected);
        if (paths.length === 0) { showAlert('请至少选择一个视频'); return; }
        addVideosToSeries(_createState.editingId, paths);
    } else {
        if (!name) { showAlert('请输入系列名称'); return; }
        apiFetch('/api/video/series/' + _createState.editingId, {
            method: 'PUT',
            body: {name: name, description: desc}
        }).then(function(d) {
            if (d.success) {
                closeCreateSeriesModal();
                showAlert('系列更新成功');
                if (_seriesState.currentId === _createState.editingId) {
                    viewSeriesDetail(_createState.editingId);
                } else {
                    loadSeriesList(true);
                }
            } else {
                showAlert(d.error || '更新失败');
            }
        }).catch(function(e) {
            showAlert('更新失败: ' + e.message);
        });
    }
}

function addVideosToSeries(seriesId, paths) {
    if (!seriesId || !paths || paths.length === 0) return;
    var completed = 0;
    var failed = 0;
    var total = paths.length;
    paths.forEach(function(path) {
        apiFetch('/api/video/series/' + seriesId + '/add', {
            method: 'POST',
            body: {path: path}
        }).then(function(d) {
            completed++;
            if (completed + failed === total) done();
        }).catch(function(e) {
            failed++;
            if (completed + failed === total) done();
        });
    });
    function done() {
        closeCreateSeriesModal();
        if (failed > 0) {
            showAlert('已添加 ' + completed + ' 个视频，' + failed + ' 个失败');
        } else {
            showAlert('成功添加 ' + completed + ' 个视频');
        }
        if (_seriesState.currentId === seriesId) {
            viewSeriesDetail(seriesId);
        } else {
            loadSeriesList(true);
        }
    }
}

function openAddVideoModal() {
    // 复用创建弹窗，进入添加模式
    openCreateSeriesModal();
    _createState.mode = 'add_to_series';
    _createState.editingId = _seriesState.currentId;
    document.getElementById('create-series-modal-title').textContent = '添加视频到系列';
    document.getElementById('create-series-submit-btn').textContent = '添加';
    document.getElementById('series-name-input').value = _seriesState.currentSeries.name || '';
    document.getElementById('series-name-input').readOnly = true;
    document.getElementById('series-desc-input').value = _seriesState.currentSeries.description || '';
    document.getElementById('series-desc-input').readOnly = true;
}

function deleteCurrentSeries() {
    if (!_seriesState.currentId) return;
    showConfirm('确定要删除这个系列吗？', function() {
        apiFetch('/api/video/series/' + _seriesState.currentId, {method:'DELETE'}).then(function(d) {
            if (d.success) {
                showAlert('系列已删除');
                goBackToSeriesList();
                loadSeriesList(true);
            } else {
                showAlert(d.error || '删除失败');
            }
        }).catch(function(e) {
            showAlert('删除失败: ' + e.message);
        });
    }, '确认删除');
}

function removeVideoFromCurrentSeries(index) {
    if (!_seriesState.currentId || !_seriesState.currentVideos[index]) return;
    var path = _seriesState.currentVideos[index].path;
    showConfirm('确定从系列中移除这个视频？', function() {
        apiFetch('/api/video/series/' + _seriesState.currentId + '/remove', {
            method: 'DELETE',
            body: {path: path}
        }).then(function(d) {
            if (d.success) {
                viewSeriesDetail(_seriesState.currentId);
            } else {
                showAlert(d.error || '移除失败');
            }
        }).catch(function(e) {
            showAlert('移除失败: ' + e.message);
        });
    }, '确认移除');
}

// 搜索视频选择（文件名本地过滤，主演/标签走后端搜索）
(function() {
    var input = document.getElementById('video-select-search');
    var searchTypeSelect = document.getElementById('search-metadata-type');
    var recursiveCheckbox = document.getElementById('recursive-search');

    function scheduleBackendSearch() {
        if (_createState.searchTimer) clearTimeout(_createState.searchTimer);
        _createState.searchTimer = setTimeout(function() {
            loadDirectory(_createState.dirPath, { useKeyword: true });
        }, 350);
    }

    if (input) {
        input.addEventListener('input', function() {
            var searchType = document.getElementById('search-metadata-type').value || 'name';
            if (searchType === 'name') {
                renderVideoSelectList();
            } else {
                scheduleBackendSearch();
            }
        });
    }

    if (searchTypeSelect) {
        searchTypeSelect.addEventListener('change', function() {
            var searchType = searchTypeSelect.value || 'name';
            var inputEl = document.getElementById('video-select-search');
            if (inputEl) {
                if (searchType === 'name') {
                    inputEl.placeholder = '搜索当前目录视频...';
                } else if (searchType === 'actor') {
                    inputEl.placeholder = '搜索主演...';
                } else if (searchType === 'tag') {
                    inputEl.placeholder = '搜索标签...';
                }
            }
            if (searchType === 'name') {
                // 文件名搜索纯前端过滤，重新渲染即可
                renderVideoSelectList();
            } else if (inputEl && inputEl.value.trim()) {
                scheduleBackendSearch();
            } else {
                loadDirectory(_createState.dirPath, { useKeyword: false });
            }
        });
    }

    if (recursiveCheckbox) {
        recursiveCheckbox.addEventListener('change', function() {
            loadDirectory(_createState.dirPath, { useKeyword: true });
        });
    }
})();

// 暴露到全局
window.goBackToSeriesList = goBackToSeriesList;
window.viewSeriesDetail = viewSeriesDetail;
window.playCurrentSeries = playCurrentSeries;
window.openCreateSeriesModal = openCreateSeriesModal;
window.openEditSeriesModal = openEditSeriesModal;
window.closeCreateSeriesModal = closeCreateSeriesModal;
window.openAddVideoModal = openAddVideoModal;
window.deleteCurrentSeries = deleteCurrentSeries;
window.removeVideoFromCurrentSeries = removeVideoFromCurrentSeries;
window.toggleVideoSelection = toggleVideoSelection;
window.toggleSelectAllVideos = toggleSelectAllVideos;
window.submitCreateSeries = submitCreateSeries;
window.playMobileSwipe = playMobileSwipe;
window.playMobilePlayer = playMobilePlayer;
window.closeMobilePlayModal = closeMobilePlayModal;
window.enterDirectory = enterDirectory;
window.jumpToDir = jumpToDir;

// 启动
initSeriesPage();
})();
