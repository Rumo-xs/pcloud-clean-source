/* 防御性加载：确保在正确的页面执行 */
(function () {
  function init() {
    // video.html 使用 #video-grid 加载视频列表
    const videoGrid = document.getElementById('video-grid');
    const filterBar = document.getElementById('video-filter-bar');
    const searchInput = document.getElementById('video-search');
    const sortSelect = document.getElementById('video-sort');
    if (!videoGrid) return; // 不在视频库页面则退出

  let allVideos = [];
  let activeTags = new Set();
  let selectedVideos = new Set(); // 存储选中的视频 path
  let currentView = 'grid';
  const usernameDisplay = document.getElementById('username-display');
  if (usernameDisplay) usernameDisplay.textContent = sessionStorage.getItem('pycloud_user') || '用户';

  // ========== 加载视频列表（把搜索关键词与排序交给后端处理） ==========
  async function loadVideos() {
    try {
      const kw = encodeURIComponent((searchInput?.value || '').trim());
      const sortBy = (sortSelect?.value || 'name').split(':')[0];
      const sortOrder = (sortSelect?.value || 'name:asc').split(':')[1] || 'asc';
      const url = '/api/video/list?keyword=' + kw + '&sort_by=' + sortBy + '&sort_order=' + sortOrder;
      const res = await fetch(url);
      if (!res.ok) {
        throw new Error('网络请求失败: HTTP ' + res.status);
      }
      const data = await res.json();
      // 兼容：后端可能返回数组，也可能返回 {'videos': [...]}
      if (Array.isArray(data)) {
        allVideos = data;
      } else {
        allVideos = Array.isArray(data.videos) ? data.videos : [];
      }
      renderVideos();
      renderFilterTags();
    } catch (e) {
      allVideos = [];
      videoGrid.innerHTML =
        '<div class="empty-state">' +
        '<div class="empty-state-icon"><img src="/icons/ic_video.svg" alt="" class="icon-lg"></div>' +
        '<div class="empty-state-text">加载失败: ' + (e && e.message ? e.message : e) + '</div>' +
        '</div>';
    }
  }

  // ========== 渲染视频 ==========
  function renderVideos() {
    const filtered = filterVideos();
    if (filtered.length === 0) {
      videoGrid.innerHTML = `<div style="text-align:center;padding:40px;color:var(--text-secondary);font-size:14px;">${allVideos.length === 0 ? '暂无视频' : '无匹配视频'}</div>`;
      return;
    }
    if (currentView === 'grid') {
      videoGrid.className = 'video-grid';
      videoGrid.innerHTML = filtered.map(renderVideoCard).join('');
    } else {
      videoGrid.className = 'video-list';
      videoGrid.innerHTML = filtered.map(renderVideoListItem).join('');
    }
  }

  function renderVideoCard(v) {
    const tags = (v.tags || []).slice(0, 3).map(t => `<span class="video-tag">${t}</span>`).join('');
    const bad = [];
    if (v.hls_available) bad.push('<span class="badge-hls">HLS</span>');
    else bad.push('<span class="badge-raw">原画</span>');
    if (v.subtitle_available) bad.push('<span class="badge-sub">字幕</span>');
    const selected = selectedVideos.has(v.path) ? ' selected' : '';
    const checkedAttr = selectedVideos.has(v.path) ? 'checked' : '';
    return `<div class="video-card${selected}" data-path="${v.path}">
      <div class="video-card-checkbox" onclick="event.stopPropagation();window._toggleVideoSelect('${encodeAttr(v.path)}')">
        <input type="checkbox" ${checkedAttr} onclick="event.stopPropagation()"/>
      </div>
      <div class="video-thumb" onclick="location.href='/player?video=${encodeURIComponent(v.path)}'">
        <img src="${v.thumbnail || '/img/video-placeholder.png'}" alt="${v.name}" loading="lazy"
             onerror="this.style.display='none'">
        <div class="video-play-overlay"><div class="play-btn-big"><img src="/icons/ic_play.svg" alt="" class="icon-lg"></div></div>
        <div class="video-card-badges">${bad.join('')}</div>
      </div>
      <div class="video-info" onclick="location.href='/player?video=${encodeURIComponent(v.path)}'">
        <div class="video-name" title="${v.name}">${v.name}</div>
        <div class="video-meta">
          <span>${formatSize(v.size)}</span>
          ${v.root ? `<span><img src="/icons/ic_folder.svg" alt="" class="icon-sm"> ${v.root}</span>` : ''}
        </div>
        ${tags ? `<div class="video-card-tags">${tags}</div>` : ''}
      </div>
    </div>`;
  }

  function renderVideoListItem(v) {
    const tags = (v.tags || []).slice(0, 3).map(t => `<span class="video-tag">${t}</span>`).join('');
    const bad = [];
    if (v.hls_available) bad.push('<span class="badge-hls">HLS</span>');
    else bad.push('<span class="badge-raw">原画</span>');
    const selected = selectedVideos.has(v.path) ? ' selected' : '';
    const checkedAttr = selectedVideos.has(v.path) ? 'checked' : '';
    return `<div class="video-list-item${selected}" data-path="${v.path}">
      <div class="video-list-checkbox" onclick="event.stopPropagation();window._toggleVideoSelect('${encodeAttr(v.path)}')">
        <input type="checkbox" ${checkedAttr} onclick="event.stopPropagation()"/>
      </div>
      <div class="video-list-thumb" onclick="location.href='/player?video=${encodeURIComponent(v.path)}'">
        <img src="${v.thumbnail || '/img/video-placeholder.png'}" alt="${v.name}" loading="lazy"
             onerror="this.style.display='none'; this.parentElement.style.background='linear-gradient(135deg,#1c2541,#0f1729)'">
        <div class="video-list-play"><img src="/icons/ic_play.svg" alt="" class="icon-sm"></div>
      </div>
      <div class="video-list-info" onclick="location.href='/player?video=${encodeURIComponent(v.path)}'">
        <div class="video-list-name">${v.name}</div>
        <div class="video-list-meta">
          ${bad.join('')}
          <span>${formatSize(v.size)}</span>
          ${tags}
        </div>
      </div>
    </div>`;
  }

  // ========== 筛选（主要用于标签过滤；模糊搜索已交给后端） ==========
  function filterVideos() {
    return allVideos.filter(v => {
      if (activeTags.size === 0) return true;
      return [...activeTags].every(t => (v.tags || []).includes(t));
    });
  }

  // ========== 标签筛选 ==========
  function renderFilterTags() {
    if (!filterBar) return;
    const tagsEl = document.getElementById('filter-tags');
    if (!tagsEl) return;
    const allTags = [...new Set(allVideos.flatMap(v => v.tags || []))].sort();
    if (allTags.length === 0) {
      filterBar.style.display = 'none';
      return;
    }
    filterBar.style.display = 'flex';
    tagsEl.innerHTML = allTags.map(t => {
      const act = activeTags.has(t) ? 'active' : '';
      return `<button class="filter-tag ${act}" onclick="window._toggleTag('${t}')">${t}</button>`;
    }).join('');
  }

  window._toggleTag = function (tag) {
    if (activeTags.has(tag)) activeTags.delete(tag);
    else activeTags.add(tag);
    renderFilterTags();
    renderVideos();
  };

  // ========== 视图切换 ==========
  window.setVideoView = function (view) {
    currentView = view;
    document.querySelectorAll('.view-toggle-btn').forEach(b => {
      b.classList.toggle('active', b.dataset.view === view);
    });
    renderVideos();
  };

  // ========== 搜索 & 排序（debounce 300ms 避免频繁请求） ==========
  let searchTimer = null;
  if (searchInput) {
    searchInput.addEventListener('input', () => {
      if (searchTimer) clearTimeout(searchTimer);
      searchTimer = setTimeout(() => loadVideos(), 300);
    });
  }
  if (sortSelect) {
    sortSelect.addEventListener('change', () => loadVideos());
  }

  // ========== 工具 ==========
  function formatSize(bytes) {
    if (!bytes || bytes === 0) return '未知';
    if (bytes < 1024 * 1024) return (bytes / 1024).toFixed(1) + ' KB';
    if (bytes < 1024 * 1024 * 1024) return (bytes / 1024 / 1024).toFixed(1) + ' MB';
    return (bytes / 1024 / 1024 / 1024).toFixed(2) + ' GB';
  }

  function encodeAttr(s) {
    return String(s == null ? '' : s).replace(/'/g, "\\'").replace(/"/g, '&quot;');
  }

  // ========== 多选管理 ==========
  function updateBatchBar() {
    const bar = document.getElementById('batch-bar');
    const count = document.getElementById('batch-count');
    const selectAll = document.getElementById('batch-select-all');
    if (!bar) return;
    const filtered = filterVideos();
    if (count) count.textContent = String(selectedVideos.size);
    if (filtered.length > 0) {
      bar.style.display = 'flex';
    } else {
      bar.style.display = 'none';
    }
    if (selectAll) {
      const allSelected = filtered.length > 0 && filtered.every(v => selectedVideos.has(v.path));
      selectAll.checked = allSelected;
    }
  }

  window._toggleVideoSelect = function (path) {
    if (selectedVideos.has(path)) {
      selectedVideos.delete(path);
    } else {
      selectedVideos.add(path);
    }
    // 只更新被点击的卡片，避免整页重渲染
    const cards = document.querySelectorAll(`.video-card[data-path="${CSS.escape(path)}"], .video-list-item[data-path="${CSS.escape(path)}"]`);
    cards.forEach(c => {
      c.classList.toggle('selected', selectedVideos.has(path));
      const cb = c.querySelector('input[type="checkbox"]');
      if (cb) cb.checked = selectedVideos.has(path);
    });
    updateBatchBar();
  };

  window.toggleSelectAllVideos = function (checked) {
    const filtered = filterVideos();
    if (checked) {
      filtered.forEach(v => selectedVideos.add(v.path));
    } else {
      filtered.forEach(v => selectedVideos.delete(v.path));
    }
    renderVideos();
    updateBatchBar();
  };

  window.clearVideoSelection = function () {
    selectedVideos.clear();
    renderVideos();
    updateBatchBar();
  };

  // ========== 批量生成字幕 ==========
  window.batchGenerateSubtitles = function () {
    if (selectedVideos.size === 0) {
      alert('请先选择视频');
      return;
    }
    const paths = Array.from(selectedVideos);
    if (!confirm(`确认对 ${paths.length} 个视频申请生成字幕？生成过程可能需要较长时间。`)) {
      return;
    }
    doBatchSubtitle(paths);
  };

  async function doBatchSubtitle(paths) {
    let done = 0;
    let failed = 0;
    // 在顶部显示进度提示
    const bar = document.getElementById('batch-bar');
    const originalRight = bar ? bar.querySelector('.batch-bar-right') : null;
    const statusDiv = document.createElement('div');
    statusDiv.className = 'batch-status';
    statusDiv.style.cssText = 'margin-left:16px;padding:6px 12px;background:rgba(79,157,255,0.15);border-radius:6px;font-size:13px;';
    if (originalRight) originalRight.appendChild(statusDiv);

    for (let i = 0; i < paths.length; i++) {
      const path = paths[i];
      statusDiv.textContent = `字幕生成中... ${i + 1}/${paths.length}`;
      try {
        const res = await fetch('/api/video/subtitle/request', {
          method: 'POST',
          headers: {'Content-Type': 'application/json'},
          body: JSON.stringify({ video_path: path })
        });
        const data = await res.json();
        if (data && data.success) {
          done++;
        } else {
          failed++;
          console.warn('字幕申请失败:', path, data);
        }
      } catch (e) {
        failed++;
        console.error('字幕请求异常:', path, e);
      }
    }
    statusDiv.textContent = `完成（成功 ${done}，失败 ${failed}）`;
    statusDiv.style.background = 'rgba(80,200,120,0.18)';
    setTimeout(() => {
      if (statusDiv.parentNode) statusDiv.parentNode.removeChild(statusDiv);
    }, 3500);
    // 刷新列表以更新字幕状态
    setTimeout(() => loadVideos(), 500);
  }

  // ========== 初始化 ==========
  loadVideos();
  // 初次渲染后显示批量栏
  setTimeout(() => updateBatchBar(), 50);

  // 移动端自动关闭移动菜单
  window.addEventListener('resize', () => {
    if (window.innerWidth > 768) {
      const overlay = document.getElementById('mobile-nav-overlay');
      const menu = document.getElementById('topnav-menu');
      if (overlay) overlay.classList.remove('mobile-open');
      if (menu) menu.classList.remove('mobile-open');
      document.body.style.overflow = '';
    }
  });
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
})();
