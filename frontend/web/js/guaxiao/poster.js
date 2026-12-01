/**
 * guaxiao/poster.js - 海报搜索（联网搜索/下载在线海报）
 * 拆分自原 guaxiao.js，保持全局函数作用域供 HTML onclick 直接调用
 */

function openPosterSearchModal() {
    if (!currentVideoId) {
        showToast('请先选择视频', 'error');
        return;
    }
    var kwInput = document.getElementById('poster-search-keyword');
    var titleEl = document.getElementById('guaxiao-title');
    kwInput.value = titleEl ? titleEl.value.trim() : '';
    document.getElementById('poster-search-modal').style.display = 'flex';
    document.getElementById('poster-search-status').textContent = '';
    document.getElementById('poster-search-results').innerHTML =
        '<div style="grid-column:1/-1;padding:20px;text-align:center;color:var(--text3);font-size:12px">输入关键词点击搜索</div>';
    setTimeout(function() { kwInput.focus(); kwInput.select(); }, 100);
}

function closePosterSearchModal(e) {
    if (e && e.target !== e.currentTarget) return;
    document.getElementById('poster-search-modal').style.display = 'none';
}

function doSearchPoster() {
    var kw = document.getElementById('poster-search-keyword').value.trim();
    if (!kw) {
        showToast('请输入关键词', 'error');
        return;
    }
    var status = document.getElementById('poster-search-status');
    var results = document.getElementById('poster-search-results');
    status.textContent = '搜索中...';
    results.innerHTML = '<div style="grid-column:1/-1;padding:20px;text-align:center;color:var(--text3);font-size:12px">正在搜索，请稍候...</div>';

    guaxiaoApi('/api/guaxiao/search_poster', {method: 'POST', body: {keyword: kw}}).then(function(r) {
        if (!r.success) {
            status.textContent = '搜索失败';
            results.innerHTML = '<div style="grid-column:1/-1;padding:20px;text-align:center;color:#e5535b;font-size:12px">' + escapeHtml(r.error || '搜索失败') + '</div>';
            return;
        }
        var list = r.results || [];
        status.textContent = '共找到 ' + list.length + ' 个结果';
        if (list.length === 0) {
            results.innerHTML = '<div style="grid-column:1/-1;padding:20px;text-align:center;color:var(--text3);font-size:12px">未找到相关海报，请尝试其他关键词</div>';
            return;
        }
        results.innerHTML = '';
        list.forEach(function(item, idx) {
            var card = document.createElement('div');
            card.className = 'poster-card';
            card.setAttribute('data-poster-url', item.poster || '');
            card.setAttribute('data-source', item.source || '');

            var imgSrc = item.poster || '';
            var img = document.createElement('img');
            img.className = 'poster-card-img';
            img.src = imgSrc;
            img.alt = item.title || '';
            img.onerror = function() { this.style.background = 'var(--bg)'; this.style.opacity = '0.3'; };
            card.appendChild(img);

            var title = document.createElement('div');
            title.className = 'poster-card-title';
            title.textContent = item.title || item.code || '未命名';
            title.title = item.title || '';
            card.appendChild(title);

            var source = document.createElement('div');
            source.className = 'poster-card-source';
            source.textContent = '来源: ' + (item.source || '?');
            card.appendChild(source);

            card.onclick = function() { downloadOnlinePoster(item.poster, item.title); };
            results.appendChild(card);
        });
    }).catch(function(e) {
        status.textContent = '搜索出错';
        results.innerHTML = '<div style="grid-column:1/-1;padding:20px;text-align:center;color:#e5535b;font-size:12px">' + escapeHtml(e.message || '搜索出错') + '</div>';
    });
}

function downloadOnlinePoster(posterUrl, title) {
    if (!currentVideoId) {
        showToast('请先选择视频', 'error');
        return;
    }
    if (!posterUrl) {
        showToast('海报URL无效', 'error');
        return;
    }
    showToast('正在下载海报...');
    guaxiaoApi('/api/guaxiao/download_poster', {
        method: 'POST',
        body: {vid_id: currentVideoId, poster_url: posterUrl}
    }).then(function(r) {
        if (r.success && r.poster_url) {
            currentPosterUrl = r.poster_url;
            var box = document.getElementById('guaxiao-poster-box');
            if (box) {
                box.innerHTML = '<img src="' + r.poster_url + '?t=' + Date.now() + '" class="guaxiao-poster-img" id="guaxiao-poster-img">';
            }
            var hint = document.getElementById('guaxiao-poster-hint');
            if (hint) hint.textContent = '联网海报已载入' + (title ? ': ' + title : '');
            closePosterSearchModal();
            showToast('海报下载成功');
        } else {
            showToast(r.error || '下载失败', 'error');
        }
    }).catch(function(e) { showToast(e.message, 'error'); });
}
