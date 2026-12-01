/* === 资源版本（P3 资产版本机制）：继承本脚本自身的 ?v= ===
 * 模板用 {{ asset('/js/video_pc_inline.js') }} 注入该值，其内容哈希已涵盖本 loader 及其全部依赖
 * （见 backend/core/base/assets.py 的 BUNDLES），故动态注入的子资源直接复用它即可，
 * 无需再手写版本串，也不会出现"loader 换版但子资源没换"的缓存不一致。 */
var __AV = (function () {
    var FB = '20260818';
    try {
        var el = document.currentScript;
        if (!el && document.scripts) {
            var ss = document.scripts, i;
            for (i = ss.length - 1; i >= 0; i--) {
                if (ss[i].src && ss[i].src.indexOf('/js/video_pc_inline.js') >= 0) { el = ss[i]; break; }
            }
        }
        var v = el && new URL(el.src, location.href).searchParams.get('v');
        return v || FB;
    } catch (e) { return FB; }
})();

/* video_pc_inline.js - 从 video_pc.html 抽取的内联 JS */
/* 抽取时间: 2026-08-04 */
/* 原内联 JS 行数: 1027 行 */
/* 注意：保留全局作用域，因 HTML 中 onclick 等内联事件需访问全局函数 */

(function(){
'use strict';
// ===== 全局函数优先绑定（利用函数声明提升，包装内部实现）=====
window.performSearch = function() { try { performSearch(); } catch(e) { console.error('[video_pc] performSearch:', e); } };
window.setActiveTag = function(tag) { try { setActiveTag(tag); } catch(e) { console.error('[video_pc] setActiveTag:', e); } };
window.toggleSeriesPicker = function() { try { toggleSeriesPicker(); } catch(e) { console.error('[video_pc] toggleSeriesPicker:', e); } };
window.selectSeries = function(id, name, count) { try { selectSeries(id, name, count); } catch(e) { console.error('[video_pc] selectSeries:', e); } };
window.clearSeriesFilter = function() { try { clearSeriesFilter(); } catch(e) { console.error('[video_pc] clearSeriesFilter:', e); } };
window.closeMetadataModal = function() { try { closeMetadataModal(); } catch(e) { console.error('[video_pc] closeMetadataModal:', e); } };
window.saveMetadata = function() { try { saveMetadata(); } catch(e) { console.error('[video_pc] saveMetadata:', e); } };
window.openMetadataEditorFromMenu = function() { try { openMetadataEditorFromMenu(); } catch(e) { console.error('[video_pc] openMetadataEditorFromMenu:', e); } };
window.playFromContextMenu = function() { try { playFromContextMenu(); } catch(e) { console.error('[video_pc] playFromContextMenu:', e); } };
window.transcodeFromContextMenu = function() { try { transcodeFromContextMenu(); } catch(e) { console.error('[video_pc] transcodeFromContextMenu:', e); } };

var videoGrid = document.getElementById('video-grid');
var searchInput = document.getElementById('video-search');
var channelTabs = document.getElementById('channel-tabs');
var seriesPicker = document.getElementById('series-picker');
var seriesAddBtn = document.getElementById('series-add-btn');
var sortBy = document.getElementById('sort-by');
var filterActor = document.getElementById('filter-actor');
var filterYear = document.getElementById('filter-year');
var filterClearBtn = document.getElementById('filter-clear-btn');
var paginationEl = document.getElementById('video-pagination');
var metadataModal = document.getElementById('metadata-modal');
var contextMenu = document.getElementById('video-context-menu');
var carouselSection = document.getElementById('video-carousel-section');
var carouselStage = document.getElementById('video-carousel-stage');
var carouselIndicators = document.getElementById('video-carousel-indicators');
var currentPageVideos = [];
var currentPage = 1;
var totalPages = 1;
var pageSize = 50;
var isLoading = false;
var selectedActor = '';
var selectedYear = '';
var currentSortBy = 'index';
// 时长分流筛选：'' 全部 | 'long' 长视频(>6min) | 'short' 短视频(<6min)
var durationFilter = '';
// 系列（视频包）筛选：{id, name, count} 或 null
var selectedSeries = null;
var seriesList = [];
var contextVideoPath = '';
var videoMetadata = {};
var carouselVideos = [];
var carouselIndex = 0;
var carouselTimer = null;

// 视频列表刷新节流：页面加载冷启动首次立即执行；短时间内重复触发合并为最后一次。
// 注意：原为 30 秒窗口，用户点搜索后可能一直等到窗口结束才发请求（表现为"搜索无效/很慢"）。
// 现改为 300ms 输入防抖窗口，且搜索/筛选等主动操作一律传 skipThrottle=true 立即执行。
var REFRESH_THROTTLE_MS = 300;
var firstLoadDone = false;
var lastLoadTime = 0;
var pendingLoadPage = null;
var throttleTimer = null;

function loadTopVideos() {
    fetch('/api/video/top_videos?limit=5')
    .then(function(r) { return r.json(); })
    .then(function(d) {
        if (d.success && d.videos && d.videos.length > 0) {
            carouselVideos = d.videos;
            carouselIndex = 0;
            renderCarousel();
            startCarouselTimer();
        }
    })
    .catch(function() {});
}

function renderCarousel() {
    var n = carouselVideos.length;
    if (n === 0) return;

    // 为每张卡片计算位置 class
    carouselStage.innerHTML = carouselVideos.map(function(v, i) {
        var pos = getCarouselPosition(i, carouselIndex, n);
        var _ts = _videoThumbSources(v);
        var thumb = _ts.first;
        var thumbAttrs = ' data-local="' + escapeHtml(_ts.local) + '" data-remote="' + escapeHtml(_ts.remote) + '"';
        var duration = '';
        if (v.duration) {
            var h = Math.floor(v.duration / 3600);
            var m = Math.floor((v.duration % 3600) / 60);
            var s = Math.floor(v.duration % 60);
            duration = h > 0 ? h + ':' + String(m).padStart(2, '0') + ':' + String(s).padStart(2, '0') : String(m).padStart(2, '0') + ':' + String(s).padStart(2, '0');
        }
        var meta = v.metadata || {};
        var displayTitle = _videoDisplayTitle(v, meta);
        var playCount = v.play_count || 0;
        var encPath = encodeURIComponent(v.path);

        return '<div class="video-carousel-card ' + pos + '" data-index="' + i + '" onclick="carouselCardClick(' + i + ')">' +
            '<div class="video-carousel-thumb">' +
                '<img src="' + escapeHtml(thumb) + '"' + thumbAttrs + ' alt="" loading="lazy" onerror="_videoThumbFallback(this)">' +
                '<div class="video-carousel-overlay">' +
                    (duration ? '<div class="video-carousel-duration"><svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polygon points="5 3 19 12 5 21 5 3"/></svg> ' + duration + '</div>' : '') +
                    '<div class="video-carousel-title-text" title="' + escapeHtml(displayTitle) + '">' + escapeHtml(displayTitle) + '</div>' +
                    '<div class="video-carousel-stats">' +
                        '<div class="video-carousel-stat"><svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polygon points="5 3 19 12 5 21 5 3"/></svg>' + playCount + ' 播放</div>' +
                        '<div class="video-carousel-stat"><svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="3" width="18" height="18" rx="2" ry="2"/><circle cx="8.5" cy="8.5" r="1.5"/><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/></svg>' + formatSize(v.size) + '</div>' +
                    '</div>' +
                '</div>' +
            '</div>' +
        '</div>';
    }).join('');

    if (typeof syncHero === 'function') syncHero();
    // 渲染指示器
    carouselIndicators.innerHTML = carouselVideos.map(function(v, i) {
        return '<div class="video-carousel-indicator' + (i === carouselIndex ? ' active' : '') + '" onclick="carouselGoto(' + i + ')"></div>';
    }).join('');
}

function getCarouselPosition(i, center, n) {
    if (i === center) return 'focus';
    var diff = i - center;
    // 处理环形距离
    if (diff > n / 2) diff -= n;
    if (diff < -n / 2) diff += n;
    if (diff === -1) return 'left-1';
    if (diff === 1) return 'right-1';
    if (diff === -2) return 'left-2';
    if (diff === 2) return 'right-2';
    return 'hidden';
}

function playVideoWithCheck(path, label) {
    // 点击播放前检查物理文件；缺失时由用户确认后清理元数据（防误删，磁盘文件不动）
    PcloudUtils.handleMissingSource({
        kind: 'video',
        path: path,
        label: label,
        proceed: function() { location.href = '/player?video=' + encodeURIComponent(path); },
        refresh: function() { loadVideos(currentPage, true); }
    });
}

function carouselCardClick(i) {
    if (i === carouselIndex) {
        // 焦点卡片点击 -> 播放
        var cv = carouselVideos[i] || {};
        playVideoWithCheck(cv.path, cv.title || cv.name);
    } else {
        carouselGoto(i);
    }
}

function carouselGoto(i) {
    carouselIndex = i;
    renderCarousel();
    resetCarouselTimer();
}

function carouselPrev() {
    carouselIndex = (carouselIndex - 1 + carouselVideos.length) % carouselVideos.length;
    renderCarousel();
    resetCarouselTimer();
}

function carouselNext() {
    carouselIndex = (carouselIndex + 1) % carouselVideos.length;
    renderCarousel();
    resetCarouselTimer();
}

function startCarouselTimer() {
    if (carouselTimer) clearInterval(carouselTimer);
    carouselTimer = setInterval(function() {
        carouselIndex = (carouselIndex + 1) % carouselVideos.length;
        renderCarousel();
    }, 5000);
}

function resetCarouselTimer() {
    if (carouselTimer) clearInterval(carouselTimer);
    startCarouselTimer();
}

function buildListUrl(page) {
    var params = {};
    var kw = (searchInput && searchInput.value || '').trim();
    if (kw) params.keyword = kw;
    params.sort_by = currentSortBy;
    params.sort_order = 'desc';
    params.page = page;
    params.per_page = pageSize;

    if (selectedActor) params.actor = selectedActor;
    if (selectedYear) params.year = selectedYear;
    if (durationFilter) params.duration_type = durationFilter;
    if (selectedSeries && selectedSeries.id) params.series_id = selectedSeries.id;

    var qs = Object.keys(params).map(function(k) {
        return k + '=' + encodeURIComponent(params[k]);
    }).join('&');
    return '/api/video/list?' + qs;
}

function loadVideos(page, skipThrottle) {
    page = page || 1;
    var now = Date.now();
    if (!firstLoadDone) {
        firstLoadDone = true;
    } else if (!skipThrottle && (now - lastLoadTime < REFRESH_THROTTLE_MS)) {
        // 输入防抖窗口（300ms）内：合并尾触发，仅记录最新页，窗口结束后执行一次。
        // 搜索/筛选/翻页等主动操作都传 skipThrottle=true，立即响应不再等待。
        pendingLoadPage = page;
        if (!throttleTimer) {
            throttleTimer = setTimeout(function() {
                throttleTimer = null;
                var p = pendingLoadPage;
                pendingLoadPage = null;
                if (p) {
                    lastLoadTime = Date.now();
                    loadVideos(p);
                }
            }, REFRESH_THROTTLE_MS - (now - lastLoadTime));
        }
        return;
    }
    lastLoadTime = now;
    // 加载中再次触发（如连点搜索/翻页）：记住最新页，本次完成后立即补发，
    // 不能直接 return 丢弃，否则用户会觉得"搜索点了没反应"
    if (isLoading) { pendingLoadPage = page; return; }
    isLoading = true;
    setPaginationDisabled(true);
    if (videoGrid) videoGrid.style.opacity = '0.45';   // 轻量加载反馈
    fetch(buildListUrl(page))
    .then(function(r) { if (!r.ok) throw Error('HTTP ' + r.status); return r.json(); })
    .then(function(d) {
	        var videos = Array.isArray(d.videos) ? d.videos : [];
	        currentPage = d.page || page;
	        totalPages = d.total_pages || 1;
	        currentPageVideos = videos;
	        loadMetadataForVideos(videos);
	        loadFavoriteStatus(videos);
	        render();
	        renderPagination();
	        isLoading = false;
	        setPaginationDisabled(false);
	        if (videoGrid) videoGrid.style.opacity = '';
	        _runPendingLoad();
	    })
    .catch(function(e) {
        console.error('加载视频失败:', e);
        currentPageVideos = [];
        totalPages = 1;
        currentPage = 1;
        render();
        renderPagination();
        isLoading = false;
        setPaginationDisabled(false);
        if (videoGrid) videoGrid.style.opacity = '';
        _runPendingLoad();
    });
}

// 加载中被打断的请求（搜索/翻页）在本次完成后补发
function _runPendingLoad() {
    if (!pendingLoadPage) return;
    var p = pendingLoadPage;
    pendingLoadPage = null;
    loadVideos(p, true);
}

function loadFavoriteStatus(videos) {
    if (!videos || videos.length === 0) return;
    var paths = videos.map(function(v) { return v.path; });
    fetch('/api/favorites/check_batch', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ type: 'video', paths: paths })
    })
    .then(function(r) { return r.json(); })
    .then(function(d) {
        if (d.success && d.items) {
            videos.forEach(function(v) {
                v.is_favorite = !!d.items[v.path];
            });
            render();
        }
    })
    .catch(function() {});
}

function loadMetadataForVideos(videos) {
    var paths = videos.map(function(v) { return v.path; }).filter(function(p) { return !videoMetadata[p]; });
    if (!paths.length) return;
    fetch('/api/video/metadata/batch', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ paths: paths })
    })
    .then(function(r) { return r.json(); })
    .then(function(d) {
        if (d.success && d.metadata_map) {
            var changed = false;
            for (var p in d.metadata_map) {
                if (!videoMetadata[p]) {
                    videoMetadata[p] = d.metadata_map[p];
                    changed = true;
                }
            }
            if (changed) render();
        }
    })
    .catch(function() {});
}

function render() {
    var filteredVideos = currentPageVideos;

    if (!filteredVideos.length) {
        var kw = (searchInput && searchInput.value || '').trim();
        var hasFilter = durationFilter || selectedSeries || selectedActor || selectedYear || kw;
        var emptyText = hasFilter ? '无匹配视频' : '暂无视频';
        videoGrid.innerHTML = '<div class="video-empty-state"><div class="video-empty-text">' + emptyText + '</div></div>';
        return;
    }

    // 分块渲染优化：先构建全部卡片 HTML 字符串数组，再分块插入 DOM
    // 避免 50 个复杂卡片一次性 innerHTML 导致翻到靠后页时主线程长时间阻塞
    var cardHtmlArray = filteredVideos.map(_renderVideoCardHtml);

    // 清空容器，取消上一次未完成的渲染任务（快速翻页场景）
    videoGrid.innerHTML = '';
    if (videoGrid._renderToken) {
        videoGrid._renderToken.cancelled = true;
    }
    var token = { cancelled: false };
    videoGrid._renderToken = token;

    _renderChunkedPc(cardHtmlArray, 0, token);
}

// 分块大小：每帧渲染 10 个卡片，平衡首屏速度与帧数
var RENDER_CHUNK_SIZE = 10;

function _renderChunkedPc(cardHtmlArray, startIndex, token) {
    if (token.cancelled) return;
    var endIndex = Math.min(startIndex + RENDER_CHUNK_SIZE, cardHtmlArray.length);
    var fragment = document.createDocumentFragment();

    for (var i = startIndex; i < endIndex; i++) {
        var tmp = document.createElement('div');
        tmp.innerHTML = cardHtmlArray[i];
        while (tmp.firstChild) {
            fragment.appendChild(tmp.firstChild);
        }
    }

    videoGrid.appendChild(fragment);
    _bindCardEventsPc(videoGrid, startIndex, endIndex);

    if (endIndex < cardHtmlArray.length) {
        requestAnimationFrame(function() {
            _renderChunkedPc(cardHtmlArray, endIndex, token);
        });
    } else {
        if (videoGrid._renderToken === token) {
            videoGrid._renderToken = null;
        }
        updateBatchUI();
    }
}

// 绑定指定区间卡片的交互事件（避免 querySelectorAll 全量扫描）
function _bindCardEventsPc(container, startIndex, endIndex) {
    var cards = container.querySelectorAll('.video-card');
    for (var i = startIndex; i < endIndex && i < cards.length; i++) {
        _bindSingleCardEventsPc(cards[i]);
    }
}

function _bindSingleCardEventsPc(card) {
    card.addEventListener('click', function(e) {
        if (_batchSelectMode) {
            var path = decodeURIComponent(card.dataset.path);
            toggleSelectVideo(path);
            return;
        }
        if (!e.target.classList.contains('video-card-menu') &&
            !e.target.classList.contains('video-card-check') &&
            !e.target.classList.contains('video-favorite-btn')) {
            var path = decodeURIComponent(card.dataset.path);
            playVideoWithCheck(path);
        }
    });

    // 鼠标悬停 2 秒后加载动态图并轮播，离开恢复静态缩略图
    card.addEventListener('mouseenter', function() {
        var dynamicsJson = card.dataset.dynamics;
        if (!dynamicsJson) return;
        var urls = [];
        try {
            urls = JSON.parse(dynamicsJson) || [];
        } catch(e) { urls = []; }
        if (urls.length === 0) return;

        if (card._dynamicDelayTimer) {
            clearTimeout(card._dynamicDelayTimer);
        }
        card._dynamicDelayTimer = setTimeout(function() {
            card._dynamicDelayTimer = null;
            var dynImg = card.querySelector('.video-card-dynamic');
            if (!dynImg) return;

            dynImg.src = urls[0];
            dynImg.style.display = 'block';

            if (urls.length > 1) {
                var currentIndex = 0;
                card._dynamicCarouselTimer = setInterval(function() {
                    currentIndex = (currentIndex + 1) % urls.length;
                    dynImg.src = urls[currentIndex];
                }, 3000);
            }
        }, 2000);
    });
    card.addEventListener('mouseleave', function() {
        if (card._dynamicDelayTimer) {
            clearTimeout(card._dynamicDelayTimer);
            card._dynamicDelayTimer = null;
        }
        if (card._dynamicCarouselTimer) {
            clearInterval(card._dynamicCarouselTimer);
            card._dynamicCarouselTimer = null;
        }
        var dynImg = card.querySelector('.video-card-dynamic');
        if (!dynImg) return;
        dynImg.style.display = 'none';
        dynImg.src = '';
        dynImg.removeAttribute('data-loaded');
    });
}

// 卡片 HTML 构建（纯函数，便于分块调用）
// ===== 卡片标题 / 缩略图统一规则 =====
// 标题：数据库（刮削）标题优先；「未知」/空视为无标题 → 回退文件名（去扩展名）。
// 统一后不会再出现"有的卡显示刮削名、有的显示带扩展名文件名"的混用。
function _videoDisplayTitle(v, meta) {
    var t = ((v && v.title) || (meta && meta.title) || '').trim();
    if (t === '未知') t = '';
    if (t) return t;
    var n = (v && v.name) || '';
    return n.replace(/\.[^.]+$/, '') || n;
}

// 缩略图：优先本地（扫描时已验证存在的 metadata 海报 / h3 缩略图），
// 远程 CDN 海报（poster_url）只作回退——部分外链 CDN 不可达会让整格空白。
function _videoThumbSources(v) {
    var isDefault = function(u) { return !u || u.indexOf('default_video') >= 0; };
    var local = (v && v.thumbnail) || '';
    var remote = (v && v.poster) || '';
    var first = !isDefault(local) ? local : (!isDefault(remote) ? remote : '/static/default_video.jpg');
    return { first: first, local: isDefault(local) ? '' : local, remote: remote };
}

// 缩略图加载失败时的逐级回退：本地 → 远程 → 默认占位（占位会触发生成 40 帧联系表）
window._videoThumbFallback = function (img) {
    if (!img) return;
    var tried = (img.getAttribute('data-tried') || '').split('|');
    var cands = [img.getAttribute('data-local') || '',
                 img.getAttribute('data-remote') || '',
                 '/static/default_video.jpg'];
    for (var i = 0; i < cands.length; i++) {
        var c = cands[i];
        if (!c || tried.indexOf(c) !== -1 || img.getAttribute('src') === c) continue;
        tried.push(c);
        img.setAttribute('data-tried', tried.join('|'));
        img.setAttribute('src', c);
        return;
    }
    img.onerror = null;   // 全部失败：保留默认占位图，交给联系表脚本兜底
};

function _renderVideoCardHtml(v) {
    var _ts = _videoThumbSources(v);
    var thumb = _ts.first;
    var thumbAttrs = ' data-local="' + escapeHtml(_ts.local) + '" data-remote="' + escapeHtml(_ts.remote) + '"';
    var duration = '';
    if (v.duration) {
        var h = Math.floor(v.duration / 3600);
        var m = Math.floor((v.duration % 3600) / 60);
        var s = Math.floor(v.duration % 60);
        if (h > 0) {
            duration = h + ':' + String(m).padStart(2, '0') + ':' + String(s).padStart(2, '0');
        } else {
            duration = String(m).padStart(2, '0') + ':' + String(s).padStart(2, '0');
        }
    }
    var size = formatSize(v.size);
    var hasSubtitle = v.subtitle_available;

    var progressHtml = '';
    var wp = v.watch_progress || 0;
    var wd = v.watch_duration || 0;
    if (wp > 0 && wd > 0 && wp < wd * 0.95) {
        var pct = Math.min(100, Math.round(wp / wd * 100));
        var pm = Math.floor(wp / 60);
        var ps = Math.floor(wp % 60);
        var timeStr = String(pm).padStart(2, '0') + ':' + String(ps).padStart(2, '0');
        progressHtml = '<div class="video-progress-bar"><div class="video-progress-fill" style="width:' + pct + '%"></div></div>' +
                       '<div class="video-progress-time">' + timeStr + '</div>';
    }

    var playCount = v.play_count || 0;
    var displayTitle = _videoDisplayTitle(v);
    var year = v.year || '';
    var rating = v.rating || 0;
    var metaTags = Array.isArray(v.tags) ? v.tags.filter(function(t) {
        return !['1080p','4K','蓝光','MP4','MKV','HDR','WebRip','在线','字幕','中字','无中字','内封'].includes(t);
    }).slice(0, 3) : [];
    var actorsStr = v.actors || '';
    var actors = actorsStr && actorsStr !== '未知' ? actorsStr.split(/[,，、]/).slice(0, 2) : [];
    var isFavorite = v.is_favorite || false;
    var isSelected = _selectedVideos[v.path] ? ' selected' : '';
    var batchClass = _batchSelectMode ? ' batch-mode' : '';

    // 收集所有动态图组 URL，用于悬停轮播
    var dynamicsUrls = (v.dynamics && v.dynamics.length > 0)
        ? v.dynamics.map(function(d) { return d.url; })
        : (v.dynamic ? [v.dynamic] : []);
    var dynamicsAttr = dynamicsUrls.length > 0
        ? ' data-dynamics="' + JSON.stringify(dynamicsUrls).replace(/"/g, '&quot;') + '"'
        : '';

    return '<div class="video-card' + isSelected + batchClass + '" data-path="' + encodeURIComponent(v.path) + '" data-dynamic="' + (v.dynamic || '') + '"' + dynamicsAttr + ' oncontextmenu="showContextMenu(event, \'' + encodeURIComponent(v.path) + '\'); return false;">' +
            '<div class="video-thumb">' +
                '<div class="video-card-check" onclick="event.stopPropagation(); toggleSelectVideo(\'' + encodeURIComponent(v.path) + '\');">✓</div>' +
                '<img src="' + escapeHtml(thumb) + '"' + thumbAttrs + ' alt="" loading="lazy" onerror="_videoThumbFallback(this)">' +
                '<img class="video-card-dynamic" alt="" onerror="this.onerror=null;this.style.display=\'none\';this.src=\'\';">' +
                '<div class="video-card-menu" onclick="event.stopPropagation(); showContextMenu(event, \'' + encodeURIComponent(v.path) + '\');">' +
                    '<svg xmlns="http://www.w3.org/2000/svg" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="1"/><circle cx="19" cy="12" r="1"/><circle cx="5" cy="12" r="1"/></svg>' +
                '</div>' +
                '<div class="video-favorite-btn' + (isFavorite ? ' active' : '') + '" onclick="event.stopPropagation(); toggleVideoFavorite(\'' + encodeURIComponent(v.path) + '\', \'' + encodeURIComponent(displayTitle) + '\', \'' + encodeURIComponent(thumb) + '\');" title="收藏">' +
                    '<svg xmlns="http://www.w3.org/2000/svg" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polygon points="12 2 15.09 8.26 22 9.27 17 14.14 18.18 21.02 12 17.77 5.82 21.02 7 14.14 2 9.27 8.91 8.26 12 2"/></svg>' +
                '</div>' +
                (hasSubtitle ? '<div class="video-badge subtitle"><svg xmlns="http://www.w3.org/2000/svg" width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M7 21h10"/><path d="M12 17c-2-3-4.5-3-6.5 0-1.5 2.5 0 4.5 2.5 4.5H16c2.5 0 4-2 2.5-4.5-2-3-4.5-3-6.5 0"/></svg> CC</div>' : '') +
                (duration ? '<div class="video-duration"><svg xmlns="http://www.w3.org/2000/svg" width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polygon points="5 3 19 12 5 21 5 3"/></svg> ' + duration + '</div>' : '') +
                progressHtml +
                (actors.length ? '<div class="video-actors-overlay"><span class="video-actors-text">' + escapeHtml(actors.join(' ')) + '</span></div>' : '') +
            '</div>' +
            '<div class="video-card-info">' +
                '<div class="video-title" title="' + escapeHtml(displayTitle) + '">' + escapeHtml(displayTitle) + '</div>' +
                '<div class="video-meta-row">' +
                    (year ? '<div class="video-meta-item"><svg xmlns="http://www.w3.org/2000/svg" width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="4" width="18" height="18" rx="2" ry="2"/><line x1="16" y1="2" x2="16" y2="6"/><line x1="8" y1="2" x2="8" y2="6"/><line x1="3" y1="10" x2="21" y2="10"/></svg><span class="video-meta-value">' + escapeHtml(String(year)) + '</span></div>' : '') +
                    (rating ? '<div class="video-meta-item"><svg xmlns="http://www.w3.org/2000/svg" width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polygon points="12 2 15.09 8.26 22 9.27 17 14.14 18.18 21.02 12 17.77 5.82 21.02 7 14.14 2 9.27 8.91 8.26 12 2"/></svg><span class="video-meta-value">' + escapeHtml(String(rating)) + '★</span></div>' : '') +
                    (actors.length ? '<div class="video-meta-item"><svg xmlns="http://www.w3.org/2000/svg" width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2"/><circle cx="9" cy="7" r="4"/><path d="M20 8v6"/><path d="M23 11h-6"/></svg><span class="video-meta-value">' + escapeHtml(actors.join(', ')) + '</span></div>' : '') +
                '</div>' +
                '<div class="video-card-tags">' +
                    metaTags.map(function(t) { return '<span class="video-card-tag">' + escapeHtml(String(t)) + '</span>'; }).join('') +
                '</div>' +
                '<div class="video-card-footer">' +
                    '<div class="video-card-stats">' +
                        '<div class="video-card-stat"><svg xmlns="http://www.w3.org/2000/svg" width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polygon points="5 3 19 12 5 21 5 3"/></svg>' + playCount + '</div>' +
                        '<div class="video-card-stat"><svg xmlns="http://www.w3.org/2000/svg" width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="3" width="18" height="18" rx="2" ry="2"/><circle cx="8.5" cy="8.5" r="1.5"/><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/></svg>' + size + '</div>' +
                    '</div>' +
                '</div>' +
            '</div>' +
        '</div>';
}

function formatSize(b) {
    if (!b || b === 0) return '未知';
    if (b < 1048576) return (b / 1024).toFixed(1) + ' KB';
    if (b < 1073741824) return (b / 1048576).toFixed(1) + ' MB';
    return (b / 1073741824).toFixed(2) + ' GB';
}

function escapeHtml(s) {
    return String(s).replace(/[&<>"']/g, function(c) {
        return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
    });
}

// 回到页面最顶部（进入页面不滚动；翻页/搜索/筛选后统一回顶）
function scrollPageTop() {
    try {
        window.scrollTo({ top: 0, behavior: 'smooth' });
    } catch (e) {
        window.scrollTo(0, 0);
    }
}

function updateFilterClearBtn() {
    var hasFilter = selectedActor || selectedYear || currentSortBy !== 'index' ||
                    durationFilter || selectedSeries;
    if (filterClearBtn) {
        filterClearBtn.classList.toggle('active', hasFilter);
    }
}

function loadFilterOptions() {
    // 系列（视频包）列表：筛选器加号框的数据源
    loadSeriesList();
    fetch('/api/video/filter_options')
    .then(function(r) { return r.json(); })
    .then(function(d) {
        if (!d.success) return;
        // 填充主演下拉框
        if (Array.isArray(d.actors) && filterActor) {
            d.actors.forEach(function(a) {
                var opt = document.createElement('option');
                opt.value = a;
                opt.textContent = a;
                filterActor.appendChild(opt);
            });
        }
        // 填充年份下拉框
        if (Array.isArray(d.years) && filterYear) {
            d.years.forEach(function(y) {
                var opt = document.createElement('option');
                opt.value = y;
                opt.textContent = y;
                filterYear.appendChild(opt);
            });
        }
    })
    .catch(function() {});
}

function renderPagination() {
    if (!paginationEl) return;
    if (totalPages <= 1) {
        paginationEl.innerHTML = '';
        return;
    }

    var html = '';
    // 上一页
    html += '<button class="video-pagination-btn" data-page="' + (currentPage - 1) + '"' + (currentPage <= 1 ? ' disabled' : '') + '>上一页</button>';

    // 页码按钮：当前页±2 + 首末页 + 省略号
    var pages = [];
    var start = Math.max(1, currentPage - 2);
    var end = Math.min(totalPages, currentPage + 2);

    if (start > 1) {
        pages.push(1);
        if (start > 2) pages.push('...');
    }
    for (var i = start; i <= end; i++) {
        pages.push(i);
    }
    if (end < totalPages) {
        if (end < totalPages - 1) pages.push('...');
        pages.push(totalPages);
    }

    pages.forEach(function(p) {
        if (p === '...') {
            html += '<span class="video-pagination-ellipsis">...</span>';
        } else {
            html += '<button class="video-pagination-btn' + (p === currentPage ? ' active' : '') + '" data-page="' + p + '">' + p + '</button>';
        }
    });

    // 下一页
    html += '<button class="video-pagination-btn" data-page="' + (currentPage + 1) + '"' + (currentPage >= totalPages ? ' disabled' : '') + '>下一页</button>';

    // 跳页输入框
    html += '<div class="video-pagination-jump">第 <input type="number" min="1" max="' + totalPages + '" value="' + currentPage + '" id="pagination-jump-input"> / ' + totalPages + ' 页</div>';

    paginationEl.innerHTML = html;
}

function setPaginationDisabled(disabled) {
    var buttons = document.querySelectorAll('.video-pagination-btn');
    buttons.forEach(function(btn) { btn.disabled = disabled; });
    var input = document.getElementById('pagination-jump-input');
    if (input) input.disabled = disabled;
}

function performSearch() {
    // 搜索时清空筛选条件（保留系列选择，系列是内容范围而非搜索条件）
    selectedActor = '';
    selectedYear = '';
    durationFilter = '';
    currentSortBy = 'index';
    if (sortBy) sortBy.value = 'index';
    if (filterActor) filterActor.value = '';
    if (filterYear) filterYear.value = '';
    var tabs = channelTabs.querySelectorAll('.video-channel-tab[data-duration]');
    tabs.forEach(function(t) { t.classList.toggle('active', t.dataset.duration === ''); });
    updateFilterClearBtn();
    currentPage = 1;
    loadVideos(1, true);
    scrollPageTop();
}

// 频道标签点击：全部 / 长视频 / 短视频（按录制时长分流）
function setActiveTag(tag) {
    durationFilter = tag || '';
    var tabs = channelTabs.querySelectorAll('.video-channel-tab[data-duration]');
    tabs.forEach(function(t) {
        t.classList.toggle('active', (t.dataset.duration || '') === durationFilter);
    });
    updateFilterClearBtn();
    loadVideos(1, true);
    scrollPageTop();
}

searchInput && searchInput.addEventListener('keydown', function(e) {
    if (e.key === 'Enter') performSearch();
});

channelTabs && channelTabs.addEventListener('click', function(e) {
    // 加号框：展开/收起系列选择面板
    if (e.target.closest('#series-add-btn')) {
        toggleSeriesPicker();
        return;
    }
    var tab = e.target.closest('.video-channel-tab[data-duration]');
    if (tab) {
        setActiveTag(tab.dataset.duration);
    }
});

sortBy && sortBy.addEventListener('change', function() {
    currentSortBy = sortBy.value;
    updateFilterClearBtn();
    loadVideos(1, true);
    scrollPageTop();
});

filterActor && filterActor.addEventListener('change', function() {
    selectedActor = filterActor.value;
    updateFilterClearBtn();
    loadVideos(1, true);
    scrollPageTop();
});

filterYear && filterYear.addEventListener('change', function() {
    selectedYear = filterYear.value;
    updateFilterClearBtn();
    loadVideos(1, true);
    scrollPageTop();
});

// ==== 系列（视频包）筛选：加号框 ====

function loadSeriesList() {
    fetch('/api/video/series?page=1&per_page=200')
    .then(function(r) { return r.json(); })
    .then(function(d) {
        var list = (d && (d.series || d.items || d.data)) || [];
        seriesList = Array.isArray(list) ? list : [];
        renderSeriesPicker();
        // 已选系列若仍存在，用服务端最新名称/数量刷新
        if (selectedSeries) {
            var still = seriesList.filter(function(s) { return String(s.id) === String(selectedSeries.id); })[0];
            if (still) {
                selectedSeries.name = still.name || selectedSeries.name;
                selectedSeries.count = (still.video_count != null ? still.video_count : (still.videos || []).length);
            } else {
                selectedSeries = null;
            }
            renderSeriesChip();
        }
    })
    .catch(function() { seriesList = []; renderSeriesPicker(); });
}

function renderSeriesPicker() {
    if (!seriesPicker) return;
    if (!seriesList.length) {
        seriesPicker.innerHTML = '<div class="video-series-picker-empty">暂无系列<br>可在「播放 → 添加到系列」中创建</div>';
        return;
    }
    seriesPicker.innerHTML = seriesList.map(function(s) {
        var count = (s.video_count != null ? s.video_count : (s.videos || []).length);
        var active = selectedSeries && String(selectedSeries.id) === String(s.id);
        return '<div class="video-series-picker-item' + (active ? ' active' : '') + '"' +
               ' data-id="' + escapeHtml(String(s.id)) + '"' +
               ' data-name="' + escapeHtml(s.name || '未命名') + '"' +
               ' data-count="' + escapeHtml(String(count)) + '">' +
               '<span class="video-series-picker-name">' + escapeHtml(s.name || '未命名') + '</span>' +
               '<span class="video-series-picker-count">' + count + ' 个</span>' +
               '</div>';
    }).join('');
}

function toggleSeriesPicker() {
    if (!seriesPicker) return;
    var willOpen = !seriesPicker.classList.contains('open');
    seriesPicker.classList.toggle('open', willOpen);
    if (seriesAddBtn) seriesAddBtn.classList.toggle('active', willOpen || !!selectedSeries);
    if (willOpen) renderSeriesPicker();
}

function closeSeriesPicker() {
    if (seriesPicker) seriesPicker.classList.remove('open');
    if (seriesAddBtn) seriesAddBtn.classList.toggle('active', !!selectedSeries);
}

function selectSeries(id, name, count) {
    // 再次点击同一系列 = 取消选择
    if (selectedSeries && String(selectedSeries.id) === String(id)) {
        clearSeriesFilter();
        return;
    }
    selectedSeries = { id: id, name: name, count: parseInt(count, 10) || 0 };
    closeSeriesPicker();
    renderSeriesChip();
    updateFilterClearBtn();
    loadVideos(1, true);
    scrollPageTop();
}

function clearSeriesFilter() {
    selectedSeries = null;
    closeSeriesPicker();
    renderSeriesChip();
    updateFilterClearBtn();
    loadVideos(1, true);
    scrollPageTop();
}

// 在频道标签区追加/移除「系列芯片」
function renderSeriesChip() {
    if (!channelTabs) return;
    var existing = channelTabs.querySelector('.video-channel-tag[data-series-chip]');
    if (existing) existing.remove();
    if (!selectedSeries) return;
    var chip = document.createElement('button');
    chip.type = 'button';
    chip.className = 'video-channel-tab video-channel-tag';
    chip.setAttribute('data-series-chip', '1');
    chip.innerHTML = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="3" width="7" height="7" rx="1"/><rect x="14" y="3" width="7" height="7" rx="1"/><rect x="3" y="14" width="7" height="7" rx="1"/><rect x="14" y="14" width="7" height="7" rx="1"/></svg>' +
                  '<span class="video-channel-tag-label">' + escapeHtml(selectedSeries.name) + '</span>' +
                  '<span class="video-channel-tag-x" title="移除系列筛选">×</span>';
    chip.querySelector('.video-channel-tag-x').addEventListener('click', function(e) {
        e.stopPropagation();
        clearSeriesFilter();
    });
    seriesPicker && seriesPicker.parentNode === channelTabs
        ? channelTabs.insertBefore(chip, seriesPicker)
        : channelTabs.appendChild(chip);
    chip.classList.add('active');
}

// 系列选择面板内的点击
seriesPicker && seriesPicker.addEventListener('click', function(e) {
    var item = e.target.closest('.video-series-picker-item');
    if (!item) return;
    e.stopPropagation();
    selectSeries(item.dataset.id, item.dataset.name, item.dataset.count);
});

// 点击外部关闭系列面板
document.addEventListener('click', function(e) {
    if (seriesPicker && seriesPicker.classList.contains('open') &&
        !e.target.closest('#channel-tabs')) {
        closeSeriesPicker();
    }
});

// 清除筛选按钮
filterClearBtn && filterClearBtn.addEventListener('click', function() {
    selectedActor = '';
    selectedYear = '';
    currentSortBy = 'index';
    durationFilter = '';
    selectedSeries = null;
    if (sortBy) sortBy.value = 'index';
    if (filterActor) filterActor.value = '';
    if (filterYear) filterYear.value = '';
    var tabs = channelTabs.querySelectorAll('.video-channel-tab[data-duration]');
    tabs.forEach(function(t) { t.classList.toggle('active', t.dataset.duration === ''); });
    renderSeriesChip();
    closeSeriesPicker();
    updateFilterClearBtn();
    loadVideos(1, true);
    scrollPageTop();
});

// 分页按钮点击
paginationEl && paginationEl.addEventListener('click', function(e) {
    var btn = e.target.closest('.video-pagination-btn');
    if (btn && !btn.disabled && btn.dataset.page) {
        var page = parseInt(btn.dataset.page);
        if (page >= 1 && page <= totalPages) {
            loadVideos(page, true);
            scrollPageTop();
        }
    }
});

// 跳页输入框回车
paginationEl && paginationEl.addEventListener('keydown', function(e) {
    if (e.key === 'Enter' && e.target.id === 'pagination-jump-input') {
        var page = parseInt(e.target.value);
        if (page >= 1 && page <= totalPages) {
            loadVideos(page, true);
            scrollPageTop();
        } else {
            e.target.value = currentPage;
        }
    }
});

window.showContextMenu = function(e, path) {
    contextVideoPath = decodeURIComponent(path);
    e.preventDefault();
    contextMenu.style.left = e.clientX + 'px';
    contextMenu.style.top = e.clientY + 'px';
    contextMenu.classList.add('active');
};

document.addEventListener('click', function(e) {
    if (!contextMenu.contains(e.target)) {
        contextMenu.classList.remove('active');
    }
});

function openMetadataEditorFromMenu() {
    contextMenu.classList.remove('active');
    openMetadataEditor(contextVideoPath);
}

function playFromContextMenu() {
    contextMenu.classList.remove('active');
    playVideoWithCheck(contextVideoPath);
}

function toggleVideoFavorite(path, title, thumbnail) {
    var decodedPath = decodeURIComponent(path);
    fetch('/api/favorites/check?type=video&path=' + encodeURIComponent(decodedPath))
    .then(function(r) { return r.json(); })
    .then(function(d) {
        var isFavorite = d.success && d.is_favorite;
        if (isFavorite) {
            return fetch('/api/favorites/remove', {
                method: 'DELETE',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ type: 'video', path: decodedPath })
            });
        } else {
            return fetch('/api/favorites/add', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    type: 'video',
                    path: decodedPath,
                    title: decodeURIComponent(title),
                    thumbnail: decodeURIComponent(thumbnail)
                })
            });
        }
    })
    .then(function(r) { return r.json(); })
    .then(function(d) {
        if (d.success) {
            render();
        }
    })
    .catch(function(e) {
        console.error('收藏操作失败:', e);
    });
}

function openMetadataEditor(path) {
    fetch('/api/video/metadata?path=' + encodeURIComponent(path))
    .then(function(r) { return r.json(); })
    .then(function(d) {
        var meta = d.success && d.metadata ? d.metadata : {};
        document.getElementById('metadata-path').value = path;
        document.getElementById('metadata-title').value = meta.title || '';
        document.getElementById('metadata-description').value = meta.description || '';
        document.getElementById('metadata-year').value = meta.year || '';
        document.getElementById('metadata-director').value = meta.director || '';
        document.getElementById('metadata-actors').value = Array.isArray(meta.actors) ? meta.actors.join(', ') : '';
        document.getElementById('metadata-tags').value = Array.isArray(meta.tags) ? meta.tags.join(', ') : '';
        setRating(meta.rating || 0);
        document.getElementById('form-error').style.display = 'none';
        metadataModal.classList.add('active');
    });
}

function closeMetadataModal() {
    metadataModal.classList.remove('active');
}

function setRating(rating) {
    var stars = document.querySelectorAll('.video-rating-star');
    stars.forEach(function(star, index) {
        star.classList.toggle('active', index < rating);
        star.classList.toggle('inactive', index >= rating);
    });
}

var ratingStars = document.getElementById('rating-stars');
if (ratingStars) {
    ratingStars.addEventListener('click', function(e) {
        var star = e.target.closest('.video-rating-star');
        if (star) {
            var rating = parseInt(star.dataset.rating);
            setRating(rating);
        }
    });
}

function saveMetadata() {
    var path = document.getElementById('metadata-path').value;
    var title = document.getElementById('metadata-title').value.trim();
    var description = document.getElementById('metadata-description').value.trim();
    var year = parseInt(document.getElementById('metadata-year').value) || 0;
    var director = document.getElementById('metadata-director').value.trim();
    var actorsInput = document.getElementById('metadata-actors').value.trim();
    var tagsInput = document.getElementById('metadata-tags').value.trim();
    
    var stars = document.querySelectorAll('.video-rating-star.active');
    var rating = stars.length;

    var actors = actorsInput ? actorsInput.split(',').map(function(a) { return a.trim(); }).filter(function(a) { return a; }) : [];
    var tags = tagsInput ? tagsInput.split(',').map(function(t) { return t.trim(); }).filter(function(t) { return t; }) : [];

    var errorEl = document.getElementById('form-error');
    if (year < 1900 || year > 2099) {
        errorEl.textContent = '年份必须在 1900-2099 之间';
        errorEl.style.display = 'block';
        return;
    }

    fetch('/api/video/metadata', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
            path: path,
            title: title,
            description: description,
            year: year,
            director: director,
            actors: actors,
            tags: tags,
            rating: rating
        })
    })
    .then(function(r) { return r.json(); })
    .then(function(d) {
        if (d.success) {
            videoMetadata[path] = {
                path: path,
                title: title,
                description: description,
                year: year,
                director: director,
                actors: actors,
                tags: tags,
                rating: rating
            };
            render();
            closeMetadataModal();
        } else {
            errorEl.textContent = d.error || '保存失败';
            errorEl.style.display = 'block';
        }
    })
    .catch(function(e) {
        errorEl.textContent = '保存失败: ' + e.message;
        errorEl.style.display = 'block';
    });
}

metadataModal && metadataModal.addEventListener('click', function(e) {
    if (e.target === metadataModal) {
        closeMetadataModal();
    }
});

// 将轮播函数暴露到全局作用域，供 onclick 调用
window.carouselCardClick = carouselCardClick;
window.carouselGoto = carouselGoto;
window.carouselPrev = carouselPrev;
window.carouselNext = carouselNext;

// 把频道条真实高度写入 --vh-h，供 CSS 用 margin-top 负值精确收起自身。
// 不同断点下该条高度不同，避免硬编码像素导致收起不干净或收过头。
function syncHeaderHeightVar() {
    var header = document.querySelector('.video-header');
    if (!header) return;
    var h = header.offsetHeight || 0;
    document.documentElement.style.setProperty('--vh-h', h + 'px');
}
// 把频道条真实高度写入 --vh-h，供 CSS 用 margin-top 负值精确收起自身。
// 不同断点下该条高度不同，避免硬编码像素导致收起不干净或收过头。
function syncHeaderHeightVar() {
    var header = document.querySelector('.video-header');
    if (!header) return;
    var h = header.offsetHeight || 0;
    document.documentElement.style.setProperty('--vh-h', h + 'px');
}
syncHeaderHeightVar();
window.addEventListener('resize', syncHeaderHeightVar);

loadVideos(1, true);
loadTopVideos();
loadFilterOptions();
setInterval(function(){
    if (!document.hidden) {
        loadVideos(currentPage);
    }
}, 30000);

// ===== 转码功能 =====
function transcodeFromContextMenu() {
    contextMenu.classList.remove('active');
    if (typeof window.openTranscodeDialog === 'function') {
        window.openTranscodeDialog([{ path: contextVideoPath, name: contextVideoPath.split('/').pop() }]);
    } else {
        alert('转码模块加载中，请稍候再试');
    }
}

// 动态加载 transcode.js 和 file_selector.js
var s1 = document.createElement('script');
s1.src = '/js/file_selector.js';
document.head.appendChild(s1);
var s = document.createElement('script');
s.src = '/js/transcode.js?v=' + __AV + '';
document.head.appendChild(s);

function openFileSelectorForTranscode() {
    FileSelector.open({
        title: '选择视频文件',
        root: '/videos',
        extensions: ['mp4','mkv','avi','mov','flv','wmv','webm','ts','m4v','rmvb','rm'],
        multiple: true,
        onConfirm: function(files) {
            files.forEach(function(f) {
                var exists = _selectedFilesForTranscode.some(function(item) {
                    return (item.path || item) === f.path;
                });
                if (!exists) {
                    _selectedFilesForTranscode.push(f);
                }
            });
            renderTranscodeFileList();
        }
    });
}

// 转码对话框 HTML（注入到页面）
var transcodeDialogHtml = '\
<div class="transcode-dialog-overlay" id="transcode-dialog" onclick="closeTranscodeDialog(event)" style="display:none;">\
    <div class="transcode-dialog-box">\
        <div class="transcode-dialog-header">\
            <span>视频格式转换</span>\
            <button class="transcode-dialog-close" onclick="closeTranscodeDialog()">&times;</button>\
        </div>\
        <div class="transcode-dialog-body">\
            <div id="transcode-file-list" class="transcode-file-list"></div>\
            <div class="transcode-add-files">\
                <input type="text" id="dlg_add_file_path" placeholder="输入视频路径，多个用逗号分隔" onkeydown="if(event.key===\'Enter\')addTranscodeFile()">\
                <button class="btn btn-sm btn-secondary" onclick="addTranscodeFile()">➕ 添加</button>\
                <button class="btn btn-sm btn-primary" onclick="openFileSelectorForTranscode()">📁 浏览选择</button>\
            </div>\
            <div class="form-row">\
                <div class="form-group">\
                    <label>输出格式</label>\
                    <select id="dlg_output_format">\
                        <option value="mp4">MP4 (H.264)</option>\
                        <option value="mkv">MKV</option>\
                        <option value="webm">WebM</option>\
                        <option value="mov">MOV</option>\
                        <option value="avi">AVI</option>\
                    </select>\
                </div>\
                <div class="form-group">\
                    <label>视频编码</label>\
                    <select id="dlg_video_codec">\
                        <option value="h264">H.264 (通用)</option>\
                        <option value="hevc">H.265 / HEVC</option>\
                        <option value="vp9">VP9</option>\
                        <option value="av1">AV1</option>\
                    </select>\
                </div>\
            </div>\
            <div class="form-row">\
                <div class="form-group">\
                    <label>音频编码</label>\
                    <select id="dlg_audio_codec">\
                        <option value="aac">AAC</option>\
                        <option value="mp3">MP3</option>\
                        <option value="opus">Opus</option>\
                        <option value="copy">原样复制</option>\
                    </select>\
                </div>\
                <div class="form-group">\
                    <label>码率模式</label>\
                    <select id="dlg_bitrate_mode" onchange="updateDlgBitrateUnit()">\
                        <option value="percent">原始码率百分比</option>\
                        <option value="fixed">固定码率</option>\
                    </select>\
                </div>\
            </div>\
            <div class="form-group">\
                <label>码率值 <span id="dlg_bitrate_unit">%</span></label>\
                <input type="number" id="dlg_bitrate_value" value="80" min="10" max="50000">\
            </div>\
            <div class="form-group">\
                <label>输出目录（留空则与源文件同目录）</label>\
                <input type="text" id="dlg_output_dir" placeholder="例如：/converted">\
            </div>\
            <div class="form-group checkbox-group">\
                <label><input type="checkbox" id="dlg_delete_source"> 转换完成后删除源文件</label>\
            </div>\
        </div>\
        <div class="transcode-dialog-footer">\
            <button class="btn btn-secondary" onclick="closeTranscodeDialog()">取消</button>\
            <button class="btn btn-primary" onclick="startTranscode()">开始转换</button>\
        </div>\
    </div>\
</div>';
document.body.insertAdjacentHTML('beforeend', transcodeDialogHtml);

// ===== 批量选择功能 =====
var _batchSelectMode = false;
var _selectedVideos = {};

window.toggleBatchSelect = function() {
    _batchSelectMode = !_batchSelectMode;
    if (!_batchSelectMode) {
        _selectedVideos = {};
    }
    var grid = document.getElementById('video-grid');
    if (grid) {
        grid.classList.toggle('batch-mode', _batchSelectMode);
    }
    var cards = document.querySelectorAll('.video-card');
    cards.forEach(function(card) {
        card.classList.toggle('batch-mode', _batchSelectMode);
    });
    updateBatchUI();
};

window.toggleSelectVideo = function(path) {
    if (_selectedVideos[path]) {
        delete _selectedVideos[path];
    } else {
        _selectedVideos[path] = true;
    }
    var card = document.querySelector('.video-card[data-path="' + encodeURIComponent(path) + '"]');
    if (card) {
        card.classList.toggle('selected', !!_selectedVideos[path]);
    }
    updateBatchUI();
};

function updateBatchUI() {
    var batchBtn = document.getElementById('batch-select-btn');
    var transcodeBtn = document.getElementById('batch-transcode-btn');
    var count = Object.keys(_selectedVideos).length;
    if (batchBtn) {
        batchBtn.textContent = _batchSelectMode ? '取消选择' : '批量选择';
    }
    if (transcodeBtn) {
        if (_batchSelectMode && count > 0) {
            transcodeBtn.style.display = '';
            transcodeBtn.textContent = '批量转码 (' + count + ')';
        } else {
            transcodeBtn.style.display = 'none';
        }
    }
}

window.batchTranscode = function() {
    var paths = Object.keys(_selectedVideos);
    if (paths.length === 0) return;
    var files = paths.map(function(p) {
        return { path: p, name: p.split('/').pop() };
    });
    if (typeof window.openTranscodeDialog === 'function') {
        window.openTranscodeDialog(files);
    } else {
        alert('转码模块加载中，请稍候再试');
    }
};


/* ================= Hero 区（全宽大图） =================
 * 数据源是同一作用域的 carouselVideos / carouselIndex（原 3D 轮播区已视觉隐藏）。
 * 注意：这段必须留在主 IIFE 内部 —— 放到文件末尾会变成全局作用域，
 * 那里访问不到 carouselVideos（实测报 "carouselVideos is not defined"）。
 */
function _vheroFmtDuration(sec) {
    if (!sec) return '';
    var h = Math.floor(sec / 3600), m = Math.floor((sec % 3600) / 60), ss = Math.floor(sec % 60);
    return h > 0 ? (h + ':' + String(m).padStart(2, '0') + ':' + String(ss).padStart(2, '0'))
                 : (String(m).padStart(2, '0') + ':' + String(ss).padStart(2, '0'));
}

function syncHero() {
    var bg = document.getElementById('vhero-bg');
    var titleEl = document.getElementById('vhero-title');
    var metaEl = document.getElementById('vhero-meta');
    var dotsEl = document.getElementById('vhero-dots');
    if (!bg || !carouselVideos.length) return;

    var v = carouselVideos[carouselIndex] || carouselVideos[0];
    var ts = (typeof _videoThumbSources === 'function') ? _videoThumbSources(v) : { first: v.thumb || '' };
    var meta = v.metadata || {};
    var title = (typeof _videoDisplayTitle === 'function') ? _videoDisplayTitle(v, meta) : (v.title || v.path);

    bg.style.backgroundImage = 'url("' + (ts.first || '') + '")';
    if (titleEl) titleEl.textContent = title || '未命名';

    var parts = [];
    var d = _vheroFmtDuration(v.duration);
    if (d) parts.push(d);
    if (v.play_count) parts.push(v.play_count + ' 次播放');
    if (v.size) parts.push(formatSize(v.size));
    if (meta.year) parts.push(meta.year + ' 年');
    if (meta.rating) parts.push('★ ' + meta.rating);
    if (meta.actors) parts.push(String(meta.actors).slice(0, 30));
    if (meta.description) parts.push(String(meta.description).slice(0, 46));
    if (metaEl) metaEl.textContent = parts.join('  ·  ');

    if (dotsEl) {
        dotsEl.innerHTML = carouselVideos.map(function(_, i) {
            return '<i class="' + (i === carouselIndex ? 'on' : '') + '" onclick="carouselGoto(' + i + ')"></i>';
        }).join('');
    }
}

/* onclick 需要全局入口 */
window.vheroPlay = function () {
    if (typeof carouselCardClick === 'function' && carouselVideos.length) {
        carouselCardClick(carouselIndex);
    }
};

})();
