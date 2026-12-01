/* video_mobile_inline.js - 从 video_mobile.html 抽取的内联 JS */
/* 抽取时间: 2026-08-04 */
/* 原内联 JS 行数: 681 行 */
/* 注意：保留全局作用域，因 HTML 中 onclick 等内联事件需访问全局函数 */

try {
(function(){
'use strict';
// ===== 全局函数优先绑定（利用函数声明提升，保证即使后续代码崩溃，HTML onclick 也不会报错）=====
window.performSearch = function() { try { performSearch(); } catch(e) { console.error('[video_m] performSearch:', e); } };
window.goToPlayer = function(p) { try { goToPlayer(p); } catch(e) { console.error('[video_m] goToPlayer:', e); } };
window.mCarouselCardClick = function(i) { try { mCarouselCardClick(i); } catch(e) { console.error('[video_m] mCarouselCardClick:', e); } };
window.mCarouselGoto = function(i) { try { mCarouselGoto(i); } catch(e) { console.error('[video_m] mCarouselGoto:', e); } };
window.mCarouselPrev = function() { try { mCarouselPrev(); } catch(e) { console.error('[video_m] mCarouselPrev:', e); } };
window.mCarouselNext = function() { try { mCarouselNext(); } catch(e) { console.error('[video_m] mCarouselNext:', e); } };
window.mToggleBatchSelect = function() { try { mToggleBatchSelect(); } catch(e) { console.error('[video_m] mToggleBatchSelect:', e); } };
window.mBatchTranscode = function() { try { mBatchTranscode(); } catch(e) { console.error('[video_m] mBatchTranscode:', e); } };
window.render = function() { try { render(); } catch(e) { console.error('[video_m] render:', e); } };
window.prevPage = function() { try { prevPage(); } catch(e) { console.error('[video_m] prevPage:', e); } };
window.nextPage = function() { try { nextPage(); } catch(e) { console.error('[video_m] nextPage:', e); } };
window.gotoPage = function(p) { try { gotoPage(p); } catch(e) { console.error('[video_m] gotoPage:', e); } };
window.openJumpModal = function() { try { openJumpModal(); } catch(e) { console.error('[video_m] openJumpModal:', e); } };
window.closeJumpModal = function() { try { closeJumpModal(); } catch(e) { console.error('[video_m] closeJumpModal:', e); } };
window.confirmJump = function() { try { confirmJump(); } catch(e) { console.error('[video_m] confirmJump:', e); } };
window.toggleFilterPanel = function() { try { toggleFilterPanel(); } catch(e) { console.error('[video_m] toggleFilterPanel:', e); } };
window.closeFilterPanel = function() { try { closeFilterPanel(); } catch(e) { console.error('[video_m] closeFilterPanel:', e); } };
window.onFilterDropdownChange = function(n, v) { try { onFilterDropdownChange(n, v); } catch(e) { console.error('[video_m] onFilterDropdownChange:', e); } };
window.applyFilters = function() { try { applyFilters(); } catch(e) { console.error('[video_m] applyFilters:', e); } };
window.clearFilters = function() { try { clearFilters(); } catch(e) { console.error('[video_m] clearFilters:', e); } };
window.formatSize = function(b) { try { return formatSize(b); } catch(e) { console.error('[video_m] formatSize:', e); return ''; } };
window.mToggleSelectVideo = function(p) { try { mToggleSelectVideo(p); } catch(e) { console.error('[video_m] mToggleSelectVideo:', e); } };
window.setActiveTag = function(t) { try { setActiveTag(t); } catch(e) { console.error('[video_m] setActiveTag:', e); } };
window.rotateTags = function() { try { rotateTags(); } catch(e) { console.error('[video_m] rotateTags:', e); } };
window.openTagEditModal = function(p) { try { openTagEditModal(p); } catch(e) { console.error('[video_m] openTagEditModal:', e); } };
window.closeTagEditModal = function(e) { try { closeTagEditModal(e); } catch(err) { console.error('[video_m] closeTagEditModal:', err); } };
window.addTagToInput = function(t) { try { addTagToInput(t); } catch(e) { console.error('[video_m] addTagToInput:', e); } };
window.removeTagFromEdit = function(t) { try { removeTagFromEdit(t); } catch(e) { console.error('[video_m] removeTagFromEdit:', e); } };
window.saveVideoTags = function() { try { saveVideoTags(); } catch(e) { console.error('[video_m] saveVideoTags:', e); } };

var debugStatus = document.getElementById('debug-status');
function showDebug(msg) {
    console.log('[DEBUG]', msg);
    if (debugStatus) {
        debugStatus.style.display = 'block';
        debugStatus.textContent = '调试: ' + msg;
        // 持久显示，不再自动隐藏
    }
}
showDebug('JS启动');
var videoGrid = document.getElementById('video-grid');
showDebug('videoGrid=' + (videoGrid ? 'ok' : 'null'));
var searchInput = document.getElementById('video-search');
var channelTabs = document.getElementById('channel-tabs');
var loadingEl = document.getElementById('loading-indicator');
var loadEndEl = document.getElementById('load-end');
var mCurrentPageVideos = [];
var currentPage = 1;
var totalPages = 1;
var pageSize = 50;
var isLoading = false;
var currentTag = '';
var mSearchKeyword = '';  // 当前搜索关键词，用于实时搜索防抖

var mCarouselVideos = [];
var mCarouselIndex = 0;
var mCarouselTimer = null;

// 视频列表刷新节流：页面加载冷启动首次立即执行；短时间内重复触发合并为最后一次。
// 原 30 秒窗口会让主动搜索长时间排队（表现为"搜索无效/很慢"），改为 300ms 输入防抖。
var mRefreshThrottleMs = 300;
var mFirstLoadDone = false;
var mLastLoadTime = 0;
var mPendingLoad = null;
var mThrottleTimer = null;

// 筛选状态
var mFilterOptions = { tags: [], actors: [], years: [] };
var mActiveFilters = {
    sort_by: 'index',
    sort_order: 'desc',
    tags: [],
    actor: '',
    year: ''
};
// 排序字段对应默认方向
var mSortOrders = { index: 'desc', size: 'desc', title: 'asc', rating: 'desc', year: 'desc' };

// ===== 列表状态持久化（页码 / 搜索 / 筛选 / 滚动位置）=====
// 从 /video 点进播放页再返回时，移动浏览器常常不复用 bfcache，页面会重新初始化，
// 之前的表现是被打回第一页。这里把状态同时放进 URL 与 sessionStorage：
//   · URL 承载「第几页 + 搜索词 + 筛选」，返回/刷新/分享都能落回同一屏；
//   · sessionStorage 只补一个滚动位置，渲染完再滚回去。
var VM_SCROLL_KEY = 'vm:scroll';

function _vmStateHref() {
    return location.pathname + location.search;
}

// 滚动容器不一定在 window 上：老浏览器里 body 的 overflow-x:hidden 会把 body 变成
// 滚动容器，此时 window.scrollY 恒为 0、window.scrollTo 无效 ⇒ 必须三路兜底。
function _vmScrollTop() {
    return window.scrollY || window.pageYOffset ||
           document.documentElement.scrollTop || document.body.scrollTop || 0;
}

function _vmScrollTo(y) {
    try { window.scrollTo(0, y); } catch (e) {}
    try { document.documentElement.scrollTop = y; } catch (e) {}
    try { document.body.scrollTop = y; } catch (e) {}
}

function _vmReadUrlState() {
    var sp = new URLSearchParams(location.search);
    var page = parseInt(sp.get('page'), 10);
    if (page > 0) currentPage = page;
    var kw = sp.get('keyword');
    if (kw) mSearchKeyword = kw;
    var sortBy = sp.get('sort_by');
    if (sortBy && mSortOrders[sortBy]) {
        mActiveFilters.sort_by = sortBy;
        var order = sp.get('sort_order');
        mActiveFilters.sort_order = (order === 'asc' || order === 'desc') ? order : mSortOrders[sortBy];
    }
    var tags = sp.get('tag');
    if (tags) mActiveFilters.tags = tags.split(',').filter(Boolean);
    var actor = sp.get('actor');
    if (actor) mActiveFilters.actor = actor;
    var year = sp.get('year');
    if (year) mActiveFilters.year = year;
    currentTag = mActiveFilters.tags.length === 1 ? mActiveFilters.tags[0] : '';
    if (mSearchKeyword && searchInput) searchInput.value = mSearchKeyword;
    updateFilterBtnActive();
}

function _vmSyncUrl(page) {
    // 保留非状态类参数（如 device=mobile），只重写我们管理的这几个
    var q = new URLSearchParams(location.search);
    ['keyword', 'sort_by', 'sort_order', 'tag', 'actor', 'year', 'page'].forEach(function(k) { q.delete(k); });
    if (mSearchKeyword) q.set('keyword', mSearchKeyword);
    if (mActiveFilters.sort_by !== 'index') {
        q.set('sort_by', mActiveFilters.sort_by);
        if (mActiveFilters.sort_order !== (mSortOrders[mActiveFilters.sort_by] || 'desc')) {
            q.set('sort_order', mActiveFilters.sort_order);
        }
    }
    if (mActiveFilters.tags.length) q.set('tag', mActiveFilters.tags.join(','));
    if (mActiveFilters.actor) q.set('actor', mActiveFilters.actor);
    if (mActiveFilters.year) q.set('year', mActiveFilters.year);
    if (page > 1) q.set('page', String(page));
    var qs = q.toString();
    try {
        history.replaceState(history.state, '', location.pathname + (qs ? '?' + qs : ''));
    } catch (e) {}
}

function _vmRememberScroll() {
    try {
        sessionStorage.setItem(VM_SCROLL_KEY, JSON.stringify({
            href: _vmStateHref(),
            y: _vmScrollTop()
        }));
    } catch (e) {}
}

function _vmRestoreScroll() {
    var raw = null;
    try { raw = sessionStorage.getItem(VM_SCROLL_KEY); } catch (e) { return; }
    if (!raw) return;
    try { sessionStorage.removeItem(VM_SCROLL_KEY); } catch (e) {}
    var saved = null;
    try { saved = JSON.parse(raw); } catch (e) { return; }
    if (!saved || saved.href !== _vmStateHref() || !saved.y) return;
    // 卡片是分块渲染 + 缩略图懒加载，刚渲染完文档高度可能还不达标。
    // 连续几次尝试，直到真的滚到位（否则会被夹到更小的位置）。
    var tries = 0;
    (function attempt() {
        _vmScrollTo(saved.y);
        if (Math.abs(_vmScrollTop() - saved.y) > 4 && ++tries < 6) {
            setTimeout(attempt, 80);
        }
    })();
}

function loadTopVideos() {
    console.log('[DEBUG] 加载热门视频');
    fetch('/api/video/top_videos?limit=5')
    .then(function(r) { return r.json(); })
    .then(function(d) {
        console.log('[DEBUG] 热门视频返回:', d.success, d.videos ? d.videos.length : 0);
        var section = document.getElementById('m-carousel-section');
        if (d.success && d.videos && d.videos.length > 0) {
            mCarouselVideos = d.videos;
            mCarouselIndex = 0;
            mRenderCarousel();
            section.style.display = '';
            mStartCarouselTimer();
        } else {
            section.style.display = 'none';
        }
    })
    .catch(function(err) { console.error('[DEBUG] 热门视频加载失败:', err); });
}

function mRenderCarousel() {
    var stage = document.getElementById('m-carousel-stage');
    var indicators = document.getElementById('m-carousel-indicators');
    var n = mCarouselVideos.length;
    if (n === 0) return;

    stage.innerHTML = mCarouselVideos.map(function(v, i) {
        var pos = mGetCarouselPosition(i, mCarouselIndex, n);
        var _ts = _mVideoThumbSources(v);
        var thumb = _ts.first;
        var thumbAttrs = ' data-local="' + _mEsc(_ts.local) + '" data-remote="' + _mEsc(_ts.remote) + '"';
        var duration = '';
        if (v.duration) {
            var h = Math.floor(v.duration / 3600);
            var m = Math.floor((v.duration % 3600) / 60);
            var s = Math.floor(v.duration % 60);
            duration = h > 0 ? h + ':' + String(m).padStart(2, '0') + ':' + String(s).padStart(2, '0') : String(m).padStart(2, '0') + ':' + String(s).padStart(2, '0');
        }
        var displayTitle = _mVideoDisplayTitle(v);
        var playCount = v.play_count || 0;

        return '<div class="m-carousel-card ' + pos + '" data-index="' + i + '" onclick="mCarouselCardClick(' + i + ')">' +
            '<div class="m-carousel-thumb">' +
                '<img src="' + _mEsc(thumb) + '"' + thumbAttrs + ' alt="" loading="lazy" onerror="_mVideoThumbFallback(this)">' +
                '<div class="m-carousel-overlay">' +
                    (duration ? '<div class="m-carousel-duration"><svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polygon points="5 3 19 12 5 21 5 3"/></svg> ' + duration + '</div>' : '') +
                    '<div class="m-carousel-title-text" title="' + _mEsc(displayTitle) + '">' + _mEsc(displayTitle) + '</div>' +
                    '<div class="m-carousel-stats">' +
                        '<div class="m-carousel-stat"><svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polygon points="5 3 19 12 5 21 5 3"/></svg>' + playCount + '</div>' +
                    '</div>' +
                '</div>' +
            '</div>' +
        '</div>';
    }).join('');

    indicators.innerHTML = mCarouselVideos.map(function(v, i) {
        return '<div class="m-carousel-indicator' + (i === mCarouselIndex ? ' active' : '') + '" onclick="mCarouselGoto(' + i + ')"></div>';
    }).join('');
}

function mGetCarouselPosition(i, center, n) {
    if (i === center) return 'focus';
    var diff = i - center;
    if (diff > n / 2) diff -= n;
    if (diff < -n / 2) diff += n;
    if (diff === -1) return 'left-1';
    if (diff === 1) return 'right-1';
    if (diff === -2) return 'left-2';
    if (diff === 2) return 'right-2';
    return 'hidden';
}

function mCarouselCardClick(i) {
    if (i === mCarouselIndex) {
        goToPlayer(encodeURIComponent(mCarouselVideos[i].path));
    } else {
        mCarouselGoto(i);
    }
}

function mCarouselGoto(i) {
    mCarouselIndex = i;
    mRenderCarousel();
    mResetCarouselTimer();
}

function mCarouselPrev() {
    mCarouselIndex = (mCarouselIndex - 1 + mCarouselVideos.length) % mCarouselVideos.length;
    mRenderCarousel();
    mResetCarouselTimer();
}

function mCarouselNext() {
    mCarouselIndex = (mCarouselIndex + 1) % mCarouselVideos.length;
    mRenderCarousel();
    mResetCarouselTimer();
}

function mStartCarouselTimer() {
    if (mCarouselTimer) clearInterval(mCarouselTimer);
    mCarouselTimer = setInterval(function() {
        mCarouselIndex = (mCarouselIndex + 1) % mCarouselVideos.length;
        mRenderCarousel();
    }, 5000);
}

function mResetCarouselTimer() {
    if (mCarouselTimer) clearInterval(mCarouselTimer);
    mStartCarouselTimer();
}

function setLoading(show) {
    isLoading = show;
    if (loadingEl) loadingEl.style.display = show ? 'flex' : 'none';
}

function setLoadEnd(show) {
    if (loadEndEl) loadEndEl.style.display = show ? 'block' : 'none';
}

function loadVideos(page, onDone, skipThrottle) {
    page = page || 1;
    var now = Date.now();
    if (!mFirstLoadDone) {
        mFirstLoadDone = true;
    } else if (!skipThrottle && (now - mLastLoadTime < mRefreshThrottleMs)) {
        // 30秒窗口内：合并尾触发，仅记录最新页与回调，窗口结束后执行一次
        // 仅对搜索/筛选类刷新走节流；翻页/转跳（skipThrottle=true）必须立即响应
        mPendingLoad = { page: page, onDone: onDone };
        if (!mThrottleTimer) {
            mThrottleTimer = setTimeout(function() {
                mThrottleTimer = null;
                var p = mPendingLoad;
                mPendingLoad = null;
                if (p) {
                    mLastLoadTime = Date.now();
                    loadVideos(p.page, p.onDone, true);
                }
            }, mRefreshThrottleMs - (now - mLastLoadTime));
        }
        return;
    }
    if (isLoading) {
        // 正在加载中，记录为待处理搜索，加载完成后自动执行
        mPendingLoad = { page: page, onDone: onDone };
        return;
    }
    mLastLoadTime = now;
    setLoading(true);
    setLoadEnd(false);
    var kw = mSearchKeyword;
    var params = new URLSearchParams();
    if (kw) params.set('keyword', kw);
    params.set('sort_by', mActiveFilters.sort_by);
    params.set('sort_order', mActiveFilters.sort_order);
    params.set('page', page);
    params.set('per_page', pageSize);
    if (mActiveFilters.tags.length) params.set('tag', mActiveFilters.tags.join(','));
    if (mActiveFilters.actor) params.set('actor', mActiveFilters.actor);
    if (mActiveFilters.year) params.set('year', mActiveFilters.year);
    var apiUrl = '/api/video/list?' + params.toString();
    console.log('[DEBUG] 请求视频列表:', apiUrl);
    showDebug('请求API: ' + apiUrl.substring(0, 60));
    fetch(apiUrl)
    .then(function(r) {
        console.log('[DEBUG] API响应状态:', r.status);
        if (!r.ok) throw new Error('HTTP ' + r.status);
        return r.json();
    })
    .then(function(d) {
        var videos = Array.isArray(d.videos) ? d.videos : [];
        console.log('[DEBUG] API返回视频数:', videos.length, '总页数:', d.total_pages);
        showDebug('视频数: ' + videos.length + '/总页: ' + (d.total_pages || 1));
        mCurrentPageVideos = videos;
        currentPage = d.page || page;
        totalPages = d.total_pages || 1;
        render();
        _vmSyncUrl(currentPage);
        setLoading(false);
        updatePagination();
        if (onDone) onDone();
        // 执行待处理搜索
        var p = mPendingLoad;
        mPendingLoad = null;
        if (p) { loadVideos(p.page, p.onDone, true); }
    })
    .catch(function(err) {
        console.error('加载视频失败:', err);
        showDebug('API错误: ' + err.message);
        mCurrentPageVideos = [];
        render();
        setLoading(false);
        updatePagination();
        if (onDone) onDone();
        // 执行待处理搜索
        var p = mPendingLoad;
        mPendingLoad = null;
        if (p) { loadVideos(p.page, p.onDone, true); }
    });
}

function updatePagination() {
    var pagi = document.getElementById('m-pagination');
    if (!pagi) return;
    if (totalPages <= 1) {
        pagi.style.display = 'none';
        return;
    }
    pagi.style.display = 'flex';
    document.getElementById('m-page-num').textContent = currentPage;
    document.getElementById('m-total-pages').textContent = totalPages;
    document.getElementById('m-prev-page').disabled = isLoading || currentPage <= 1;
    document.getElementById('m-next-page').disabled = isLoading || currentPage >= totalPages;
}

function prevPage() {
    if (isLoading || currentPage <= 1) return;
    loadVideos(currentPage - 1, scrollToGridTop, true);
}

function nextPage() {
    if (isLoading || currentPage >= totalPages) return;
    loadVideos(currentPage + 1, scrollToGridTop, true);
}

function gotoPage(page) {
    page = parseInt(page, 10);
    if (isNaN(page) || page < 1 || page > totalPages || page === currentPage) return;
    loadVideos(page, scrollToGridTop, true);
}

// 回到页面最顶部（翻页后回顶，避免停在列表位置）
function scrollToGridTop() {
    var before = _vmScrollTop();
    try {
        window.scrollTo({ top: 0, behavior: 'smooth' });
    } catch (e) {
        _vmScrollTo(0);
    }
    // window 不可滚（老浏览器 body 为滚动容器）时 smooth 不生效：位置没动就瞬时归零
    if (before > 0) {
        setTimeout(function() {
            if (_vmScrollTop() >= before - 4) _vmScrollTo(0);
        }, 320);
    }
}

function openJumpModal() {
    var modal = document.getElementById('m-jump-modal');
    var input = document.getElementById('m-jump-input');
    input.value = currentPage;
    input.max = totalPages;
    modal.classList.add('show');
    setTimeout(function() { input.focus(); input.select(); }, 50);
}

function closeJumpModal() {
    document.getElementById('m-jump-modal').classList.remove('show');
}

function confirmJump() {
    var val = parseInt(document.getElementById('m-jump-input').value, 10);
    if (isNaN(val) || val < 1 || val > totalPages) {
        alert('请输入 1 到 ' + totalPages + ' 之间的页码');
        return;
    }
    closeJumpModal();
    gotoPage(val);
}

function render() {
    console.log('[DEBUG] render() 被调用, 视频数:', mCurrentPageVideos.length);
    var testEl = document.getElementById('test-visibility');
    if (testEl) testEl.textContent = 'render() 被调用, 视频数: ' + mCurrentPageVideos.length;
    var filtered = mCurrentPageVideos;

    if (!filtered.length) {
        videoGrid.innerHTML = '<div class="m-empty"><div class="m-empty-icon"><img src="/icons/ic_video.svg" alt="" class="icon-xl"></div><div class="m-empty-text">暂无视频</div></div>';
        showDebug('暂无视频 (empty)');
        if (testEl) testEl.style.background = '#ffff00';
        return;
    }

    // 分块渲染优化：避免一次性插入大量 DOM 导致翻到靠后页时卡顿
    // 先构建全部卡片 HTML 字符串数组，再每帧渲染 10 个
    var cardHtmlArray = filtered.map(_renderMobileCardHtml);

    // 清空容器，取消上一次未完成的渲染任务（快速翻页场景）
    videoGrid.innerHTML = '';
    if (videoGrid._renderToken) {
        videoGrid._renderToken.cancelled = true;
    }
    var token = { cancelled: false };
    videoGrid._renderToken = token;

    _renderChunkedMobile(cardHtmlArray, 0, token, testEl);
}

// 分块大小：每帧渲染 10 个卡片
var M_RENDER_CHUNK_SIZE = 10;

function _renderChunkedMobile(cardHtmlArray, startIndex, token, testEl) {
    if (token.cancelled) return;
    var endIndex = Math.min(startIndex + M_RENDER_CHUNK_SIZE, cardHtmlArray.length);
    var fragment = document.createDocumentFragment();

    for (var i = startIndex; i < endIndex; i++) {
        var tmp = document.createElement('div');
        tmp.innerHTML = cardHtmlArray[i];
        while (tmp.firstChild) {
            fragment.appendChild(tmp.firstChild);
        }
    }

    videoGrid.appendChild(fragment);

    if (endIndex < cardHtmlArray.length) {
        requestAnimationFrame(function() {
            _renderChunkedMobile(cardHtmlArray, endIndex, token, testEl);
        });
    } else {
        // 渲染完成，清理 token 并输出调试信息
        if (videoGrid._renderToken === token) {
            videoGrid._renderToken = null;
        }
        showDebug('渲染完成, grid子元素数: ' + videoGrid.children.length + ', 高度: ' + videoGrid.offsetHeight + 'px');
        if (testEl) { testEl.style.background = '#00ff00'; testEl.textContent = '✅ 渲染完成: ' + videoGrid.children.length + ' 个卡片'; }
        // 卡片铺满后才有足够高度，此刻恢复"从播放页返回前"的滚动位置
        _vmRestoreScroll();
    }
}

// ===== 卡片标题 / 缩略图统一规则（与 PC 端一致）=====
function _mEsc(s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) {
        return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
    });
}
function _mVideoDisplayTitle(v, meta) {
    var t = ((v && v.title) || (meta && meta.title) || '').trim();
    if (t === '未知') t = '';
    if (t) return t;
    var n = (v && v.name) || '';
    return n.replace(/\.[^.]+$/, '') || n;
}
function _mVideoThumbSources(v) {
    var isDefault = function(u) { return !u || u.indexOf('default_video') >= 0; };
    var local = (v && v.thumbnail) || '';
    var remote = (v && v.poster) || '';
    var first = !isDefault(local) ? local : (!isDefault(remote) ? remote : '/static/default_video.jpg');
    return { first: first, local: isDefault(local) ? '' : local, remote: remote };
}
window._mVideoThumbFallback = function (img) {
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
    img.onerror = null;
};

// 卡片 HTML 构建（纯函数，便于分块调用）
function _renderMobileCardHtml(v) {
    var _ts = _mVideoThumbSources(v);
    var thumb = _ts.first;
    var thumbAttrs = ' data-local="' + _mEsc(_ts.local) + '" data-remote="' + _mEsc(_ts.remote) + '"';
    var duration = '';
    if (v.duration) {
        var h = Math.floor(v.duration / 3600);
        var m = Math.floor((v.duration % 3600) / 60);
        var s = Math.floor(v.duration % 60);
        duration = h > 0 ? h + ':' + String(m).padStart(2,'0') + ':' + String(s).padStart(2,'0') : String(m).padStart(2,'0') + ':' + String(s).padStart(2,'0');
    }
    var hasSub = v.subtitle_available;
    var safeName = (v.name || '').replace(/'/g, "\\'").replace(/"/g, '&quot;');

    var progressHtml = '';
    var wp = v.watch_progress || 0;
    var wd = v.watch_duration || 0;
    if (wp > 0 && wd > 0 && wp < wd * 0.95) {
        var pct = Math.min(100, Math.round(wp / wd * 100));
        var pm = Math.floor(wp / 60);
        var ps = Math.floor(wp % 60);
        progressHtml = '<div class="m-progress-bar"><div class="m-progress-fill" style="width:' + pct + '%"></div></div>' +
                       '<div class="m-progress-time">' + String(pm).padStart(2,'0') + ':' + String(ps).padStart(2,'0') + '</div>';
    }

    var playCount = v.play_count || 0;
    // 标题显示逻辑：数据库（刮削）标题优先；「未知」/空回退文件名（去扩展名）
    var displayTitle = _mVideoDisplayTitle(v);
    var year = v.year || '';
    var rating = v.rating || 0;
    var tags = Array.isArray(v.tags) ? v.tags.slice(0, 2) : [];
    var actorsStr = v.actors || '';
    var actors = actorsStr ? actorsStr.split(/[,，、]/).slice(0, 2) : [];

    var isSelected = mSelectedVideos[v.path] ? ' selected' : '';
    var batchClass = mBatchMode ? ' batch-mode' : '';
    var cardClick = mBatchMode
        ? 'mToggleSelectVideo(\'' + encodeURIComponent(v.path) + '\')'
        : 'goToPlayer(\'' + encodeURIComponent(v.path) + '\')';

    return '<div class="m-card' + isSelected + batchClass + '" data-path="' + encodeURIComponent(v.path) + '" onclick="' + cardClick + '">' +
        '<div class="m-thumb">' +
            (mBatchMode ? '<div class="m-check' + (isSelected ? ' on' : '') + '"><img src="/icons/ic_check.svg" alt="" class="icon-sm"></div>' : '') +
            '<img src="' + _mEsc(thumb) + '"' + thumbAttrs + ' alt="" loading="lazy" onerror="_mVideoThumbFallback(this)">' +
            (hasSub ? '<div class="m-sub"><svg xmlns="http://www.w3.org/2000/svg" width="10" height="10" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M7 21h10"/><path d="M12 17c-2-3-4.5-3-6.5 0-1.5 2.5 0 4.5 2.5 4.5H16c2.5 0 4-2 2.5-4.5-2-3-4.5-3-6.5 0"/></svg> CC</div>' : '') +
            (duration ? '<div class="m-dur"><svg xmlns="http://www.w3.org/2000/svg" width="10" height="10" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polygon points="5 3 19 12 5 21 5 3"/></svg> ' + duration + '</div>' : '') +
            progressHtml +
            (actors.length ? '<div class="m-actors-overlay"><span class="m-actors-text">' + actors.join(' ') + '</span></div>' : '') +
        '</div>' +
        '<div class="m-info">' +
            '<div class="m-title">' + _mEsc(displayTitle) + '</div>' +
            '<div class="m-meta-row">' +
                (year ? '<div class="m-meta-item"><svg xmlns="http://www.w3.org/2000/svg" width="10" height="10" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="4" width="18" height="18" rx="2" ry="2"/><line x1="16" y1="2" x2="16" y2="6"/><line x1="8" y1="2" x2="8" y2="6"/><line x1="3" y1="10" x2="21" y2="10"/></svg><span class="meta-value">' + year + '</span></div>' : '') +
                (rating ? '<div class="m-meta-item"><svg xmlns="http://www.w3.org/2000/svg" width="10" height="10" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polygon points="12 2 15.09 8.26 22 9.27 17 14.14 18.18 21.02 12 17.77 5.82 21.02 7 14.14 2 9.27 8.91 8.26 12 2"/></svg><span class="meta-value">' + rating + '★</span></div>' : '') +
                (actors.length ? '<div class="m-meta-item"><svg xmlns="http://www.w3.org/2000/svg" width="10" height="10" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2"/><circle cx="9" cy="7" r="4"/><path d="M20 8v6"/><path d="M23 11h-6"/></svg><span class="meta-value">' + actors.join(', ') + '</span></div>' : '') +
            '</div>' +
            '<div class="m-tags">' +
                tags.map(function(t) { return '<span class="m-card-tag">' + t + '</span>'; }).join('') +
            '</div>' +
            '<div class="m-stats">' +
                '<div class="m-stat"><svg xmlns="http://www.w3.org/2000/svg" width="10" height="10" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polygon points="5 3 19 12 5 21 5 3"/></svg>' + playCount + '</div>' +
                '<div class="m-stat"><svg xmlns="http://www.w3.org/2000/svg" width="10" height="10" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="3" width="18" height="18" rx="2" ry="2"/><circle cx="8.5" cy="8.5" r="1.5"/><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/></svg>' + formatSize(v.size) + '</div>' +
            '</div>' +
        '</div>' +
    '</div>';
}

function formatSize(b) {
    if (!b) return '未知';
    if (b < 1048576) return (b/1024).toFixed(0) + 'KB';
    if (b < 1073741824) return (b/1048576).toFixed(1) + 'MB';
    return (b/1073741824).toFixed(2) + 'GB';
}

function performSearch() {
    var kw = (searchInput && searchInput.value || '').trim();
    // 关键词未变且非加载中时跳过（仅防重复提交，不阻止用户再次搜索相同关键词）
    if (kw === mSearchKeyword && isLoading) {
        return;
    }
    currentPage = 1;
    mCurrentPageVideos = [];
    mSearchKeyword = kw;
    // 清空待处理搜索，避免旧的关键词影响新搜索
    mPendingLoad = null;
    loadVideos(1, scrollToGridTop, true);
}

function goToPlayer(path) {
    // path 为已编码路径；点击播放前检查物理文件，缺失时由用户确认后清理元数据
    var raw = path;
    try { raw = decodeURIComponent(path); } catch (e) { raw = path; }
    PcloudUtils.handleMissingSource({
        kind: 'video',
        path: raw,
        proceed: function() {
            _vmRememberScroll();
            location.href = '/player?video=' + path + '&device=mobile';
        },
        refresh: function() { loadVideos(currentPage, null, true); }
    });
}

// ===== 批量选择功能 =====
var mBatchMode = false;
var mSelectedVideos = {};

function mToggleBatchSelect() {
    mBatchMode = !mBatchMode;
    if (!mBatchMode) { mSelectedVideos = {}; }
    document.getElementById('m-batch-bar').style.display = mBatchMode ? 'flex' : 'none';
    document.getElementById('m-batch-btn').innerHTML = mBatchMode ? '<img src="/icons/ic_close.svg" alt="" class="icon-sm"> 取消选择' : '<img src="/icons/ic_check.svg" alt="" class="icon-sm"> 批量选择';
    render();
}

function mToggleSelectVideo(path) {
    path = decodeURIComponent(path);
    if (mSelectedVideos[path]) {
        delete mSelectedVideos[path];
    } else {
        mSelectedVideos[path] = true;
    }
    var count = Object.keys(mSelectedVideos).length;
    document.getElementById('m-batch-count').textContent = '已选 ' + count + ' 个';
    render();
}

function mBatchTranscode() {
    var paths = Object.keys(mSelectedVideos);
    if (paths.length === 0) {
        alert('请先选择视频');
        return;
    }
    // 跳转到 PC 端设置页面带参数，或直接提交
    if (!confirm('确认将选中的 ' + paths.length + ' 个视频提交转码？')) return;

    fetch('/api/transcode/jobs', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ paths: paths })
    })
    .then(function(r) { return r.json(); })
    .then(function(data) {
        if (data.success) {
            alert('已提交 ' + data.created + ' 个转码任务');
            mToggleBatchSelect();
        } else {
            alert('提交失败: ' + (data.error || '未知错误'));
        }
    })
    .catch(function(e) { alert('提交失败: ' + e.message); });
}

function setActiveTag(tag) {
    currentTag = tag;
    // 标签作为筛选取代客户端过滤，同步到 mActiveFilters.tags
    mActiveFilters.tags = tag ? [tag] : [];
    // 同步筛选面板里的标签勾选状态
    document.querySelectorAll('#filter-tags-list .m-filter-tag').forEach(function(el) {
        var v = el.getAttribute('data-tag');
        el.classList.toggle('on', mActiveFilters.tags.indexOf(v) !== -1);
    });
    updateFilterBtnActive();
    channelTabs.querySelectorAll('.m-tag').forEach(function(t) {
        t.classList.toggle('active', t.dataset.tag === tag && !t.classList.contains('m-tag-more'));
    });
    currentPage = 1;
    loadVideos(1, scrollToGridTop, true);
}

searchInput.addEventListener('keydown', function(e) { if (e.key === 'Enter') performSearch(); });
// 实时模糊搜索：输入即搜，防抖300ms
var mSearchTimer = null;
searchInput.addEventListener('input', function() {
    if (mSearchTimer) clearTimeout(mSearchTimer);
    mSearchTimer = setTimeout(function() {
        mSearchTimer = null;
        performSearch();
    }, 300);
});
// 移动端键盘搜索按钮触发
searchInput.addEventListener('search', function() {
    performSearch();
});
channelTabs.addEventListener('click', function(e) {
    var tab = e.target.closest('.m-tag');
    if (tab && !tab.classList.contains('m-tag-more')) setActiveTag(tab.dataset.tag);
});

// ===== 筛选面板 =====
function loadFilterOptions() {
    console.log('[DEBUG] loadFilterOptions');
    fetch('/api/video/filter_options')
    .then(function(r) { return r.json(); })
    .then(function(d) {
        console.log('[DEBUG] 筛选选项返回:', d.success);
        if (!d.success) return;
        mFilterOptions.tags = Array.isArray(d.tags) ? d.tags : [];
        mFilterOptions.actors = Array.isArray(d.actors) ? d.actors : [];
        mFilterOptions.years = Array.isArray(d.years) ? d.years : [];
        renderFilterOptions();
    })
    .catch(function(err) { console.error('[DEBUG] 筛选选项加载失败:', err); });
}

function renderFilterOptions() {
    var tagsBox = document.getElementById('filter-tags-list');
    tagsBox.innerHTML = mFilterOptions.tags.map(function(t) {
        var on = mActiveFilters.tags.indexOf(t) !== -1 ? ' on' : '';
        return '<label class="m-filter-tag' + on + '" data-tag="' + t + '">' +
            '<input type="checkbox" value="' + t + '" ' + (on ? 'checked' : '') + '>' + t +
            '</label>';
    }).join('');

    var actorSel = document.getElementById('filter-actor');
    var actorHtml = '<option value="">全部</option>';
    mFilterOptions.actors.forEach(function(a) {
        actorHtml += '<option value="' + a + '"' + (mActiveFilters.actor === a ? ' selected' : '') + '>' + a + '</option>';
    });
    actorSel.innerHTML = actorHtml;

    var yearSel = document.getElementById('filter-year');
    var yearHtml = '<option value="">全部</option>';
    mFilterOptions.years.forEach(function(y) {
        yearHtml += '<option value="' + y + '"' + (mActiveFilters.year === String(y) ? ' selected' : '') + '>' + y + '</option>';
    });
    yearSel.innerHTML = yearHtml;

    document.getElementById('filter-sort').value = mActiveFilters.sort_by;
}

function toggleFilterPanel() {
    var panel = document.getElementById('m-filter-panel');
    var backdrop = document.getElementById('m-filter-backdrop');
    var show = !panel.classList.contains('show');
    panel.classList.toggle('show', show);
    backdrop.classList.toggle('show', show);
}

function closeFilterPanel() {
    document.getElementById('m-filter-panel').classList.remove('show');
    document.getElementById('m-filter-backdrop').classList.remove('show');
}

function onFilterDropdownChange() {
    var sortBy = document.getElementById('filter-sort').value;
    mActiveFilters.sort_by = sortBy;
    mActiveFilters.sort_order = mSortOrders[sortBy] || 'desc';
    mActiveFilters.actor = document.getElementById('filter-actor').value;
    mActiveFilters.year = document.getElementById('filter-year').value;
    // 下拉框变更立即应用，不影响已选标签
    currentPage = 1;
    loadVideos(1, scrollToGridTop, true);
    updateFilterBtnActive();
}

function applyFilters() {
    // 收集标签多选
    var selected = [];
    document.querySelectorAll('#filter-tags-list .m-filter-tag.on').forEach(function(el) {
        selected.push(el.getAttribute('data-tag'));
    });
    mActiveFilters.tags = selected;
    mActiveFilters.actor = document.getElementById('filter-actor').value;
    mActiveFilters.year = document.getElementById('filter-year').value;
    var sortBy = document.getElementById('filter-sort').value;
    mActiveFilters.sort_by = sortBy;
    mActiveFilters.sort_order = mSortOrders[sortBy] || 'desc';
    // 同步顶部标签栏：仅当选中单个标签时高亮对应标签
    currentTag = selected.length === 1 ? selected[0] : '';
    channelTabs.querySelectorAll('.m-tag').forEach(function(t) {
        t.classList.toggle('active', t.dataset.tag === currentTag && !t.classList.contains('m-tag-more'));
    });
    closeFilterPanel();
    currentPage = 1;
    loadVideos(1, scrollToGridTop, true);
    updateFilterBtnActive();
}

function clearFilters() {
    mActiveFilters = { sort_by: 'index', sort_order: 'desc', tags: [], actor: '', year: '' };
    currentTag = '';
    renderFilterOptions();
    document.getElementById('filter-sort').value = 'index';
    document.getElementById('filter-actor').value = '';
    document.getElementById('filter-year').value = '';
    channelTabs.querySelectorAll('.m-tag').forEach(function(t) {
        t.classList.toggle('active', t.dataset.tag === '' && !t.classList.contains('m-tag-more'));
    });
    currentPage = 1;
    loadVideos(1, scrollToGridTop, true);
    updateFilterBtnActive();
}

function updateFilterBtnActive() {
    var btn = document.getElementById('m-filter-btn');
    if (!btn) return;
    var has = mActiveFilters.tags.length || mActiveFilters.actor || mActiveFilters.year || mActiveFilters.sort_by !== 'index';
    btn.classList.toggle('active', !!has);
}

// 标签多选点击切换
document.getElementById('filter-tags-list').addEventListener('click', function(e) {
    var label = e.target.closest('.m-filter-tag');
    if (!label) return;
    e.preventDefault();
    label.classList.toggle('on');
    var cb = label.querySelector('input');
    if (cb) cb.checked = label.classList.contains('on');
});

// 点击跳页弹窗外部关闭
document.getElementById('m-jump-modal').addEventListener('click', function(e) {
    if (e.target === this) closeJumpModal();
});

console.log('[DEBUG] IIFE 结束（全局绑定已移至顶部）');

// ===== 初始化调用（在 IIFE 内部，确保能访问内部函数；每个调用独立 try/catch 避免相互影响）=====
console.log('[DEBUG] 开始初始化...');
// 先恢复 URL 里的页码/搜索/筛选，后面的加载与渲染才按"上次停留的位置"走
try { _vmReadUrlState(); } catch(e) { console.error('_vmReadUrlState 失败:', e.message); }
try { loadAvailableTags(); } catch(e) { console.error('loadAvailableTags 失败:', e.message); }
try { loadFilterOptions(); } catch(e) { console.error('loadFilterOptions 失败:', e.message); }
try { loadVideos(currentPage || 1); } catch(e) { console.error('loadVideos 失败:', e.message); }
try { loadTopVideos(); } catch(e) { console.error('loadTopVideos 失败:', e.message); }
showDebug('JS初始化完成, 等待API响应...');
})();
console.log('[DEBUG] 脚本块完成');
} catch(e) {
    console.error('[DEBUG] 顶层错误:', e.message, e.stack);
    var ds = document.getElementById('debug-status');
    var tv = document.getElementById('test-visibility');
    if (ds) { ds.style.display = 'block'; ds.textContent = 'JS错误: ' + e.message; ds.style.background = '#ff0000'; }
    if (tv) { tv.textContent = '❌ JS错误: ' + e.message; tv.style.background = '#ff0000'; tv.style.color = '#fff'; }
}

var allAvailableTags = [];
var tagOffset = 0;
var editingVideoPath = '';
var editingVideoTags = [];

function loadAvailableTags() {
    console.log('[DEBUG] loadAvailableTags');
    fetch('/api/video/tags/all').then(function(r) { return r.json(); }).then(function(data) {
        allAvailableTags = data.tags || [];
        console.log('[DEBUG] 标签数:', allAvailableTags.length);
        renderChannelTabs();
    }).catch(function(err) { console.error('[DEBUG] 标签加载失败:', err); });
}

function renderChannelTabs() {
    var container = document.getElementById('channel-tabs');
    var activeEl = container.querySelector('.m-tag.active:not(.m-tag-more)');
    // currentTag 是真源：从 URL 恢复标签筛选后，"全部"不应再默认高亮
    var activeVal = currentTag || (activeEl ? activeEl.dataset.tag : '');
    var html = '<button class="m-tag' + (activeVal === '' ? ' active' : '') + '" data-tag="">全部</button>';
    allAvailableTags.slice(tagOffset, tagOffset + 8).forEach(function(tag) {
        html += '<button class="m-tag' + (activeVal === tag ? ' active' : '') + '" data-tag="' + tag + '">' + tag + '</button>';
    });
    html += '<button class="m-tag m-tag-more" onclick="rotateTags()">换一批</button>';
    container.innerHTML = html;
}

function rotateTags() {
    tagOffset += 8;
    if (tagOffset >= allAvailableTags.length) tagOffset = 0;
    renderChannelTabs();
}

function openTagEditModal(videoPath, videoName) {
    editingVideoPath = videoPath;
    document.getElementById('tag-edit-video-name').textContent = videoName;
    document.getElementById('tag-edit-input').value = '';
    fetch('/api/video/tags/get', { method: 'POST', headers: {'Content-Type':'application/json'}, body: JSON.stringify({video_path: videoPath}) })
    .then(function(r) { return r.json(); })
    .then(function(data) { editingVideoTags = data.tags || []; renderEditingTags(); })
    .catch(function() { editingVideoTags = []; renderEditingTags(); });
    document.getElementById('tag-edit-modal').classList.add('show');
}

function renderEditingTags() {
    document.getElementById('tag-edit-current').innerHTML = editingVideoTags.map(function(tag, idx) {
        return '<span style="display:inline-flex;align-items:center;gap:3px;padding:4px 10px;background:rgba(91,156,245,0.1);color:#5b9cf5;border-radius:14px;font-size:12px;">' + tag + '<span style="cursor:pointer;font-size:14px;opacity:0.6;" onclick="removeTagFromEdit(' + idx + ')">×</span></span>';
    }).join('');
}

function addTagToInput() {
    var input = document.getElementById('tag-edit-input');
    var val = input.value.trim();
    if (val && editingVideoTags.indexOf(val) === -1) {
        editingVideoTags.push(val);
        input.value = '';
        renderEditingTags();
    }
}

function removeTagFromEdit(idx) { editingVideoTags.splice(idx, 1); renderEditingTags(); }

function saveVideoTags() {
    fetch('/api/video/tags/update', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        credentials: 'same-origin',
        body: JSON.stringify({video_path: editingVideoPath, tags: editingVideoTags})
    }).then(function(r) {
        if (!r.ok) throw new Error('HTTP ' + r.status);
        return r.json();
    }).then(function(data) {
        if (data.success) {
            closeTagEditModal();
            loadAvailableTags();
            performSearch();
        } else {
            alert('保存失败: ' + (data.error || '未知错误'));
        }
    }).catch(function(e) {
        alert('网络错误: ' + e.message);
    });
}

function closeTagEditModal(e) {
    if (e) {
        var target = e.target;
        if (target.id !== 'tag-edit-modal' && !target.closest('.modal-close')) return;
    }
    document.getElementById('tag-edit-modal').classList.remove('show');
}
