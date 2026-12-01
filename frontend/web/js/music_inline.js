/* music_inline.js - 从 music.html 抽取的内联 JS */
/* 抽取时间: 2026-08-04 */
/* 原内联 JS 行数: 1406 行 */
/* 注意：保留全局作用域，因 HTML 中 onclick 等内联事件需访问全局函数 */

let audio = null;
let musicList = [];
let musicDirs = [];
let currentIndex = -1;
let playMode = 'list';
let isMuted = false;
let prevVolume = 0.7;
let playQueue = [];
let queueCurrentIndex = -1;
let preloadAudio = null;
const VOLUME_KEY = 'music_volume';
const MODE_KEY = 'music_play_mode';
const QUEUE_KEY = 'music_play_queue';

const formatTime = (seconds) => {
    if (!seconds || !isFinite(seconds)) return '00:00';
    const m = Math.floor(seconds / 60);
    const s = Math.floor(seconds % 60);
    return String(m).padStart(2, '0') + ':' + String(s).padStart(2, '0');
};

const escapeHtml = (s) => {
    if (s == null) return '';
    return String(s).replace(/[&<>"']/g, ch => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[ch]);
};

const escapeAttr = (s) => escapeHtml(s);

const initAudio = () => {
    if (audio) return;
    audio = new Audio();
    audio.volume = parseFloat(localStorage.getItem(VOLUME_KEY) || '0.7');
    syncVolumeUI(audio.volume);

    audio.addEventListener('timeupdate', () => {
        if (audio.duration) {
            const pct = (audio.currentTime / audio.duration) * 100;
            document.getElementById('mp-fill').style.width = pct + '%';
            document.getElementById('mp-bar').querySelector('.mp-thumb').style.left = pct + '%';
            document.getElementById('mp-current').textContent = formatTime(audio.currentTime);
            if (pct > 80 && !preloadAudio) {
                preloadNext();
            }
        }
        if (typeof recordRecentVisit === 'function' && currentIndex >= 0 && currentIndex < musicList.length) {
            const m = musicList[currentIndex];
            recordRecentVisit('music', m.path, m.name, '', audio.currentTime || 0, audio.duration || 0);
        }
        updateLyrics();
    });

    audio.addEventListener('loadedmetadata', () => {
        document.getElementById('mp-duration').textContent = formatTime(audio.duration);
        preloadNext();
    });

    audio.addEventListener('play', () => {
        document.getElementById('btn-play').innerHTML = '<img src="/icons/ic_pause.svg" alt="" class="icon-md">';
        if (!mfx) initMfx();
        if (mfx.ctx && mfx.ctx.state === 'suspended') mfx.ctx.resume().catch(()=>{});
        if (audio && !mfxAttached) attachMfx();
        
        initMusicVisualizer();
        if (musicVisualizer) {
            musicVisualizer.connectAudio(audio);
            musicVisualizer.start();
        }
    });

    audio.addEventListener('pause', () => {
        document.getElementById('btn-play').innerHTML = '<img src="/icons/ic_play.svg" alt="" class="icon-md">';
        if (musicVisualizer) {
            musicVisualizer.stop();
        }
    });

    audio.addEventListener('ended', () => {
        playNext();
    });

    audio.addEventListener('error', () => {
        showAlert('播放失败，请重试');
        document.getElementById('btn-play').innerHTML = '<img src="/icons/ic_play.svg" alt="" class="icon-md">';
    });

    playMode = localStorage.getItem(MODE_KEY) || 'list';
    updateModeButton();
};

const loadMusicDirs = async () => {
    try {
        const res = await fetch('/api/music/dirs');
        const data = await res.json();
        musicDirs = data.dirs || [];
    } catch (e) {
        musicDirs = [];
    }
    renderMusicDirs();
};

const renderMusicDirs = () => {
    const list = document.getElementById('music-dir-list');
    if (musicDirs.length === 0) {
        list.innerHTML = '<div style="padding:12px;text-align:center;color:var(--text3);font-size:13px;">暂无目录</div>';
        return;
    }
    list.innerHTML = musicDirs.map(dir => `
        <div class="music-dir-item" onclick="navigateDir('${escapeAttr(dir.path)}', '${escapeHtml(dir.name)}')">
            <span class="dir-icon"><img src="/icons/ic_folder.svg" alt="" class="icon-sm"></span>
            <span style="flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${escapeHtml(dir.name)}</span>
        </div>
    `).join('');
};

const navigateDir = async (path, name) => {
    try {
        const params = new URLSearchParams();
        if (path) params.set('dir', path);
        const res = await fetch('/api/music/list?' + params.toString());
        const data = await res.json();
        musicList = data.files || [];
        document.getElementById('music-breadcrumb').innerHTML = '<img src="/icons/ic_music.svg" alt="" class="icon-sm"> ' + (path ? name : '全部音乐');
        document.getElementById('music-stat').textContent = '共 ' + musicList.length + ' 首';
        await loadMusicFavorites();
        renderMusicTable();
    } catch (e) {
        showAlert('加载音乐列表失败：' + e.message);
    }
};

const openMusicFromFile = async (openPath) => {
    // 从文件管理跳转而来：加载曲目所在目录列表后，匹配并自动播放
    const slash = openPath.lastIndexOf('/');
    const parent = slash > 0 ? openPath.slice(0, slash) : '';
    const showName = parent ? parent.split('/').pop() : '';
    try {
        await navigateDir(parent, showName);
    } catch (e) {
        return;
    }
    for (let i = 0; i < musicList.length; i++) {
        if (musicList[i].path === openPath) {
            playMusic(i);
            return;
        }
    }
};

const renderMusicTable = () => {
    // Vue 化后：渲染委托给 music.html 内联的 Vue 实例（MusicVueSync），保留兜底避免时序问题
    if (window.MusicVueSync && window.MusicVueSync.table) {
        window.MusicVueSync.table();
        return;
    }
    const tbody = document.getElementById('music-tbody');
    if (musicList.length === 0) {
        tbody.innerHTML = '<tr><td colspan="5" style="text-align:center;padding:40px;color:var(--text3);">暂无音乐文件</td></tr>';
        return;
    }
    tbody.innerHTML = musicList.map((m, idx) => `
        <tr class="${currentIndex === idx ? 'music-playing' : ''}" onclick="playMusic(${idx})" style="cursor:pointer;">
            <td style="width:40px;color:var(--text3);font-size:12px;">${currentIndex === idx ? '<img src="/icons/ic_music.svg" alt="" class="icon-sm">' : (idx + 1)}</td>
            <td style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap;max-width:0;" title="${escapeHtml(m.name)}">${escapeHtml(m.name)}</td>
            <td style="width:60px;font-size:12px;color:var(--text3);">${m.duration ? formatTime(m.duration) : '—'}</td>
            <td style="width:40px;text-align:center;">
                <button class="music-favorite-btn${m.is_favorite ? ' active' : ''}" onclick="event.stopPropagation(); toggleMusicFavorite('${escapeAttr(m.path)}', '${escapeHtml(m.name)}')" title="${m.is_favorite ? '取消收藏' : '收藏'}">
                    <img src="/icons/ic_star.svg" alt="" class="icon-sm">
                </button>
            </td>
            <td style="width:40px;text-align:center;">
                <button class="music-favorite-btn" onclick="event.stopPropagation(); addToQueue(musicList[${idx}])" title="添加到队列">
                    ➕
                </button>
            </td>
        </tr>
    `).join('');
};

const loadMusicFavorites = async () => {
    try {
        const res = await fetch('/api/favorites?type=music');
        const data = await res.json();
        if (data.success) {
            const favoritePaths = (data.items || []).map(item => item.path);
            musicList.forEach(m => {
                m.is_favorite = favoritePaths.indexOf(m.path) >= 0;
            });
            renderMusicTable();
        }
    } catch (e) {}
};

const toggleMusicFavorite = async (path, name) => {
    const decodedPath = decodeURIComponent(path);
    try {
        const checkRes = await fetch('/api/favorites/check?type=music&path=' + encodeURIComponent(decodedPath));
        const checkData = await checkRes.json();
        const isFavorite = checkData.success && checkData.is_favorite;
        
        let req;
        if (isFavorite) {
            req = await fetch('/api/favorites/remove', {
                method: 'DELETE',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ type: 'music', path: decodedPath })
            });
        } else {
            req = await fetch('/api/favorites/add', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    type: 'music',
                    path: decodedPath,
                    title: name
                })
            });
        }
        const data = await req.json();
        if (data.success) {
            loadMusicFavorites();
        }
    } catch (e) {
        console.error('收藏操作失败:', e);
    }
};

const playMusic = (idx) => {
    if (idx < 0 || idx >= musicList.length) return;
    currentIndex = idx;
    const m = musicList[idx];
    initAudio();

    audio.src = '/api/music/stream?path=' + encodeURIComponent(m.path);
    audio.load();
    audio.play().catch(() => {});

    document.getElementById('music-player-title').textContent = m.name;
    document.getElementById('music-player-artist').textContent = m.artist || '—';
    document.getElementById('music-player-cover').innerHTML = '<img src="/icons/ic_music.svg" alt="" class="icon-lg">';
    document.getElementById('mp-current').textContent = '00:00';
    document.getElementById('mp-duration').textContent = '00:00';
    document.getElementById('mp-fill').style.width = '0%';
    document.getElementById('mp-bar').querySelector('.mp-thumb').style.left = '0%';

    if (document.referrer && document.referrer.indexOf('/login') === -1) {
        document.title = m.name + ' - Smedia';
    }

    if (typeof recordRecentVisit === 'function') {
        recordRecentVisit('music', m.path, m.name, '', 0, m.duration || 0);
    }

    loadLyrics(m.path);
    currentLyricsIndex = -1;

    renderMusicTable();
    preloadNext();
};

const playNext = () => {
    if (playQueue.length > 0) {
        playNextFromQueue();
    } else if (musicList.length === 0) {
        return;
    } else {
        let nextIdx;
        if (playMode === 'single') {
            nextIdx = currentIndex;
        } else if (playMode === 'random') {
            nextIdx = Math.floor(Math.random() * musicList.length);
        } else if (playMode === 'order') {
            nextIdx = currentIndex + 1;
            if (nextIdx >= musicList.length) return;
        } else {
            nextIdx = currentIndex + 1;
            if (nextIdx >= musicList.length) nextIdx = 0;
        }
        if (nextIdx !== undefined) playMusic(nextIdx);
    }
};

const playNextFromQueue = () => {
    if (playQueue.length === 0) return;
    let nextIdx;
    if (playMode === 'single') {
        nextIdx = queueCurrentIndex;
    } else if (playMode === 'random') {
        nextIdx = Math.floor(Math.random() * playQueue.length);
    } else if (playMode === 'order') {
        nextIdx = queueCurrentIndex + 1;
        if (nextIdx >= playQueue.length) return;
    } else {
        nextIdx = queueCurrentIndex + 1;
        if (nextIdx >= playQueue.length) nextIdx = 0;
    }
    if (nextIdx !== undefined) playQueueMusic(nextIdx);
};

const playPrev = () => {
    if (playQueue.length > 0) {
        playPrevFromQueue();
    } else if (musicList.length === 0) {
        return;
    } else {
        let prevIdx;
        if (playMode === 'random') {
            prevIdx = Math.floor(Math.random() * musicList.length);
        } else {
            prevIdx = currentIndex - 1;
            if (prevIdx < 0) prevIdx = musicList.length - 1;
        }
        playMusic(prevIdx);
    }
};

const playPrevFromQueue = () => {
    if (playQueue.length === 0) return;
    let prevIdx;
    if (playMode === 'random') {
        prevIdx = Math.floor(Math.random() * playQueue.length);
    } else {
        prevIdx = queueCurrentIndex - 1;
        if (prevIdx < 0) prevIdx = playQueue.length - 1;
    }
    playQueueMusic(prevIdx);
};

const togglePlay = () => {
    if (!audio) return;
    if (audio.paused) {
        audio.play().catch(() => {});
    } else {
        audio.pause();
    }
};

const toggleMode = () => {
    const modes = ['list', 'order', 'single', 'random'];
    const idx = modes.indexOf(playMode);
    playMode = modes[(idx + 1) % modes.length];
    localStorage.setItem(MODE_KEY, playMode);
    updateModeButton();
};

const updateModeButton = () => {
    const btn = document.getElementById('btn-mode');
    const icons = { 
        list: '<img src="/icons/ic_refresh.svg" alt="" class="icon-sm">', 
        order: '<img src="/icons/ic_chevron_right.svg" alt="" class="icon-sm">', 
        single: '🔂', 
        random: '🔀' 
    };
    btn.innerHTML = icons[playMode] || icons.list;
};

const seekProgress = (e) => {
    if (!audio || !audio.duration) return;
    const bar = document.getElementById('mp-bar');
    const rect = bar.getBoundingClientRect();
    const pct = Math.max(0, Math.min(1, (e.clientX - rect.left) / rect.width));
    audio.currentTime = pct * audio.duration;
};

const seekVolume = (e) => {
    if (!audio) return;
    const bar = document.getElementById('mp-vol-bar');
    const rect = bar.getBoundingClientRect();
    const pct = Math.max(0, Math.min(1, (e.clientX - rect.left) / rect.width));
    audio.volume = pct;
    if (pct === 0) {
        isMuted = true;
    } else {
        isMuted = false;
        prevVolume = pct;
    }
    syncVolumeUI(audio.volume);
    localStorage.setItem(VOLUME_KEY, String(pct));
};

const toggleMute = () => {
    if (!audio) return;
    if (isMuted) {
        audio.volume = prevVolume;
        isMuted = false;
    } else {
        prevVolume = audio.volume || 0.7;
        audio.volume = 0;
        isMuted = true;
    }
    syncVolumeUI(audio.volume);
};

const syncVolumeUI = (vol) => {
    const fill = document.getElementById('mp-vol-fill');
    if (fill) fill.style.width = (vol * 100) + '%';
    const icon = document.getElementById('mp-vol-icon');
    const ico = document.getElementById('btn-mode');
    if (icon) {
        if (vol === 0) icon.textContent = '🔇';
        else if (vol < 0.5) icon.textContent = '🔉';
        else icon.textContent = '🔊';
    }
};

const refreshMusicDirs = async () => {
    await loadMusicDirs();
    navigateDir('');
};

document.getElementById('btn-play').addEventListener('click', togglePlay);
document.getElementById('btn-prev').addEventListener('click', playPrev);
document.getElementById('btn-next').addEventListener('click', playNext);
document.getElementById('btn-mode').addEventListener('click', toggleMode);

document.getElementById('music-search').addEventListener('input', (e) => {
    const q = (e.target.value || '').trim().toLowerCase();
    const rows = document.querySelectorAll('#music-tbody tr');
    rows.forEach(row => {
        const titleCell = row.querySelector('td:nth-child(2)');
        if (titleCell) {
            const text = (titleCell.textContent || '').toLowerCase();
            row.style.display = text.includes(q) ? '' : 'none';
        }
    });
});

document.addEventListener('keydown', (e) => {
    if (e.target.tagName === 'INPUT' || e.target.tagName === 'TEXTAREA') return;
    if (e.key === ' ') {
        e.preventDefault();
        togglePlay();
    }
});

loadMusicDirs().then(() => {
    // 支持从文件管理中「打开」跳转：?path=@i/目录/曲名.mp3 时定位并自动播放该曲
    const qOpen = (new URLSearchParams(location.search).get('path') || '').trim();
    if (qOpen) {
        openMusicFromFile(qOpen);
        return;
    }
    navigateDir('');
    loadQueue();
});

// ===== 歌词同步功能 =====
let lyricsLines = [];
let lyricsInfo = {};
let currentLyricsIndex = -1;
let lyricsPanelVisible = false;

const parseLRC = (text) => {
    const lines = text.split('\n');
    const result = [];
    const info = {};
    const timeRegex = /\[(\d{2}):(\d{2})\.(\d{2,3})\]/g;
    const tagRegex = /^\[([a-z]{2}):(.+)\]$/i;

    lines.forEach(line => {
        const trimmed = line.trim();
        if (!trimmed) return;

        const tagMatch = trimmed.match(tagRegex);
        if (tagMatch) {
            const key = tagMatch[1].toLowerCase();
            info[key] = tagMatch[2].trim();
            return;
        }

        const times = [];
        let match;
        while ((match = timeRegex.exec(trimmed)) !== null) {
            const minutes = parseInt(match[1]);
            const seconds = parseInt(match[2]);
            const milliseconds = parseInt(match[3].padEnd(3, '0'));
            times.push(minutes * 60 + seconds + milliseconds / 1000);
        }

        const textContent = trimmed.replace(timeRegex, '').trim();
        if (times.length > 0 && textContent) {
            times.forEach(time => {
                result.push({ time, text: textContent });
            });
        }
    });

    result.sort((a, b) => a.time - b.time);
    return { lines: result, info };
};

const loadLyrics = async (path) => {
    try {
        const res = await fetch('/api/music/lyrics?path=' + encodeURIComponent(path));
        const data = await res.json();
        if (data.success && data.has_lrc && data.lyrics) {
            const parsed = parseLRC(data.lyrics);
            lyricsLines = parsed.lines;
            lyricsInfo = parsed.info;
            renderLyrics();
            if (lyricsInfo.ti) {
                document.getElementById('lyrics-title').innerHTML = '<img src="/icons/ic_music.svg" alt="" class="icon-sm"> ' + lyricsInfo.ti;
            } else {
                document.getElementById('lyrics-title').innerHTML = '<img src="/icons/ic_music.svg" alt="" class="icon-sm"> 歌词';
            }
        } else {
            lyricsLines = [];
            lyricsInfo = {};
            renderLyrics();
            document.getElementById('lyrics-title').innerHTML = '<img src="/icons/ic_music.svg" alt="" class="icon-sm"> 歌词';
        }
    } catch (e) {
        console.error('加载歌词失败:', e);
        lyricsLines = [];
        lyricsInfo = {};
        renderLyrics();
    }
};

const renderLyrics = () => {
    const container = document.getElementById('music-lyrics-content');
    if (!lyricsLines || lyricsLines.length === 0) {
        container.innerHTML = '<div class="music-lyrics-empty">暂无歌词</div>';
        return;
    }

    container.innerHTML = lyricsLines.map((line, idx) => `
        <div class="music-lyrics-item" id="lyrics-line-${idx}" onclick="seekToLyrics(${idx})">
            ${escapeHtml(line.text)}
        </div>
    `).join('');
};

const updateLyrics = () => {
    if (!audio || !lyricsLines || lyricsLines.length === 0) return;

    const currentTime = audio.currentTime;
    let newIndex = -1;

    for (let i = lyricsLines.length - 1; i >= 0; i--) {
        if (currentTime >= lyricsLines[i].time) {
            newIndex = i;
            break;
        }
    }

    if (newIndex !== currentLyricsIndex) {
        if (currentLyricsIndex >= 0) {
            const prevLine = document.getElementById('lyrics-line-' + currentLyricsIndex);
            if (prevLine) prevLine.classList.remove('active');
        }

        currentLyricsIndex = newIndex;

        if (currentLyricsIndex >= 0) {
            const currentLine = document.getElementById('lyrics-line-' + currentLyricsIndex);
            if (currentLine) {
                currentLine.classList.add('active');
                scrollToLyrics(currentLine);
            }
        }
    }
};

const scrollToLyrics = (element) => {
    const container = document.getElementById('music-lyrics-content');
    if (!container || !element) return;

    const containerRect = container.getBoundingClientRect();
    const elementRect = element.getBoundingClientRect();
    const scrollTop = container.scrollTop;

    const elementTop = elementRect.top - containerRect.top + scrollTop;
    const elementBottom = elementTop + elementRect.height;

    if (elementTop < scrollTop + 50) {
        container.scrollTo({ top: elementTop - 50, behavior: 'smooth' });
    } else if (elementBottom > scrollTop + containerRect.height - 50) {
        container.scrollTo({ top: elementBottom - containerRect.height + 50, behavior: 'smooth' });
    }
};

const seekToLyrics = (index) => {
    if (!audio || !lyricsLines || index < 0 || index >= lyricsLines.length) return;
    audio.currentTime = lyricsLines[index].time;
};

const toggleLyricsPanel = () => {
    const panel = document.getElementById('music-lyrics-panel');
    lyricsPanelVisible = !lyricsPanelVisible;
    if (lyricsPanelVisible) {
        panel.classList.add('show');
    } else {
        panel.classList.remove('show');
    }
};

document.getElementById('btn-lyrics').addEventListener('click', toggleLyricsPanel);

// ===== 音效引擎（基于 audio_fx.js）=====
var mfx = null;             // AudioFXEngine 实例
var mfxAttached = false;
var MFX_KEY = 'music_audio_fx';

function initMfx() {
    if (mfx) return;
    mfx = new AudioFXEngine({ storageKey: MFX_KEY });
    mfx.init();
    mfx.load();
}

// 原生 Audio 元素直接返回 audio 对象
function getMfxAudioEl() {
    return audio;
}

// 音量读取器：原生 Audio 用属性 audio.volume
function getMfxVolume() {
    try { return audio ? audio.volume : 0.7; } catch (e) { return 0.7; }
}

function attachMfx() {
    if (!mfx) initMfx();
    if (mfxAttached) return;
    var audioEl = getMfxAudioEl();
    if (!audioEl) return;
    // attach 异步接入（resume 落定后完成），收尾统一放 onDone 回调（2026-09-29 缺陷 D 修复）
    mfx.attach(audioEl, getMfxVolume, function(ok) {
        mfxAttached = ok;
        if (ok) {
            var canvas = document.getElementById('mfx-visualizer');
            if (canvas) mfx.bindVisualizer(canvas);
            try { mfx.update(); } catch (e) {}
        }
    });
    mfxAttached = mfx.attached;
}

// ===== UI 操作函数 =====
function mfxSetEffect(type, value) {
    if (!mfx) initMfx();
    mfx.setEffect(type, value);
    var valEl = document.getElementById('mfx-' + type + '-val');
    if (valEl) valEl.textContent = type === 'balance' ? value : value + '%';
    // 拖滑块自动接入音效（满足浏览器手势策略）
    if (!mfxAttached) attachMfx();
}

function mfxApplyPreset(name) {
    if (!mfx) initMfx();
    if (!mfxAttached) attachMfx();
    mfx.applyPreset(name);
    mfxSyncUI();
}

function mfxSetReverb(preset, wet) {
    if (!mfx) initMfx();
    if (!mfxAttached) attachMfx();
    mfx.setReverb(preset, wet);
    var wetEl = document.getElementById('mfx-wet');
    var wetVal = document.getElementById('mfx-wet-val');
    if (wetEl) wetEl.value = Math.round(wet * 100);
    if (wetVal) wetVal.textContent = Math.round(wet * 100) + '%';
}

function mfxSetWet(value) {
    if (!mfx) return;
    var wet = parseInt(value) / 100;
    mfx.setReverb(mfx.reverbPreset, wet);
    var wetVal = document.getElementById('mfx-wet-val');
    if (wetVal) wetVal.textContent = value + '%';
}

function mfxToggleBypass() {
    if (!mfx) return;
    var bypassed = mfx.toggleBypass();
    var btn = document.getElementById('mfx-bypass-btn');
    if (btn) {
        btn.textContent = bypassed ? '恢复' : 'A/B 对比';
        btn.style.background = bypassed ? 'var(--accent)' : '';
        btn.style.color = bypassed ? '#fff' : '';
        btn.style.borderColor = bypassed ? 'var(--accent)' : '';
    }
}

function mfxSetGEQ(idx, value) {
    if (!mfx) return;
    mfx.setGEQBand(idx, parseFloat(value));
    var vl = document.getElementById('mfx-geq-' + idx + '-val');
    if (vl) {
        var v = parseFloat(value);
        vl.textContent = (v > 0 ? '+' : '') + v;
    }
}

function mfxSyncUI() {
    if (!mfx) return;
    ['bass','vocal','treble','balance'].forEach(function(t) {
        var sl = document.getElementById('mfx-' + t);
        var vl = document.getElementById('mfx-' + t + '-val');
        if (sl) sl.value = mfx.effects[t] || 0;
        if (vl) vl.textContent = t === 'balance' ? (mfx.effects[t] || 0) : (mfx.effects[t] || 0) + '%';
    });
    mfx.geq.forEach(function(v, i) {
        var sl = document.getElementById('mfx-geq-' + i);
        var vl = document.getElementById('mfx-geq-' + i + '-val');
        if (sl) sl.value = v;
        if (vl) vl.textContent = (v > 0 ? '+' : '') + v;
    });
    var wetEl = document.getElementById('mfx-wet');
    var wetVal = document.getElementById('mfx-wet-val');
    if (wetEl) wetEl.value = Math.round(mfx.wetGain * 100);
    if (wetVal) wetVal.textContent = Math.round(mfx.wetGain * 100) + '%';
    var btn = document.getElementById('mfx-bypass-btn');
    if (btn) {
        btn.textContent = mfx.bypassed ? '恢复' : 'A/B 对比';
        btn.style.background = mfx.bypassed ? 'var(--accent)' : '';
        btn.style.color = mfx.bypassed ? '#fff' : '';
        btn.style.borderColor = mfx.bypassed ? 'var(--accent)' : '';
    }
}

function buildMfxGEQSliders() {
    var container = document.getElementById('mfx-geq-container');
    if (!container) return;
    var freqs = AudioFXEngine.GEQ_BANDS;
    var html = '';
    for (var i = 0; i < freqs.length; i++) {
        var f = freqs[i];
        var label = f >= 1000 ? (f / 1000) + 'k' : f;
        html += '<div style="text-align:center;">';
        html += '<div style="font-size:10px;color:var(--text3);margin-bottom:2px;" id="mfx-geq-' + i + '-val">0</div>';
        html += '<input type="range" class="mfx-geq-slider" id="mfx-geq-' + i + '" min="-12" max="12" value="0" step="0.5" oninput="mfxSetGEQ(' + i + ', this.value)">';
        html += '<div style="font-size:10px;color:var(--text3);margin-top:2px;">' + label + '</div>';
        html += '</div>';
    }
    container.innerHTML = html;
}

function mfxReset() {
    if (!mfx) initMfx();
    mfx.applyPreset('none');
    // 同时清空十段 GEQ
    mfx.setGEQ([0,0,0,0,0,0,0,0,0,0]);
    mfxSyncUI();
}

function toggleAudioEffectsMenu() {
    var modal = document.getElementById('music-audio-fx-modal');
    if (!modal) return;
    if (modal.style.display === 'flex') {
        modal.style.display = 'none';
        return;
    }
    modal.style.display = 'flex';
    // 用户手势内初始化 AudioContext
    if (!mfx) initMfx();
    if (mfx.ctx && mfx.ctx.state === 'suspended') mfx.ctx.resume().catch(function(){});
    if (audio && !mfxAttached) attachMfx();
    // 构建 GEQ 滑块（仅一次）
    if (!document.getElementById('mfx-geq-0')) buildMfxGEQSliders();
    // 同步 UI 显示
    mfxSyncUI();
}

// 兼容旧调用
function applyAudioEffect() { if (!mfxAttached) attachMfx(); }
function disableAudioEffect() {}

// ===== 播放队列功能 =====
let queuePanelVisible = false;
let dragSrcIndex = -1;

const toggleQueuePanel = () => {
    const panel = document.getElementById('music-queue-panel');
    queuePanelVisible = !queuePanelVisible;
    if (queuePanelVisible) {
        panel.classList.add('show');
    } else {
        panel.classList.remove('show');
    }
};

const addToQueue = (music) => {
    if (!music) return;
    const exists = playQueue.some(item => item.path === music.path);
    if (!exists) {
        playQueue.push({ ...music });
        saveQueue();
        renderQueue();
    }
};

const addAllToQueue = () => {
    musicList.forEach(music => addToQueue(music));
};

const removeFromQueue = (idx) => {
    if (idx < 0 || idx >= playQueue.length) return;
    playQueue.splice(idx, 1);
    if (queueCurrentIndex > idx) {
        queueCurrentIndex--;
    } else if (queueCurrentIndex === idx) {
        queueCurrentIndex = -1;
    }
    saveQueue();
    renderQueue();
};

const clearQueue = () => {
    playQueue = [];
    queueCurrentIndex = -1;
    saveQueue();
    renderQueue();
};

const playQueueMusic = (idx) => {
    if (idx < 0 || idx >= playQueue.length) return;
    queueCurrentIndex = idx;
    const m = playQueue[idx];
    initAudio();

    audio.src = '/api/music/stream?path=' + encodeURIComponent(m.path);
    audio.load();
    audio.play().catch(() => {});

    document.getElementById('music-player-title').textContent = m.name;
    document.getElementById('music-player-artist').textContent = m.artist || '—';
    document.getElementById('music-player-cover').innerHTML = '<img src="/icons/ic_music.svg" alt="" class="icon-lg">';
    document.getElementById('mp-current').textContent = '00:00';
    document.getElementById('mp-duration').textContent = '00:00';
    document.getElementById('mp-fill').style.width = '0%';
    document.getElementById('mp-bar').querySelector('.mp-thumb').style.left = '0%';

    if (document.referrer && document.referrer.indexOf('/login') === -1) {
        document.title = m.name + ' - Smedia';
    }

    if (typeof recordRecentVisit === 'function') {
        recordRecentVisit('music', m.path, m.name, '', 0, m.duration || 0);
    }

    loadLyrics(m.path);
    currentLyricsIndex = -1;

    renderQueue();
    preloadNext();
};

const renderQueue = () => {
    const countEl = document.getElementById('music-queue-count');
    if (countEl) countEl.textContent = playQueue.length + ' 首';
    // Vue 化后：队列内容渲染委托给 music.html 内联的 Vue 实例（MusicVueSync），保留兜底
    if (window.MusicVueSync && window.MusicVueSync.queue) {
        window.MusicVueSync.queue();
        return;
    }
    const container = document.getElementById('music-queue-content');

    if (playQueue.length === 0) {
        container.innerHTML = '<div class="music-queue-empty">暂无歌曲</div>';
        return;
    }

    container.innerHTML = playQueue.map((m, idx) => `
        <div class="music-queue-item ${queueCurrentIndex === idx ? 'active' : ''}" 
             draggable="true" 
             ondragstart="dragStart(event, ${idx})"
             ondragenter="dragEnter(event)"
             ondragover="dragOver(event)"
             ondragleave="dragLeave(event)"
             ondrop="drop(event, ${idx})"
             onclick="playQueueMusic(${idx})">
            <div class="music-queue-icon">${queueCurrentIndex === idx ? '<img src="/icons/ic_music.svg" alt="" class="icon-sm">' : (idx + 1)}</div>
            <div class="music-queue-info">
                <div class="music-queue-title" title="${escapeHtml(m.name)}">${escapeHtml(m.name)}</div>
                <div class="music-queue-duration">${m.duration ? formatTime(m.duration) : '—'}</div>
            </div>
            <button class="music-queue-delete" onclick="event.stopPropagation(); removeFromQueue(${idx})" title="移除"><img src="/icons/ic_close.svg" alt="" class="icon-sm"></button>
        </div>
    `).join('');
};

const dragStart = (e, idx) => {
    dragSrcIndex = idx;
    e.dataTransfer.effectAllowed = 'move';
    e.target.classList.add('dragging');
};

const dragEnter = (e) => {
    if (e.target.classList.contains('music-queue-item')) {
        e.target.classList.add('drag-over');
    }
};

const dragOver = (e) => {
    e.preventDefault();
    e.dataTransfer.dropEffect = 'move';
};

const dragLeave = (e) => {
    if (e.target.classList.contains('music-queue-item')) {
        e.target.classList.remove('drag-over');
    }
};

const drop = (e, targetIdx) => {
    e.preventDefault();
    e.target.classList.remove('drag-over');
    document.querySelectorAll('.music-queue-item').forEach(el => el.classList.remove('dragging'));
    
    if (dragSrcIndex !== -1 && dragSrcIndex !== targetIdx) {
        const item = playQueue.splice(dragSrcIndex, 1)[0];
        playQueue.splice(targetIdx, 0, item);
        
        if (queueCurrentIndex === dragSrcIndex) {
            queueCurrentIndex = targetIdx;
        } else if (queueCurrentIndex > dragSrcIndex && queueCurrentIndex <= targetIdx) {
            queueCurrentIndex--;
        } else if (queueCurrentIndex < dragSrcIndex && queueCurrentIndex >= targetIdx) {
            queueCurrentIndex++;
        }
        
        saveQueue();
        renderQueue();
    }
    dragSrcIndex = -1;
};

const saveQueue = () => {
    try {
        localStorage.setItem(QUEUE_KEY, JSON.stringify({
            queue: playQueue,
            currentIndex: queueCurrentIndex
        }));
    } catch (e) {
        console.error('保存队列失败:', e);
    }
};

const loadQueue = () => {
    try {
        const data = localStorage.getItem(QUEUE_KEY);
        if (data) {
            const parsed = JSON.parse(data);
            playQueue = parsed.queue || [];
            queueCurrentIndex = parsed.currentIndex || -1;
            renderQueue();
        }
    } catch (e) {
        console.error('加载队列失败:', e);
    }
};

// ===== 预加载功能 =====
const preloadNext = () => {
    if (preloadAudio) {
        preloadAudio.pause();
        preloadAudio.src = '';
    }

    let nextMusic = null;
    
    if (playQueue.length > 0) {
        let nextIdx;
        if (playMode === 'single') {
            nextIdx = queueCurrentIndex;
        } else if (playMode === 'random') {
            nextIdx = Math.floor(Math.random() * playQueue.length);
        } else if (playMode === 'order') {
            nextIdx = queueCurrentIndex + 1;
            if (nextIdx >= playQueue.length) return;
        } else {
            nextIdx = (queueCurrentIndex + 1) % playQueue.length;
        }
        if (nextIdx !== undefined && nextIdx >= 0 && nextIdx < playQueue.length) {
            nextMusic = playQueue[nextIdx];
        }
    } else if (musicList.length > 0) {
        let nextIdx;
        if (playMode === 'single') {
            nextIdx = currentIndex;
        } else if (playMode === 'random') {
            nextIdx = Math.floor(Math.random() * musicList.length);
        } else if (playMode === 'order') {
            nextIdx = currentIndex + 1;
            if (nextIdx >= musicList.length) return;
        } else {
            nextIdx = (currentIndex + 1) % musicList.length;
        }
        if (nextIdx !== undefined && nextIdx >= 0 && nextIdx < musicList.length) {
            nextMusic = musicList[nextIdx];
        }
    }

    if (nextMusic) {
        preloadAudio = new Audio();
        preloadAudio.src = '/api/music/stream?path=' + encodeURIComponent(nextMusic.path);
        preloadAudio.preload = 'auto';
        preloadAudio.load();
    }
};

// ===== 音乐可视化引擎 =====
class MusicVisualizer {
    constructor() {
        this.canvas = document.getElementById('music-visualizer');
        this.ctx = this.canvas ? this.canvas.getContext('2d') : null;
        this.mode = 'bars';
        this.analyser = null;
        this.audioContext = null;
        this.source = null;
        this.dataArray = null;
        this.bufferLength = 0;
        this.rafId = null;
        this.isPlaying = false;
        this.particles = [];
        this.particleCount = 60;
        this.resizeObserver = null;
        
        this.init();
    }

    init() {
        if (!this.canvas || !this.ctx) return;
        
        this.resizeCanvas();
        this.initParticles();
        
        this.resizeObserver = new ResizeObserver(() => {
            this.resizeCanvas();
        });
        this.resizeObserver.observe(this.canvas.parentElement);
        
        this.bindEvents();
    }

    resizeCanvas() {
        if (!this.canvas) return;
        const rect = this.canvas.getBoundingClientRect();
        const dpr = window.devicePixelRatio || 1;
        this.canvas.width = rect.width * dpr;
        this.canvas.height = rect.height * dpr;
        this.ctx.scale(dpr, dpr);
        this.width = rect.width;
        this.height = rect.height;
    }

    initParticles() {
        this.particles = [];
        for (let i = 0; i < this.particleCount; i++) {
            this.particles.push({
                x: Math.random() * this.width,
                y: Math.random() * this.height,
                vx: (Math.random() - 0.5) * 0.5,
                vy: (Math.random() - 0.5) * 0.5,
                radius: Math.random() * 3 + 1,
                alpha: Math.random() * 0.5 + 0.2,
                hue: Math.random() * 360,
                life: Math.random() * 100
            });
        }
    }

    bindEvents() {
        document.querySelectorAll('.vis-mode-btn').forEach(btn => {
            btn.addEventListener('click', (e) => {
                document.querySelectorAll('.vis-mode-btn').forEach(b => b.classList.remove('active'));
                e.target.classList.add('active');
                this.mode = e.target.dataset.mode;
            });
        });

        document.getElementById('btn-vis-toggle')?.addEventListener('click', () => {
            const panel = document.getElementById('music-visualizer-panel');
            if (panel) {
                panel.classList.toggle('show');
            }
        });
    }

    connectAudio(audioElement) {
        if (!audioElement || !this.canvas) return;
        
        try {
            if (mfx && mfx.attached && mfx.analyser) {
                this.analyser = mfx.analyser;
                this.audioContext = mfx.ctx;
                this.bufferLength = this.analyser.frequencyBinCount;
                this.dataArray = new Uint8Array(this.bufferLength);
                console.log('MusicVisualizer: 使用音效引擎的 analyser');
                return;
            }
            
            if (!this.audioContext) {
                this.audioContext = new (window.AudioContext || window.webkitAudioContext)();
            }
            
            if (this.audioContext.state === 'suspended') {
                this.audioContext.resume().catch(() => {});
            }
            
            if (this.source) {
                try { this.source.disconnect(); } catch (e) {}
            }
            
            this.source = this.audioContext.createMediaElementSource(audioElement);
            this.analyser = this.audioContext.createAnalyser();
            this.analyser.fftSize = 256;
            this.analyser.smoothingTimeConstant = 0.85;
            this.bufferLength = this.analyser.frequencyBinCount;
            this.dataArray = new Uint8Array(this.bufferLength);
            
            this.source.connect(this.analyser);
            this.analyser.connect(this.audioContext.destination);
            
            console.log('MusicVisualizer: 独立音频连接成功');
        } catch (e) {
            console.error('MusicVisualizer: 音频连接失败', e);
        }
    }

    start() {
        if (this.rafId) return;
        this.isPlaying = true;
        this.animate();
    }

    stop() {
        this.isPlaying = false;
        if (this.rafId) {
            cancelAnimationFrame(this.rafId);
            this.rafId = null;
        }
    }

    animate() {
        if (!this.isPlaying || !this.ctx || !this.canvas) return;
        
        this.rafId = requestAnimationFrame(() => this.animate());
        
        if (this.analyser && this.dataArray) {
            this.analyser.getByteFrequencyData(this.dataArray);
        }
        
        this.draw();
    }

    draw() {
        if (!this.ctx || !this.width || !this.height) return;
        
        const w = this.width;
        const h = this.height;
        
        this.ctx.fillStyle = 'rgba(11, 14, 20, 0.3)';
        this.ctx.fillRect(0, 0, w, h);
        
        if (!this.dataArray || this.dataArray.every(v => v === 0)) {
            this.drawIdle();
            return;
        }
        
        switch (this.mode) {
            case 'bars':
                this.drawBars();
                break;
            case 'waveform':
                this.drawWaveform();
                break;
            case 'particles':
                this.drawParticles();
                break;
        }
    }

    drawIdle() {
        if (!this.ctx) return;
        
        const w = this.width;
        const h = this.height;
        const cx = w / 2;
        const cy = h / 2;
        
        this.ctx.strokeStyle = 'rgba(255, 255, 255, 0.1)';
        this.ctx.lineWidth = 1;
        
        for (let i = 0; i < 3; i++) {
            const radius = 20 + i * 15;
            this.ctx.beginPath();
            this.ctx.arc(cx, cy, radius, 0, Math.PI * 2);
            this.ctx.stroke();
        }
        
        const time = Date.now() / 1000;
        this.ctx.strokeStyle = `hsla(${180 + time * 30}, 60%, 50%, 0.3)`;
        this.ctx.lineWidth = 2;
        this.ctx.beginPath();
        this.ctx.arc(cx, cy, 35 + Math.sin(time * 2) * 5, 0, Math.PI * 2);
        this.ctx.stroke();
    }

    drawBars() {
        if (!this.ctx || !this.dataArray) return;
        
        const w = this.width;
        const h = this.height;
        const barCount = 64;
        const barWidth = (w / barCount) * 0.8;
        const gap = w / barCount * 0.2;
        const step = Math.floor(this.bufferLength / barCount);
        
        const centerX = w / 2;
        
        for (let i = 0; i < barCount; i++) {
            const dataIndex = i * step;
            const v = this.dataArray[dataIndex] / 255;
            const barH = v * h * 0.85;
            
            const hue = 180 + (i / barCount) * 180;
            const brightness = 35 + v * 35;
            
            const gradient = this.ctx.createLinearGradient(0, h - barH, 0, h);
            gradient.addColorStop(0, `hsla(${hue}, 80%, ${brightness}%, 0.9)`);
            gradient.addColorStop(1, `hsla(${hue}, 80%, ${brightness * 0.5}%, 0.3)`);
            
            const x = centerX - (barCount * (barWidth + gap)) / 2 + i * (barWidth + gap);
            
            this.ctx.fillStyle = gradient;
            this.roundRect(this.ctx, x, h - barH, barWidth, barH, 2);
            
            const mirrorX = centerX + (barWidth + gap) / 2 - i * (barWidth + gap) - barWidth;
            this.ctx.fillStyle = gradient;
            this.roundRect(this.ctx, mirrorX, h - barH, barWidth, barH, 2);
        }
    }

    drawWaveform() {
        if (!this.ctx || !this.dataArray) return;
        
        const w = this.width;
        const h = this.height;
        const centerY = h / 2;
        
        this.ctx.beginPath();
        this.ctx.moveTo(0, centerY);
        
        const sliceWidth = w / this.bufferLength;
        let x = 0;
        
        for (let i = 0; i < this.bufferLength; i++) {
            const v = this.dataArray[i] / 255;
            const y = centerY - (v * h * 0.4);
            
            if (i === 0) {
                this.ctx.moveTo(x, y);
            } else {
                const prevX = x - sliceWidth;
                const prevY = centerY - (this.dataArray[i - 1] / 255 * h * 0.4);
                const cpX = (prevX + x) / 2;
                this.ctx.quadraticCurveTo(prevX, prevY, cpX, (prevY + y) / 2);
            }
            
            x += sliceWidth;
        }
        
        this.ctx.lineTo(w, centerY);
        
        const gradient = this.ctx.createLinearGradient(0, 0, 0, centerY);
        gradient.addColorStop(0, 'hsla(180, 80%, 60%, 0.6)');
        gradient.addColorStop(1, 'hsla(180, 80%, 60%, 0)');
        
        this.ctx.fillStyle = gradient;
        this.ctx.fill();
        
        this.ctx.strokeStyle = 'hsla(180, 80%, 60%, 0.8)';
        this.ctx.lineWidth = 2;
        this.ctx.stroke();
        
        this.ctx.beginPath();
        x = 0;
        
        for (let i = 0; i < this.bufferLength; i++) {
            const v = this.dataArray[i] / 255;
            const y = centerY + (v * h * 0.4);
            
            if (i === 0) {
                this.ctx.moveTo(x, y);
            } else {
                const prevX = x - sliceWidth;
                const prevY = centerY + (this.dataArray[i - 1] / 255 * h * 0.4);
                const cpX = (prevX + x) / 2;
                this.ctx.quadraticCurveTo(prevX, prevY, cpX, (prevY + y) / 2);
            }
            
            x += sliceWidth;
        }
        
        this.ctx.lineTo(w, centerY);
        
        const gradientBottom = this.ctx.createLinearGradient(0, centerY, 0, h);
        gradientBottom.addColorStop(0, 'hsla(300, 80%, 60%, 0)');
        gradientBottom.addColorStop(1, 'hsla(300, 80%, 60%, 0.6)');
        
        this.ctx.fillStyle = gradientBottom;
        this.ctx.fill();
        
        this.ctx.strokeStyle = 'hsla(300, 80%, 60%, 0.8)';
        this.ctx.lineWidth = 2;
        this.ctx.stroke();
    }

    drawParticles() {
        if (!this.ctx || !this.dataArray) return;
        
        const w = this.width;
        const h = this.height;
        
        const avgEnergy = this.dataArray.reduce((a, b) => a + b) / this.dataArray.length;
        const energyScale = avgEnergy / 128;
        
        this.particles.forEach(p => {
            p.x += p.vx * (1 + energyScale);
            p.y += p.vy * (1 + energyScale);
            
            const maxRadius = 3 + energyScale * 3;
            p.radius += (maxRadius - p.radius) * 0.1;
            
            p.hue += energyScale * 0.5;
            p.life++;
            
            if (p.x < 0 || p.x > w || p.y < 0 || p.y > h || p.life > 150) {
                p.x = Math.random() * w;
                p.y = Math.random() * h;
                p.life = 0;
                p.radius = Math.random() * 2 + 1;
            }
            
            const gradient = this.ctx.createRadialGradient(p.x, p.y, 0, p.x, p.y, p.radius);
            gradient.addColorStop(0, `hsla(${p.hue}, 80%, 70%, ${p.alpha})`);
            gradient.addColorStop(1, `hsla(${p.hue}, 80%, 50%, 0)`);
            
            this.ctx.fillStyle = gradient;
            this.ctx.beginPath();
            this.ctx.arc(p.x, p.y, p.radius, 0, Math.PI * 2);
            this.ctx.fill();
        });
        
        const centerX = w / 2;
        const centerY = h / 2;
        const beat = this.dataArray[Math.floor(this.bufferLength / 4)] / 255;
        const pulseRadius = 30 + beat * 60;
        
        const pulseGradient = this.ctx.createRadialGradient(centerX, centerY, 0, centerX, centerY, pulseRadius);
        pulseGradient.addColorStop(0, 'hsla(260, 80%, 70%, 0.2)');
        pulseGradient.addColorStop(1, 'hsla(260, 80%, 70%, 0)');
        
        this.ctx.fillStyle = pulseGradient;
        this.ctx.beginPath();
        this.ctx.arc(centerX, centerY, pulseRadius, 0, Math.PI * 2);
        this.ctx.fill();
    }

    roundRect(ctx, x, y, width, height, radius) {
        ctx.beginPath();
        ctx.moveTo(x + radius, y);
        ctx.lineTo(x + width - radius, y);
        ctx.quadraticCurveTo(x + width, y, x + width, y + radius);
        ctx.lineTo(x + width, y + height);
        ctx.lineTo(x, y + height);
        ctx.lineTo(x, y + radius);
        ctx.quadraticCurveTo(x, y, x + radius, y);
        ctx.closePath();
        ctx.fill();
    }

    destroy() {
        this.stop();
        if (this.resizeObserver) {
            this.resizeObserver.disconnect();
        }
        if (this.source) {
            try { this.source.disconnect(); } catch (e) {}
        }
        if (this.audioContext) {
            this.audioContext.close().catch(() => {});
        }
    }
}

let musicVisualizer = null;

const initMusicVisualizer = () => {
    if (musicVisualizer) return;
    musicVisualizer = new MusicVisualizer();
};

const toggleVisualizerPanel = () => {
    const panel = document.getElementById('music-visualizer-panel');
    if (panel) {
        panel.classList.toggle('show');
    }
};

document.getElementById('btn-vis-toggle')?.addEventListener('click', toggleVisualizerPanel);

// ===== 音乐播放器快捷键 =====
(function() {
    if (window.shortcutManager) {
        shortcutManager.setContext('music');

        shortcutManager.register('music', 'space', function() {
            togglePlay();
        }, '暂停/播放');

        shortcutManager.register('music', 'arrowleft', function() {
            playPrev();
        }, '上一首');

        shortcutManager.register('music', 'arrowright', function() {
            playNext();
        }, '下一首');

        shortcutManager.register('music', 'arrowup', function() {
            if (!audio) return;
            audio.volume = Math.min(1, audio.volume + 0.1);
            syncVolumeUI(audio.volume);
            localStorage.setItem(VOLUME_KEY, String(audio.volume));
        }, '音量+10%');

        shortcutManager.register('music', 'arrowdown', function() {
            if (!audio) return;
            audio.volume = Math.max(0, audio.volume - 0.1);
            syncVolumeUI(audio.volume);
            localStorage.setItem(VOLUME_KEY, String(audio.volume));
        }, '音量-10%');

        shortcutManager.register('music', 'm', function() {
            toggleMute();
        }, '静音切换');

        shortcutManager.register('music', 'r', function() {
            toggleMode();
        }, '切换播放模式');
    }
})();
