/**
 * guaxiao/list.js - 列表管理（未刮削/已刮削/待手工处理/缺失视频）
 * 拆分自原 guaxiao.js，保持全局函数作用域供 HTML onclick 直接调用
 */

function showGuaxiaoList(mode) {
    currentGuaxiaoMode = mode;
    var titles = { 'unscraped': '未刮削视频', 'scraped': '已刮削视频', 'manual': '待手工处理' };
    document.getElementById('guaxiao-list-title').textContent = titles[mode] || '视频列表';
    document.getElementById('guaxiao-list-modal').style.display = 'flex';
    loadGuaxiaoList(mode);
}

function closeGuaxiaoListModal(e) {
    if (e && e.target !== e.currentTarget) return;
    document.getElementById('guaxiao-list-modal').style.display = 'none';
    // 关闭弹窗时清空待手工处理选中状态，避免下次打开时残留
    _manualRestoreSelectedIds.clear();
    var selAllCb = document.getElementById('guaxiao-manual-select-all');
    if (selAllCb) selAllCb.checked = false;
    updateManualSelectedCount();
}

function renderGuaxiaoListItems(videos, mode) {
    var list = document.getElementById('guaxiao-list-content');
    if (!videos || videos.length === 0) {
        list.innerHTML = '<div style="padding:20px;text-align:center;color:var(--text3);font-size:12px">暂无匹配的视频</div>';
        return;
    }
    list.innerHTML = '';
    var frag = document.createDocumentFragment();
    videos.forEach(function(v) {
        var div = document.createElement('div');
        div.style.cssText = 'padding:8px 12px;cursor:pointer;border-radius:4px;color:var(--text);font-size:13px;border-bottom:1px solid var(--border);display:flex;gap:12px;align-items:center;flex-wrap:wrap';
        div.onmouseover = function() { div.style.background = 'var(--glass-hover)'; };
        div.onmouseout = function() { div.style.background = ''; };

        var idxSpan = document.createElement('span');
        idxSpan.style.cssText = 'color:var(--text3);min-width:30px;font-weight:600';
        idxSpan.textContent = v.index;

        var nameWrap = document.createElement('div');
        nameWrap.style.cssText = 'flex:1;min-width:200px;display:flex;flex-direction:column;gap:2px';

        var nameSpan = document.createElement('span');
        nameSpan.style.cssText = 'overflow:hidden;text-overflow:ellipsis;white-space:nowrap';
        nameSpan.textContent = v.title || v.name;
        nameSpan.title = v.title || v.name;
        nameWrap.appendChild(nameSpan);

        div.appendChild(idxSpan);
        div.appendChild(nameWrap);

        if (mode === 'scraped') {
            var fileLine = document.createElement('div');
            fileLine.style.cssText = 'display:flex;gap:6px;align-items:center;width:100%;padding-left:42px';

            var fileSpan = document.createElement('span');
            fileSpan.style.cssText = 'font-size:11px;color:var(--text3);overflow:hidden;text-overflow:ellipsis;white-space:nowrap;flex:1;min-width:200px';
            fileSpan.textContent = '文件: ' + (v.name || '');
            fileSpan.title = v.name || '';
            fileLine.appendChild(fileSpan);

            var baseName = v.name ? v.name.replace(/\.[^.]+$/, '') : '';
            var isLongName = baseName.length > 18;

            var shortBtn = document.createElement('button');
            shortBtn.className = 'btn btn-sm btn-secondary';
            shortBtn.innerHTML = '<img src="/icons/ic_zap.svg" alt="" class="icon-sm"> 缩短名字';
            shortBtn.style.cssText = 'font-size:10px;padding:1px 6px;';
            if (!isLongName) { shortBtn.disabled = true; shortBtn.style.opacity = '0.4'; shortBtn.title = '文件名不长，无需缩短'; }
            shortBtn.onclick = function(e) { e.stopPropagation(); shortenVideoFilename(v.id, v.name); };
            fileLine.appendChild(shortBtn);

            var copyBtn = document.createElement('button');
            copyBtn.className = 'btn btn-sm btn-ghost';
            copyBtn.innerHTML = '<img src="/icons/ic_copy.svg" alt="" class="icon-sm"> 复制原名';
            copyBtn.style.cssText = 'font-size:10px;padding:1px 6px;';
            copyBtn.onclick = function(e) { e.stopPropagation(); copyOriginalVideoName(v.id); };
            fileLine.appendChild(copyBtn);

            var delBtn = document.createElement('button');
            delBtn.className = 'btn btn-sm btn-danger';
            delBtn.innerHTML = '<img src="/icons/ic_delete.svg" alt="" class="icon-sm"> 删除';
            delBtn.style.cssText = 'font-size:10px;padding:1px 6px;';
            delBtn.onclick = function(e) {
                e.stopPropagation();
                if (confirm('确定删除该视频的刮削数据吗？')) deleteGuaxiaoVideo(v.id);
            };
            fileLine.appendChild(delBtn);

            div.appendChild(fileLine);
        }

        div.onclick = function() { loadGuaxiaoVideo(v.id); closeGuaxiaoListModal(); };
        frag.appendChild(div);
    });
    list.appendChild(frag);
}

function filterGuaxiaoList() {
    var kw = document.getElementById('guaxiao-list-search').value.trim().toLowerCase();
    var countLabel = document.getElementById('guaxiao-list-search-count');
    var filtered;
    if (!kw) {
        filtered = _guaxiaoListCache;
    } else {
        filtered = _guaxiaoListCache.filter(function(v) {
            var t = (v.title || '').toLowerCase();
            var n = (v.name || '').toLowerCase();
            return t.indexOf(kw) >= 0 || n.indexOf(kw) >= 0;
        });
    }
    if (countLabel) countLabel.textContent = '显示 ' + filtered.length + ' / ' + _guaxiaoListCache.length;
    renderGuaxiaoListItems(filtered, currentGuaxiaoMode);
    // manual 模式下同步更新右侧待手工处理列表的搜索显示
    if (currentGuaxiaoMode === 'manual') {
        renderManualRestoreList(filtered, true);
    }
}

function loadGuaxiaoList(mode) {
    var urls = { 'unscraped': '/api/guaxiao/unscraped', 'scraped': '/api/guaxiao/scraped', 'manual': '/api/guaxiao/manual' };
    var url = urls[mode] || '/api/guaxiao/unscraped';
    // 清空搜索框
    var searchInput = document.getElementById('guaxiao-list-search');
    if (searchInput) searchInput.value = '';
    guaxiaoApi(url).then(function(r) {
        if (!r.success) return;
        var count = document.getElementById('guaxiao-list-count');
        var scrapedActions = document.getElementById('guaxiao-scraped-actions');
        var manualActions = document.getElementById('guaxiao-manual-actions');
        if (!count) return;

        _guaxiaoListCache = r.videos || [];
        count.textContent = '共有 ' + (r.count || 0) + ' 个视频';
        var countLabel = document.getElementById('guaxiao-list-search-count');
        if (countLabel) countLabel.textContent = '显示 ' + _guaxiaoListCache.length + ' / ' + _guaxiaoListCache.length;

        if (scrapedActions) scrapedActions.style.display = mode === 'scraped' ? '' : 'none';
        if (manualActions) manualActions.style.display = mode === 'manual' ? '' : 'none';

        if (mode === 'manual') {
            _manualRestoreCache = r.videos || [];
            renderManualRestoreList(_manualRestoreCache);
        } else {
            _manualRestoreSelectedIds.clear();
            var selAllCb = document.getElementById('guaxiao-manual-select-all');
            if (selAllCb) selAllCb.checked = false;
            updateManualSelectedCount();
        }

        renderGuaxiaoListItems(_guaxiaoListCache, mode);
    }).catch(function(e) { showToast(e.message, 'error'); });
}

function loadGuaxiaoVideo(vidId) {
    currentVideoId = vidId;
    currentPosterUrl = '';
    guaxiaoApi('/api/guaxiao/video/' + encodeURIComponent(vidId)).then(function(r) {
        if (!r.success) {
            showToast(r.error || '加载失败', 'error');
            return;
        }
        renderGuaxiaoWorkspace(r.video);
    }).catch(function(e) { showToast(e.message, 'error'); });
}

// ===== 清除不存在视频 =====
var _missingVideos = [];
var _missingSelected = {};

function checkMissingVideos() {
    var infoEl = document.getElementById('missing-videos-info');
    var listEl = document.getElementById('missing-videos-list');
    var modalEl = document.getElementById('missing-videos-modal');
    if (!infoEl || !listEl || !modalEl) {
        showToast('弹窗元素未找到，请刷新页面重试', 'error');
        return;
    }
    infoEl.textContent = '正在检查...';
    listEl.innerHTML = '';
    modalEl.style.display = 'flex';

    guaxiaoApi('/api/guaxiao/check_exist', {method: 'POST'}).then(function(r) {
        if (!r) {
            infoEl.textContent = '检查失败: 服务器无响应';
            return;
        }
        if (!r.success) {
            infoEl.textContent = '检查失败: ' + (r.error || '未知错误');
            return;
        }

        _missingVideos = r.missing || [];
        _missingSelected = {};

        if (_missingVideos.length === 0) {
            infoEl.textContent = '所有 ' + (r.total || 0) + ' 个已刮削视频文件均存在，无需清理';
            listEl.innerHTML = '<div style="padding:20px;text-align:center;color:var(--text3);font-size:13px">全部正常</div>';
            return;
        }

        infoEl.textContent = '共检查 ' + (r.total || 0) + ' 个视频，发现 ' + _missingVideos.length + ' 个文件不存在';

        listEl.innerHTML = '';
        _missingVideos.forEach(function(v) {
            _missingSelected[v.id] = true;

            var div = document.createElement('div');
            div.style.cssText = 'padding:8px 12px;border-bottom:1px solid var(--border);display:flex;gap:10px;align-items:center';

            var cb = document.createElement('input');
            cb.type = 'checkbox';
            cb.checked = true;
            cb.style.cssText = 'width:16px;height:16px;cursor:pointer';
            cb.onchange = function() {
                _missingSelected[v.id] = cb.checked;
            };

            var nameSpan = document.createElement('span');
            nameSpan.style.cssText = 'flex:1;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;font-size:13px;color:var(--text)';
            nameSpan.textContent = v.title || v.name;
            nameSpan.title = v.title || v.name;

            var badge = document.createElement('span');
            badge.style.cssText = 'font-size:11px;color:#e74c3c;background:rgba(231,76,60,0.1);padding:2px 6px;border-radius:4px;white-space:nowrap';
            badge.textContent = '不存在';

            div.appendChild(cb);
            div.appendChild(nameSpan);
            div.appendChild(badge);
            listEl.appendChild(div);
        });
    }).catch(function(e) {
        infoEl.textContent = '检查失败: ' + (e && e.message ? e.message : '网络错误');
    });
}

function closeMissingVideosModal(e) {
    if (e && e.target !== e.currentTarget) return;
    document.getElementById('missing-videos-modal').style.display = 'none';
}

function selectAllMissing() {
    var checkboxes = document.querySelectorAll('#missing-videos-list input[type="checkbox"]');
    var allChecked = true;
    checkboxes.forEach(function(cb) { if (!cb.checked) allChecked = false; });

    checkboxes.forEach(function(cb) {
        cb.checked = !allChecked;
        var vid = cb.parentElement.querySelector('span').getAttribute('data-vid');
    });

    // 更新选中状态
    _missingVideos.forEach(function(v) {
        _missingSelected[v.id] = !allChecked;
    });

    // 更新checkbox
    checkboxes.forEach(function(cb, i) {
        cb.checked = !allChecked;
    });
}

function deleteMissingVideos() {
    var selectedIds = _missingVideos.filter(function(v) {
        return _missingSelected[v.id];
    }).map(function(v) { return v.id; });

    if (selectedIds.length === 0) {
        showToast('请至少选择一个视频', 'error');
        return;
    }

    if (!confirm('确定删除选中的 ' + selectedIds.length + ' 条无效元数据吗？\n将同时删除刮削记录和 video_Metadata 目录中的对应文件。')) {
        return;
    }

    guaxiaoApi('/api/guaxiao/batch_delete', {
        method: 'POST',
        body: {vid_ids: selectedIds}
    }).then(function(r) {
        if (r.success) {
            showToast(r.message || '删除成功');
            closeMissingVideosModal();
            // 刷新已刮削列表
            if (currentGuaxiaoMode === 'scraped') {
                loadGuaxiaoList('scraped');
            }
        } else {
            showToast(r.error || '删除失败', 'error');
        }
    }).catch(function(e) { showToast(e.message, 'error'); });
}
