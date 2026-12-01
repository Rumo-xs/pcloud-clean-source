/* video_inline.js - 从 video.html 抽取的内联 JS */
/* 抽取时间: 2026-08-04 */
/* 原内联 JS 行数: 165 行 */
/* 注意：保留全局作用域，因 HTML 中 onclick 等内联事件需访问全局函数 */

(function(){
'use strict';
function escapeHtml(s) {
    if (s == null) return '';
    return String(s).replace(/[&<>"']/g, function(ch) {
        return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[ch];
    });
}
// ===== 全局函数优先绑定（保证即使后续代码崩溃，HTML onclick 也不会报错）=====
window.performSearch = function() {
    try {
        currentPage = 1;
        allVideos = [];
        var track = document.getElementById('carousel-track');
        var grid = document.getElementById('video-grid');
        if (track) track.innerHTML = '<div class="skeleton-carousel"><div class="skeleton-carousel-card"><div class="skeleton-carousel-thumb"></div><div class="skeleton-carousel-title"></div><div class="skeleton-carousel-meta"></div></div><div class="skeleton-carousel-card"><div class="skeleton-carousel-thumb"></div><div class="skeleton-carousel-title"></div><div class="skeleton-carousel-meta"></div></div><div class="skeleton-carousel-card"><div class="skeleton-carousel-thumb"></div><div class="skeleton-carousel-title"></div><div class="skeleton-carousel-meta"></div></div><div class="skeleton-carousel-card"><div class="skeleton-carousel-thumb"></div><div class="skeleton-carousel-title"></div><div class="skeleton-carousel-meta"></div></div></div>';
        if (grid) grid.innerHTML = '<div class="skeleton-grid"><div class="skeleton-video-card"><div class="skeleton-video-thumb"></div><div class="skeleton-video-info"><div class="skeleton-video-avatar"></div><div class="skeleton-video-meta"><div class="skeleton-video-title"></div><div class="skeleton-video-text"></div></div></div></div><div class="skeleton-video-card"><div class="skeleton-video-thumb"></div><div class="skeleton-video-info"><div class="skeleton-video-avatar"></div><div class="skeleton-video-meta"><div class="skeleton-video-title"></div><div class="skeleton-video-text"></div></div></div></div><div class="skeleton-video-card"><div class="skeleton-video-thumb"></div><div class="skeleton-video-info"><div class="skeleton-video-avatar"></div><div class="skeleton-video-meta"><div class="skeleton-video-title"></div><div class="skeleton-video-text"></div></div></div></div><div class="skeleton-video-card"><div class="skeleton-video-thumb"></div><div class="skeleton-video-info"><div class="skeleton-video-avatar"></div><div class="skeleton-video-meta"><div class="skeleton-video-title"></div><div class="skeleton-video-text"></div></div></div></div><div class="skeleton-video-card"><div class="skeleton-video-thumb"></div><div class="skeleton-video-info"><div class="skeleton-video-avatar"></div><div class="skeleton-video-meta"><div class="skeleton-video-title"></div><div class="skeleton-video-text"></div></div></div></div><div class="skeleton-video-card"><div class="skeleton-video-thumb"></div><div class="skeleton-video-info"><div class="skeleton-video-avatar"></div><div class="skeleton-video-meta"><div class="skeleton-video-title"></div><div class="skeleton-video-text"></div></div></div></div><div class="skeleton-video-card"><div class="skeleton-video-thumb"></div><div class="skeleton-video-info"><div class="skeleton-video-avatar"></div><div class="skeleton-video-meta"><div class="skeleton-video-title"></div><div class="skeleton-video-text"></div></div></div></div><div class="skeleton-video-card"><div class="skeleton-video-thumb"></div><div class="skeleton-video-info"><div class="skeleton-video-avatar"></div><div class="skeleton-video-meta"><div class="skeleton-video-title"></div><div class="skeleton-video-text"></div></div></div></div></div>';
        loadVideos(1);
    } catch (e) { console.error('[video] performSearch:', e); }
};
window.setActiveVideoTag = function(tag) {
    try { setActiveTag(tag); } catch (e) { console.error('[video] setActiveTag:', e); }
};

var videoGrid = document.getElementById('video-grid');
var carouselTrack = document.getElementById('carousel-track');
var searchInput = document.getElementById('video-search');
var channelTabs = document.getElementById('channel-tabs');
var allVideos = [];
var currentPage = 1;
var totalPages = 1;
var pageSize = 20;
var isLoading = false;
var currentTag = '';

function formatDuration(duration) {
    if (!duration) return '';
    var h = Math.floor(duration / 3600);
    var m = Math.floor((duration % 3600) / 60);
    var s = Math.floor(duration % 60);
    if (h > 0) {
        return h + ':' + String(m).padStart(2, '0') + ':' + String(s).padStart(2, '0');
    }
    return String(m).padStart(2, '0') + ':' + String(s).padStart(2, '0');
}

function formatSize(b) {
    if (!b || b === 0) return '未知';
    if (b < 1048576) return (b / 1024).toFixed(1) + ' KB';
    if (b < 1073741824) return (b / 1048576).toFixed(1) + ' MB';
    return (b / 1073741824).toFixed(2) + ' GB';
}

function renderCarousel(videos) {
    var topVideos = videos.slice(0, 6);
    if (!topVideos.length) {
        carouselTrack.innerHTML = '<div class="bilibili-empty-state"><div class="bilibili-empty-icon"><img src="/icons/ic_zap.svg" alt="" class="icon-xl"></div><div>暂无精选视频</div></div>';
        return;
    }
    carouselTrack.innerHTML = topVideos.map(function(v) {
        var thumb = v.thumbnail || '/static/default_video.jpg';
        var duration = formatDuration(v.duration);
        var hasSubtitle = v.subtitle_available || (Array.isArray(v.tags) && v.tags.indexOf('字幕') !== -1);
        return '<div class="bilibili-carousel-card" onclick="location.href=\'/player?video=' + encodeURIComponent(v.path) + '\'">' +
            '<div class="bilibili-carousel-thumb">' +
                '<img src="' + thumb + '" alt="" loading="lazy" onerror="this.parentElement.innerHTML=\'<div style=\\\'display:flex;align-items:center;justify-content:center;height:100%;\\\'><img src=\\\'/icons/ic_video.svg\\\' alt=\\\'\\\' class=\\\'icon-xl\\\'></div>\'">' +
                (hasSubtitle ? '<div class="bilibili-carousel-badge">字幕</div>' : '') +
                (duration ? '<div class="bilibili-carousel-duration">' + duration + '</div>' : '') +
            '</div>' +
            '<div class="bilibili-carousel-title-text" title="' + escapeHtml(v.title || v.name || '') + '">' + escapeHtml(v.title || v.name || '') + '</div>' +
            '<div class="bilibili-carousel-meta">' + escapeHtml(v.root || 'Smedia') + ' · ' + formatSize(v.size) + '</div>' +
        '</div>';
    }).join('');
}

function renderVideos(videos) {
    var filteredVideos = videos;
    if (currentTag) {
        filteredVideos = videos.filter(function(v) {
            var tags = Array.isArray(v.tags) ? v.tags : [];
            return tags.some(function(t) { return t.toLowerCase().includes(currentTag.toLowerCase()); });
        });
    }
    
    if (!filteredVideos.length) {
        videoGrid.innerHTML = '<div class="bilibili-empty-state"><div class="bilibili-empty-icon"><img src="/icons/ic_video.svg" alt="" class="icon-xl"></div><div>' + (currentTag ? '暂无"' + currentTag + '"标签的视频' : '暂无视频') + '</div></div>';
        return;
    }
    
    videoGrid.innerHTML = filteredVideos.map(function(v) {
        var thumb = v.thumbnail || '/static/default_video.jpg';
        var duration = formatDuration(v.duration);
        var size = formatSize(v.size);
        var tags = Array.isArray(v.tags) ? v.tags.slice(0, 3) : [];
        var tagsHtml = tags.map(function(t) {
            return '<span class="bilibili-video-tag">' + escapeHtml(String(t)) + '</span>';
        }).join('');
        var hasSubtitle = v.subtitle_available || (tags.indexOf('字幕') !== -1);
        
        return '<div class="bilibili-video-card" onclick="location.href=\'/player?video=' + encodeURIComponent(v.path) + '\'">' +
            '<div class="bilibili-video-thumb">' +
                '<img src="' + thumb + '" alt="" loading="lazy" onerror="this.parentElement.innerHTML=\'<div style=\\\'display:flex;align-items:center;justify-content:center;height:100%;\\\'><img src=\\\'/icons/ic_video.svg\\\' alt=\\\'\\\' class=\\\'icon-xl\\\'></div>\'">' +
                (hasSubtitle ? '<div class="bilibili-video-badge">字幕</div>' : '') +
                (duration ? '<div class="bilibili-video-duration">' + duration + '</div>' : '') +
            '</div>' +
            '<div class="bilibili-video-info">' +
                '<div class="bilibili-video-author-avatar"><img src="/static/default_avatar.png" alt="" onerror="this.style.display=\\\'none\\\'"></div>' +
                '<div class="bilibili-video-meta">' +
                    '<div class="bilibili-video-title" title="' + escapeHtml(v.title || v.name || '') + '">' + escapeHtml(v.title || v.name || '') + '</div>' +
                    (tagsHtml ? '<div class="bilibili-video-tags">' + tagsHtml + '</div>' : '') +
                    '<div class="bilibili-video-author">' + escapeHtml(v.root || 'Smedia') + '</div>' +
                    '<div class="bilibili-video-stats">' +
                        '<span>播放 ' + (v.play_count || '0') + '</span>' +
                        '<span>' + size + '</span>' +
                    '</div>' +
                '</div>' +
            '</div>' +
        '</div>';
    }).join('');
}

function loadVideos(page) {
    if (isLoading) return;
    isLoading = true;
    page = page || 1;
    var kw = encodeURIComponent((searchInput && searchInput.value || '').trim());
    fetch('/api/video/list?keyword=' + kw + '&sort_by=modified&sort_order=desc&page=' + page + '&per_page=' + pageSize)
    .then(function(r) { if (!r.ok) throw Error('HTTP ' + r.status); return r.json(); })
    .then(function(d) {
        var videos = Array.isArray(d.videos) ? d.videos : [];
        currentPage = d.page || 1;
        totalPages = d.total_pages || 0;
        if (page > 1) {
            for (var i = 0; i < videos.length; i++) allVideos.push(videos[i]);
        } else {
            allVideos = videos.slice();
            renderCarousel(allVideos);
        }
        renderVideos(allVideos);
        isLoading = false;
    })
    .catch(function(e) {
        if (page === 1) allVideos = [];
        renderCarousel(allVideos);
        renderVideos(allVideos);
        isLoading = false;
    });
}

function setActiveTag(tag) {
    currentTag = tag;
    if (channelTabs) {
        var tabs = channelTabs.querySelectorAll('.bilibili-channel-tab');
        Array.prototype.forEach.call(tabs, function(t) {
            t.classList.toggle('active', t.dataset.tag === tag);
        });
    }
    renderVideos(allVideos);
}

searchInput && searchInput.addEventListener('keydown', function(e) {
    if (e.key === 'Enter') { try { window.performSearch(); } catch(_){} }
});

channelTabs && channelTabs.addEventListener('click', function(e) {
    var tab = e.target.closest('.bilibili-channel-tab');
    if (tab) setActiveTag(tab.dataset.tag);
});

window.addEventListener('scroll', function() {
    if (isLoading || currentPage >= totalPages || !videoGrid) return;
    try {
        var rect = videoGrid.getBoundingClientRect();
        if (rect.bottom - window.innerHeight < 300) {
            currentPage++;
            loadVideos(currentPage);
        }
    } catch(_) {}
}, { passive: true });

try { loadVideos(1); } catch(e) { console.error('[video] init:', e); }
})();
