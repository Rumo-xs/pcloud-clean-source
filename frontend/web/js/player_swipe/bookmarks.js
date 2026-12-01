/* player_swipe/bookmarks.js — 刷视频（滑动播放）模式的书签支持
 *
 * 背景：手机底部导航「刷视频」进入的 /player/swipe 此前完全没有书签功能，
 * 与手机播放页/PC 端"有书签"的体验不一致（用户反馈"书签系统好像不是同一套"）。
 * 实际后端只有一套（/api/video/bookmarks，落 video_Metadata/{base}/{base}_bookmarks.json
 * 并同步 unified_inventory.video_bookmarks 索引），本模块直接复用 XgPlayerHelper
 * 已有的 loadBookmarks / createBookmark / deleteBookmark / seekToBookmark，
 * 只补 UI（面板列表 + 进度条标记）。
 */
(function () {
    'use strict';

    var swBookmarks = [];
    var SW_BM_POLL = null;

    function _player() {
        return (window.XgPlayerHelper && XgPlayerHelper.getPlayer()) || null;
    }

    /**
     * 当前视频路径。优先取 XgPlayerHelper 的内部记录——滑动播放页的
     * window.currentVideoPath 并不总是与正在播放的视频一致（实测取到空串），
     * 用播放器自己的记录才可靠。
     */
    function _path() {
        try {
            if (window.XgPlayerHelper && XgPlayerHelper.getCurrentVideoPath) {
                var p = XgPlayerHelper.getCurrentVideoPath();
                if (p) return p;
            }
        } catch (e) {}
        return window.currentVideoPath || '';
    }

    function _fmt(sec) {
        sec = Math.max(0, Math.floor(sec || 0));
        var h = Math.floor(sec / 3600);
        var m = Math.floor((sec % 3600) / 60);
        var s = sec % 60;
        var mm = (h > 0 ? String(m).padStart(2, '0') : String(m));
        return (h > 0 ? h + ':' : '') + mm + ':' + String(s).padStart(2, '0');
    }

    function _esc(s) {
        return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) {
            return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
        });
    }

    /** 加载当前视频的书签并刷新面板/标记（切视频后必须重新调用）。 */
    window.swLoadBookmarks = async function () {
        var path = _path();
        if (!path || typeof XgPlayerHelper === 'undefined') {
            swBookmarks = [];
            swRenderBookmarkList();
            return;
        }
        try {
            swBookmarks = await XgPlayerHelper.loadBookmarks(path) || [];
        } catch (e) {
            swBookmarks = [];
        }
        swRenderBookmarkList();
        swRenderBookmarkMarkers();
        twUpdateHint();
    };

    function twUpdateHint() {
        var el = document.getElementById('swipe-bookmark-hint');
        if (el) el.textContent = swBookmarks.length ? (swBookmarks.length + ' 个') : '';
    }

    window.swToggleBookmarkPanel = function () {
        var pop = document.getElementById('sw-bm-popover');
        var mask = document.getElementById('sw-bm-mask');
        if (!pop || !mask) return;
        var open = pop.classList.contains('show');
        if (open) {
            pop.classList.remove('show');
            mask.classList.remove('show');
        } else {
            swRenderBookmarkList();
            pop.classList.add('show');
            mask.classList.add('show');
            swLoadBookmarks();      // 打开时拉一次最新（其它端可能刚改过书签文件）
        }
    };

    /** 供外部读写当前书签集合（也是自测入口，避免只能靠模块内部状态判断）。 */
    window.swGetBookmarks = function () { return swBookmarks; };
    window.swSetBookmarks = function (list) {
        swBookmarks = Array.isArray(list) ? list : [];
        swRenderBookmarkList();
        swRenderBookmarkMarkers();
        twUpdateHint();
    };

    window.closeSwipeBookmarkPanel = function () {
        var pop = document.getElementById('sw-bm-popover');
        var mask = document.getElementById('sw-bm-mask');
        if (pop) pop.classList.remove('show');
        if (mask) mask.classList.remove('show');
    };

    /** 把当前播放位置存为书签（交给用户命名，取消则用默认名）。 */
    window.swAddBookmarkAtCurrent = async function () {
        var p = _player();
        var path = _path();
        if (!p || !path) return;
        var time = p.currentTime || 0;
        if (time <= 0) { if (window.showToast) showToast('还没开始播放'); return; }
        // Electron 壳不支持 window.prompt；取消时保持原语义（留空 → 用时间点作默认名）
        var _t = await uiPrompt({ title: '添加书签', desc: '名称可留空，留空则用时间点', defaultValue: _fmt(time) });
        var title = _t === null ? '' : String(_t).trim();
        var res = await XgPlayerHelper.createBookmark(path, time, title || _fmt(time));
        if (res && res.success === false) {
            if (window.showToast) showToast('添加失败：' + (res.error || '未知错误'));
            return;
        }
        if (window.showToast) showToast('已添加书签 ' + _fmt(time));
        await swLoadBookmarks();
    };

    window.swJumpToBookmark = function (time, end) {
        var p = _player();
        if (!p) return;
        p.currentTime = time;                    // 经 helper 劫持 → WebRTC 会话内 seek
        if (p.play) { try { p.play(); } catch (e) {} }
        closeSwipeBookmarkPanel();
        if (window.showToast) {
            showToast(end != null && end > time
                ? ('跳转到章节 ' + _fmt(time) + ' - ' + _fmt(end))
                : ('跳转到 ' + _fmt(time)));
        }
    };

    window.swDeleteBookmark = async function (id, ev) {
        if (ev && ev.stopPropagation) ev.stopPropagation();
        var path = _path();
        if (!id || !path) return;
        await XgPlayerHelper.deleteBookmark(id, path);
        await swLoadBookmarks();
    };

    /** 重命名书签（PC 端有、手机端原先缺失 → 补齐同一套体验）。 */
    window.swRenameBookmark = async function (id, oldTitle, ev) {
        if (ev && ev.stopPropagation) ev.stopPropagation();
        var path = _path();
        if (!id || !path) return;
        var _n = await uiPrompt({ title: '重命名书签', defaultValue: oldTitle || '' });
        if (_n === null) return;
        var name = String(_n || '').trim();
        if (!name) return;
        var res = await XgPlayerHelper.updateBookmark(id, path, { title: name });
        if (res && res.success === false) {
            if (window.showToast) showToast('重命名失败：' + (res.error || '未知错误'));
            return;
        }
        if (window.showToast) showToast('已重命名');
        await swLoadBookmarks();
    };

    window.swRenderBookmarkList = function () {
        var box = document.getElementById('sw-bm-list');
        if (!box) return;
        if (!swBookmarks.length) {
            box.innerHTML = '<div class="sw-bm-empty">暂无书签。点上方按钮可记住当前进度，<br>编辑好的 .bookmarks.json 章节也会显示在这里。</div>';
            return;
        }
        var sorted = swBookmarks.slice().sort(function (a, b) { return (a.time || 0) - (b.time || 0); });
        box.innerHTML = sorted.map(function (bm) {
            var isRange = bm.end != null && bm.end > bm.time;
            var timeText = isRange ? (_fmt(bm.time) + ' - ' + _fmt(bm.end)) : _fmt(bm.time);
            return '<div class="sw-bm-item' + (isRange ? ' is-range' : '') + '" data-id="' + _esc(bm.id) + '">' +
                '<span class="sw-bm-time">' + timeText + '</span>' +
                (isRange ? '<span class="sw-bm-kind">章节</span>' : '') +
                '<span class="sw-bm-name">' + _esc(bm.title || '未命名书签') + '</span>' +
                '<span class="sw-bm-edit" data-edit="' + _esc(bm.id) + '" data-title="' + _esc(bm.title || '') + '">✎</span>' +
                '<span class="sw-bm-del" data-del="' + _esc(bm.id) + '">✕</span>' +
                '</div>';
        }).join('');

        // 事件委托（避免在 HTML 里拼 onclick 造成引号/转义问题）
        box.onclick = function (e) {
            var closest = function (sel) { return e.target.closest ? e.target.closest(sel) : null; };
            var editEl = closest('[data-edit]');
            if (editEl) {
                e.stopPropagation();
                swRenameBookmark(editEl.getAttribute('data-edit'), editEl.getAttribute('data-title'), e);
                return;
            }
            var delEl = closest('[data-del]');
            if (delEl) {
                e.stopPropagation();
                swDeleteBookmark(delEl.getAttribute('data-del'), e);
                return;
            }
            var item = closest('.sw-bm-item');
            if (!item) return;
            var id = item.getAttribute('data-id');
            var bm = null;
            for (var i = 0; i < swBookmarks.length; i++) {
                if (String(swBookmarks[i].id) === String(id)) { bm = swBookmarks[i]; break; }
            }
            if (bm) swJumpToBookmark(bm.time, bm.end);
        };
    };

    /** 在 xgplayer 进度条上画书签标记（颜色区分点/章节）。 */
    window.swRenderBookmarkMarkers = function () {
        var p = _player();
        var duration = (p && p.duration) || 0;
        if (duration <= 0) {
            // 元数据未就绪，稍后重试（最多重试若干次，避免无限轮询）
            if ((swRenderBookmarkMarkers._tries = (swRenderBookmarkMarkers._tries || 0) + 1) <= 20) {
                setTimeout(swRenderBookmarkMarkers, 800);
            }
            return;
        }
        swRenderBookmarkMarkers._tries = 0;
        var progressEl = document.querySelector('.xgplayer-progress') ||
                         document.querySelector('.xg-progress');
        if (!progressEl) {
            if ((swRenderBookmarkMarkers._tries = (swRenderBookmarkMarkers._tries || 0) + 1) <= 20) {
                setTimeout(swRenderBookmarkMarkers, 800);
            }
            return;
        }
        var old = progressEl.querySelectorAll('.xg-bookmark-marker');
        for (var i = 0; i < old.length; i++) old[i].remove();

        swBookmarks.forEach(function (bm) {
            var pct = (bm.time / duration) * 100;
            if (pct < 0 || pct > 100) return;
            var isRange = bm.end != null && bm.end > bm.time;
            var marker = document.createElement('div');
            marker.className = 'xg-bookmark-marker' + (isRange ? ' range' : '');
            marker.style.left = pct + '%';
            marker.title = bm.title || '';
            progressEl.appendChild(marker);
        });
    };

    /** 面板打开时保持列表新鲜（外部书签文件可能被其他端改动）。 */
    function startPoll() {
        if (SW_BM_POLL) return;
        SW_BM_POLL = setInterval(function () {
            var pop = document.getElementById('sw-bm-popover');
            if (pop && pop.classList.contains('show')) swLoadBookmarks();
        }, 15000);
    }
    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', startPoll);
    } else {
        startPoll();
    }
})();
