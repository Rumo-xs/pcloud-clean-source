/* xg.js - xgplayer 播放器集成 */
/* 拆分自 player_pc_xg_inline.js（原内联 JS 行数: 1689 行） */
/* 注意：保留全局作用域，因 HTML 中 onclick 等内联事件需访问全局函数 */

// ===== 全局状态 =====
let currentVideoPath = '';
let currentVideoName = '';
let currentToken = '';
let videoBookmarks = [];
let availableQualities = [];
let currentQuality = '';
// sunshine/moonlight 式码率/帧率调节（空值=用档位默认/源帧率）
let currentBitrate = '';
let currentFps = '';
let currentVariantApplied = '';
let allVideos = [];
let allPlaylists = [];
let currentPlaylistId = '';
// 标签：metaTags 来自刮削元数据（/api/guaxiao/get 的 tags），
// customTags 来自用户自定义标签（/api/video/tags）。两者合并展示。
let metaTags = [];
let customTags = [];
// 播放列表数据源：same_actor（默认）| series | all | playlist:<id>
let playlistSource = 'same_actor';
let seriesOfVideo = [];
let audioFX = null;
let audioFXAttached = false;

// ===== 解析 URL 参数 =====
function parseUrlParams() {
    const params = new URLSearchParams(window.location.search);
    currentVideoPath = params.get('video') || params.get('path') || '';
    if (currentVideoPath) {
        const parts = currentVideoPath.split('/');
        currentVideoName = decodeURIComponent(parts[parts.length - 1]);
        document.getElementById('player-name').textContent = currentVideoName;
        document.getElementById('video-title').textContent = currentVideoName;
    }
    // 播放列表数据源由列表项跳转带回，保证翻页后保持同一视图（如同系列连续播放）
    const src = params.get('pl_source');
    if (src === 'series' || src === 'all') playlistSource = src;
}
parseUrlParams();

// ===== 返回上一页 =====
function goBack() {
    // 退出前彻底销毁播放器与音效引擎，避免 WebRTC 流/音频图残留导致退出后仍有声音
    try { if (window.XgPlayerHelper) XgPlayerHelper.destroyPlayer(); } catch (e) {}
    if (document.referrer && document.referrer.indexOf('/login') === -1) {
        history.back();
    } else {
        location.href = '/video';
    }
}

// ===== 初始化播放器 =====
async function initPlayer() {
    if (!currentVideoPath) {
        XgPlayerHelper.showError('xg-player', '未指定视频');
        return;
    }

    // 隐藏 loading
    document.getElementById('xg-player-loading').style.display = 'none';

    // 获取历史进度
    const savedProgress = await XgPlayerHelper.getProgress(currentVideoPath);

    // 注册书签标记渲染器（在进度条上显示书签点）
    XgPlayerHelper.setBookmarkRenderer(renderBookmarkMarkers);

    // 初始化播放器
    const player = await XgPlayerHelper.initPlayer('xg-player', currentVideoPath, {
        videoName: currentVideoName,
        startTime: savedProgress || 0,
        autoplay: true,
        onEnded: function() {
            // 播放结束：上报最终进度并提示
            XgPlayerHelper.reportProgress(true);
        }
    });

    if (player) {
        // 同步当前 token 与画质（供画质菜单判断是否允许切换）
        currentToken = XgPlayerHelper.getToken() || '';
        currentQuality = XgPlayerHelper.getQuality() || currentQuality;
        currentVariantApplied = currentQuality;
        updateQualityLabel();
        // 播放器就绪后绑定额外事件
        bindPlayerExtraEvents(player);
        // 尝试接入音效引擎
        attachAudioEffectsToXgPlayer(player);
        // 加载收藏状态
        checkFavoriteStatus();
        // 加载书签
        loadBookmarks();
        // 加载播放列表：默认同主演（若由列表项跳转带回 pl_source 则沿用）；
        // 并行探测当前视频所属系列（供"系列中的视频"选项）
        loadEpisodeSource(playlistSource);
        loadSeriesOfVideo();
        loadAllPlaylists();
        // 加载刮削元数据
        loadVideoMetadata();
        // 加载标签
        loadVideoTags();
        // 检查字幕状态
        checkSubtitleStatus();
        // 初始化字幕样式设置（带 localStorage 记忆）
        initSubtitleStyleControls();
        // 设置顶部栏自动隐藏
        setupTopBarAutoHide();
    }
}

// ===== 绑定播放器额外事件 =====
function bindPlayerExtraEvents(player) {
    if (!player) return;
    // 使用字符串事件名称，兼容不同版本 xgplayer
    player.on('durationchange', function() {
        const dur = player.duration || 0;
        if (dur > 0) {
            document.getElementById('video-duration').textContent = formatTime(dur);
        }
    });
    player.on('timeupdate', function() {
        updateActiveBookmark(player.currentTime);
    });
    // 播放事件（用户点击播放/恢复 = 手势时机）：解锁 AudioContext 并确保音效接入。
    // WebRTC 模式下建连成功前音效无法接管 MediaStream 音频，这里在真实播放
    // 开始后再补一次接入；同时 resume 必须在手势内才被浏览器允许。
    player.on('play', function() {
        try {
            if (audioFX && audioFX.ctx && audioFX.ctx.state === 'suspended') {
                audioFX.ctx.resume().catch(function() { /* 非手势场景忽略 */ });
            }
            setTimeout(function() {
                attachAudioEffectsToXgPlayer(player);
            }, 300);
        } catch (e) { /* 忽略 */ }
    });
}

// ===== 顶部栏自动隐藏 =====
function setupTopBarAutoHide() {
    const topBar = document.getElementById('xg-top-bar');
    const section = document.getElementById('player-section');
    if (!topBar || !section) return;

    let hideTimer = null;
    section.addEventListener('mousemove', function() {
        topBar.classList.remove('auto-hidden');
        clearTimeout(hideTimer);
        hideTimer = setTimeout(function() {
            const player = XgPlayerHelper.getPlayer();
            if (player && !player.paused) {
                topBar.classList.add('auto-hidden');
            }
        }, 2500);
    });
    section.addEventListener('mouseleave', function() {
        const player = XgPlayerHelper.getPlayer();
        if (player && !player.paused) {
            topBar.classList.add('auto-hidden');
        }
    });
}

// ===== 进度记忆（页面卸载时通过 sendBeacon 上报） =====
window.addEventListener('beforeunload', function() {
    XgPlayerHelper.reportProgress(true);
});
// 兼容移动端 pagehide
window.addEventListener('pagehide', function() {
    XgPlayerHelper.reportProgress(true);
});

// ===== 书签功能（完整 CRUD） =====

// 加载书签列表
async function loadBookmarks() {
    if (!currentVideoPath) return;
    videoBookmarks = await XgPlayerHelper.loadBookmarks(currentVideoPath);
    renderBookmarks();
    renderBookmarkMarkers();
}

// 渲染书签列表
function renderBookmarks() {
    const container = document.getElementById('bookmark-list');
    if (!container) return;
    if (!videoBookmarks.length) {
        container.innerHTML = '<div class="xg-empty-hint">暂无书签</div>';
        return;
    }
    // 按时间排序
    const sorted = videoBookmarks.slice().sort(function(a, b) { return a.time - b.time; });
    container.innerHTML = sorted.map(function(bm) {
        const isRange = bm.end != null && bm.end > bm.time;
        // 区间（章节）书签：显示「起 - 止」并加章节标记；点位书签只显示起点
        const timeText = isRange
            ? formatTime(bm.time) + ' - ' + formatTime(bm.end)
            : formatTime(bm.time);
        return '<div class="xg-bookmark-item' + (isRange ? ' is-range' : '') + '" data-time="' + bm.time + '"' +
                (isRange ? ' data-end="' + bm.end + '"' : '') + ' data-id="' + escapeHtml(bm.id) + '" onclick="jumpToBookmark(' + bm.time + ')">' +
            '<span class="xg-bookmark-time">' + timeText + '</span>' +
            (isRange ? '<span class="xg-bookmark-kind">章节</span>' : '') +
            '<span class="xg-bookmark-name">' + escapeHtml(bm.title || '未命名书签') + '</span>' +
            '<span class="xg-bookmark-edit" onclick="event.stopPropagation();renameBookmark(\'' + escapeHtml(bm.id) + '\')" title="重命名" style="display:flex;align-items:center;justify-content:center;"><span class="xg-ui-icon sm"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M11 4H4a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2v-7"/><path d="M18.5 2.5a2.121 2.121 0 0 1 3 3L12 15l-4 1 1-4 9.5-9.5z"/></svg></span></span>' +
            '<span class="xg-bookmark-delete" onclick="event.stopPropagation();deleteBookmark(\'' + escapeHtml(bm.id) + '\')" title="删除" style="display:flex;align-items:center;justify-content:center;"><span class="xg-ui-icon sm"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><line x1="18" y1="6" x2="6" y2="18"/><line x1="6" y1="6" x2="18" y2="18"/></svg></span></span>' +
        '</div>';
    }).join('');
}

// 重命名书签
async function renameBookmark(bookmarkId) {
    // 从本地列表中查找原始标题（避免 HTML 实体转义问题）
    const bm = videoBookmarks.find(function(b) { return b.id === bookmarkId; });
    const currentTitle = bm ? (bm.title || '') : '';
    // Electron 壳不支持 window.prompt，改用通用输入浮层
    const newTitle = await uiPrompt({ title: '重命名书签', defaultValue: currentTitle });
    if (newTitle === null) return; // 用户取消
    const trimmed = newTitle.trim();
    if (!trimmed) {
        showAlert('书签名称不能为空');
        return;
    }
    const result = await XgPlayerHelper.updateBookmark(bookmarkId, currentVideoPath, { title: trimmed });
    if (result.success !== false) {
        showAlert('书签已重命名');
    } else {
        showAlert(result.error || '重命名失败');
    }
}

// 在进度条上渲染书签标记点
function renderBookmarkMarkers(currentTime, duration) {
    const player = XgPlayerHelper.getPlayer();
    if (!player) return;
    // 获取 xgplayer 进度条容器
    const progress = document.querySelector('.xgplayer-progress');
    if (!progress) {
        // 进度条尚未渲染，稍后重试
        setTimeout(function() { renderBookmarkMarkers(); }, 500);
        return;
    }

    const dur = duration || player.duration || 0;
    if (dur <= 0) return;

    // 清除旧标记
    const oldMarkers = progress.querySelectorAll('.xg-bookmark-marker');
    oldMarkers.forEach(function(el) { el.remove(); });

    // 创建新标记
    videoBookmarks.forEach(function(bm) {
        const percentage = (bm.time / dur) * 100;
        if (percentage < 0 || percentage > 100) return;
        const isRange = bm.end != null && bm.end > bm.time;
        const marker = document.createElement('div');
        marker.className = 'xg-bookmark-marker' + (isRange ? ' range' : '');
        marker.style.left = percentage + '%';
        if (isRange) {
            // 区间（章节）书签：用带宽度的色带表示覆盖范围
            const endPct = Math.min(100, (bm.end / dur) * 100);
            marker.style.width = Math.max(0.4, endPct - percentage) + '%';
            marker.dataset.end = bm.end;
        }
        // 不使用原生 title（不会自动隐藏），改为自定义浮窗
        const rangeText = isRange
            ? formatTime(bm.time) + ' - ' + formatTime(bm.end)
            : formatTime(bm.time);
        const tipText = (bm.title || '未命名书签') + ' · ' + rangeText;
        let hideTipTimer = null;
        marker.addEventListener('mouseenter', function() {
            showBookmarkTip(marker, tipText);
            clearTimeout(hideTipTimer);
            // 2 秒后自动隐藏
            hideTipTimer = setTimeout(function() {
                hideBookmarkTip(marker);
            }, 2000);
        });
        marker.addEventListener('mouseleave', function() {
            clearTimeout(hideTipTimer);
            hideBookmarkTip(marker);
        });
        marker.addEventListener('click', function(e) {
            e.stopPropagation();
            clearTimeout(hideTipTimer);
            hideBookmarkTip(marker);
            jumpToBookmark(bm.time);
        });
        progress.appendChild(marker);
    });
}

// 书签标记浮窗显示/隐藏
function showBookmarkTip(marker, text) {
    let tip = marker.querySelector('.xg-bm-tooltip');
    if (!tip) {
        tip = document.createElement('div');
        tip.className = 'xg-bm-tooltip';
        marker.appendChild(tip);
    }
    tip.textContent = text;
    // 强制重排以触发过渡
    requestAnimationFrame(function() { tip.classList.add('show'); });
}

function hideBookmarkTip(marker) {
    const tip = marker.querySelector('.xg-bm-tooltip');
    if (tip) tip.classList.remove('show');
}

// 更新当前激活的书签高亮（区间书签按 [time, end) 命中）
function updateActiveBookmark(currentTime) {
    const items = document.querySelectorAll('.xg-bookmark-item');
    if (!items.length) return;
    const sorted = videoBookmarks.slice().sort(function(a, b) { return a.time - b.time; });
    let activeId = '';
    for (let i = 0; i < sorted.length; i++) {
        const bm = sorted[i];
        if (currentTime < bm.time) break;
        const isRange = bm.end != null && bm.end > bm.time;
        // 区间命中：处于区间内；点位/已越过区间：取最后一个起点 <= 当前时间
        if (isRange && currentTime >= bm.time && currentTime < bm.end) {
            activeId = bm.id;
        } else if (activeId === '' || !isRange) {
            activeId = bm.id;
        }
    }
    items.forEach(function(el) {
        el.classList.toggle('active', el.dataset.id === activeId);
    });
}

// 显示添加书签输入框
function showCreateBookmarkInput() {
    document.getElementById('add-bookmark-row').classList.add('active');
    const input = document.getElementById('bookmark-title-input');
    input.value = '';
    input.focus();
}

// 隐藏添加书签输入框
function hideCreateBookmarkInput() {
    document.getElementById('add-bookmark-row').classList.remove('active');
}

// 确认创建书签
async function confirmCreateBookmark() {
    const input = document.getElementById('bookmark-title-input');
    const title = input.value.trim();
    const player = XgPlayerHelper.getPlayer();
    if (!player) {
        showAlert('播放器未就绪');
        return;
    }
    const currentTime = player.currentTime || 0;
    if (currentTime <= 0) {
        showAlert('请先播放视频到需要标记的位置');
        return;
    }
    const result = await XgPlayerHelper.createBookmark(currentVideoPath, currentTime, title || '未命名书签');
    if (result.success !== false) {
        showAlert('书签已添加');
        hideCreateBookmarkInput();
        await loadBookmarks();
    } else {
        showAlert(result.error || '添加失败');
    }
}

// 删除书签
async function deleteBookmark(bookmarkId) {
    showConfirm('确定删除此书签？', async function() {
        const result = await XgPlayerHelper.deleteBookmark(bookmarkId, currentVideoPath);
        if (result.success !== false) {
            await loadBookmarks();
        } else {
            showAlert(result.error || '删除失败');
        }
    });
}

// 跳转到书签位置
function jumpToBookmark(time) {
    XgPlayerHelper.seekToBookmark(time);
}

// ===== 画质切换 =====

// 打开画质菜单
function openQualityMenu() {
    const modal = document.getElementById('quality-modal');
    renderQualityMenu();
    modal.classList.add('active');
}

// 关闭画质菜单
function closeQualityMenu(e) {
    if (e && e.target.id !== 'quality-modal' && !e.target.classList.contains('xg-modal-close')) return;
    document.getElementById('quality-modal').classList.remove('active');
}

// 源视频码率（kbps）：原画档默认显示/使用源码率（后端 metadata.bitrate）
function getSourceBitrateKb() {
    try {
        const m = (window.WebRTCPlayer && WebRTCPlayer.getMetadata) ? WebRTCPlayer.getMetadata() : null;
        if (m && m.bitrate > 0) return Math.round(m.bitrate / 1000);
    } catch (e) { /* 忽略 */ }
    return 3000;
}

// 渲染画质菜单（档位 + 码率滑杆 + 帧率四档）
function renderQualityMenu() {
    const list = document.getElementById('quality-menu-list');
    const hint = document.getElementById('quality-menu-hint');
    if (!list) return;

    // WebRTC 帧级直推模式：直接渲染后端支持的档位，切换走 WebRTC 重建会话
    if (XgPlayerHelper.isWebRTC()) {
        const bitrateKb = currentBitrate ? parseInt(currentBitrate, 10) : getSourceBitrateKb();
        const fpsOptions = [0, 60, 30, 24, 15];
        const fpsLabels = {0: '自动', 60: '60', 30: '30', 24: '24', 15: '15'};
        const variantHtml =
            '<div class="xg-variant-block">' +
                bitrateRowHtml(bitrateKb) +
                '<div class="xg-variant-row">' +
                    '<span class="xg-variant-label">帧率</span>' +
                    '<div class="xg-fps-group">' +
                        fpsOptions.map(function(f) {
                            const active = (currentFps ? currentFps : 0) === f;
                            return '<span class="xg-fps-btn' + (active ? ' active' : '') + '" data-fps="' + f + '" onclick="setFps(' + f + ')">' + fpsLabels[f] + '</span>';
                        }).join('') +
                    '</div>' +
                '</div>' +
            '</div>';
        const qualities = ['原画', '高清', '标清'];
        list.innerHTML = variantHtml + qualities.map(function(q) {
            const isActive = currentQuality === q;
            return '<div class="xg-menu-item' + (isActive ? ' active' : '') + '" onclick="switchQuality(\'' + q + '\')">' + q + '</div>';
        }).join('');
        hint.style.display = 'none';
        return;
    }

    // 非 WebRTC（raw）模式：HLS 已停用，无在线画质切换
    if (!currentToken) {
        list.innerHTML = '<div class="xg-menu-item disabled">当前为直连播放，不支持画质切换</div>';
        hint.style.display = 'none';
        return;
    }

    // HLS 已停用：不再查询后端画质状态（hls_status 接口已停用），统一提示不支持切换
    list.innerHTML = '<div class="xg-menu-item disabled">当前为原始文件流播放，不支持在线画质切换</div>';
    hint.style.display = 'none';
}

// 构建变体档位名：高清_3000k_30fps（码率/帧率为空时省略）
function buildVariantQuality(quality) {
    let v = quality;
    if (currentBitrate) v += '_' + currentBitrate;
    if (currentFps) v += '_' + currentFps + 'fps';
    return v;
}

// 更新画质按钮标签
function updateQualityLabel() {
    const label = document.getElementById('current-quality-label');
    if (!label) return;
    let text = currentQuality || '画质';
    if (currentBitrate) text += ' ' + currentBitrate;
    if (currentFps) text += ' ' + currentFps + 'fps';
    label.textContent = text;
}

// 码率滑杆变化（防抖，避免拖动时频繁重启转码）
let bitrateDebounceTimer = null;
function setBitrate(value) {
    currentBitrate = parseInt(value, 10) ? parseInt(value, 10) + 'k' : '';
    clearTimeout(bitrateDebounceTimer);
    bitrateDebounceTimer = setTimeout(function() {
        // currentQuality 可能为空（用户未点过档位直接拖滑块）：兜底用当前档位/默认高清
        const q = currentQuality || (window.XgPlayerHelper ? XgPlayerHelper.getQuality() : '') || '高清';
        if (q) switchQuality(q);
    }, 500);
}

// 码率行 HTML（滑块 + 自定义 kbps 输入框，支持任意大小码率）
function bitrateRowHtml(bitrateKb) {
    return (
        '<div class="xg-variant-row">' +
            '<span class="xg-variant-label">码率</span>' +
            '<input type="range" min="500" max="100000" step="500" value="' + bitrateKb + '" ' +
                'oninput="document.getElementById(\'bitrate-value\').textContent=this.value+\'k\';setBitrate(this.value)">' +
            '<span class="xg-variant-value" id="bitrate-value">' + bitrateKb + 'k</span>' +
        '</div>' +
        '<div class="xg-variant-row">' +
            '<span class="xg-variant-label">自定义</span>' +
            '<input type="number" id="bitrate-input" min="100" max="500000" step="100" placeholder="任意大小，如 30000" ' +
                'onchange="applyBitrateInput(this.value)" ' +
                'style="width:130px;padding:4px 6px;background:rgba(255,255,255,0.06);border:1px solid rgba(255,255,255,0.15);border-radius:4px;color:var(--text);font-size:12px;">' +
            '<span style="font-size:10px;color:var(--text3);">kbps</span>' +
        '</div>'
    );
}

// 自定义码率输入（kbps，无大小限制）：应用并同步滑块/标签
function applyBitrateInput(value) {
    const v = parseInt(value, 10);
    if (!v || v < 100) return;
    setBitrate(v);
    const slider = document.querySelector('#quality-menu-list input[type="range"]');
    if (slider) slider.value = v;
    const val = document.getElementById('bitrate-value');
    if (val) val.textContent = v + 'k';
    const input = document.getElementById('bitrate-input');
    if (input) input.value = v;
}

// 帧率档位切换（0=自动/源帧率）
function setFps(fps) {
    currentFps = fps || '';
    // 即时更新激活态
    document.querySelectorAll('.xg-fps-btn').forEach(function(btn) {
        btn.classList.toggle('active', (currentFps ? currentFps : 0) === parseInt(btn.getAttribute('data-fps'), 10));
    });
    const q = currentQuality || (window.XgPlayerHelper ? XgPlayerHelper.getQuality() : '') || '高清';
    if (q) switchQuality(q);
}

// 切换画质
async function switchQuality(quality) {
    const variant = buildVariantQuality(quality);
    if (currentQuality === quality && currentVariantApplied === variant) {
        closeQualityMenu();
        return;
    }
    closeQualityMenu();
    showLoading();
    await XgPlayerHelper.switchQuality(variant);
    // 同步 token（switchQuality 内部会刷新 _currentToken）
    currentToken = XgPlayerHelper.getToken() || '';
    currentQuality = quality;
    currentVariantApplied = variant;
    updateQualityLabel();
    hideLoading();
    // 切换后重新接入音效引擎
    setTimeout(function() {
        const player = XgPlayerHelper.getPlayer();
        if (player) attachAudioEffectsToXgPlayer(player);
    }, 800);
}

// ===== 浮动面板通用切换 =====
function closeAllFloatingPanels() {
    ['subtitle-panel', 'filter-panel', 'audio-fx-panel'].forEach(function(id) {
        const el = document.getElementById(id);
        if (el) el.classList.remove('active');
    });
    ['tool-btn-subtitle', 'tool-btn-filter', 'tool-btn-audio'].forEach(function(id) {
        const el = document.getElementById(id);
        if (el) el.classList.remove('active');
    });
}

function togglePanel(panelId, btnId, onOpen) {
    const panel = document.getElementById(panelId);
    const btn = document.getElementById(btnId);
    if (!panel) return;
    const isActive = panel.classList.contains('active');
    closeAllFloatingPanels();
    if (!isActive) {
        panel.classList.add('active');
        if (btn) btn.classList.add('active');
        // 固定显示工具栏，便于操作
        const toolbar = document.getElementById('xg-side-toolbar');
        if (toolbar) toolbar.classList.add('pin-visible');
        if (typeof onOpen === 'function') onOpen();
    } else {
        const toolbar = document.getElementById('xg-side-toolbar');
        if (toolbar) toolbar.classList.remove('pin-visible');
    }
}

function toggleSubtitlePanel() {
    togglePanel('subtitle-panel', 'tool-btn-subtitle', function() {
        // 打开时刷新字幕状态
        if (currentVideoPath) checkSubtitleStatus();
    });
}

function closeSubtitlePanel() {
    document.getElementById('subtitle-panel').classList.remove('active');
    document.getElementById('tool-btn-subtitle').classList.remove('active');
    document.getElementById('xg-side-toolbar').classList.remove('pin-visible');
}

function toggleFilterPanel() {
    togglePanel('filter-panel', 'tool-btn-filter', function() {
        // 素材类型：打开面板时自动用 ffprobe 探测色彩类型（按路径缓存，重复打开不重复请求）
        if (typeof detectVideoColorSpace === 'function') detectVideoColorSpace(false);
        if (window.FilterModule) {
            if (FilterModule.updateFilterUI) {
                const settings = FilterModule.getFilterSettings ? FilterModule.getFilterSettings() : null;
                if (settings) FilterModule.updateFilterUI(settings);
            }
            if (FilterModule.renderPresetsList) FilterModule.renderPresetsList();
        }
        // tab 栏宽度在 display:none → flex 后才可测，必须等布局完成再算渐隐/滚动位置
        requestAnimationFrame(updateFilterTabsFade);
    });
}

function closeFilterPanel() {
    document.getElementById('filter-panel').classList.remove('active');
    document.getElementById('tool-btn-filter').classList.remove('active');
    document.getElementById('xg-side-toolbar').classList.remove('pin-visible');
}

function toggleAudioPanel() {
    const modal = document.getElementById('vfx-modal');
    if (!modal) return;
    if (modal.style.display === 'flex') {
        closeAudioPanel();
        return;
    }
    modal.style.display = 'flex';
    if (!audioFX) initAudioFX();
    // 接入播放器（使用回调确保异步完成）
    ensureAudioAttached();
    buildFxUI();
}

function closeAudioPanel() {
    const modal = document.getElementById('vfx-modal');
    if (modal) modal.style.display = 'none';
}

// 懒接入：每次操作都尝试接入（与音乐播放器一致）
// 关键修复：检测 video 元素变化（切换视频/画质时 xgplayer 会创建新 video 元素）
function ensureAudioAttached() {
    if (!audioFX) initAudioFX();
    if (!audioFX) {
        console.warn('[视频音效] AudioFXEngine 未加载');
        return;
    }
    const player = XgPlayerHelper.getPlayer();
    if (!player) {
        console.warn('[视频音效] 播放器实例不存在');
        return;
    }
    let videoEl = null;
    try {
        videoEl = player.video || document.querySelector('#xg-player video');
    } catch (e) {
        console.warn('[视频音效] 获取 video 元素失败:', e);
    }
    if (!videoEl) {
        console.warn('[视频音效] video 元素不存在');
        return;
    }
    // 关键：检测 video 元素是否变化（切换视频/画质后 xgplayer 会创建新 video 元素）
    // 一旦对旧 videoEl 调用过 createMediaElementSource，旧元素已不可用，必须重新接入新元素
    if (audioFXAttached && audioFX.attached && audioFX.mediaEl === videoEl) return;
    // 元素变化清理：用引擎自带 _detachSource 统一清理（含看护定时器/事件监听/节点图）
    try { if (audioFX.mediaEl && audioFX.mediaEl !== videoEl) { audioFXAttached = false; audioFX._detachSource(); } } catch (e) {}
    // 必须在用户手势内 resume AudioContext，否则浏览器会拒绝
    if (audioFX.ctx && audioFX.ctx.state === 'suspended') {
        audioFX.ctx.resume().catch(function(err) {
            console.warn('[视频音效] AudioContext resume 失败:', err);
        });
    }
    const getter = function() {
        try { return player.volume || 1; } catch (e) { return 1; }
    };
    // 调用 attach，使用回调确保异步完成
    const attachResult = audioFX.attach(videoEl, getter, function(success) {
        audioFXAttached = success;
        if (success) {
            console.log('[视频音效] 接入成功');
            const canvas = document.getElementById('fx-visualizer');
            if (canvas && audioFX.bindVisualizer) audioFX.bindVisualizer(canvas);
            // 接入成功后立即应用一次当前设置（解决 attach 前修改的参数不生效问题）
            try { audioFX.update(); } catch (e) {}
        } else {
            console.warn('[视频音效] 接入失败，下次操作时重试');
        }
    });
    // attach 同步返回 true 时也标记为已接入
    if (attachResult === true) {
        audioFXAttached = true;
    }
}

// 兼容旧接口（避免其他地方调用出错）
function openSubtitleMenu() { toggleSubtitlePanel(); }
function openXgFilterMenu() { toggleFilterPanel(); }
function openAudioFxMenu() { toggleAudioPanel(); }
function closeAudioFxMenu() { closeAudioPanel(); }
function closeXgFilterMenu() { closeFilterPanel(); }

// ===== 滤镜更多预设二级窗口（统一使用 presets.js 的 FilterPresetExplorer）=====
function openXgMorePresets() {
    // 交由统一的 openFilterMorePresets 处理
    if (typeof openFilterMorePresets === 'function') {
        openFilterMorePresets();
    }
}
function closeXgMorePresets() {
    if (typeof closeFilterMorePresets === 'function') {
        closeFilterMorePresets();
    }
}
function applyXgMorePreset(presetId) {
    if (typeof applyMorePreset === 'function') {
        applyMorePreset(presetId);
    }
}

// 切换滤镜标签页（仅切换本模板的 CSS 类）
function switchXgFilterTab(tabName) {
    document.querySelectorAll('.xg-filter-tab').forEach(function(btn) {
        btn.classList.toggle('active', btn.dataset.tab === tabName);
    });
    document.querySelectorAll('.xg-filter-pane').forEach(function(pane) {
        pane.classList.toggle('active', pane.id === 'tab-' + tabName);
    });
    // tab 栏隐藏了滚动条，切到靠右的 tab 时把它滚进可视区，避免"点了没反应"的错觉
    const active = document.querySelector('.xg-filter-tab.active');
    if (active && active.scrollIntoView) {
        try { active.scrollIntoView({ block: 'nearest', inline: 'nearest' }); } catch (e) { /* 旧内核忽略参数 */ }
    }
    updateFilterTabsFade();
}

// 计算 tab 栏两侧渐隐提示：隐藏滚动条后唯一的"还有内容"线索
function updateFilterTabsFade() {
    const wrap = document.getElementById('filter-tabs-wrap');
    const strip = document.getElementById('filter-tabs');
    if (!wrap || !strip) return;
    const maxScroll = strip.scrollWidth - strip.clientWidth;
    wrap.classList.toggle('can-scroll-start', strip.scrollLeft > 1);
    wrap.classList.toggle('can-scroll-end', maxScroll > 1 && strip.scrollLeft < maxScroll - 1);
    // 右侧渐隐要避开滚动区右侧的 padding 留白（滚动到底时 gap = 右 padding），
    // 否则渐隐会盖住最后一个 tab；上限 20px 与 .xg-filter-tabs 的 padding 对齐。
    const rightGap = Math.min(20, Math.max(0, strip.clientWidth - (strip.scrollWidth - strip.scrollLeft)));
    wrap.style.setProperty('--tabs-fade-right', rightGap + 'px');
}

(function initFilterTabsFade() {
    const strip = document.getElementById('filter-tabs');
    if (!strip) return;
    strip.addEventListener('scroll', updateFilterTabsFade, { passive: true });
    window.addEventListener('resize', updateFilterTabsFade);
    updateFilterTabsFade();
})();

// ===== 字幕功能 =====

// 检查字幕状态
async function checkSubtitleStatus() {
    if (!currentVideoPath) return;
    try {
        const resp = await fetch('/api/video/subtitle/status', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ video_path: currentVideoPath })
        });
        const data = await resp.json();
        // 渲染已有字幕
        if (data.subtitles && data.subtitles.length) {
            renderSubtitleMenu(data.subtitles);
        } else {
            renderSubtitleMenu([]);
        }
        // 如果有正在进行的任务，恢复进度显示
        if (data.task_id) {
            currentSubtitleTaskId = data.task_id;
            const progressBox = document.getElementById('subtitle-progress');
            if (progressBox) progressBox.style.display = 'block';
            pollSubtitleProgress(data.task_id);
        }
    } catch (e) {
        console.warn('字幕状态查询失败:', e);
    }
}

// 渲染字幕菜单（按分类分组：双语字幕/中文翻译/原版字幕/其他）
function renderSubtitleMenu(subtitles) {
    const list = document.getElementById('subtitle-menu-list');
    if (!list) return;
    if (!subtitles || !subtitles.length) {
        list.innerHTML = '<div class="xg-menu-item" style="opacity:0.5;cursor:default;">暂无字幕，可使用下方按钮搜索或生成</div>';
        return;
    }

    // 按 label 分类
    const categories = { '双语字幕': [], '中文翻译': [], '原版字幕': [], '其他': [] };
    subtitles.forEach(function(sub, idx) {
        const label = sub.label || sub.filename || ('字幕' + (idx + 1));
        const url = sub.url || '';
        const filename = sub.filename || '';
        const item = { label: label, url: url, filename: filename };
        if (label === '双语字幕' || label.indexOf('双语') >= 0) {
            categories['双语字幕'].push(item);
        } else if (label === '中文翻译' || label.indexOf('中文') >= 0 || label.indexOf('翻译') >= 0) {
            categories['中文翻译'].push(item);
        } else if (label === '原版字幕' || label === '原版' || label.indexOf('原版') >= 0) {
            categories['原版字幕'].push(item);
        } else {
            categories['其他'].push(item);
        }
    });

    let html = '';
    // 分类图标（lucide 风格 SVG，与 Aurora Tech 主题配色统一）
    const categoryIconSvg = {
        '双语字幕': '<span class="xg-ui-icon accent"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M5 8l6 6"/><path d="M4 14l6-6 2-3"/><path d="M2 5h12"/><path d="M7 2h1"/><path d="M22 22l-5-10-5 10"/><path d="M14 18h6"/></svg></span>',
        '中文翻译': '<span class="xg-ui-icon accent"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="10"/><line x1="2" y1="12" x2="22" y2="12"/><path d="M12 2a15.3 15.3 0 0 1 4 10 15.3 15.3 0 0 1-4 10 15.3 15.3 0 0 1-4-10 15.3 15.3 0 0 1 4-10z"/></svg></span>',
        '原版字幕': '<span class="xg-ui-icon warning"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 1a3 3 0 0 0-3 3v8a3 3 0 0 0 6 0V4a3 3 0 0 0-3-3z"/><path d="M19 10v2a7 7 0 0 1-14 0v-2"/><line x1="12" y1="19" x2="12" y2="23"/><line x1="8" y1="23" x2="16" y2="23"/></svg></span>',
        '其他': '<span class="xg-ui-icon muted"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><polyline points="14 2 14 8 20 8"/><line x1="16" y1="13" x2="8" y2="13"/><line x1="16" y1="17" x2="8" y2="17"/></svg></span>'
    };
    const playIconSvg = '<span class="xg-ui-icon sm accent"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polygon points="5 3 19 12 5 21 5 3"/></svg></span>';
    Object.keys(categories).forEach(function(cat) {
        if (!categories[cat].length) return;
        html += '<div style="font-size:11px;color:var(--text3);padding:8px 0 4px;font-weight:600;display:flex;align-items:center;gap:6px;">' +
            (categoryIconSvg[cat] || categoryIconSvg['其他']) + cat + ' (' + categories[cat].length + ')</div>';
        html += categories[cat].map(function(item) {
            const label = escapeHtml(item.label);
            const filename = item.filename ? escapeHtml(' · ' + item.filename) : '';
            const url = item.url;
            return '<div class="xg-menu-item" onclick="loadSpecificSubtitle(\'' + label + '\',\'' + url + '\')" style="display:flex;align-items:center;justify-content:space-between;">' +
                '<span>' + label + '<span style="font-size:11px;color:var(--text3);">' + filename + '</span></span>' +
                playIconSvg + '</div>';
        }).join('');
    });
    list.innerHTML = html || '<div class="xg-menu-item" style="opacity:0.5;cursor:default;">暂无字幕</div>';
}

// 全局状态：自定义字幕渲染层（WebRTC MediaStream 浏览器不渲染原生 track，需自建 DOM）
var _customSubtitleLayer = null;
var _customSubtitleCleanup = null;

// 创建自定义字幕渲染层
function _ensureCustomSubtitleLayer(videoEl) {
    if (_customSubtitleLayer && _customSubtitleLayer.videoEl === videoEl) {
        return _customSubtitleLayer;
    }
    // 清理旧层
    if (_customSubtitleLayer && _customSubtitleLayer.el && _customSubtitleLayer.el.parentNode) {
        _customSubtitleLayer.el.parentNode.removeChild(_customSubtitleLayer.el);
    }
    // xgplayer 容器（video 嵌套在 .xgplayer > .xgplayer-video-wrap 内）
    const container = videoEl.closest('.xgplayer') || videoEl.parentElement;
    if (!container) return null;
    const el = document.createElement('div');
    el.className = 'xg-custom-subtitles';
    el.style.cssText = 'position:absolute;left:0;right:0;z-index:9999;pointer-events:none;text-align:center;transition:opacity 0.15s;';
    container.style.position = container.style.position || 'relative';
    container.appendChild(el);
    _customSubtitleLayer = { el: el, videoEl: videoEl };
    return _customSubtitleLayer;
}

// 更新自定义字幕层位置（跟随视频缩放）
function _positionCustomSubtitleLayer() {
    if (!_customSubtitleLayer) return;
    const layer = _customSubtitleLayer.el;
    const video = _customSubtitleLayer.videoEl;
    if (!layer || !video) return;
    const style = loadSubtitleStyle() || {};
    const posValue = parseInt(style.position || '92');
    layer.style.top = posValue + '%';
    layer.style.bottom = 'auto';
    layer.style.transform = (posValue === 50) ? 'translateY(-50%)' : 'none';
}

// 加载指定字幕（PC xgplayer 版，参数顺序：label, url）
function loadSpecificSubtitle(label, url) {
    const player = XgPlayerHelper.getPlayer();
    if (!player) {
        showAlert('播放器未就绪');
        return;
    }
    try {
        const vidEl = player.video || (player.el && player.el().querySelector('video'));
        if (vidEl) {
            // 移除旧的自定义 track
            vidEl.querySelectorAll('track[data-custom="1"]').forEach(function(t) { t.remove(); });
            // 清理旧监听器
            if (_customSubtitleCleanup) { _customSubtitleCleanup(); _customSubtitleCleanup = null; }

            const track = document.createElement('track');
            track.kind = 'subtitles';
            track.label = label;
            track.srclang = 'zh';
            track.src = url;
            track.default = true;
            track.setAttribute('data-custom', '1');
            track.mode = 'showing';
            vidEl.appendChild(track);

            // 等待 track 加载完成后安装自定义渲染
            const setupCustomRender = function() {
                // 动态查找当前真正的 video 元素（xgplayer WebRTC play 可能替换 DOM）
                const getVid = function() {
                    return document.querySelector('video');
                };
                const vidEl = getVid();
                if (!vidEl) return;

                // 绕过 cuechange + activeCues（WebRTC MediaStream 下 Chromium 有 bug）
                // 改用 setInterval 轮询 currentTime，彻底规避事件绑定失效问题
                let cues = [];
                const tryGetCues = function() {
                    try {
                        const tt = vidEl.textTracks[vidEl.textTracks.length - 1];
                        if (!tt) return false;
                        cues = Array.from(tt.cues || []);
                    } catch (e) { cues = []; }
                    return cues.length > 0;
                };

                if (!tryGetCues()) {
                    setTimeout(function() {
                        if (!tryGetCues()) return;
                        doSetup();
                    }, 800);
                    return;
                }
                doSetup();

                function doSetup() {
                    const layer = _ensureCustomSubtitleLayer(vidEl);
                    if (!layer) return;

                    let lastTime = -1;
                    const render = function() {
                        try {
                            const v = getVid();
                            if (!v || !v.isConnected) return;
                            const now = v.currentTime;
                            if (Math.abs(now - lastTime) < 0.05) return; // 去抖
                            lastTime = now;

                            let matched = null;
                            for (let i = 0; i < cues.length; i++) {
                                const c = cues[i];
                                if (c.startTime <= now && now <= c.endTime) {
                                    matched = c;
                                    break;
                                }
                                if (c.startTime > now) break;
                            }
                            if (matched) {
                                // 字幕文件是第三方内容，先转义防 XSS，再换行
                                layer.el.innerHTML = escapeHtml(matched.text).replace(/\n/g, '<br>');
                                layer.el.style.opacity = '1';
                            } else {
                                layer.el.innerHTML = '';
                                layer.el.style.opacity = '0';
                            }
                        } catch (e) {}
                    };

                    // 200ms 轮询，兼容 WebRTC MediaStream 模式
                    const timerId = setInterval(render, 200);
                    render();

                    const onResize = function() { _positionCustomSubtitleLayer(); };
                    window.addEventListener('resize', onResize);
                    _positionCustomSubtitleLayer();

                    _customSubtitleCleanup = function() {
                        clearInterval(timerId);
                        window.removeEventListener('resize', onResize);
                    };
                }
            };

            // track load 可能异步，先等待 cues 可访问
            setTimeout(setupCustomRender, 300);
        }
    } catch (e) {
        console.warn('加载字幕失败:', e);
    }
    showAlert('字幕已加载: ' + label);
}

// 关闭字幕
function disableSubtitles() {
    const player = XgPlayerHelper.getPlayer();
    if (player) {
        try {
            const vidEl = player.video || (player.el && player.el().querySelector('video'));
            if (vidEl) {
                vidEl.querySelectorAll('track[data-custom="1"]').forEach(function(t) {
                    t.mode = 'disabled';
                    t.remove();
                });
            }
        } catch (e) {}
        // 清理自定义渲染
        if (_customSubtitleCleanup) { _customSubtitleCleanup(); _customSubtitleCleanup = null; }
        if (_customSubtitleLayer && _customSubtitleLayer.el && _customSubtitleLayer.el.parentNode) {
            _customSubtitleLayer.el.parentNode.removeChild(_customSubtitleLayer.el);
        }
        _customSubtitleLayer = null;
    }
    showAlert('字幕已关闭');
}

// ===== 字幕样式设置（带 localStorage 记忆） =====
const SUBTITLE_STYLE_KEY = 'xg_subtitle_style';

function loadSubtitleStyle() {
    try {
        const saved = localStorage.getItem(SUBTITLE_STYLE_KEY);
        if (!saved) return null;
        return JSON.parse(saved);
    } catch (e) { return null; }
}

function saveSubtitleStyle(style) {
    try {
        localStorage.setItem(SUBTITLE_STYLE_KEY, JSON.stringify(style));
    } catch (e) {}
}

function applySubtitleStyle() {
    const style = {
        size: document.getElementById('sub-style-size').value,
        font: document.getElementById('sub-style-font').value,
        position: document.getElementById('sub-style-position').value,
        bg: document.getElementById('sub-style-bg').value,
        color: document.getElementById('sub-style-color').value,
        stroke: document.getElementById('sub-style-stroke').value
    };
    saveSubtitleStyle(style);
    injectSubtitleStyleCSS(style);
    // 同步自定义字幕层位置
    _positionCustomSubtitleLayer();
    // 更新所有数值显示
    const sizeVal = document.getElementById('sub-style-size-val');
    if (sizeVal) sizeVal.textContent = style.size + 'px';
    const posVal = document.getElementById('sub-style-position-val');
    if (posVal) {
        const v = parseInt(style.position);
        if (v <= 10) posVal.textContent = '顶部';
        else if (v >= 85) posVal.textContent = '底部';
        else posVal.textContent = v + '%';
    }
    const bgVal = document.getElementById('sub-style-bg-val');
    if (bgVal) bgVal.textContent = style.bg + '%';
}

function injectSubtitleStyleCSS(style) {
    let styleEl = document.getElementById('xg-subtitle-style-el');
    if (!styleEl) {
        styleEl = document.createElement('style');
        styleEl.id = 'xg-subtitle-style-el';
        document.head.appendChild(styleEl);
    }
    const bgAlpha = parseInt(style.bg) / 100;
    const strokeParts = style.stroke.split(' ');
    const strokeWidth = strokeParts[0] || '0';
    const strokeColor = strokeParts[1] || 'black';
    const textShadow = style.stroke === 'none' ? 'none' : `0 0 2px ${strokeColor}, 0 0 2px ${strokeColor}`;

    // 位置滑块：0=顶部，100=底部，用百分比表示距顶部的距离
    const posValue = parseInt(style.position);
    const topCss = posValue + '%';
    const bottomCss = 'auto';
    const transformCss = (posValue === 50) ? 'translateY(-50%)' : 'none';

    const css = `
        /* 原生 ::cue 样式（文件 src 视频生效） */
        #xg-player video::cue {
            font-size: ${style.size}px !important;
            font-family: ${style.font} !important;
            color: ${style.color} !important;
            background: rgba(0,0,0,${bgAlpha}) !important;
            -webkit-text-stroke: ${strokeWidth} ${strokeColor} !important;
            text-shadow: ${textShadow} !important;
            line-height: 1.4 !important;
        }
        #xg-player video::-webkit-media-text-track-container {
            top: ${topCss} !important;
            bottom: ${bottomCss} !important;
            transform: ${transformCss} !important;
            position: absolute !important;
        }
        #xg-player video::-webkit-media-text-track-display {
            font-size: ${style.size}px !important;
            font-family: ${style.font} !important;
        }
        /* 自定义字幕层（WebRTC MediaStream 兜底） */
        .xg-custom-subtitles {
            font-size: ${style.size}px !important;
            font-family: ${style.font} !important;
            color: ${style.color} !important;
            background: rgba(0,0,0,${bgAlpha}) !important;
            -webkit-text-stroke: ${strokeWidth} ${strokeColor} !important;
            text-shadow: ${textShadow} !important;
            line-height: 1.4 !important;
            padding: 2px 8px !important;
            border-radius: 3px !important;
            white-space: pre-line !important;
            word-wrap: break-word !important;
            max-width: 90% !important;
            margin: 0 auto !important;
        }
    `;
    styleEl.textContent = css;
}

function resetSubtitleStyle() {
    const def = {
        size: '18', font: 'inherit', position: '92',
        bg: '50', color: '#ffffff', stroke: '1px black'
    };
    document.getElementById('sub-style-size').value = def.size;
    document.getElementById('sub-style-font').value = def.font;
    document.getElementById('sub-style-position').value = def.position;
    document.getElementById('sub-style-bg').value = def.bg;
    document.getElementById('sub-style-color').value = def.color;
    document.getElementById('sub-style-stroke').value = def.stroke;
    applySubtitleStyle();
    showAlert('字幕样式已重置');
}

// 兼容旧版位置值（top/middle/bottom）转换为新版百分比
function normalizePosition(pos) {
    if (pos === 'top') return '8';
    if (pos === 'middle') return '50';
    if (pos === 'bottom') return '92';
    return pos; // 数字字符串
}

function initSubtitleStyleControls() {
    const saved = loadSubtitleStyle();
    if (saved) {
        // 兼容旧版位置值
        saved.position = normalizePosition(saved.position);
        if (saved.size) document.getElementById('sub-style-size').value = saved.size;
        if (saved.font) document.getElementById('sub-style-font').value = saved.font;
        if (saved.position) document.getElementById('sub-style-position').value = saved.position;
        if (saved.bg !== undefined) document.getElementById('sub-style-bg').value = saved.bg;
        if (saved.color) document.getElementById('sub-style-color').value = saved.color;
        if (saved.stroke) document.getElementById('sub-style-stroke').value = saved.stroke;
        applySubtitleStyle();
    } else {
        applySubtitleStyle();
    }
}

// ===== 本地字幕文件选择 =====
function pickLocalSubtitleFile() {
    const input = document.getElementById('local-subtitle-input');
    if (input) input.click();
}

function onLocalSubtitlePicked(event) {
    const file = event.target.files[0];
    event.target.value = '';  // 重置以便重复选择
    if (!file) return;

    const label = '本地: ' + file.name;
    // ASS/SSA/SUB/SMI 先转 VTT 再交给 video.js/xgplayer 原生字幕轨道
    const ext = (file.name.split('.').pop() || '').toLowerCase();
    if (typeof window.convertSubtitleToVtt === 'function' && ['ass', 'ssa', 'sub', 'smi'].indexOf(ext) >= 0) {
        const reader = new FileReader();
        reader.onload = function () {
            try {
                const vtt = window.convertSubtitleToVtt(String(reader.result), ext);
                const url = URL.createObjectURL(new Blob([vtt], { type: 'text/vtt' }));
                loadSpecificSubtitle(label, url);
            } catch (e) {
                showToast('字幕转换失败');
            }
        };
        reader.onerror = function () { showToast('读取字幕文件失败'); };
        reader.readAsText(file);
        return;
    }

    // 创建本地字幕 URL
    const url = URL.createObjectURL(file);
    loadSpecificSubtitle(label, url);
}

// ===== 联网搜索字幕 =====
let _onlineSubtitles = [];

function showOnlineSubtitleSearch() {
    document.getElementById('online-subtitle-search-area').style.display = 'block';
    const input = document.getElementById('online-sub-input');
    if (input && !input.value && currentVideoName) {
        // 默认填充视频名（去扩展名）
        input.value = currentVideoName.replace(/\.[^.]+$/, '');
    }
    input.focus();
}

function hideOnlineSubtitleSearch() {
    document.getElementById('online-subtitle-search-area').style.display = 'none';
    document.getElementById('online-sub-result').innerHTML = '';
    document.getElementById('online-sub-status').textContent = '';
    _onlineSubtitles = [];
}

async function doOnlineSubtitleSearch() {
    const input = document.getElementById('online-sub-input');
    const btn = document.getElementById('online-sub-search-btn');
    const resultEl = document.getElementById('online-sub-result');
    const statusEl = document.getElementById('online-sub-status');

    let keyword = input ? input.value.trim() : '';
    if (!keyword && currentVideoName) {
        keyword = currentVideoName.replace(/\.[^.]+$/, '');
    }
    if (!keyword) {
        showAlert('请输入搜索关键词');
        return;
    }

    btn.disabled = true;
    btn.textContent = '搜索中...';
    resultEl.innerHTML = '<div style="padding:24px;text-align:center;color:var(--text3);font-size:12px;">正在搜索...</div>';
    statusEl.textContent = '';

    try {
        const resp = await fetch('/api/subtitle/search', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ keyword: keyword, video_path: currentVideoPath })
        });
        const data = await resp.json();
        btn.disabled = false;
        btn.textContent = '搜索';

        if (data.success === false) {
            resultEl.innerHTML = '<div style="padding:24px;text-align:center;color:var(--danger);font-size:12px;">' + escapeHtml(data.error || '搜索失败') + '</div>';
            statusEl.textContent = data.error || '搜索失败';
            if (data.disabled) {
                statusEl.textContent = '联网搜索字幕功能已关闭，请在管理后台开启';
            }
            return;
        }

        const subs = data.subtitles || [];
        _onlineSubtitles = subs;
        if (subs.length === 0) {
            resultEl.innerHTML = '<div style="padding:24px;text-align:center;color:var(--text3);font-size:12px;">未找到匹配字幕</div>';
            statusEl.textContent = '未找到字幕';
            return;
        }
        statusEl.textContent = '找到 ' + subs.length + ' 个字幕，点击下载并加载';
        renderOnlineSubtitleResults();
    } catch (err) {
        btn.disabled = false;
        btn.textContent = '搜索';
        resultEl.innerHTML = '<div style="padding:24px;text-align:center;color:var(--danger);font-size:12px;">网络错误：' + escapeHtml(err.message) + '</div>';
        statusEl.textContent = '网络错误';
    }
}

function renderOnlineSubtitleResults() {
    const list = document.getElementById('online-sub-result');
    if (!list) return;
    let html = '';
    for (let i = 0; i < _onlineSubtitles.length; i++) {
        const s = _onlineSubtitles[i];
        const langs = (s.languages || []).join(' / ') || '未知';
        const mtTag = s.mt ? '<span class="sub-tag" style="background:rgba(255,180,0,0.15);color:#ffb400;">机翻</span>' : '';
        const extTag = '<span class="sub-tag">' + (s.ext || 'srt').toUpperCase() + '</span>';
        let srcTag = '<span class="sub-tag">迅雷</span>';
        if (s.source === 'avsubtitles') srcTag = '<span class="sub-tag" style="background:rgba(91,156,245,0.15);color:var(--accent);">AVSub</span>';
        else if (s.source === 'opensubtitles') srcTag = '<span class="sub-tag" style="background:rgba(46,204,113,0.15);color:#2ecc71;">OSub</span>';
        else if (s.source === 'shooter') srcTag = '<span class="sub-tag" style="background:rgba(155,89,182,0.15);color:#9b59b6;">射手</span>';
        html += '<div class="xg-online-sub-item" onclick="downloadOnlineSubtitle(' + i + ')">' +
            '<div class="sub-name">' + escapeHtml(s.name || '未命名') + '</div>' +
            '<div class="sub-meta">' +
            '<span style="display:inline-flex;align-items:center;gap:3px;"><span class="xg-ui-icon sm" style="width:12px;height:12px;"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="10"/><line x1="2" y1="12" x2="22" y2="12"/><path d="M12 2a15.3 15.3 0 0 1 4 10 15.3 15.3 0 0 1-4 10 15.3 15.3 0 0 1-4-10 15.3 15.3 0 0 1 4-10z"/></svg></span>' + escapeHtml(langs) + '</span>' +
            extTag + mtTag + srcTag +
            '</div>' +
            '</div>';
    }
    list.innerHTML = html;
}

async function downloadOnlineSubtitle(index) {
    const sub = _onlineSubtitles[index];
    if (!sub) return;
    const statusEl = document.getElementById('online-sub-status');
    statusEl.textContent = '正在下载: ' + (sub.name || '字幕');

    try {
        const resp = await fetch('/api/subtitle/download', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                url: sub.url,
                video_path: currentVideoPath,
                name: sub.name,
                ext: sub.ext,
                languages: sub.languages
            })
        });
        const data = await resp.json();
        if (data.success && data.url) {
            const label = ((sub.languages && sub.languages.length) ? sub.languages.join('/') + ' - ' : '') + '在线字幕';
            loadSpecificSubtitle(label, data.url);
            statusEl.textContent = '字幕下载并加载成功';
            // 刷新字幕菜单
            setTimeout(checkSubtitleStatus, 500);
        } else {
            statusEl.textContent = '下载失败：' + (data.error || '未知错误');
        }
    } catch (err) {
        statusEl.textContent = '网络错误：' + err.message;
    }
}

// ===== AI 生成字幕 =====
let currentSubtitleTaskId = null;
let subtitlePollTimer = null;
// vivo 语音转写（外部插件）可选入口：仅在 /api/plugin/status 检测到插件时启用
let _xgSubVivoReady = false;

// 能力模块未引入时视为“未知能力” → 不禁用任何语言，避免误伤
function _xgSubVivoAllows(lang) {
    return (typeof VivoCaps !== 'undefined') ? VivoCaps.allows(lang) : true;
}

// 打开 AI 字幕语言选择对话框时初始化识别引擎 UI（幂等，插件检测失败则保持隐藏）
function initXgSubEngineUI() {
    if (_xgSubVivoReady) return;
    if (typeof VivoCaps === 'undefined') return;
    VivoCaps.load(function(caps) {
        if (!caps) return;   // 未检测到插件：行为同旧版
        _xgSubVivoReady = true;
        const wrap = document.getElementById('ai-sub-engine-wrap');
        if (wrap) wrap.style.display = 'flex';
        onXgSubEngineChange();
    });
}

// 识别引擎切换：按插件实测能力禁用不支持的语言（如越南语/阿拉伯语）
function onXgSubEngineChange() {
    const sel = document.getElementById('ai-sub-engine');
    const vivo = _xgSubVivoReady && sel && sel.value === 'vivo';
    const langSel = document.getElementById('ai-sub-source-lang');
    if (langSel) {
        for (let i = 0; i < langSel.options.length; i++) {
            const opt = langSel.options[i];
            opt.disabled = vivo && !_xgSubVivoAllows(opt.value);
        }
        if (vivo && langSel.value && !_xgSubVivoAllows(langSel.value)) {
            langSel.value = '';   // 切到 vivo 时若当前语言不支持，回落到自动检测
        }
    }
    const hint = document.getElementById('ai-sub-engine-hint');
    if (hint) {
        hint.textContent = vivo
            ? ((typeof VivoCaps !== 'undefined') ? VivoCaps.hint() : '')
            : '';
    }
}

// 显示 AI 字幕语言选择对话框
function showAISubtitleDialog() {
    if (!currentVideoPath) {
        showAlert('未指定视频');
        return;
    }
    initXgSubEngineUI();
    document.getElementById('ai-subtitle-lang-dialog').style.display = 'block';
    const sel = document.getElementById('ai-sub-source-lang');
    if (sel) sel.focus();
}

function hideAISubtitleDialog() {
    document.getElementById('ai-subtitle-lang-dialog').style.display = 'none';
}

async function confirmAISubtitleRequest() {
    const sel = document.getElementById('ai-sub-source-lang');
    const sourceLang = sel ? sel.value : '';
    hideAISubtitleDialog();
    await requestAISubtitle(sourceLang);
}

async function requestAISubtitle(sourceLang) {
    if (!currentVideoPath) {
        showAlert('未指定视频');
        return;
    }
    const progressBox = document.getElementById('subtitle-progress');
    const fill = document.getElementById('subtitle-progress-fill');
    const text = document.getElementById('subtitle-progress-text');
    progressBox.style.display = 'block';
    fill.style.width = '0%';
    const langLabel = sourceLang ? ('语言: ' + sourceLang) : '语言: 自动检测';
    text.textContent = '正在提交 AI 字幕生成请求（' + langLabel + '）...';

    try {
        const payload = { video_path: currentVideoPath };
        if (sourceLang) payload.source_lang = sourceLang;
        // 识别引擎：vivo 仅在插件可用且被选中时携带
        const engSel = document.getElementById('ai-sub-engine');
        if (_xgSubVivoReady && engSel && engSel.value === 'vivo') payload.provider = 'vivo';
        const resp = await fetch('/api/video/subtitle/request', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(payload)
        });
        const data = await resp.json();
        if (data.success && data.task_id) {
            currentSubtitleTaskId = data.task_id;
            text.textContent = '已提交（' + langLabel + '），等待处理...';
            pollSubtitleProgress(data.task_id);
        } else {
            text.textContent = data.error || '请求失败';
            // 5 秒后隐藏进度框
            setTimeout(function() { progressBox.style.display = 'none'; }, 5000);
        }
    } catch (err) {
        text.textContent = '网络错误：' + err.message;
        setTimeout(function() { progressBox.style.display = 'none'; }, 5000);
    }
}

function pollSubtitleProgress(taskId) {
    if (!taskId) return;
    currentSubtitleTaskId = taskId;
    const fill = document.getElementById('subtitle-progress-fill');
    const text = document.getElementById('subtitle-progress-text');
    const progressBox = document.getElementById('subtitle-progress');
    if (subtitlePollTimer) clearInterval(subtitlePollTimer);

    subtitlePollTimer = setInterval(async function() {
        try {
            const resp = await fetch('/api/video/subtitle/progress', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ task_id: taskId })
            });
            const data = await resp.json();

            if (data.error) {
                clearInterval(subtitlePollTimer);
                subtitlePollTimer = null;
                text.textContent = '错误：' + data.error;
                return;
            }

            const progress = data.progress || 0;
            fill.style.width = progress + '%';

            if (data.status === 'completed') {
                clearInterval(subtitlePollTimer);
                subtitlePollTimer = null;
                fill.style.width = '100%';
                text.innerHTML = '<img src="/icons/ic_success.svg" alt="" class="icon-sm"> 字幕生成完成';
                if (data.subtitles && data.subtitles.length) {
                    renderSubtitleMenu(data.subtitles);
                }
                setTimeout(function() {
                    progressBox.style.display = 'none';
                    // 再次刷新字幕状态
                    checkSubtitleStatus();
                }, 2000);
            } else if (data.status === 'failed') {
                clearInterval(subtitlePollTimer);
                subtitlePollTimer = null;
                text.textContent = '生成失败：' + (data.error || '未知错误');
            } else if (data.status === 'cancelled') {
                clearInterval(subtitlePollTimer);
                subtitlePollTimer = null;
                text.textContent = '已取消';
                setTimeout(function() { progressBox.style.display = 'none'; }, 2000);
            } else {
                // queued 或 running
                let msg = '生成中... ' + Math.round(progress) + '%';
                if (data.detail) msg += ' (' + data.detail + ')';
                if (data.device_used) msg += ' [' + data.device_used + ']';
                text.textContent = msg;
            }
        } catch (err) {
            // 网络错误时不停止轮询，但提示
            text.textContent = '轮询失败：' + err.message + '（重试中）';
        }
    }, 2000);
}

async function cancelAISubtitleTask() {
    if (!currentSubtitleTaskId) return;
    try {
        await fetch('/api/video/subtitle/cancel', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ task_id: currentSubtitleTaskId })
        });
        if (subtitlePollTimer) {
            clearInterval(subtitlePollTimer);
            subtitlePollTimer = null;
        }
        const text = document.getElementById('subtitle-progress-text');
        if (text) text.textContent = '已取消';
        const progressBox = document.getElementById('subtitle-progress');
        setTimeout(function() { progressBox.style.display = 'none'; }, 1500);
        currentSubtitleTaskId = null;
    } catch (err) {
        showAlert('取消失败：' + err.message);
    }
}

// ===== 收藏功能 =====

async function toggleFavorite() {
    if (!currentVideoPath) return;
    const el = document.getElementById('action-favorite');
    el.classList.toggle('active');
    const result = await XgPlayerHelper.toggleFavorite(currentVideoPath);
    if (result.success === false) {
        el.classList.toggle('active'); // 回滚
        showAlert(result.error || '操作失败');
    } else {
        showAlert(el.classList.contains('active') ? '已收藏' : '已取消收藏');
    }
}

// 检查收藏状态
async function checkFavoriteStatus() {
    if (!currentVideoPath) return;
    const result = await XgPlayerHelper.checkFavorite(currentVideoPath);
    if (result.favorited) {
        document.getElementById('action-favorite').classList.add('active');
    }
}

// ===== 分享功能 =====
function shareVideo() {
    // 复制链接到剪贴板
    if (navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard.writeText(window.location.href).then(function() {
            showAlert('链接已复制到剪贴板');
        }).catch(function() {
            fallbackCopy(window.location.href);
        });
    } else {
        fallbackCopy(window.location.href);
    }
}

// 兼容旧浏览器的复制方法
function fallbackCopy(text) {
    const textarea = document.createElement('textarea');
    textarea.value = text;
    textarea.style.position = 'fixed';
    textarea.style.opacity = '0';
    document.body.appendChild(textarea);
    textarea.select();
    try {
        document.execCommand('copy');
        showAlert('链接已复制');
    } catch (e) {
        showAlert('复制失败，请手动复制: ' + text);
    }
    document.body.removeChild(textarea);
}

// ===== 音效引擎（可选） =====

// 初始化音效引擎
function initAudioFX() {
    if (audioFX) return;
    if (!window.AudioFXEngine) return;
    audioFX = new AudioFXEngine({ storageKey: 'pc_xg_audio_fx' });
    audioFX.init();
    audioFX.load();
    // 自愈通知：引擎检测到"接管后持续无声"会自行重建音频源，这里只做可见提示。
    // 现场取证用：console 里执行 JSON.stringify(window.__fxDiag) 把结果发回来。
    audioFX.onSelfHeal = function (ok) {
        syncFxBypassBtn();
        if (window.showToast) {
            showToast(ok ? '音效异常已自动恢复' : '音效链路异常，已切到原声直通');
        }
    };
    // 浏览器 autoplay 策略：AudioContext 的 resume 必须在用户手势内执行。
    // 在播放器容器上绑定一次手势监听，用户一交互就解锁，后续 attach 才能成功。
    unlockAudioContextOnGesture();
}

// 用户手势解锁 AudioContext（mousedown/touchstart/click 任一即可）
function unlockAudioContextOnGesture() {
    const container = document.getElementById('xg-player');
    if (!container || container.__fxUnlockBound) return;
    container.__fxUnlockBound = true;
    ['mousedown', 'touchstart', 'click'].forEach(function(evt) {
        container.addEventListener(evt, function() {
            if (audioFX && audioFX.ctx && audioFX.ctx.state === 'suspended') {
                audioFX.ctx.resume().then(function() {
                    // 解锁后引擎若仍未接入（此前接入曾被 autoplay 策略拒绝/挂起中断），
                    // 必须在这里补一次接入 —— 此前只 resume 不重挂，ctx 已运行却没人
                    // 再调 attach，音效从此静默失效（2026-09-29 视频端失效排查）。
                    try { attachAudioEffectsToXgPlayer(XgPlayerHelper.getPlayer()); } catch (e) {}
                }).catch(function() {});
            } else if (audioFX && audioFX.ctx && audioFX.ctx.state === 'running' && !audioFX.attached) {
                // ctx 已解锁但从未接入成功（如页面加载时 attach 被 resume 挂起跳过）
                try { attachAudioEffectsToXgPlayer(XgPlayerHelper.getPlayer()); } catch (e) {}
            }
        }, { passive: true });
    });
}

// 将音效引擎接入 xgplayer（在播放器初始化或切换画质后调用）
function attachAudioEffectsToXgPlayer(player) {
    if (!player) return;
    if (!audioFX) initAudioFX();
    if (!audioFX) return;
    let videoEl = null;
    try {
        videoEl = player.video || document.querySelector('#xg-player video');
    } catch (e) {
        console.warn('获取 video 元素失败:', e);
    }
    if (!videoEl) return;
    // 检测 video 元素变化，已接入同一元素则跳过
    if (audioFXAttached && audioFX.attached && audioFX.mediaEl === videoEl) return;
    // video 元素变化时清理旧接入：用引擎自带 _detachSource 统一清理
    // （含静默看护定时器/暂停播放事件监听/节点图），避免残留旧图节点
    try { if (audioFX.mediaEl && audioFX.mediaEl !== videoEl) { audioFXAttached = false; audioFX._detachSource(); } } catch (e) {}
    const getter = function() {
        try { return player.volume || 1; } catch (e) { return 1; }
    };
    // 注意：此处可能不在用户手势内，resume 可能失败，真正的接入在用户打开音效面板时完成
    if (audioFX.ctx && audioFX.ctx.state === 'suspended') {
        audioFX.ctx.resume().catch(function(){});
    }
    audioFX.attach(videoEl, getter, function(success) {
        audioFXAttached = success;
        if (success) {
            console.log('[视频音效] 接入成功（自动）');
            const canvas = document.getElementById('fx-visualizer');
            if (canvas && audioFX.bindVisualizer) audioFX.bindVisualizer(canvas);
            try { audioFX.update(); } catch (e) {}
        }
    });
}

// 构建音效 UI（同步当前值 + 构建 GEQ）
function buildFxUI() {
    if (!audioFX) return;
    const geqEl = document.getElementById('fx-geq');
    if (!geqEl) return;

    // 同步主滑块当前值
    const effects = audioFX.effects || {};
    const sliderKeys = ['bass', 'vocal', 'treble', 'balance'];
    sliderKeys.forEach(function(key) {
        const slider = document.getElementById('fx-' + key);
        const valEl = document.getElementById('fx-' + key + '-val');
        const v = effects[key] !== undefined ? effects[key] : 0;
        if (slider) slider.value = v;
        if (valEl) valEl.textContent = key === 'balance' ? v : v + '%';
    });

    // 同步混响湿度
    const wetPct = Math.round((audioFX.wetGain || 0) * 100);
    const wetSlider = document.getElementById('fx-wet');
    const wetVal = document.getElementById('fx-wet-val');
    if (wetSlider) wetSlider.value = wetPct;
    if (wetVal) wetVal.textContent = wetPct + '%';

    // 构建十段 GEQ
    const freqs = AudioFXEngine.GEQ_BANDS;
    let html = '';
    for (var i = 0; i < freqs.length; i++) {
        var f = freqs[i];
        var label = f >= 1000 ? (f / 1000) + 'k' : f;
        var v = audioFX.geq[i] || 0;
        html += '<div style="text-align:center;">';
        html += '<div style="font-size:10px;color:var(--accent);margin-bottom:2px;" id="fx-geq-' + i + '-val">' + (v > 0 ? '+' : '') + v.toFixed(1) + '</div>';
        html += '<input type="range" class="vfx-geq-slider" min="-12" max="12" value="' + v + '" step="0.5" oninput="updateFxGEQ(' + i + ', this.value)" style="width:100%;height:60px;writing-mode:vertical-lr;direction:rtl;">';
        html += '<div style="font-size:10px;color:var(--text3);margin-top:2px;">' + label + '</div>';
        html += '</div>';
    }
    geqEl.innerHTML = html;

    // 同步高级效果
    const advKeys = ['stereoWidth','delayTime','delayFeedback','chorusDepth','chorusRate','noiseGateThreshold','multiCompLow','multiCompMid','multiCompHigh','transientAttack','transientSustain'];
    advKeys.forEach(function(key) {
        const slider = document.getElementById('fx-' + key);
        const valEl = document.getElementById('fx-' + key + '-val');
        const v = audioFX[key] !== undefined ? audioFX[key] : 0;
        if (slider) slider.value = v;
        if (valEl) {
            if (key === 'delayTime') valEl.textContent = v + 'ms';
            else if (key === 'noiseGateThreshold') valEl.textContent = v + 'dB';
            else valEl.textContent = v;
        }
    });
    // 同步卡拉OK
    const karaokeEl = document.querySelector('#fx-advanced input[type="checkbox"]');
    if (karaokeEl) karaokeEl.checked = audioFX.karaoke || false;

    // 同步 A/B 按钮文案：applyPreset 内部会 setBypass(false)，若不重新同步，
    // 按钮会停在「恢复」高亮上 —— 用户看到"恢复"亮着却仍无声，极易误判状态。
    syncFxBypassBtn();

    const canvas = document.getElementById('fx-visualizer');
    if (canvas && audioFX.bindVisualizer) {
        audioFX.bindVisualizer(canvas);
    }
}

// 应用音效预设
function applyAudioPreset(name) {
    ensureAudioAttached();
    if (audioFX && audioFX.applyPreset) {
        audioFX.applyPreset(name);
        buildFxUI();
    }
}

// 更新音效参数
function updateFxParam(key, value) {
    ensureAudioAttached();
    if (audioFX && audioFX.setEffect) {
        audioFX.setEffect(key, parseFloat(value));
        const valEl = document.getElementById('fx-' + key + '-val');
        if (valEl) {
            if (key === 'balance') valEl.textContent = value;
            else valEl.textContent = value + '%';
        }
    }
}

// 更新十段 GEQ
function updateFxGEQ(idx, value) {
    ensureAudioAttached();
    if (audioFX && audioFX.setGEQBand) {
        audioFX.setGEQBand(idx, parseFloat(value));
        const valEl = document.getElementById('fx-geq-' + idx + '-val');
        if (valEl) {
            const v = parseFloat(value);
            valEl.textContent = (v > 0 ? '+' : '') + v.toFixed(1);
        }
    }
}

// 设置混响
function setFxReverb(preset, wet) {
    ensureAudioAttached();
    if (audioFX && audioFX.setReverb) {
        audioFX.setReverb(preset, wet);
        const wetSlider = document.getElementById('fx-wet');
        const wetVal = document.getElementById('fx-wet-val');
        const pct = Math.round(wet * 100);
        if (wetSlider) wetSlider.value = pct;
        if (wetVal) wetVal.textContent = pct + '%';
    }
}

// 更新混响湿度
function updateFxWet(value) {
    if (audioFX && audioFX.setReverb) {
        const wet = parseInt(value) / 100;
        audioFX.setReverb(audioFX.reverbPreset || 'none', wet);
        const valEl = document.getElementById('fx-wet-val');
        if (valEl) valEl.textContent = value + '%';
    }
}

// 更新高级效果参数
function updateAdvancedFx(key, value) {
    ensureAudioAttached();
    if (audioFX && audioFX.setAdvancedFx) {
        audioFX.setAdvancedFx(key, value);
        const valEl = document.getElementById('fx-' + key + '-val');
        if (valEl) {
            const v = parseFloat(value);
            if (key === 'stereoWidth') valEl.textContent = v;
            else if (key === 'delayTime') valEl.textContent = v + 'ms';
            else if (key === 'noiseGateThreshold') valEl.textContent = v + 'dB';
            else if (key === 'karaoke') valEl.textContent = '';
            else valEl.textContent = v;
        }
    }
}

// 重置音效
function resetAudioFx() {
    if (audioFX) {
        audioFX.applyPreset('none');
        audioFX.setGEQ([0,0,0,0,0,0,0,0,0,0]);
        // 重置高级效果
        ['stereoWidth','delayTime','delayFeedback','chorusDepth','chorusRate','noiseGateThreshold','multiCompLow','multiCompMid','multiCompHigh','transientAttack','transientSustain'].forEach(function(k) {
            audioFX.setAdvancedFx(k, 0);
        });
        // 噪声门语义例外：-60=关闭(门全开)，0=压得最狠 —— 重置必须是 -60 而不是 0
        audioFX.setAdvancedFx('noiseGateThreshold', -60);
        // ⚠ 必须传布尔 false 而不是字符串 '0'：JS 里 !!'0' === true（非空字符串一律
        // truthy），传 '0' 会被解析成【开启卡拉OK】并持久化 —— 用户点一次「重置」
        // 就等于给处理链上了一个静音开关（2026-09-29 缺陷 F）。
        audioFX.setAdvancedFx('karaoke', false);
        buildFxUI();
    }
}

// 按引擎真实状态刷新 A/B 按钮外观（单一来源，避免各处各写一套导致状态漂移）
function syncFxBypassBtn() {
    const btn = document.getElementById('fx-bypass-btn');
    if (!btn || !audioFX) return;
    const b = !!audioFX.bypassed;
    btn.textContent = b ? '恢复' : 'A/B 对比';
    btn.style.background = b ? 'var(--accent)' : '';
    btn.style.color = b ? '#fff' : '';
    btn.style.borderColor = b ? 'var(--accent)' : '';
}

// A/B 对比
function toggleFxBypass() {
    if (audioFX && audioFX.toggleBypass) {
        audioFX.toggleBypass();
        syncFxBypassBtn();
    }
}

// ===== 播放列表 =====

// 当前视频转成列表项（同主演接口会排除自身，需要手动补回并置顶）
function currentVideoAsItem() {
    return {
        path: currentVideoPath,
        name: currentVideoName || '',
        title: currentVideoName || ''
    };
}

// 加载所有视频用于播放列表
function loadAllVideosForEpisodes() {
    fetch('/api/video/list?sort_by=name&sort_order=asc&page=1&per_page=100')
        .then(function(r) { return r.json(); })
        .then(function(data) {
            allVideos = data.videos || [];
            renderEpisodes();
        })
        .catch(function() {});
}

// 统一入口：按数据源加载播放列表
// same_actor（默认）| series | all
function loadEpisodeSource(source) {
    playlistSource = source || 'same_actor';
    if (playlistSource === 'all') { loadAllVideosForEpisodes(); return; }
    if (playlistSource === 'series') { loadSeriesVideos(); return; }
    loadSameActorVideos();
}

// 同主演视频列表（播放列表默认视图）
function loadSameActorVideos() {
    if (!currentVideoPath) return;
    fetch('/api/guaxiao/same_actor?path=' + encodeURIComponent(currentVideoPath) + '&limit=200')
        .then(function(r) { return r.json(); })
        .then(function(data) {
            if (!data || !data.success) { loadAllVideosForEpisodes(); return; }
            const items = (data.videos || []).map(function(v) {
                return { path: v.path, name: v.name || '', title: v.title || '' };
            });
            // 刮削数据里没有主演（或该主演只有这一部）时回退全部视频，避免列表空白
            if (!items.length) { loadAllVideosForEpisodes(); return; }
            allVideos = [currentVideoAsItem()].concat(items);
            renderEpisodes();
            renderPlaylistSelector();
        })
        .catch(function() { loadAllVideosForEpisodes(); });
}

// 探测当前视频归属的系列（可能属于多个），供"系列中的视频"选项使用
function loadSeriesOfVideo() {
    if (!currentVideoPath) return;
    fetch('/api/video/series_by_video?path=' + encodeURIComponent(currentVideoPath))
        .then(function(r) { return r.json(); })
        .then(function(data) {
            if (data && data.success) {
                seriesOfVideo = data.series || [];
                renderPlaylistSelector();
            }
        })
        .catch(function() {});
}

// 系列中的视频（属于多个系列时取第一个，按 order 升序）
function loadSeriesVideos() {
    if (!seriesOfVideo.length) { loadSameActorVideos(); return; }
    const series = seriesOfVideo[0];
    allVideos = (series.videos || []).map(function(v) {
        return { path: v.path, name: v.name || '', title: v.title || '' };
    });
    renderEpisodes();
    renderPlaylistSelector();
}

// 渲染播放列表
function renderEpisodes() {
    const container = document.getElementById('episode-list');
    if (!container) return;
    if (!allVideos.length) {
        container.innerHTML = '<div class="xg-empty-hint">暂无视频</div>';
        return;
    }
    // 跳转沿用当前数据源（pl_source），使系列/全部视图在翻页后保持连续；
    // 注意路由是 /player（历史写法 /player_xg 无对应路由，会 404）
    const keepSource = (playlistSource === 'series' || playlistSource === 'all')
        ? '&pl_source=' + playlistSource : '';
    container.innerHTML = allVideos.map(function(v, index) {
        const isActive = v.path === currentVideoPath;
        const displayName = v.title || v.name || '未知';
        return '<div class="xg-episode-item ' + (isActive ? 'active' : '') + '" onclick="location.href=\'/player?video=' + encodePathAttr(v.path) + keepSource + '\'">' +
            '<div class="xg-episode-num">' + (index + 1) + '</div>' +
            '<div style="flex:1;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;" title="' + escapeHtml(v.name || '') + '">' + escapeHtml(displayName) + '</div>' +
        '</div>';
    }).join('');
}

// 加载播放列表
function loadAllPlaylists() {
    fetch('/api/user/playlists')
        .then(function(r) { return r.json(); })
        .then(function(data) {
            if (data.success) {
                allPlaylists = data.playlists || [];
                renderPlaylistSelector();
            }
        })
        .catch(function() {});
}

// 渲染播放列表选择器：智能列表（同主演/系列/全部）+ 用户自建播放列表
function renderPlaylistSelector() {
    const sel = document.getElementById('playlist-selector');
    if (!sel) return;
    const hasSeries = seriesOfVideo.length > 0;
    let html = '<optgroup label="智能列表">';
    html += '<option value="same_actor"' + (playlistSource === 'same_actor' ? ' selected' : '') + '>同主演</option>';
    html += '<option value="series"' + (playlistSource === 'series' ? ' selected' : '') +
        (hasSeries ? '' : ' disabled') + '>系列中的视频' +
        (hasSeries ? ' (' + seriesOfVideo[0].videos.length + ')' : '（无）') + '</option>';
    html += '<option value="all"' + (playlistSource === 'all' ? ' selected' : '') + '>全部视频</option>';
    html += '</optgroup>';
    if (allPlaylists.length) {
        html += '<optgroup label="我的播放列表">';
        allPlaylists.forEach(function(pl) {
            html += '<option value="playlist:' + pl.id + '"' +
                (pl.id === currentPlaylistId ? ' selected' : '') + '>' +
                escapeHtml(pl.name) + ' (' + pl.videos.length + ')</option>';
        });
        html += '</optgroup>';
    }
    sel.innerHTML = html;
    const actions = document.getElementById('playlist-actions');
    if (actions) actions.style.display = currentPlaylistId ? 'flex' : 'none';
}

// 切换播放列表
function switchPlaylist() {
    const sel = document.getElementById('playlist-selector');
    const value = sel.value || '';
    // 用户自建播放列表：值形如 playlist:<id>
    if (value.indexOf('playlist:') === 0) {
        currentPlaylistId = value.slice('playlist:'.length);
        const pl = allPlaylists.find(function(p) { return p.id === currentPlaylistId; });
        if (pl) {
            allVideos = pl.videos.map(function(v) {
                return { path: v.path, name: v.name, title: v.title };
            });
            renderEpisodes();
        }
        renderPlaylistSelector();
        return;
    }
    // 智能列表：交给统一入口（其内部会重渲染选择器与列表）
    currentPlaylistId = '';
    loadEpisodeSource(value || 'same_actor');
}

// 新建播放列表
function showCreatePlaylist() {
    showPrompt('请输入播放列表名称：', function(name) {
        if (!name || !name.trim()) return;
        fetch('/api/user/playlists/create', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ name: name.trim() })
        }).then(function(r) { return r.json(); }).then(function(data) {
            if (data.success) {
                currentPlaylistId = data.id;
                loadAllPlaylists();
            } else {
                showAlert(data.error || '创建失败');
            }
        }).catch(function() { showAlert('网络错误'); });
    });
}

// 添加当前视频到播放列表
function addCurrentToPlaylist() {
    if (!currentPlaylistId || !currentVideoPath) return;
    fetch('/api/user/playlists/add_video', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ id: currentPlaylistId, video_path: currentVideoPath, video_name: currentVideoName })
    }).then(function(r) { return r.json(); }).then(function(data) {
        if (data.success) {
            showAlert('已添加到播放列表');
            loadAllPlaylists();
        } else {
            showAlert(data.error || '添加失败');
        }
    }).catch(function() { showAlert('网络错误'); });
}

// 删除当前播放列表
function deleteCurrentPlaylist() {
    if (!currentPlaylistId) return;
    showConfirm('确定删除此播放列表？', function() {
        fetch('/api/user/playlists/delete', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ id: currentPlaylistId })
        }).then(function(r) { return r.json(); }).then(function(data) {
            if (data.success) {
                // 删除后回到默认视图（同主演），并刷新选择器
                currentPlaylistId = '';
                loadAllPlaylists();
                loadEpisodeSource('same_actor');
            } else {
                showAlert(data.error || '删除失败');
            }
        }).catch(function() { showAlert('网络错误'); });
    });
}

// ===== 加载刮削元数据 =====
function loadVideoMetadata() {
    if (!currentVideoPath) return;
    fetch('/api/guaxiao/get?path=' + encodeURIComponent(currentVideoPath))
        .then(function(r) { return r.json(); })
        .then(function(data) {
            if (!data || !data.success || !data.video) return;
            const v = data.video;
            if (v.title && v.title !== '未知') {
                document.getElementById('video-title').textContent = v.title;
                document.getElementById('player-name').textContent = v.title;
                currentVideoName = v.title;
            }
            if (v.year && v.year !== '未知') {
                document.getElementById('video-year').textContent = v.year;
            }
            if (v.author && v.author !== '未知') {
                document.getElementById('video-studio').textContent = v.author;
            }
            if (v.actors && v.actors !== '未知') {
                document.getElementById('video-actors').textContent = v.actors;
            }
            if (v.rating) {
                document.getElementById('video-rating').textContent = v.rating;
            }
            if (v.description && v.description !== '未知') {
                document.getElementById('video-desc-content').textContent = v.description;
                document.getElementById('video-description').style.display = 'block';
            }
            if (v.size) {
                const sizeEl = document.getElementById('video-size');
                if (sizeEl) sizeEl.textContent = formatSize(v.size);
            }
            // 刮削标签：与自定义标签合并渲染（此前完全未读取，导致标签区恒为"暂无标签"）
            metaTags = splitTagList(v.tags);
            renderPlayerTags();
        })
        .catch(function() {});
}

// ===== 标签 =====
// 归一化标签字段：兼容数组与逗号/顿号/斜杠等分隔的字符串，并去重去占位值
function splitTagList(value) {
    if (!value) return [];
    const parts = Array.isArray(value)
        ? value.map(function(t) { return String(t); })
        : String(value).split(/[,，、/;；|]+/);
    const seen = {};
    const result = [];
    parts.forEach(function(t) {
        const name = t.trim();
        if (!name || name === '未知' || seen[name]) return;
        seen[name] = true;
        result.push(name);
    });
    return result;
}

// 合并渲染：刮削标签（metaTags）+ 用户自定义标签（customTags），去重且保持先后顺序
function renderPlayerTags() {
    const container = document.getElementById('tags-list');
    if (!container) return;
    const merged = splitTagList(metaTags);
    const seen = {};
    merged.forEach(function(t) { seen[t] = true; });
    customTags.forEach(function(t) {
        if (!seen[t]) { seen[t] = true; merged.push(t); }
    });
    if (!merged.length) {
        container.innerHTML = '<span class="xg-tag-item">暂无标签</span>';
        return;
    }
    container.innerHTML = merged.map(function(tag) {
        return '<span class="xg-tag-item">' + escapeHtml(tag) + '</span>';
    }).join('');
}

// 加载用户自定义标签；刮削标签由 loadVideoMetadata 提供，二者最终合并渲染
function loadVideoTags() {
    if (!currentVideoPath) return;
    fetch('/api/video/tags', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ video_path: currentVideoPath })
    }).then(function(r) { return r.json(); }).then(function(data) {
        customTags = splitTagList(data.tags);
        renderPlayerTags();
    }).catch(function() {});
}

// ===== 键盘快捷键 =====
document.addEventListener('keydown', function(e) {
    // 忽略输入框中的按键
    if (e.target.tagName === 'INPUT' || e.target.tagName === 'TEXTAREA') return;
    const player = XgPlayerHelper.getPlayer();
    if (!player) return;

    switch (e.key) {
        case ' ':
            e.preventDefault();
            player.paused ? player.play() : player.pause();
            break;
        case 'ArrowLeft':
            e.preventDefault();
            player.currentTime = Math.max(0, player.currentTime - 5);
            break;
        case 'ArrowRight':
            e.preventDefault();
            player.currentTime = Math.min(player.duration, player.currentTime + 5);
            break;
        case 'ArrowUp':
            e.preventDefault();
            player.volume = Math.min(1, player.volume + 0.1);
            break;
        case 'ArrowDown':
            e.preventDefault();
            player.volume = Math.max(0, player.volume - 0.1);
            break;
        case 'f':
        case 'F':
            if (player.getFullscreen) {
                player.getFullscreen();
            }
            break;
    }
});

// ===== 工具函数 =====

// 格式化时间（秒 -> HH:MM:SS 或 MM:SS）
function formatTime(seconds) {
    if (!seconds || isNaN(seconds)) return '00:00';
    const h = Math.floor(seconds / 3600);
    const m = Math.floor((seconds % 3600) / 60);
    const s = Math.floor(seconds % 60);
    if (h > 0) {
        return h + ':' + String(m).padStart(2, '0') + ':' + String(s).padStart(2, '0');
    }
    return String(m).padStart(2, '0') + ':' + String(s).padStart(2, '0');
}

// 格式化文件大小
// 兼容两种输入：字节数（数字）与后端已格式化字符串（如 '1.74 GB'）。
// 刮削元数据的 size 字段存的就是人类可读字符串，若直接走 toFixed() 会抛
// TypeError（字符串没有该方法），而调用方的 .catch 会静默吞掉异常，
// 表现为"大小一栏恒为空"。
function formatSize(bytes) {
    if (bytes === null || bytes === undefined || bytes === '') return '-';
    if (typeof bytes === 'string') return bytes.trim() || '-';
    let num = Number(bytes);
    if (!isFinite(num) || num <= 0) return '-';
    const units = ['B', 'KB', 'MB', 'GB', 'TB'];
    let i = 0;
    while (num >= 1024 && i < units.length - 1) {
        num /= 1024;
        i++;
    }
    return num.toFixed(1) + ' ' + units[i];
}

// 把视频路径编码成可安全嵌入 onclick 属性 URL 的形式。
// encodeURIComponent 不会编码单引号，而值最终落在 onclick="location.href='...'"
// 的单引号字符串里，故额外把 ' 转成 %27；双引号本就由 encodeURIComponent 处理。
function encodePathAttr(path) {
    return encodeURIComponent(path == null ? '' : String(path)).replace(/'/g, '%27');
}

// HTML 转义，防止 XSS
function escapeHtml(str) {
    if (str == null) return '';
    return String(str)
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;')
        .replace(/'/g, '&#39;');
}

// ===== 启动 =====
// DOM 就绪后初始化播放器
if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', initPlayer);
} else {
    initPlayer();
}
