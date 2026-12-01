/* api.js - API 调用 + xgplayer 集成 + 初始化逻辑 */
/* 职责：封装所有与后端 API 交互的函数、播放队列/选择器、字幕菜单、联网字幕搜索、xgplayer 集成 */
/* 来源：从 player_swipe_inline.js 和 player_swipe_xg_inline.js 抽取 */
/* 注意：保留全局作用域，因 HTML 中 onclick 等内联事件需访问全局函数 */
/* 说明：本文件必须在最后加载（base → gestures → transition → api） */
/*       videojs 函数为默认实现；xgplayer 函数以 window 赋值形式覆盖（仅 xgplayer 页面生效） */

/* player_swipe_xg_inline.js - 从 player_swipe_xg.html 抽取的内联 JS */
/* 抽取时间: 2026-08-04 */
/* 原内联 JS 行数: 1072 行 */

// ========================================================================
// videojs API 调用（来自 player_swipe_inline.js，作为默认实现）
// ========================================================================

function loadVideos() {
    // 支持从系列页/其它入口带参进入：?video=<rel_path>&series=<id>&series_videos=<a,b,c>&index=<n>
    // 原实现无条件"随机挑一个视频"，导致从系列页点进来却播了别的片子，
    // 书签/进度也都对不上（用户反馈"刷视频里书签跟电脑端不是一套"的诱因之一）。
    var params = new URLSearchParams(location.search);
    var wantPath = params.get('video') || params.get('path') || '';
    var seriesVideosStr = params.get('series_videos') || '';
    var seriesList = [];
    if (seriesVideosStr) {
        seriesList = seriesVideosStr.split(',').filter(function(s) { return !!s; });
    }

    fetch('/api/video/list?sort_by=modified&sort_order=desc&page=1&per_page=200')
        .then(function(r) { return r.json(); })
        .then(function(data) {
            var list = (data && data.videos) || [];
            // 带系列信息时：以系列成员顺序为滑动词条（与手机播放页的"下一集"语义一致）
            if (seriesList.length > 0) {
                var byPath = {};
                list.forEach(function(v) { byPath[v.path] = v; });
                var ordered = [];
                seriesList.forEach(function(p) {
                    ordered.push(byPath[p] || { path: p, name: decodeURIComponent(p.split('/').pop()) });
                });
                list = ordered;
            }
            if (list.length > 0) {
                allVideos = list;
                if (wantPath) {
                    var idx = -1;
                    for (var i = 0; i < allVideos.length; i++) {
                        if (allVideos[i].path === wantPath) { idx = i; break; }
                    }
                    if (idx < 0) {
                        // 目标视频不在"最近 200 条"里也要尊重用户意图：插到队首播它，
                        // 否则从系列页点进来会被随机/默认视频顶掉，书签与进度都对不上。
                        allVideos.unshift({
                            path: wantPath,
                            name: decodeURIComponent(wantPath.split('/').pop() || wantPath)
                        });
                        idx = 0;
                    }
                    currentIndex = idx;
                } else {
                    currentIndex = Math.floor(Math.random() * allVideos.length);
                }
                loadVideo(allVideos[currentIndex]);
            } else {
                document.getElementById('swipe-video-name').textContent = '没有可播放的视频';
            }
        })
        .catch(function(e) {
            console.error('加载视频列表失败:', e);
            document.getElementById('swipe-video-name').textContent = '加载失败: ' + e.message;
        });
}

function loadVideo(video) {
    if (isLoadingVideo) return;
    isLoadingVideo = true;

    currentVideoPath = video.path;
    currentVideoName = video.title || video.name || '未知视频';
    document.getElementById('swipe-video-name').textContent = currentVideoName;

    // 清理旧的播放器
    if (_hlsInstance) {
        try { _hlsInstance.destroy(); } catch(e) {}
        _hlsInstance = null;
    }
    if (_playerInstance) {
        try { _playerInstance.dispose(); } catch(e) {}
        _playerInstance = null;
        window._playerInstance = null;
    }

    if (progressTimer) {
        clearInterval(progressTimer);
        progressTimer = null;
    }

    var container = document.getElementById('video-container');
    container.innerHTML = '<video id="swipe-video-player" class="video-js vjs-big-play-centered" playsinline webkit-playsinline></video>';

    _playerInstance = videojs('swipe-video-player', {
        controls: false,
        autoplay: true,
        preload: 'auto',
        playsinline: true,
        webkitPlaysinline: true,
        fluid: false,
        fill: false
    });
    window._playerInstance = _playerInstance;

    _playerInstance.ready(function() {
        try {
            var videoEl = getVideoEl();
            var videoInner = document.querySelector('#video-container video');
            if (videoEl) {
                videoEl.removeAttribute('width');
                videoEl.removeAttribute('height');
                videoEl.style.width = 'auto';
                videoEl.style.height = 'auto';
                videoEl.style.maxWidth = '100%';
                videoEl.style.maxHeight = '100%';
            }
            if (videoInner) {
                videoInner.removeAttribute('width');
                videoInner.removeAttribute('height');
                videoInner.style.width = 'auto';
                videoInner.style.height = 'auto';
                videoInner.style.maxWidth = '100%';
                videoInner.style.maxHeight = '100%';
                videoInner.style.objectFit = 'contain';
            }
            applyVideoTransform();
            if (typeof rebindAudioEffectAfterVideoSwitch === 'function') {
                rebindAudioEffectAfterVideoSwitch();
            }
            if (typeof window.applyFilterAfterVideoSwitch === 'function') {
                window.applyFilterAfterVideoSwitch();
            }
        } catch(e) {
            console.error('播放器初始化错误:', e);
        }
    });

    _playerInstance.on('loadedmetadata', function() {
        try {
            var videoInner = document.querySelector('#video-container video');
            if (videoInner) {
                videoInner.width = videoInner.videoWidth;
                videoInner.height = videoInner.videoHeight;
                videoInner.style.width = 'auto';
                videoInner.style.height = 'auto';
            }
            applyVideoTransform();
        } catch(e) {
            console.error('视频尺寸调整错误:', e);
        }
    });

    _playerInstance.on('loadeddata', function() {
        try {
            var videoInner = document.querySelector('#video-container video');
            if (videoInner) {
                videoInner.width = videoInner.videoWidth;
                videoInner.height = videoInner.videoHeight;
                videoInner.style.width = 'auto';
                videoInner.style.height = 'auto';
            }
            applyVideoTransform();
        } catch(e) {
            console.error('视频数据加载后尺寸调整错误:', e);
        }
    });

    // 使用 hls_play API 获取播放信息（若已预加载则直接消费缓存，省一次网络往返）
    var preloaded = consumePreloadedNext();
    var playInfoPromise;
    if (preloaded && preloaded.video && preloaded.video.path === currentVideoPath && preloaded.data) {
        playInfoPromise = Promise.resolve(preloaded.data);
    } else {
        playInfoPromise = fetch('/api/video/hls_play', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ video_path: currentVideoPath, caps: (window.ClientCaps ? ClientCaps.get() : null) })
        }).then(function(r) { return r.json(); });
    }
    playInfoPromise.then(function(data) {
        isLoadingVideo = false;
        if (!data || !data.success) {
            console.error('获取播放信息失败:', data);
            return;
        }

        var videoEl = _playerInstance.tech().el();

        // HLS 已停用：后端只可能返回 raw，其余类型一律回退 raw 原始文件流播放
        _playerInstance.src({ src: data.url || ('/api/video/raw?path=' + encodeURIComponent(currentVideoPath)), type: 'video/mp4' });
        _playerInstance.ready(function() {
            _playerInstance.play();
            isPlaying = true;
            startProgress();
        });
    }).catch(function(e) {
        isLoadingVideo = false;
        console.error('获取播放信息失败:', e);
    });

    // 加载字幕状态（与 player_mobile.html 统一的字幕菜单）
    loadSubtitles();
}

// 保留原有的 loadSubtitles / renderSubtitles，适配新的字幕菜单 HTML 结构
function loadSubtitles() {
    // 委托给与 player_mobile.html 统一的字幕状态检查（包含 AI 任务进度）
    checkSubtitleStatus();
}

function renderSubtitles() {
    // 适配新的字幕菜单结构：将 availableSubtitles 渲染到 #subtitle-menu-dynamic
    var dyn = document.getElementById('subtitle-menu-dynamic');
    if (!dyn) return;
    if (availableSubtitles.length > 0) {
        var order = ['原版字幕', '中文翻译', '双语字幕'];
        var sorted = availableSubtitles.slice().sort(function(a, b) {
            var ai = order.indexOf(a.label);
            var bi = order.indexOf(b.label);
            return (ai < 0 ? 99 : ai) - (bi < 0 ? 99 : bi);
        });
        dyn.innerHTML = sorted.map(function(sub) {
            return '<div class="sub-menu-item' + (activeSubtitleLabel === sub.label ? ' active' : '') + '" onclick="loadSpecificSubtitle(\'' + sub.label + '\', \'' + sub.url + '\')">' + sub.label + '</div>';
        }).join('');
    } else {
        dyn.innerHTML = '<div class="sub-menu-item" style="opacity:0.5;cursor:default;">暂无字幕</div>';
    }
}

function togglePlay() {
    if (!_playerInstance) return;
    if (isPlaying) {
        _playerInstance.pause();
        isPlaying = false;
    } else {
        _playerInstance.play();
        isPlaying = true;
    }
}

function seekTo(e) {
    if (!_playerInstance) return;
    var rect = e.currentTarget.getBoundingClientRect();
    var percent = (e.clientX - rect.left) / rect.width;
    var duration = _playerInstance.duration() || 0;
    _playerInstance.currentTime(percent * duration);
}

function startProgress() {
    if (progressTimer) clearInterval(progressTimer);
    progressTimer = setInterval(function() {
        if (!_playerInstance) return;
        try {
            var current = _playerInstance.currentTime() || 0;
            var duration = _playerInstance.duration() || 0;
            var percent = duration > 0 ? (current / duration) * 100 : 0;
            document.getElementById('swipe-progress-bar').style.width = percent + '%';
            document.getElementById('swipe-current-time').textContent = formatTime(current);
            document.getElementById('swipe-duration').textContent = formatTime(duration);

            // 智能预加载：播放到 70% 时预热下一个视频的播放信息
            if (percent >= 70 && percent < 99 && !_preloadedNext && allVideos.length > 1) {
                preloadNextVideo();
            }

            if (percent >= 99 && duration > 30) {
                nextVideo();
            }
        } catch(e) {}
    }, 1000);
}

function preloadNextVideo() {
    var nextVid;
    if (_currentQueueId) {
        var plVideos = _getPlaylistVideos();
        if (plVideos.length === 0) return;
        var curIdx = plVideos.findIndex(function(v) { return v.path === currentVideoPath; });
        var nextIdx = (curIdx + 1 + plVideos.length) % plVideos.length;
        nextVid = plVideos[nextIdx];
    } else {
        if (allVideos.length === 0) return;
        var nextIdx = (currentIndex + 1) % allVideos.length;
        nextVid = allVideos[nextIdx];
    }
    if (!nextVid || !nextVid.path) return;
    _preloadedNext = { video: nextVid, data: null, ts: Date.now() };
    fetch('/api/video/hls_play', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ video_path: nextVid.path })
    }).then(function(r) { return r.json(); }).then(function(data) {
        if (_preloadedNext && _preloadedNext.video === nextVid) {
            _preloadedNext.data = data;
            _preloadedNext.ts = Date.now();
            if (data && data.success && data.type === 'raw' && data.url) {
                try {
                    var warmReq = new XMLHttpRequest();
                    warmReq.open('HEAD', data.url, true);
                    warmReq.send();
                } catch(e) {}
            }
        }
    }).catch(function() {});
}

function consumePreloadedNext() {
    if (!_preloadedNext) return null;
    // 过期则丢弃
    if (Date.now() - _preloadedNext.ts > PRELOAD_CACHE_MS) {
        _preloadedNext = null;
        return null;
    }
    var result = _preloadedNext;
    _preloadedNext = null;
    return result;
}

function nextVideo() {
    if (_currentQueueId) {
        var plVideos = _getPlaylistVideos();
        if (plVideos.length === 0) return;
        var curPath = currentVideoPath;
        var curIdx = plVideos.findIndex(function(v) { return v.path === curPath; });
        var nextIdx = (curIdx + 1 + plVideos.length) % plVideos.length;
        var nextV = plVideos[nextIdx];
        var allIdx = allVideos.findIndex(function(v) { return v.path === nextV.path; });
        if (allIdx === -1) {
            allVideos.push(nextV);
            allIdx = allVideos.length - 1;
        }
        currentIndex = allIdx;
        _preloadedNext = null;
        loadVideo(allVideos[currentIndex]);
    } else {
        if (allVideos.length === 0) return;
        currentIndex = (currentIndex + 1) % allVideos.length;
        loadVideo(allVideos[currentIndex]);
    }
}

function prevVideo() {
    if (_currentQueueId) {
        var plVideos = _getPlaylistVideos();
        if (plVideos.length === 0) return;
        var curPath = currentVideoPath;
        var curIdx = plVideos.findIndex(function(v) { return v.path === curPath; });
        var prevIdx = (curIdx - 1 + plVideos.length) % plVideos.length;
        var prevV = plVideos[prevIdx];
        var allIdx = allVideos.findIndex(function(v) { return v.path === prevV.path; });
        if (allIdx === -1) {
            allVideos.push(prevV);
            allIdx = allVideos.length - 1;
        }
        currentIndex = allIdx;
        _preloadedNext = null;
        loadVideo(allVideos[currentIndex]);
    } else {
        if (allVideos.length === 0) return;
        currentIndex = (currentIndex - 1 + allVideos.length) % allVideos.length;
        loadVideo(allVideos[currentIndex]);
    }
}

// ====== 播放队列与播放列表 ======
function toggleQueuePanel() {
    var overlay = document.getElementById('swipe-queue-overlay');
    if (!overlay) return;
    if (overlay.classList.contains('show')) {
        overlay.classList.remove('show');
    } else {
        if (_queueTab === 'all') {
            renderQueueList();
        } else {
            loadAndRenderPlaylists();
        }
        overlay.classList.add('show');
    }
}
function closeQueuePanel(event) {
    if (event && event.target !== event.currentTarget) return;
    var overlay = document.getElementById('swipe-queue-overlay');
    if (overlay) overlay.classList.remove('show');
}
function switchQueueTab(tab) {
    _queueTab = tab;
    document.querySelectorAll('.swipe-queue-tab').forEach(function(el, i) {
        el.classList.toggle('active', (i === 0 && tab === 'all') || (i === 1 && tab === 'playlists'));
    });
    var titleEl = document.getElementById('swipe-queue-title');
    if (tab === 'all') {
        if (titleEl) titleEl.textContent = '全部视频';
        renderQueueList();
    } else {
        if (titleEl) titleEl.textContent = '我的列表';
        loadAndRenderPlaylists();
    }
}
function getVideoTitle(v) {
    return v.title || v.name || (v.path ? v.path.split('/').pop() : '未知视频');
}
function renderQueueList() {
    var list = document.getElementById('swipe-queue-list');
    var countEl = document.getElementById('swipe-queue-count');
    if (!list) return;
    list.innerHTML = '';
    var videos = _currentQueueId ? _getPlaylistVideos() : allVideos;
    if (countEl) countEl.textContent = videos.length ? '(' + videos.length + ')' : '(0)';
    if (videos.length === 0) {
        list.innerHTML = '<div style="text-align:center;color:var(--text3,#6b7280);padding:30px 0;font-size:13px;">暂无视频</div>';
        return;
    }
    videos.forEach(function(v, i) {
        var item = document.createElement('div');
        item.className = 'swipe-queue-item' + (i === currentIndex ? ' active' : '');
        var num = document.createElement('div');
        num.className = 'swipe-queue-num';
        num.textContent = (i + 1);
        var name = document.createElement('div');
        name.className = 'swipe-queue-name';
        var title = getVideoTitle(v);
        name.textContent = title;
        name.title = title;
        item.appendChild(num);
        item.appendChild(name);
        item.onclick = function() { jumpToVideo(i); };
        list.appendChild(item);
    });
    setTimeout(function() {
        var active = list.querySelector('.swipe-queue-item.active');
        if (active) active.scrollIntoView({ block: 'center', behavior: 'smooth' });
    }, 50);
}
function _getPlaylistVideos() {
    if (!_currentQueueId) return allVideos;
    var pl = _queues.find(function(p) { return p.id === _currentQueueId; });
    if (!pl) return allVideos;
    var plVideos = pl.videos || [];
    // 根据路径从 allVideos 中匹配完整信息
    var result = [];
    plVideos.forEach(function(pv) {
        var path = typeof pv === 'string' ? pv : pv.path;
        var match = allVideos.find(function(av) { return av.path === path; });
        if (match) {
            result.push(match);
        } else if (typeof pv === 'object' && pv.path) {
            result.push({ path: pv.path, title: pv.name || pv.title || pv.path.split('/').pop(), name: pv.name || pv.path.split('/').pop() });
        }
    });
    return result;
}
function jumpToVideo(index) {
    var videos = _currentQueueId ? _getPlaylistVideos() : allVideos;
    if (index < 0 || index >= videos.length) return;
    if (index === currentIndex && videos === allVideos) {
        closeQueuePanel();
        return;
    }
    // 如果在队列中跳转，需要同步 allVideos
    if (_currentQueueId) {
        // 将队列视频合并到 allVideos 以确保可播放
        var targetVideo = videos[index];
        // 在allVideos中找对应的索引
        var allIdx = allVideos.findIndex(function(v) { return v.path === targetVideo.path; });
        if (allIdx === -1) {
            // 不在allVideos中，添加进去
            allVideos.push(targetVideo);
            allIdx = allVideos.length - 1;
        }
        currentIndex = allIdx;
    } else {
        currentIndex = index;
    }
    _preloadedNext = null;
    loadVideo(allVideos[currentIndex]);
    closeQueuePanel();
}
function loadAndRenderPlaylists() {
    // 统一队列：加载队列+系列（include_series=1）
    var list = document.getElementById('swipe-queue-list');
    if (!list) return;
    list.innerHTML = '<div style="text-align:center;color:var(--text3,#6b7280);padding:30px 0;font-size:13px;">加载中...</div>';
    fetch('/api/video/queues?include_series=1')
        .then(function(r) { return r.json(); })
        .then(function(data) {
            if (data && data.success) {
                _queues = (data.queues || []).concat(data.series || []);
                renderPlaylistList();
            } else {
                _queues = [];
                renderPlaylistList();
            }
        })
        .catch(function() {
            _queues = [];
            renderPlaylistList();
        });
}
function renderPlaylistList() {
    var list = document.getElementById('swipe-queue-list');
    var countEl = document.getElementById('swipe-queue-count');
    if (!list) return;
    list.innerHTML = '';
    if (countEl) countEl.textContent = _queues.length ? '(' + _queues.length + ')' : '(0)';
    if (_queues.length === 0) {
        list.innerHTML = '<div style="text-align:center;color:var(--text3,#6b7280);padding:30px 0;font-size:13px;">暂无队列<br><span style="font-size:11px;">点击下方"新建队列"创建</span></div>';
        return;
    }
    _queues.forEach(function(pl) {
        var item = document.createElement('div');
        item.className = 'swipe-playlist-item';
        if (_currentQueueId === pl.id) {
            item.style.borderColor = 'rgba(99,102,241,0.4)';
            item.style.background = 'rgba(99,102,241,0.08)';
        }
        var icon = document.createElement('div');
        icon.className = 'swipe-playlist-icon';
        // 系列用书本图标，队列用剪贴板图标
        icon.innerHTML = '<img src="/icons/' + (pl.type === 'series' ? 'ic_book.svg' : 'ic_clipboard.svg') + '" alt="" class="icon-sm">';
        var info = document.createElement('div');
        info.className = 'swipe-playlist-info';
        var name = document.createElement('div');
        name.className = 'swipe-playlist-name';
        name.textContent = (pl.name || '未命名') + (pl.type === 'series' ? ' [系列]' : '');
        var meta = document.createElement('div');
        meta.className = 'swipe-playlist-meta';
        var vCount = pl.video_count || (pl.videos || []).length;
        meta.textContent = vCount + ' 个视频';
        info.appendChild(name);
        info.appendChild(meta);
        var delBtn = document.createElement('button');
        delBtn.className = 'swipe-playlist-del';
        delBtn.innerHTML = '<img src="/icons/ic_delete.svg" alt="" class="icon-sm">';
        delBtn.title = '删除队列';
        // 系列不允许在刷视频里删除
        if (pl.type === 'series') { delBtn.style.opacity = '0.3'; delBtn.title = '系列请在系列管理中删除'; }
        delBtn.onclick = function(e) {
            e.stopPropagation();
            if (pl.type === 'series') { showAlert('系列请在系列管理中删除'); return; }
            deleteQueue(pl.id, pl.name);
        };
        item.appendChild(icon);
        item.appendChild(info);
        item.appendChild(delBtn);
        item.onclick = function() { playQueueItem(pl); };
        list.appendChild(item);
    });
}
function playQueueItem(pl) {
    _currentQueueId = pl.id;
    _currentQueueType = pl.type || 'queue';
    // 异步加载完整视频列表
    var url = pl.type === 'series'
        ? '/api/video/series/' + pl.id
        : '/api/video/queues/' + pl.id;
    fetch(url).then(function(r) { return r.json(); }).then(function(data) {
        var videos = data.videos || (data.series && data.series.videos) || [];
        if (!videos.length) { showAlert('该队列没有视频'); return; }
        // 切换tab到全部并加载第一个视频
        switchQueueTab('all');
        currentIndex = -1;
        var firstVideo = videos[0];
        // 标准化视频对象
        var fv = { path: firstVideo.path, title: firstVideo.title || firstVideo.name || firstVideo.path.split('/').pop(), name: firstVideo.name || firstVideo.path.split('/').pop() };
        var allIdx = allVideos.findIndex(function(v) { return v.path === fv.path; });
        if (allIdx === -1) { allVideos.push(fv); allIdx = allVideos.length - 1; }
        currentIndex = allIdx;
        _preloadedNext = null;
        loadVideo(allVideos[currentIndex]);
        closeQueuePanel();
    }).catch(function(e) { showAlert('加载队列失败: ' + e.message); });
}
function deleteQueue(qId, qName) {
    showConfirm('确定删除队列「' + (qName || '未命名') + '」吗？', function() {
        fetch('/api/video/queues/' + qId, { method: 'DELETE' })
            .then(function(r) { return r.json(); }).then(function(data) {
            if (data && data.success) {
                if (_currentQueueId === qId) { _currentQueueId = null; _currentQueueType = null; }
                loadAndRenderPlaylists();
            } else {
                showAlert('删除失败: ' + (data.error || '未知错误'));
            }
        }).catch(function(e) {
            showAlert('删除失败: ' + e.message);
        });
    }, '确认删除');
}

// ====== 视频选择弹窗 ======
function openVideoPicker() {
    _pickerSelected.clear();
    _pickerFilter = '';
    _pickerActiveTags = [];
    var overlay = document.getElementById('swipe-picker-overlay');
    if (overlay) overlay.classList.add('show');
    var input = document.getElementById('swipe-picker-input');
    if (input) { input.value = ''; input.focus(); }
    _loadAllVideosForPicker();
}
function closeVideoPicker(event) {
    if (event && event.target !== event.currentTarget) return;
    var overlay = document.getElementById('swipe-picker-overlay');
    if (overlay) overlay.classList.remove('show');
}
function _loadAllVideosForPicker() {
    var list = document.getElementById('swipe-picker-list');
    if (list) list.innerHTML = '<div style="text-align:center;color:var(--text3,#6b7280);padding:40px 0;">加载中...</div>';
    // 如果缓存已存在且有数据，直接用
    if (_allVideosCache.length > 0) {
        _buildTagList();
        renderPickerList();
        return;
    }
    // 分页加载全部视频
    var allVids = [];
    var page = 1;
    var perPage = 200;
    function loadPage() {
        fetch('/api/video/list?sort_by=modified&sort_order=desc&page=' + page + '&per_page=' + perPage)
            .then(function(r) { return r.json(); })
            .then(function(data) {
                if (data && data.videos && data.videos.length > 0) {
                    allVids = allVids.concat(data.videos);
                    var total = data.total || data.count || 0;
                    if (allVids.length < total && data.videos.length === perPage) {
                        page++;
                        loadPage();
                    } else {
                        _allVideosCache = allVids;
                        _buildTagList();
                        renderPickerList();
                    }
                } else {
                    _allVideosCache = allVids;
                    _buildTagList();
                    renderPickerList();
                }
            })
            .catch(function(e) {
                console.error('加载视频列表失败:', e);
                var list = document.getElementById('swipe-picker-list');
                if (list) list.innerHTML = '<div style="text-align:center;color:var(--text3,#6b7280);padding:40px 0;">加载失败</div>';
            });
    }
    loadPage();
}
function _buildTagList() {
    var tagSet = new Set();
    _allVideosCache.forEach(function(v) {
        if (v.tags && Array.isArray(v.tags)) {
            v.tags.forEach(function(t) { if (t) tagSet.add(t); });
        }
        if (v.root) tagSet.add(v.root);
    });
    _allTags = Array.from(tagSet).sort();
    var filterEl = document.getElementById('swipe-picker-filters');
    if (!filterEl) return;
    filterEl.innerHTML = '';
    _allTags.forEach(function(tag) {
        var t = document.createElement('span');
        t.className = 'swipe-filter-tag';
        t.textContent = tag;
        t.onclick = function() { togglePickerTag(tag, t); };
        filterEl.appendChild(t);
    });
}
function togglePickerTag(tag, el) {
    var idx = _pickerActiveTags.indexOf(tag);
    if (idx >= 0) {
        _pickerActiveTags.splice(idx, 1);
        el.classList.remove('active');
    } else {
        _pickerActiveTags.push(tag);
        el.classList.add('active');
    }
    renderPickerList();
}
function filterPickerVideos() {
    var input = document.getElementById('swipe-picker-input');
    _pickerFilter = input ? input.value.trim().toLowerCase() : '';
    renderPickerList();
}
function toggleAllPickerVideos() {
    var filtered = _getFilteredPickerVideos();
    var allSelected = filtered.every(function(v) { return _pickerSelected.has(v.path); });
    if (allSelected) {
        filtered.forEach(function(v) { _pickerSelected.delete(v.path); });
    } else {
        filtered.forEach(function(v) { _pickerSelected.add(v.path); });
    }
    renderPickerList();
}
function _getFilteredPickerVideos() {
    var result = _allVideosCache;
    if (_pickerFilter) {
        result = result.filter(function(v) {
            var title = getVideoTitle(v).toLowerCase();
            var path = (v.path || '').toLowerCase();
            return title.indexOf(_pickerFilter) >= 0 || path.indexOf(_pickerFilter) >= 0;
        });
    }
    if (_pickerActiveTags.length > 0) {
        result = result.filter(function(v) {
            var videoTags = v.tags || [];
            if (v.root) videoTags = videoTags.concat([v.root]);
            return _pickerActiveTags.every(function(t) { return videoTags.indexOf(t) >= 0; });
        });
    }
    return result;
}
function renderPickerList() {
    var list = document.getElementById('swipe-picker-list');
    var statsEl = document.getElementById('swipe-picker-stats');
    if (!list) return;
    var filtered = _getFilteredPickerVideos();
    if (statsEl) statsEl.textContent = '已选 ' + _pickerSelected.size + ' / ' + filtered.length + ' 个';
    if (filtered.length === 0) {
        list.innerHTML = '<div style="text-align:center;color:var(--text3,#6b7280);padding:40px 0;">无匹配视频</div>';
        return;
    }
    list.innerHTML = '';
    // 仅渲染可视区域附近的，提高性能
    var maxRender = Math.min(filtered.length, 300);
    for (var i = 0; i < maxRender; i++) {
        var v = filtered[i];
        var item = document.createElement('div');
        var selected = _pickerSelected.has(v.path);
        item.className = 'swipe-picker-item' + (selected ? ' selected' : '');
        var check = document.createElement('div');
        check.className = 'swipe-picker-check';
        var name = document.createElement('div');
        name.className = 'swipe-picker-name';
        var title = getVideoTitle(v);
        name.textContent = title;
        name.title = title;
        var meta = document.createElement('div');
        meta.className = 'swipe-picker-meta';
        if (v.size) meta.textContent = _formatSize(v.size);
        item.appendChild(check);
        item.appendChild(name);
        if (v.size) item.appendChild(meta);
        (function(video) {
            item.onclick = function() { togglePickerItem(video.path); };
        })(v);
        list.appendChild(item);
    }
    if (filtered.length > maxRender) {
        var more = document.createElement('div');
        more.style.cssText = 'text-align:center;padding:12px;color:var(--text3,#6b7280);font-size:12px;';
        more.textContent = '仅显示前 ' + maxRender + ' 个，使用搜索缩小范围';
        list.appendChild(more);
    }
}
function togglePickerItem(path) {
    if (_pickerSelected.has(path)) {
        _pickerSelected.delete(path);
    } else {
        _pickerSelected.add(path);
    }
    // 只更新当前项的样式，不重渲染整个列表
    renderPickerList();
}
function confirmCreatePlaylist() {
    if (_pickerSelected.size === 0) {
        showAlert('请至少选择一个视频');
        return;
    }
    showPrompt('输入播放列表名称', function(name) {
        if (!name || !name.trim()) return;
        var selectedVideos = [];
        _pickerSelected.forEach(function(path) {
            var v = _allVideosCache.find(function(av) { return av.path === path; });
            if (v) {
                selectedVideos.push({ path: v.path, name: getVideoTitle(v) });
            }
        });
        fetch('/api/video/playlists/create', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ name: name.trim(), videos: selectedVideos })
        }).then(function(r) { return r.json(); }).then(function(data) {
            if (data && data.success) {
                closeVideoPicker();
                loadAndRenderPlaylists();
                switchQueueTab('playlists');
                showAlert('创建成功');
            } else {
                showAlert('创建失败: ' + (data.error || '未知错误'));
            }
        }).catch(function(e) {
            showAlert('创建失败: ' + e.message);
        });
    }, '', '例如：收藏精选', '新建播放列表');
}

// ====================================================================
// 字幕菜单 / AI 生成 / 联网搜索 / 文件选择
// ====================================================================
function checkSubtitleStatus() {
    if (!currentVideoPath) return;
    fetch('/api/video/subtitle/status', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ video_path: currentVideoPath })
    }).then(function(r) { return r.json(); }).then(function(data) {
        availableSubtitles = data.available || [];
        if (data.task_id) {
            subtitleTaskId = data.task_id;
            showSubtitleProgress(data.task_id);
        }
    }).catch(function() {});
}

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
        } catch(e) {}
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
        } catch(e) {}

        var srclang = 'zh';
        if (label.indexOf('原版') >= 0) srclang = 'ja';

        player.addRemoteTextTrack({ kind: 'subtitles', label: label, srclang: srclang, src: url, default: true }, false);

        setTimeout(function() {
            try {
                var tracks = player.textTracks();
                for (var i = 0; i < tracks.length; i++) {
                    tracks[i].mode = (tracks[i].label === label) ? 'showing' : 'hidden';
                }
            } catch(e) {
                console.warn('激活字幕轨道失败:', e);
            }
        }, 600);
    }
    closeSubtitleMenu();
}

function toggleSubtitleMenu() {
    var modal = document.getElementById('subtitle-menu-modal');
    if (!modal) return;
    if (modal.classList.contains('show')) {
        closeSubtitleMenu();
        return;
    }

    // 重置为主视图
    var mainView = document.getElementById('subtitle-menu-main');
    var onlineView = document.getElementById('subtitle-menu-online');
    var filesView = document.getElementById('subtitle-menu-files');
    var title = document.getElementById('subtitle-menu-title');
    if (mainView) mainView.style.display = 'block';
    if (onlineView) onlineView.style.display = 'none';
    if (filesView) filesView.style.display = 'none';
    if (title) title.textContent = '字幕';

    renderSubtitles();
    updateSubtitleMenuProgress();
    modal.classList.add('show');
}

function closeSubtitleMenu(e) {
    if (e && e.target.id !== 'subtitle-menu-modal' && !e.target.classList.contains('modal-close')) return;
    document.getElementById('subtitle-menu-modal').classList.remove('show');
}

function requestSubtitle() {
    document.getElementById('subtitle-menu-modal').classList.remove('show');
    document.getElementById('subtitle-lang-modal').classList.add('show');
}

function closeSubtitleLangModal(e) {
    if (e && e.target.id !== 'subtitle-lang-modal' && !e.target.classList.contains('modal-close')) return;
    document.getElementById('subtitle-lang-modal').classList.remove('show');
}

function confirmSubtitleLang() {
    var radios = document.querySelectorAll('input[name="source_lang"]');
    var sourceLang = '';
    radios.forEach(function(r) { if (r.checked) sourceLang = r.value; });

    closeSubtitleLangModal();

    fetch('/api/video/subtitle/request', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ video_path: currentVideoPath, source_lang: sourceLang })
    }).then(function(r) { return r.json(); }).then(function(data) {
        if (data.success) {
            subtitleTaskId = data.task_id;
            showSubtitleProgress(data.task_id);
            toggleSubtitleMenu();
        } else {
            showAlert(data.error || '请求失败');
        }
    }).catch(function() {
        showAlert('网络错误');
    });
}

function updateSubtitleMenuProgress() {
    var progEl = document.getElementById('subtitle-menu-progress');
    var genBtn = document.getElementById('subtitle-menu-generate-btn');
    if (!progEl || !genBtn) return;

    if (subtitleTaskId) {
        progEl.style.display = 'block';
        genBtn.style.display = 'none';
        startSubtitleMenuPolling();
    } else {
        progEl.style.display = 'none';
        genBtn.style.display = '';
        stopSubtitleMenuPolling();
    }
}

function startSubtitleMenuPolling() {
    stopSubtitleMenuPolling();
    if (!subtitleTaskId) return;

    function poll() {
        fetch('/api/video/subtitle/progress', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ task_id: subtitleTaskId })
        }).then(function(r) { return r.json(); }).then(function(data) {
            var bar = document.getElementById('subtitle-menu-bar');
            var pct = document.getElementById('subtitle-menu-pct');
            var statusEl = document.getElementById('subtitle-menu-status');
            var detailEl = document.getElementById('subtitle-menu-detail');

            var progress = data.progress || 0;
            if (bar) bar.style.width = progress + '%';
            if (pct) pct.textContent = Math.round(progress) + '%';

            var statusText = '处理中...';
            if (data.status === 'queued') statusText = '排队中...';
            else if (data.status === 'running') statusText = '生成中...';
            else if (data.status === 'completed') statusText = '已完成';
            else if (data.status === 'failed') statusText = '失败';
            else if (data.status === 'cancelled') statusText = '已取消';
            if (statusEl) statusEl.textContent = statusText;
            if (detailEl) detailEl.textContent = data.detail || '';

            if (data.status === 'completed') {
                stopSubtitleMenuPolling();
                setTimeout(function() {
                    subtitleTaskId = null;
                    updateSubtitleMenuProgress();
                    checkSubtitleStatus();
                }, 2000);
            } else if (data.status === 'failed' || data.status === 'cancelled') {
                stopSubtitleMenuPolling();
                setTimeout(function() {
                    subtitleTaskId = null;
                    updateSubtitleMenuProgress();
                }, 3000);
            }
        }).catch(function() {});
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

function cancelSubtitleTaskFromMenu() {
    if (subtitleTaskId) {
        fetch('/api/video/subtitle/cancel', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ task_id: subtitleTaskId })
        }).catch(function() {});
    }
}

function showSubtitleProgress(taskId) {
    var modal = document.getElementById('subtitle-progress-modal');
    if (!modal) return;
    modal.classList.add('show');

    function poll() {
        fetch('/api/video/subtitle/progress', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ task_id: taskId })
        }).then(function(r) { return r.json(); }).then(function(data) {
            var pbar = document.getElementById('subtitle-pbar');
            var pinfo = document.getElementById('subtitle-pinfo');
            var pdetail = document.getElementById('subtitle-pdetail');
            var logBox = document.getElementById('subtitle-log-box');

            if (pbar) pbar.style.width = (data.progress || 0) + '%';
            if (pinfo) pinfo.textContent = data.status || '处理中...';
            if (pdetail) pdetail.textContent = data.detail || '';

            // 更新日志区域
            if (logBox && data.logs && data.logs.length > 0) {
                var wasAtBottom = logBox.scrollHeight - logBox.scrollTop - logBox.clientHeight < 30;
                logBox.innerHTML = data.logs.map(function(l) {
                    var color = '#aaa';
                    if (l.indexOf('完成') >= 0 || l.indexOf('成功') >= 0) color = '#4caf50';
                    else if (l.indexOf('失败') >= 0 || l.indexOf('错误') >= 0 || l.indexOf('异常') >= 0) color = '#f85149';
                    else if (l.indexOf('进度') >= 0) color = '#5b9cf5';
                    else if (l.indexOf('翻译') >= 0) color = '#ffa500';
                    return '<div style="color:' + color + ';">' + l + '</div>';
                }).join('');
                if (wasAtBottom) {
                    logBox.scrollTop = logBox.scrollHeight;
                }
            }

            if (data.status === 'completed') {
                clearInterval(pollTimer);
                if (pinfo) pinfo.textContent = '✅ 字幕生成完成！';
                if (pdetail) pdetail.textContent = '';
                setTimeout(function() {
                    modal.classList.remove('show');
                    checkSubtitleStatus();
                }, 2000);
            } else if (data.status === 'failed') {
                clearInterval(pollTimer);
                if (pinfo) pinfo.textContent = '❌ 生成失败';
                if (pdetail) pdetail.textContent = data.error || '未知错误';
            } else if (data.status === 'cancelled') {
                clearInterval(pollTimer);
                if (pinfo) pinfo.textContent = '已取消';
            }
        }).catch(function() {
            setTimeout(poll, 1000);
        });
    }

    var pollTimer = setInterval(poll, 1000);
    poll();
}

function closeSubtitleProgress(e) {
    if (e && e.target.id !== 'subtitle-progress-modal' && !e.target.classList.contains('modal-close')) return;
    document.getElementById('subtitle-progress-modal').classList.remove('show');
}

function cancelSubtitleTask() {
    if (subtitleTaskId) {
        fetch('/api/video/subtitle/cancel', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ task_id: subtitleTaskId })
        }).catch(function() {});
    }
    document.getElementById('subtitle-progress-modal').classList.remove('show');
}

// ===== 联网字幕搜索 =====
function checkOnlineSubtitleStatus() {
    fetch('/api/subtitle/status').then(function(r) { return r.json(); }).then(function(data) {
        _onlineSubtitleEnabled = data.online_subtitle_enabled !== false;
        updateOnlineSubtitleVisibility();
    }).catch(function() {
        _onlineSubtitleEnabled = true;
        updateOnlineSubtitleVisibility();
    });
}

function updateOnlineSubtitleVisibility() {
    var display = _onlineSubtitleEnabled ? '' : 'none';
    var menuItems = document.querySelectorAll('[onclick="showOnlineSubtitleView()"]');
    menuItems.forEach(function(el) { el.style.display = display; });
}

function showOnlineSubtitleView() {
    if (!_onlineSubtitleEnabled) return;
    var mainView = document.getElementById('subtitle-menu-main');
    var onlineView = document.getElementById('subtitle-menu-online');
    var title = document.getElementById('subtitle-menu-title');
    if (!mainView || !onlineView) return;
    mainView.style.display = 'none';
    onlineView.style.display = 'block';
    if (title) title.innerHTML = '<img src="/icons/ic_search.svg" alt="" class="icon-sm"> 联网搜索字幕';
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
    if (!mainView) return;
    mainView.style.display = 'block';
    if (onlineView) onlineView.style.display = 'none';
    if (filesView) filesView.style.display = 'none';
    if (title) title.textContent = '字幕';
}

function showSubtitleFileListView() {
    var mainView = document.getElementById('subtitle-menu-main');
    var filesView = document.getElementById('subtitle-menu-files');
    var title = document.getElementById('subtitle-menu-title');
    if (!mainView || !filesView) return;
    mainView.style.display = 'none';
    filesView.style.display = 'block';
    if (title) title.innerHTML = '<img src="/icons/ic_folder.svg" alt="" class="icon-sm"> 选择字幕文件';
    loadSubtitleFileList();
}

function loadSubtitleFileList() {
    var listEl = document.getElementById('subtitle-file-list');
    if (!listEl) return;
    listEl.innerHTML = '<div style="padding:32px;text-align:center;color:var(--text3);font-size:13px;">加载中...</div>';
    fetch('/api/video/subtitle/list', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ video_path: currentVideoPath })
    }).then(function(r) { return r.json(); }).then(function(data) {
        var files = data.files || [];
        _availableSubtitleFiles = files;
        renderSubtitleFileList(files);
    }).catch(function(err) {
        listEl.innerHTML = '<div style="padding:32px;text-align:center;color:var(--danger);font-size:13px;">加载失败</div>';
    });
}

function renderSubtitleFileList(files) {
    var listEl = document.getElementById('subtitle-file-list');
    if (!listEl) return;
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
    if (!f || !f.url) return;
    loadSpecificSubtitle(f.filename, f.url);
    closeSubtitleMenu();
}

function searchOnlineSubtitles() {
    var input = document.getElementById('online-sub-search-input');
    var keyword = input ? input.value.trim() : '';
    if (!keyword && currentVideoPath) {
        keyword = decodeURIComponent(currentVideoPath.split('/').pop().replace(/\.[^.]+$/, ''));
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
    }).then(function(r) { return r.json(); }).then(function(data) {
        btn.disabled = false;
        btn.textContent = '搜索';
        if (data.success && data.subtitles && data.subtitles.length > 0) {
            _onlineSubtitles = data.subtitles;
            renderOnlineSubtitleResults();
            statusEl.textContent = '找到 ' + data.count + ' 个字幕';
        } else {
            _onlineSubtitles = [];
            resultEl.innerHTML = '<div style="padding:32px;text-align:center;color:var(--text3);font-size:13px;">未找到字幕</div>';
            statusEl.textContent = '未找到匹配的字幕';
        }
    }).catch(function(err) {
        btn.disabled = false;
        btn.textContent = '搜索';
        resultEl.innerHTML = '<div style="padding:32px;text-align:center;color:var(--danger);font-size:13px;">搜索失败</div>';
        statusEl.textContent = '网络错误';
    });
}

function renderOnlineSubtitleResults() {
    var list = document.getElementById('online-sub-result');
    if (!list) return;
    var html = '';
    for (var i = 0; i < _onlineSubtitles.length; i++) {
        var s = _onlineSubtitles[i];
        var langs = (s.languages || []).join(' / ');
        var mtTag = s.mt ? '<span style="padding:2px 6px;background:rgba(255,180,0,0.15);color:#ffb400;border-radius:4px;font-size:11px;margin-left:6px;">机翻</span>' : '';
        var extTag = '<span style="padding:2px 6px;background:var(--glass);border-radius:4px;font-size:11px;color:var(--text2);margin-left:6px;">' + (s.ext || 'srt').toUpperCase() + '</span>';
        var srcTag = '';
        if (s.source === 'avsubtitles') {
            srcTag = '<span style="padding:2px 6px;background:rgba(91,156,245,0.15);color:var(--accent);border-radius:4px;font-size:11px;margin-left:6px;">AVSub</span>';
        } else if (s.source === 'opensubtitles') {
            srcTag = '<span style="padding:2px 6px;background:rgba(46,204,113,0.15);color:#2ecc71;border-radius:4px;font-size:11px;margin-left:6px;">OSub</span>';
        } else if (s.source === 'shooter') {
            srcTag = '<span style="padding:2px 6px;background:rgba(155,89,182,0.15);color:#9b59b6;border-radius:4px;font-size:11px;margin-left:6px;">射手</span>';
        } else {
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

function downloadAndLoadOnlineSubtitle(index) {
    var sub = _onlineSubtitles[index];
    if (!sub) return;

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
    .then(function(r) { return r.json(); })
    .then(function(data) {
        if (data.success && data.url) {
            var label = (sub.languages && sub.languages.length ? sub.languages.join('/') + ' - ' : '') + '在线字幕';
            loadSpecificSubtitle(label, data.url);
            closeSubtitleMenu();
            showAlert('字幕已下载并加载');
            checkSubtitleStatus();
        } else {
            statusEl.textContent = '下载失败: ' + (data.error || '未知错误');
            showAlert(data.error || '下载失败');
        }
    })
    .catch(function(err) {
        showAlert('下载失败: ' + (err.message || '网络错误'));
    });
}

// ===== videojs 初始化（仅 videojs 页面执行）=====
if (!document.getElementById('xg-player')) {
    // 页面加载时检查状态
    checkOnlineSubtitleStatus();
    // 启动
    loadVideos();
}

// ========================================================================
// xgplayer 集成（来自 player_swipe_xg_inline.js）
// 仅在 xgplayer 页面生效，以 window 赋值形式覆盖 videojs 同名函数
// ========================================================================
if (document.getElementById('xg-player')) {

    // ===== 画质状态（复用 PC 播放器画质逻辑） =====
    let swipeCurrentQuality = '';
    let swipeCurrentBitrate = '';
    let swipeCurrentFps = '';
    let swipeCurrentVariantApplied = '';
    let swipeQualityBitrateDebounce = null;

    // showToast 已统一由 utils.js 提供（自动识别 #toast 元素），此处不再重复定义。

    window.goBack = function() {
        // 退出前彻底销毁播放器与音效引擎，避免 WebRTC 流/音频图残留导致退出后仍有声音
        try { if (window.XgPlayerHelper) XgPlayerHelper.destroyPlayer(); } catch (e) {}
        if (document.referrer && document.referrer.indexOf('/login') === -1) {
            history.back();
        } else {
            location.href = '/video';
        }
    };

    window.enterSwipeFloatingMode = function() {
        const player = XgPlayerHelper.getPlayer();
        if (!player) return;
        let videoEl = null;
        try { videoEl = player.video || document.querySelector('#xg-player video'); } catch (e) {}
        if (!videoEl) return;
        const currentVideo = videoList[currentIndex];
        const state = {
            active: true,
            videoPath: currentVideo ? currentVideo.path : '',
            videoName: currentVideo ? currentVideo.name : '',
            url: videoEl.src || '',
            currentTime: videoEl.currentTime || 0,
            playing: !videoEl.paused
        };
        FloatingPlayer.enterFloatingMode(state);
    };

    window.bootstrap = async function() {
        await loadVideoList();
        await loadPlaylists();
        initSwipeGesture();
        if (videoList.length > 0) {
            await loadVideo(currentIndex);
        } else {
            showError('暂无视频');
        }
        // 初始显示控件，3秒后自动隐藏
        showSwipeControls();
    };

    window.loadVideoList = async function() {
        try {
            const resp = await fetch('/api/video/list');
            const data = await resp.json();
            videoList = data.videos || [];
            videoList.forEach(v => {
                v.displayName = v.title || v.name || v.path.split('/').pop().split('\\').pop();
            });
            renderQueueList();
        } catch (e) {
            console.error('加载视频列表失败:', e);
        }
    };

    window.loadPlaylists = async function() {
        try {
            const resp = await fetch('/api/video/queues?include_series=1');
            const data = await resp.json();
            allPlaylists = (data.queues || []).concat(data.series || []);
        } catch (e) {
            console.error('加载队列失败:', e);
        }
    };

    window.loadVideo = async function(index) {
        if (index < 0 || index >= videoList.length) {
            if (index >= videoList.length) showToast('已经是最后一个视频');
            if (index < 0) showToast('已经是第一个视频');
            return;
        }

        stopPreload();
        currentIndex = index;
        const video = videoList[index];
        const startTime = await XgPlayerHelper.getProgress(video.path);

        document.getElementById('swipe-video-name').textContent = video.displayName;

        const options = {
            videoName: video.displayName,
            startTime: startTime,
            enableHistory: true,
            autoplay: true,
            ignores: ['cssFullscreen'],
            onEnded: () => {
                setTimeout(() => nextVideo(), 500);
            }
        };

        XgPlayerHelper.destroyPlayer();
        // 切换视频前先禁用滤镜（清理旧 canvas）
        if (window.FilterModule && FilterModule.disableFilter) {
            FilterModule.disableFilter();
        }
        // 重置双指缩放
        if (window._resetSwipeTransform) {
            window._resetSwipeTransform();
        }
        const player = await XgPlayerHelper.initPlayer('xg-player', video.path, options);

        // 书签：与手机播放页/PC 共用同一套后端（实现见 player_swipe/bookmarks.js）
        try { if (window.swLoadBookmarks) await swLoadBookmarks(); } catch (e) {}

        // APK 原生播放器已接管播放，不走错误分支
        if (player && player.__nativeHandled) {
            await checkFavoriteStatus(video.path);
            updateProgressDisplay();
            showToast('原生播放器已打开');
            return;
        }

        if (!player) {
            // 刷视频模式下遇到无法播放的视频（如 mpeg4 编码），显示提示并自动跳到下一个
            showToast('该视频编码不支持，自动跳过');
            setTimeout(() => {
                if (currentIndex < videoList.length - 1) {
                    loadVideo(currentIndex + 1);
                } else {
                    showError('没有更多可播放的视频');
                }
            }, 1500);
            return;
        }

        await checkFavoriteStatus(video.path);
        await preloadNextVideo();
        updateProgressDisplay();

        // 同步当前 token / 画质状态，供画质菜单使用
        syncSwipeQualityState();
    };

    // 同步画质状态：从 XgPlayerHelper / WebRTCPlayer 读取当前档位与元数据
    function syncSwipeQualityState() {
        try {
            if (window.XgPlayerHelper) {
                swipeCurrentQuality = XgPlayerHelper.getQuality() || swipeCurrentQuality || '原画';
            }
        } catch (e) {}
        updateSwipeQualityHint();
    }

    function updateSwipeQualityHint() {
        const hint = document.getElementById('swipe-quality-hint');
        if (!hint) return;
        let text = swipeCurrentQuality || '画质';
        if (swipeCurrentBitrate) text += ' ' + swipeCurrentBitrate;
        if (swipeCurrentFps) text += ' ' + swipeCurrentFps + 'fps';
        hint.textContent = text;
    }

    window.updateProgressDisplay = function() {
        const player = XgPlayerHelper.getPlayer();
        if (!player) return;

        const update = () => {
            // WebRTC 直推：无 MediaSource，浏览器不知道总时长，duration/currentTime 需从
            // WebRTCPlayer 读（player.currentTime 已被 seek 劫持为逻辑时间，也可用）
            let cur, dur;
            if (window.WebRTCPlayer && XgPlayerHelper.isWebRTC && XgPlayerHelper.isWebRTC()) {
                cur = WebRTCPlayer.getCurrentTime() || 0;
                dur = WebRTCPlayer.getDuration() || 0;
            } else {
                cur = player.currentTime || 0;
                dur = player.duration || 0;
            }
            document.getElementById('swipe-current-time').textContent = formatTime(cur);
            document.getElementById('swipe-duration').textContent = formatTime(dur);
            if (dur > 0) {
                const pct = Math.min(100, (cur / dur) * 100);
                document.getElementById('swipe-progress-bar').style.width = pct + '%';
            }
        };

        player.on('timeupdate', update);
        update();
    };

    window.seekTo = function(event) {
        const player = XgPlayerHelper.getPlayer();
        if (!player) return;
        const rect = event.currentTarget.getBoundingClientRect();
        const pct = (event.clientX - rect.left) / rect.width;
        let dur;
        if (window.WebRTCPlayer && XgPlayerHelper.isWebRTC && XgPlayerHelper.isWebRTC()) {
            dur = WebRTCPlayer.getDuration() || 0;
        } else {
            dur = player.duration || 0;
        }
        player.currentTime = pct * (dur || 1);
    };

    window.togglePlay = function() {
        const player = XgPlayerHelper.getPlayer();
        if (!player) return;
        if (player.paused) {
            player.play();
        } else {
            player.pause();
        }
    };

    window.nextVideo = function() {
        if (currentIndex < videoList.length - 1) {
            loadVideo(currentIndex + 1);
        } else {
            showToast('已到最后一个视频');
        }
    };

    window.prevVideo = function() {
        if (currentIndex > 0) {
            loadVideo(currentIndex - 1);
        } else {
            showToast('已到第一个视频');
        }
    };

    window.preloadNextVideo = async function() {
        // WebRTC 直推模式：下一视频必须 token+信令建会话，无法像 HLS 那样预取 URL，
        // 跳过 hls_play 预取（避免无效请求）
        if (window.WebRTCPlayer && XgPlayerHelper.isWebRTC && XgPlayerHelper.isWebRTC()) {
            stopPreload();
            return;
        }

        const nextIdx = currentIndex + 1;
        if (nextIdx >= videoList.length) return;

        stopPreload();
        preloadIndex = nextIdx;

        try {
            const fromSeries = getQueryParam('from_series') === '1';
            const resp = await fetch('/api/video/hls_play', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ video_path: videoList[nextIdx].path, from_series: fromSeries })
            });
            const data = await resp.json();
            if (data.url) {
                const link = document.createElement('link');
                link.rel = 'prefetch';
                link.href = data.url;
                document.head.appendChild(link);
            }
        } catch (e) {
            // 静默失败
        }
    };

    window.stopPreload = function() {
        if (preloadAbort) {
            preloadAbort();
            preloadAbort = null;
        }
        preloadIndex = -1;
    };

    window.showError = function(msg) {
        const wrap = document.getElementById('swipe-video-wrap');
        wrap.innerHTML = `
            <div class="player-error-overlay">
                <div class="player-error-icon"><img src="/icons/ic_warning.svg" alt="" class="icon-xl"></div>
                <div class="player-error-text">${msg}</div>
                <button class="player-error-btn" onclick="bootstrap()">重试</button>
            </div>
        `;
    };

    window.toggleFavorite = async function() {
        const video = videoList[currentIndex];
        if (!video) return;

        const result = await XgPlayerHelper.toggleFavorite(video.path);
        if (result && result.success !== false) {
            isFavorited = !isFavorited;
            updateFavoriteUI();
            showToast(isFavorited ? '已收藏' : '已取消收藏');
        }
    };

    window.checkFavoriteStatus = async function(path) {
        const result = await XgPlayerHelper.checkFavorite(path);
        isFavorited = !!result.favorited;
        updateFavoriteUI();
    };

    window.updateFavoriteUI = function() {
        const btn = document.getElementById('favorite-btn');
        if (btn) btn.classList.toggle('active', isFavorited);
    };

    window.toggleQueuePanel = function() {
        const overlay = document.getElementById('swipe-queue-overlay');
        overlay.classList.toggle('show');
        renderQueueList();
    };

    window.closeQueuePanel = function(e) {
        if (e && e.target.id !== 'swipe-queue-overlay') return;
        document.getElementById('swipe-queue-overlay').classList.remove('show');
    };

    window.switchQueueTab = function(tab) {
        document.querySelectorAll('.swipe-queue-tab').forEach(t => t.classList.remove('active'));
        event.target.classList.add('active');
        renderQueueList();
    };

    window.renderQueueList = function() {
        const listEl = document.getElementById('swipe-queue-list');
        const titleEl = document.getElementById('swipe-queue-title');
        const countEl = document.getElementById('swipe-queue-count');
        const activeTab = document.querySelector('.swipe-queue-tab.active').textContent;

        if (activeTab === '我的列表' || activeTab === '队列') {
            titleEl.textContent = '我的队列';
            countEl.textContent = allPlaylists.length;

            if (!allPlaylists.length) {
                listEl.innerHTML = '<div class="mp-bookmark-empty" style="padding:32px;text-align:center;">暂无队列</div>';
                return;
            }

            listEl.innerHTML = allPlaylists.map(pl => {
                const isSeries = pl.type === 'series';
                const icon = isSeries ? 'ic_book.svg' : 'ic_clipboard.svg';
                const nameSuffix = isSeries ? ' [系列]' : '';
                return `
                    <div class="swipe-playlist-item" onclick="loadPlaylist('${pl.id}','${isSeries ? 'series' : 'queue'}')">
                        <div class="swipe-playlist-icon"><img src="/icons/${icon}" alt="" class="icon-sm"></div>
                        <div class="swipe-playlist-info">
                            <div class="swipe-playlist-name">${escapeHtml(pl.name)}${nameSuffix}</div>
                            <div class="swipe-playlist-meta">${pl.video_count || 0} 个视频</div>
                        </div>
                        ${isSeries ? '' : `<button class="swipe-playlist-del" onclick="event.stopPropagation();deletePlaylist('${pl.id}')">✕</button>`}
                    </div>
                `;
            }).join('');
        } else {
            titleEl.textContent = '全部视频';
            countEl.textContent = videoList.length;

            listEl.innerHTML = videoList.map((v, idx) => {
                const isActive = idx === currentIndex;
                return `
                    <div class="swipe-queue-item ${isActive ? 'active' : ''}" onclick="jumpToVideo(${idx})">
                        <span class="swipe-queue-num">${idx + 1}</span>
                        <span class="swipe-queue-name">${escapeHtml(v.displayName)}</span>
                    </div>
                `;
            }).join('');
        }
    };

    window.jumpToVideo = function(idx) {
        closeQueuePanel();
        loadVideo(idx);
    };

    window.loadPlaylist = async function(playlistId, queueType) {
        closeQueuePanel();
        try {
            // 按类型选择接口：series 走系列接口，queue 走队列接口
            const url = queueType === 'series'
                ? '/api/video/series/' + playlistId
                : '/api/video/queues/' + playlistId;
            const resp = await fetch(url);
            const data = await resp.json();
            // 系列返回 {series:{videos}}，队列返回 {videos}
            const videos = data.videos || (data.series && data.series.videos) || [];
            if (videos.length) {
                videoList = videos.map(v => ({
                    ...v,
                    displayName: v.title || v.name || v.path.split('/').pop().split('\\').pop()
                }));
                currentIndex = 0;
                currentPlaylistId = playlistId;
                await loadVideo(0);
                showToast(`已切换到队列: ${data.name || data.series.name || ''}`);
            } else {
                showToast('该队列没有视频');
            }
        } catch (e) {
            showToast('加载队列失败');
        }
    };

    window.deletePlaylist = async function(playlistId) {
        if (!confirm('确定删除此队列？')) return;
        try {
            const resp = await fetch('/api/video/queues/' + playlistId, { method: 'DELETE' });
            const data = await resp.json();
            if (data.success) {
                await loadPlaylists();
                renderQueueList();
                showToast('队列已删除');
            }
        } catch (e) {
            showToast('删除失败');
        }
    };

    window.openVideoPicker = function() {
        closeQueuePanel();
        loadAllVideos();
        document.getElementById('swipe-picker-overlay').classList.add('show');
    };

    window.closeVideoPicker = function(e) {
        if (e && e.target.id !== 'swipe-picker-overlay') return;
        document.getElementById('swipe-picker-overlay').classList.remove('show');
    };

    window.loadAllVideos = async function() {
        try {
            const resp = await fetch('/api/video/list');
            const data = await resp.json();
            allVideos = data.videos || [];
            allVideos.forEach(v => {
                v.displayName = v.name || v.path.split('/').pop().split('\\').pop();
            });
            pickerFilters = [...new Set(allVideos.map(v => v.category || '未分类'))];
            renderPickerFilters();
            renderPickerList();
        } catch (e) {
            console.error('加载视频失败:', e);
        }
    };

    window.renderPickerFilters = function() {
        const container = document.getElementById('swipe-picker-filters');
        container.innerHTML = pickerFilters.map(f => `
            <span class="swipe-filter-tag" onclick="togglePickerFilter('${escapeHtml(f)}')">${escapeHtml(f)}</span>
        `).join('');
    };

    window.togglePickerFilter = function(filter) {
        const el = event.target;
        el.classList.toggle('active');
        renderPickerList();
    };

    window.filterPickerVideos = function() {
        pickerSearch = document.getElementById('swipe-picker-input').value.toLowerCase();
        renderPickerList();
    };

    window.renderPickerList = function() {
        const list = document.getElementById('swipe-picker-list');
        const activeFilters = Array.from(document.querySelectorAll('.swipe-filter-tag.active')).map(el => el.textContent);

        let filtered = allVideos.filter(v => {
            const matchSearch = !pickerSearch || v.displayName.toLowerCase().includes(pickerSearch);
            const matchFilter = activeFilters.length === 0 || activeFilters.includes(v.category || '未分类');
            return matchSearch && matchFilter;
        });

        list.innerHTML = filtered.map(v => {
            const isSelected = selectedVideos.some(sv => sv.path === v.path);
            return `
                <div class="swipe-picker-item ${isSelected ? 'selected' : ''}" onclick="togglePickerVideo('${v.path}', '${escapeHtml(v.displayName)}')">
                    <span class="swipe-picker-check"></span>
                    <span class="swipe-picker-name">${escapeHtml(v.displayName)}</span>
                    <span class="swipe-picker-meta">${v.category || '未分类'}</span>
                </div>
            `;
        }).join('');

        updatePickerStats();
    };

    window.togglePickerVideo = function(path, name) {
        const idx = selectedVideos.findIndex(v => v.path === path);
        if (idx >= 0) {
            selectedVideos.splice(idx, 1);
        } else {
            selectedVideos.push({ path, name });
        }
        renderPickerList();
    };

    window.toggleAllPickerVideos = function() {
        const activeFilters = Array.from(document.querySelectorAll('.swipe-filter-tag.active')).map(el => el.textContent);
        const filtered = allVideos.filter(v => {
            const matchSearch = !pickerSearch || v.displayName.toLowerCase().includes(pickerSearch);
            const matchFilter = activeFilters.length === 0 || activeFilters.includes(v.category || '未分类');
            return matchSearch && matchFilter;
        });

        if (selectedVideos.length === filtered.length) {
            selectedVideos = [];
        } else {
            selectedVideos = filtered.map(v => ({ path: v.path, name: v.displayName }));
        }
        renderPickerList();
    };

    window.updatePickerStats = function() {
        document.getElementById('swipe-picker-stats').textContent = `已选 ${selectedVideos.length} 个`;
        document.querySelector('.swipe-picker-confirm').disabled = selectedVideos.length === 0;
    };

    window.confirmCreatePlaylist = function() {
        closeVideoPicker();
        showCustomDialog('新建播放列表', '请输入播放列表名称:', true, (name) => {
            if (!name.trim()) {
                showToast('请输入名称');
                return;
            }
            createPlaylist(name.trim());
        });
    };

    window.createPlaylist = async function(name) {
        try {
            const resp = await fetch('/api/video/queues', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    name: name,
                    videos: selectedVideos.map(v => v.path)
                })
            });
            const data = await resp.json();
            if (data.success) {
                showToast('播放列表创建成功');
                selectedVideos = [];
                await loadPlaylists();
            } else {
                showToast((data.error) || '创建失败');
            }
        } catch (e) {
            showToast('创建失败');
        }
    };

    window.showCustomDialog = function(title, body, hasInput, callback) {
        document.getElementById('custom-dialog-title').textContent = title;
        document.getElementById('custom-dialog-body').textContent = body;
        const inputWrap = document.getElementById('custom-dialog-input-wrap');
        inputWrap.style.display = hasInput ? 'block' : 'none';
        if (hasInput) {
            document.getElementById('custom-dialog-input').value = '';
        }
        customDialogCallback = callback;
        document.getElementById('custom-dialog-overlay').style.display = 'flex';
    };

    window.closeCustomDialog = function() {
        document.getElementById('custom-dialog-overlay').style.display = 'none';
        customDialogCallback = null;
    };

    window.confirmCustomDialog = function() {
        if (customDialogCallback) {
            const input = document.getElementById('custom-dialog-input').value;
            customDialogCallback(input);
        }
        closeCustomDialog();
    };

    // 第一组字幕菜单函数（subtitle-menu-modal 版本）
    window.toggleSubtitleMenu = function() {
        document.getElementById('subtitle-menu-modal').classList.add('show');
    };

    window.closeSubtitleMenu = function(e) {
        if (e && e.target.id !== 'subtitle-menu-modal' && !e.target.classList.contains('modal-close')) return;
        document.getElementById('subtitle-menu-modal').classList.remove('show');
    };

    window.requestSubtitle = async function() {
        closeSubtitleMenu();
        const video = videoList[currentIndex];
        if (!video) return;

        // vivo 插件可用时先弹「识别引擎 + 源语言」对话框；否则维持旧版一键默认提交
        const vivoReady = await _swEnsureVivoReady();
        if (vivoReady) {
            _swOpenAiDialog();
            return;
        }

        showToast('已提交字幕生成请求');
        try {
            const result = await XgPlayerHelper.requestSubtitle(video.path);
            if (result && result.success !== false) {
                showToast('字幕生成中...');
            } else {
                showToast((result && result.error) || '请求失败');
            }
        } catch (e) {
            showToast('请求失败');
        }
    };

    // ===== 刷视频：AI 字幕识别引擎（vivo 插件可选） =====
    let _swVivoReady = false;
    let _swVivoChecked = false;

    // 源语种能力由 VivoCaps 提供（后端下发，随插件版本更新）；模块未引入则不禁用
    function _swVivoAllows(lang) {
        return (typeof VivoCaps !== 'undefined') ? VivoCaps.allows(lang) : true;
    }

    function _swEnsureVivoReady() {
        if (_swVivoChecked) return Promise.resolve(_swVivoReady);
        _swVivoChecked = true;
        if (typeof VivoCaps === 'undefined') return Promise.resolve(false);
        return new Promise(function(resolve) {
            VivoCaps.load(function(caps) {
                _swVivoReady = !!caps;
                resolve(_swVivoReady);
            });
        });
    }

    function _swOpenAiDialog() {
        const m = document.getElementById('sw-ai-subtitle-modal');
        if (!m) return;
        m.style.display = 'flex';
        const ew = document.getElementById('sw-ai-engine-wrap');
        if (ew && _swVivoReady) ew.style.display = 'block';
        window.onSwAiEngineChange();
    }

    window.closeSwAiSubtitle = function(e) {
        if (e && e.target !== document.getElementById('sw-ai-subtitle-modal') &&
            !(e.target.classList && e.target.classList.contains('modal-close'))) return;
        const m = document.getElementById('sw-ai-subtitle-modal');
        if (m) m.style.display = 'none';
    };

    window.onSwAiEngineChange = function() {
        const sel = document.getElementById('sw-ai-engine');
        const vivo = _swVivoReady && sel && sel.value === 'vivo';
        const langSel = document.getElementById('sw-ai-source-lang');
        if (langSel) {
            for (let i = 0; i < langSel.options.length; i++) {
                const opt = langSel.options[i];
                opt.disabled = vivo && !_swVivoAllows(opt.value);
            }
            if (vivo && langSel.value && !_swVivoAllows(langSel.value)) {
                langSel.value = '';   // 回落自动检测
            }
        }
        const hint = document.getElementById('sw-ai-engine-hint');
        if (hint) {
            hint.textContent = vivo
                ? ((typeof VivoCaps !== 'undefined') ? VivoCaps.hint() : '')
                : '';
        }
    };

    window.confirmSwAiSubtitle = async function() {
        const video = videoList[currentIndex];
        if (!video) return;
        const langSel = document.getElementById('sw-ai-source-lang');
        const engSel = document.getElementById('sw-ai-engine');
        const sourceLang = langSel ? langSel.value : '';
        const provider = (_swVivoReady && engSel && engSel.value === 'vivo') ? 'vivo' : 'local';
        const m = document.getElementById('sw-ai-subtitle-modal');
        if (m) m.style.display = 'none';

        const payload = { video_path: video.path };
        if (sourceLang) payload.source_lang = sourceLang;
        if (provider === 'vivo') payload.provider = 'vivo';
        showToast('已提交字幕生成请求');
        try {
            const resp = await fetch('/api/video/subtitle/request', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(payload)
            });
            const data = await resp.json();
            if (data && data.success !== false) {
                showToast('字幕生成中...');
            } else {
                showToast((data && data.error) || '请求失败');
            }
        } catch (e) {
            showToast('请求失败');
        }
    };

    window.disableSubtitles = function() {
        const player = XgPlayerHelper.getPlayer();
        if (player && player.tracks) {
            try {
                player.tracks.forEach(t => { if (t.kind === 'subtitles') t.mode = 'disabled'; });
            } catch (e) {}
        }
        showToast('已关闭字幕');
        closeSubtitleMenu();
    };

    window.refreshSubtitleStatus = function() {
        closeSubtitleMenu();
        showToast('已刷新');
    };

    // ===== 右上角更多（面包屑）菜单 =====
    window.toggleMoreMenu = function() {
        const menu = document.getElementById('swipe-more-menu');
        if (!menu) return;
        if (menu.classList.contains('show')) {
            closeMoreMenu();
        } else {
            menu.classList.add('show');
            // 点击外部关闭
            setTimeout(() => {
                document.addEventListener('click', outsideCloseMore, { once: true });
            }, 0);
        }
    };
    window.closeMoreMenu = function() {
        const menu = document.getElementById('swipe-more-menu');
        if (menu) menu.classList.remove('show');
        document.removeEventListener('click', outsideCloseMore);
    };
    window.outsideCloseMore = function(e) {
        const wrap = document.querySelector('.swipe-more-wrap');
        if (wrap && !wrap.contains(e.target)) {
            closeMoreMenu();
        }
    };

    // ===== 字幕/滤镜/音效菜单（底部浮动面板）=====

    // 第二组字幕菜单函数（sw-sub-popover 版本，覆盖上面的 subtitle-menu-modal 版本）
    window.toggleSubtitleMenu = function() {
        const pop = document.getElementById('sw-sub-popover');
        const mask = document.getElementById('sw-sub-mask');
        if (!pop) return;
        if (pop.classList.contains('show')) {
            pop.classList.remove('show');
            if (mask) mask.classList.remove('show');
        } else {
            pop.classList.add('show');
            if (mask) mask.classList.add('show');
            refreshSwSubtitleList();
        }
    };
    window.closeSubtitleMenu = function() {
        const pop = document.getElementById('sw-sub-popover');
        const mask = document.getElementById('sw-sub-mask');
        if (pop) pop.classList.remove('show');
        if (mask) mask.classList.remove('show');
    };
    window.refreshSwSubtitleList = function() {
        const listEl = document.getElementById('sw-sub-list');
        if (!listEl) return;
        const player = XgPlayerHelper.getPlayer();
        let html = '<div style="font-size:12px;color:var(--text2);margin-bottom:4px;">内置字幕</div>';
        let count = 0;
        try {
            const video = document.querySelector('#xg-player video');
            if (video && video.textTracks) {
                for (let i = 0; i < video.textTracks.length; i++) {
                    const t = video.textTracks[i];
                    if (t.kind === 'subtitles') {
                        count++;
                        const active = t.mode === 'showing';
                        html += '<div style="padding:8px 10px;border-radius:6px;' + (active ? 'background:var(--accent-soft);color:var(--accent);' : 'color:var(--text);') +
                            'font-size:13px;cursor:pointer;margin-bottom:4px;" onclick="selectSwSubtitle(' + i + ')">' + (t.label || ('字幕 ' + (i + 1))) + '</div>';
                    }
                }
            }
        } catch (e) {}
        if (count === 0) {
            html += '<div style="padding:12px;text-align:center;color:var(--text3);font-size:12px;">暂无字幕</div>';
        }
        // 关闭字幕选项
        html += '<div style="padding:8px 10px;border-radius:6px;color:var(--danger);font-size:13px;cursor:pointer;margin-top:4px;" onclick="disableSubtitles()">关闭字幕</div>';
        listEl.innerHTML = html;
    };
    window.selectSwSubtitle = function(index) {
        const video = document.querySelector('#xg-player video');
        if (!video || !video.textTracks) return;
        for (let i = 0; i < video.textTracks.length; i++) {
            const t = video.textTracks[i];
            if (t.kind === 'subtitles') {
                t.mode = (i === index) ? 'showing' : 'disabled';
            }
        }
        refreshSwSubtitleList();
    };

    // 滤镜标签页切换（覆盖 filter.js 默认实现，适配 sw-popover 的 sw-filter-tab/sw-filter-pane）
    window.switchFilterTab = function(tabName) {
        document.querySelectorAll('.sw-filter-tab').forEach(function(btn) {
            btn.classList.toggle('active', btn.dataset.tab === tabName);
        });
        document.querySelectorAll('.sw-filter-pane').forEach(function(pane) {
            pane.classList.toggle('active', pane.id === 'sw-tab-' + tabName);
        });
    };
    window.switchSwFilterTab = function(tabName) {
        document.querySelectorAll('.sw-filter-tab').forEach(function(btn) {
            btn.classList.toggle('active', btn.dataset.tab === tabName);
        });
        document.querySelectorAll('.sw-filter-pane').forEach(function(pane) {
            pane.classList.toggle('active', pane.id === 'sw-tab-' + tabName);
        });
    };

    window.toggleFilterMenu = function() {
        const pop = document.getElementById('sw-filter-popover');
        const mask = document.getElementById('sw-filter-mask');
        if (!pop) return;
        if (pop.classList.contains('show')) {
            pop.classList.remove('show');
            if (mask) mask.classList.remove('show');
            return;
        }
        // 同步滤镜 UI
        if (window.FilterModule) {
            const settings = FilterModule.getFilterSettings();
            if (settings && FilterModule.updateFilterUI) FilterModule.updateFilterUI(settings);
            if (FilterModule.renderPresetsList) FilterModule.renderPresetsList();
            // 初始化滑块事件
            if (!pop.dataset.inited) {
                if (FilterModule.initFilterModule) FilterModule.initFilterModule();
                pop.dataset.inited = '1';
            }
        }
        pop.classList.add('show');
        if (mask) mask.classList.add('show');
    };
    window.closeFilterMenu = function() {
        const pop = document.getElementById('sw-filter-popover');
        const mask = document.getElementById('sw-filter-mask');
        if (pop) pop.classList.remove('show');
        if (mask) mask.classList.remove('show');
    };

    // 音效
    // 懒接入：每次操作都尝试接入（与音乐播放器一致）
    // 关键修复：检测 video 元素变化（刷视频切换时 xgplayer 会创建新 video 元素）
    window.ensureSwAudioAttached = function() {
        if (!swAudioFX && window.AudioFXEngine) {
            swAudioFX = new AudioFXEngine({ storageKey: 'swipe_audio_fx' });
            swAudioFX.init();
            swAudioFX.load();
        }
        if (!swAudioFX) {
            console.warn('[刷视频音效] AudioFXEngine 未加载');
            return;
        }
        const player = XgPlayerHelper.getPlayer();
        if (!player) {
            console.warn('[刷视频音效] 播放器实例不存在');
            return;
        }
        let videoEl = null;
        try {
            videoEl = player.video || document.querySelector('#xg-player video');
        } catch (e) {
            console.warn('[刷视频音效] 获取 video 元素失败:', e);
        }
        if (!videoEl) {
            console.warn('[刷视频音效] video 元素不存在');
            return;
        }
        // 关键：检测 video 元素是否变化（刷视频切换后 xgplayer 会创建新 video 元素）
        if (swAudioAttached && swAudioFX.attached && swAudioFX.mediaEl === videoEl) return;
        if (swAudioFX.mediaEl && swAudioFX.mediaEl !== videoEl) {
            console.log('[刷视频音效] 检测到 video 元素变化，重新接入');
            swAudioAttached = false;
            try { if (swAudioFX.source) swAudioFX.source.disconnect(); } catch (e) {}
            try { swAudioFX._clearNodes(); } catch (e) {}
            swAudioFX.source = null;
            swAudioFX.mediaEl = null;
            swAudioFX.attached = false;
        }
        if (swAudioFX.ctx && swAudioFX.ctx.state === 'suspended') {
            swAudioFX.ctx.resume().catch(function(err) {
                console.warn('[刷视频音效] AudioContext resume 失败:', err);
            });
        }
        const getter = function() { try { return player.volume || 1; } catch (e) { return 1; } };
        const attachResult = swAudioFX.attach(videoEl, getter, function(success) {
            swAudioAttached = success;
            if (success) {
                console.log('[刷视频音效] 接入成功');
                const canvas = document.getElementById('fx-visualizer');
                if (canvas && swAudioFX.bindVisualizer) swAudioFX.bindVisualizer(canvas);
                try { swAudioFX.update(); } catch (e) {}
            } else {
                console.warn('[刷视频音效] 接入失败，下次操作时重试');
            }
        });
        if (attachResult === true) {
            swAudioAttached = true;
        }
    };

    window.toggleAudioMenu = function() {
        const modal = document.getElementById('vfx-modal');
        if (!modal) return;
        if (modal.style.display === 'flex') {
            closeAudioMenu();
            return;
        }
        modal.style.display = 'flex';
        ensureSwAudioAttached();
        buildSwFxUI();
    };
    window.closeAudioMenu = function() {
        const modal = document.getElementById('vfx-modal');
        if (modal) modal.style.display = 'none';
    };
    window.buildSwFxUI = function() {
        if (!swAudioFX) return;
        const geqEl = document.getElementById('fx-geq');
        if (!geqEl) return;

        // 同步主滑块当前值
        const effects = swAudioFX.effects || {};
        const sliderKeys = ['bass', 'vocal', 'treble', 'balance'];
        sliderKeys.forEach(function(key) {
            const slider = document.getElementById('fx-' + key);
            const valEl = document.getElementById('fx-' + key + '-val');
            const v = effects[key] !== undefined ? effects[key] : 0;
            if (slider) slider.value = v;
            if (valEl) valEl.textContent = key === 'balance' ? v : v + '%';
        });

        // 同步混响湿度
        const wetPct = Math.round((swAudioFX.wetGain || 0) * 100);
        const wetSlider = document.getElementById('fx-wet');
        const wetVal = document.getElementById('fx-wet-val');
        if (wetSlider) wetSlider.value = wetPct;
        if (wetVal) wetVal.textContent = wetPct + '%';

        // 构建十段 GEQ
        const freqs = AudioFXEngine.GEQ_BANDS;
        let html = '';
        for (let i = 0; i < freqs.length; i++) {
            const f = freqs[i];
            const label = f >= 1000 ? (f / 1000) + 'k' : f;
            const v = swAudioFX.geq[i] || 0;
            html += '<div style="text-align:center;">';
            html += '<div style="font-size:9px;color:var(--accent);margin-bottom:2px;" id="fx-geq-' + i + '-val">' + (v > 0 ? '+' : '') + v.toFixed(1) + '</div>';
            html += '<input type="range" min="-12" max="12" value="' + v + '" step="0.5" oninput="updateSwFxGEQ(' + i + ', this.value)" style="width:100%;height:50px;writing-mode:vertical-lr;direction:rtl;accent-color:var(--accent);">';
            html += '<div style="font-size:9px;color:var(--text3);margin-top:2px;">' + label + '</div>';
            html += '</div>';
        }
        geqEl.innerHTML = html;

        const canvas = document.getElementById('fx-visualizer');
        if (canvas && swAudioFX.bindVisualizer) swAudioFX.bindVisualizer(canvas);
    };
    window.applySwFxPreset = function(name) {
        ensureSwAudioAttached();
        if (swAudioFX && swAudioFX.applyPreset) {
            swAudioFX.applyPreset(name);
            buildSwFxUI();
        }
    };
    window.updateSwFx = function(key, value) {
        ensureSwAudioAttached();
        if (swAudioFX && swAudioFX.setEffect) {
            swAudioFX.setEffect(key, parseFloat(value));
            const valEl = document.getElementById('fx-' + key + '-val');
            if (valEl) {
                if (key === 'balance') valEl.textContent = value;
                else valEl.textContent = value + '%';
            }
        }
    };
    window.updateSwFxGEQ = function(idx, value) {
        ensureSwAudioAttached();
        if (swAudioFX && swAudioFX.setGEQBand) {
            swAudioFX.setGEQBand(idx, parseFloat(value));
            const valEl = document.getElementById('fx-geq-' + idx + '-val');
            if (valEl) {
                const v = parseFloat(value);
                valEl.textContent = (v > 0 ? '+' : '') + v.toFixed(1);
            }
        }
    };
    window.setSwFxReverb = function(preset, wet) {
        ensureSwAudioAttached();
        if (swAudioFX && swAudioFX.setReverb) {
            swAudioFX.setReverb(preset, wet);
            const wetSlider = document.getElementById('fx-wet');
            const wetVal = document.getElementById('fx-wet-val');
            const pct = Math.round(wet * 100);
            if (wetSlider) wetSlider.value = pct;
            if (wetVal) wetVal.textContent = pct + '%';
        }
    };
    window.updateSwFxWet = function(value) {
        ensureSwAudioAttached();
        if (swAudioFX && swAudioFX.setReverb) {
            const wet = parseInt(value) / 100;
            swAudioFX.setReverb(swAudioFX.reverbPreset || 'none', wet);
            const valEl = document.getElementById('fx-wet-val');
            if (valEl) valEl.textContent = value + '%';
        }
    };
    window.resetAudioFx = function() {
        ensureSwAudioAttached();
        if (swAudioFX) {
            swAudioFX.applyPreset('none');
            swAudioFX.setGEQ([0,0,0,0,0,0,0,0,0,0]);
            buildSwFxUI();
        }
    };
    window.toggleFxBypass = function() {
        ensureSwAudioAttached();
        if (swAudioFX && swAudioFX.toggleBypass) {
            const bypassed = swAudioFX.toggleBypass();
            const btn = document.getElementById('sw-fx-bypass-btn');
            if (btn) {
                btn.textContent = bypassed ? '恢复' : 'A/B 对比';
                btn.style.background = bypassed ? 'var(--accent)' : '';
                btn.style.color = bypassed ? '#fff' : '';
                btn.style.borderColor = bypassed ? 'var(--accent)' : '';
            }
        }
    };

    // ===== 画质切换（复用 PC xg.js 逻辑，UI 适配竖屏滑出面板） =====
    function getSwipeSourceBitrateKb() {
        try {
            const m = (window.WebRTCPlayer && WebRTCPlayer.getMetadata) ? WebRTCPlayer.getMetadata() : null;
            if (m && m.bitrate > 0) return Math.round(m.bitrate / 1000);
        } catch (e) {}
        return 3000;
    }

    function buildSwipeBitrateRow(bitrateKb) {
        return (
            '<div class="sw-variant-row">' +
                '<span class="sw-variant-label">码率</span>' +
                '<input type="range" class="sw-variant-slider" min="500" max="100000" step="500" value="' + bitrateKb + '" ' +
                    'oninput="document.getElementById(\'sw-bitrate-value\').textContent=this.value+\'k\';setSwipeBitrate(this.value)">' +
                '<span class="sw-variant-value" id="sw-bitrate-value">' + bitrateKb + 'k</span>' +
            '</div>' +
            '<div class="sw-variant-row">' +
                '<span class="sw-variant-label">自定义</span>' +
                '<input type="number" class="sw-bitrate-input" id="sw-bitrate-input" min="100" max="500000" step="100" placeholder="任意 kbps" ' +
                    'onchange="applySwipeBitrateInput(this.value)">' +
                '<span style="font-size:11px;color:var(--text3)">kbps</span>' +
            '</div>'
        );
    }

    window.toggleQualityPanel = function() {
        const panel = document.getElementById('sw-quality-panel');
        const mask = document.getElementById('sw-quality-mask');
        if (!panel) return;
        if (panel.classList.contains('show')) {
            closeQualityPanel();
            return;
        }
        renderSwipeQualityMenu();
        panel.classList.add('show');
        if (mask) mask.classList.add('show');
    };

    window.closeQualityPanel = function(e) {
        if (e && e.target && e.target.id !== 'sw-quality-mask' && !e.target.classList.contains('sw-quality-close')) return;
        const panel = document.getElementById('sw-quality-panel');
        const mask = document.getElementById('sw-quality-mask');
        if (panel) panel.classList.remove('show');
        if (mask) mask.classList.remove('show');
    };

    function renderSwipeQualityMenu() {
        const list = document.getElementById('sw-quality-list');
        const variant = document.getElementById('sw-quality-variant');
        const hint = document.getElementById('sw-quality-hint');
        if (!list || !variant || !hint) return;

        syncSwipeQualityState();

        // WebRTC 直推：显示档位 + 码率滑块 + 帧率
        if (window.XgPlayerHelper && XgPlayerHelper.isWebRTC && XgPlayerHelper.isWebRTC()) {
            hint.textContent = '当前为 WebRTC 直推，可自由调节码率与帧率';
            const bitrateKb = swipeCurrentBitrate ? parseInt(swipeCurrentBitrate, 10) : getSwipeSourceBitrateKb();
            const fpsOptions = [0, 60, 30, 24, 15];
            const fpsLabels = {0: '自动', 60: '60', 30: '30', 24: '24', 15: '15'};
            const fpsHtml = fpsOptions.map(function(f) {
                const active = (swipeCurrentFps ? swipeCurrentFps : 0) === f;
                return '<div class="sw-fps-chip' + (active ? ' active' : '') + '" data-fps="' + f + '" onclick="setSwipeFps(' + f + ')">' + fpsLabels[f] + '</div>';
            }).join('');

            variant.innerHTML =
                buildSwipeBitrateRow(bitrateKb) +
                '<div class="sw-variant-row"><span class="sw-variant-label">帧率</span><div class="sw-fps-group">' + fpsHtml + '</div></div>';

            const qualities = ['原画', '高清', '标清'];
            list.innerHTML = qualities.map(function(q) {
                const isActive = swipeCurrentQuality === q;
                return '<div class="sw-quality-chip' + (isActive ? ' active' : '') + '" onclick="switchSwipeQuality(\'' + q + '\')">' + q + '</div>';
            }).join('');
            return;
        }

        // HLS 已停用：raw 模式不支持画质切换
        hint.textContent = '当前为原始文件流播放，不支持在线画质切换';
        variant.innerHTML = '';
        list.innerHTML = '<div class="sw-quality-chip disabled">不支持画质切换</div>';
    }

    function buildSwipeVariantQuality(quality) {
        let v = quality;
        if (swipeCurrentBitrate) v += '_' + swipeCurrentBitrate;
        if (swipeCurrentFps) v += '_' + swipeCurrentFps + 'fps';
        return v;
    }

    window.switchSwipeQuality = async function(quality) {
        const variant = buildSwipeVariantQuality(quality);
        if (swipeCurrentQuality === quality && swipeCurrentVariantApplied === variant) {
            closeQualityPanel();
            return;
        }
        closeQualityPanel();
        showToast('切换画质: ' + quality + (swipeCurrentBitrate ? ' ' + swipeCurrentBitrate : '') + (swipeCurrentFps ? ' ' + swipeCurrentFps + 'fps' : ''));
        try {
            await XgPlayerHelper.switchQuality(variant);
            swipeCurrentQuality = quality;
            swipeCurrentVariantApplied = variant;
            syncSwipeQualityState();
            updateSwipeQualityHint();
            // 切换后延迟重接音效（视频元素可能重建）
            setTimeout(function() {
                if (typeof rebindAudioEffectAfterVideoSwitch === 'function') rebindAudioEffectAfterVideoSwitch();
            }, 800);
        } catch (e) {
            console.warn('[Swipe] 画质切换失败:', e);
            showToast('画质切换失败');
        }
    };

    window.setSwipeBitrate = function(value) {
        swipeCurrentBitrate = parseInt(value, 10) ? parseInt(value, 10) + 'k' : '';
        clearTimeout(swipeQualityBitrateDebounce);
        swipeQualityBitrateDebounce = setTimeout(function() {
            const q = swipeCurrentQuality || (window.XgPlayerHelper ? XgPlayerHelper.getQuality() : '') || '高清';
            if (q) switchSwipeQuality(q);
        }, 500);
    };

    window.applySwipeBitrateInput = function(value) {
        const v = parseInt(value, 10);
        if (!v || v < 100) return;
        setSwipeBitrate(v);
        const slider = document.querySelector('#sw-quality-variant .sw-variant-slider');
        if (slider) slider.value = v;
        const val = document.getElementById('sw-bitrate-value');
        if (val) val.textContent = v + 'k';
        const input = document.getElementById('sw-bitrate-input');
        if (input) input.value = v;
    };

    window.setSwipeFps = function(fps) {
        swipeCurrentFps = fps || '';
        document.querySelectorAll('#sw-quality-variant .sw-fps-chip').forEach(function(btn) {
            btn.classList.toggle('active', (swipeCurrentFps ? swipeCurrentFps : 0) === parseInt(btn.getAttribute('data-fps'), 10));
        });
        const q = swipeCurrentQuality || (window.XgPlayerHelper ? XgPlayerHelper.getQuality() : '') || '高清';
        if (q) switchSwipeQuality(q);
    };

    // ===== xgplayer 启动引导 =====
    // 同时支持整页加载（DOMContentLoaded）和 SPA History API 路由跳转进入
    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', function() { bootstrap(); });
    } else {
        // 延迟一帧确保 DOM 和脚本都就绪
        setTimeout(function() { bootstrap(); }, 0);
    }
}
