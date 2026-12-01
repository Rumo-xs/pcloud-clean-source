/**
 * video_source.js — 外部影视源（协议 v1）前端，PC 与移动端共用
 * 规范：docs/外部影视源插件协议规范_v1_2026-09-18.md
 * 后端：backend/api/source/*（installed / search / filters / detail / preview /
 *       image / resolve / play / library / settings）
 *
 * 设计（与书城「外部书源面板」同款模式）：
 *  - 模板只留两个空壳 #source-view / #m-source-view 与入口 tab(data-source-entry)，
 *    面板 DOM 由本脚本注入；后端不可用时入口整组隐藏，页面与改动前完全一致。
 *  - 切换 = 给根容器加 .source-mode（隐藏本地区块的样式在 video_source.css），
 *    不删除 DOM、不改现有 video_*_inline.js 的任何行为。
 *  - 一切能力（有哪些源、有哪些筛选项、能不能播）都由后端下发，不硬编码源 id。
 *  - 封面走宿主代理（后端已把 needs_proxy 的地址换成 /api/source/image 签名链接）。
 *  - ?src_preview=1（或 localStorage vs_debug=1）强制预览骨架。
 *
 * ⚠ HLS 的已知边界（不影响本文件可用）：主站播放器已按项目契约停用 HLS，
 *    因此 `container: hls` 的源在本页只展示「已取到同源播放地址」的事实与原因，
 *    不内嵌播放器。`mp4` 等渐进容器直接内嵌 <video> 播放（Range 走宿主代理）。
 */
(function () {
    'use strict';
    if (window.VideoSource) return;

    var API = '/api/source';
    var LS_SRC = 'vs_source_id';

    function $(id) { return document.getElementById(id); }
    function esc(s) {
        if (s == null) return '';
        return String(s).replace(/[&<>"']/g, function (c) {
            return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
        });
    }
    function loadJSON(url) {
        return fetch(url).then(function (r) {
            return r.json().catch(function () { return {}; }).then(function (d) {
                if (!r.ok) throw new Error(d.error || ('HTTP ' + r.status));
                return d;
            });
        });
    }
    var _csrf = '';
    function ensureCsrf() {
        if (_csrf) return Promise.resolve(_csrf);
        var m = document.querySelector('meta[name="csrf-token"]');
        if (m && m.content) { _csrf = m.content; return Promise.resolve(_csrf); }
        return loadJSON('/api/auth/csrf_token').then(function (d) {
            _csrf = d.csrf_token || '';
            return _csrf;
        });
    }
    function srcPost(url, body) {
        return ensureCsrf().then(function (t) {
            return fetch(url, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': t },
                body: JSON.stringify(body || {})
            }).then(function (r) {
                return r.json().catch(function () { return {}; }).then(function (d) {
                    if (!r.ok || !d.success) throw new Error(d.error || ('HTTP ' + r.status));
                    return d;
                });
            });
        });
    }
    function toast(msg, ms) {
        var t = $('vs-toast');
        if (!t) {
            t = document.createElement('div');
            t.id = 'vs-toast';
            t.style.cssText = 'position:fixed;left:50%;bottom:26px;transform:translateX(-50%);' +
                'background:rgba(15,19,28,.95);color:#fff;padding:9px 18px;border-radius:999px;' +
                'font-size:13px;z-index:1500;max-width:86%;text-align:center;pointer-events:none;' +
                'transition:opacity .2s';
            document.body.appendChild(t);
        }
        t.textContent = msg;
        t.style.opacity = '1';
        clearTimeout(t._tm);
        t._tm = setTimeout(function () { t.style.opacity = '0'; }, ms || 2200);
    }
    function root() { return document.querySelector('.video-library,.m-app'); }
    function view() { return $('source-view') || $('m-source-view'); }
    function isPreview() {
        try {
            if (/[?&]src_preview=1/.test(location.search)) return true;
            return localStorage.getItem('vs_debug') === '1';
        } catch (e) { return false; }
    }

    var PANEL_HTML =
        '<div class="vs-root vs-filters-collapsed" id="vs-app">' +
        '<div class="vs-bar">' +
        '<div class="vs-sources" id="vs-sources"></div>' +
        '<div class="vs-search"><input type="search" id="vs-search-input" placeholder="搜索外部影视源…" autocomplete="off">' +
        '<button class="vs-btn" id="vs-sbtn" type="button">搜索</button></div>' +
        '<button type="button" class="vs-filter-toggle" id="vs-filter-toggle" aria-expanded="false">筛选 ▾</button>' +
        '</div>' +
        '<div class="vs-filters" id="vs-filters"></div>' +
        '<div class="vs-state" id="vs-state"></div>' +
        '<div id="vs-list">' +
        '<div class="vs-grid" id="vs-grid"></div>' +
        '<div class="vs-more" id="vs-more" style="display:none">' +
        '<button class="vs-btn ghost" id="vs-more-btn" type="button">加载更多</button></div>' +
        '</div>' +
        '<div class="vs-detail" id="vs-detail" style="display:none"></div>' +
        '</div>';

    var st = {
        available: false, optIn: false,
        sources: [], gated: [], groups: [], filters: {},
        curId: '', curU: '', cursor: null,
        detail: null, preview: null, inLib: false, playing: '',
        injected: false, activated: false, seq: 0
    };

    // ===== 面板注入 =====
    function ensurePanel() {
        if (st.injected) return true;
        var host = view();
        if (!host) return false;
        host.innerHTML = PANEL_HTML;
        st.injected = true;
        bindEvents();
        return true;
    }
    function setState(msg) {
        var el = $('vs-state');
        if (el) el.innerHTML = msg || '';
    }
    function showEntry(on) {
        var r = root();
        if (r) r.classList.toggle('source-ready', !!on);
    }
    function setMode(on) {
        var r = root();
        if (r) r.classList.toggle('source-mode', !!on);
        var v = view();
        if (v) v.style.display = on ? 'block' : 'none';
    }
    function markTabs(sourceOn) {
        document.querySelectorAll('[data-source-entry]').forEach(function (el) {
            el.classList.toggle('active', sourceOn);
        });
        document.querySelectorAll('[data-mode="local"]').forEach(function (el) {
            el.classList.toggle('active', !sourceOn);
        });
    }
    function showList(on) {
        $('vs-list').style.display = on ? 'block' : 'none';
        $('vs-detail').style.display = on ? 'none' : 'block';
        $('vs-filters').style.display = on ? 'flex' : 'none';
    }

    // ===== 列表 =====
    function renderSources() {
        var box = $('vs-sources');
        if (!box) return;
        box.innerHTML = st.sources.map(function (s) {
            return '<button type="button" class="vs-source' + (s.id === st.curId ? ' active' : '') +
                '" data-id="' + esc(s.id) + '">' + esc(s.name || s.id) + '</button>';
        }).join('');
    }
    function renderFilters() {
        var box = $('vs-filters');
        if (!box) return;
        if (!st.groups.length) { box.innerHTML = ''; return; }
        box.innerHTML = st.groups.map(function (g) {
            var opts = (g.options || []).slice(0, 30).map(function (o) {
                var on = st.filters[g.key] === o.value;
                return '<button type="button" class="vs-chip' + (on ? ' active' : '') +
                    '" data-key="' + esc(g.key) + '" data-value="' + esc(o.value) + '">' +
                    esc(o.label) + '</button>';
            }).join('');
            return '<span class="vs-fgroup"><span class="vs-flabel">' + esc(g.label) +
                '</span>' + opts + '</span>';
        }).join('');
    }
    function renderGate() {
        var g = st.gated[0] || {};
        $('vs-grid').innerHTML = '';
        $('vs-more').style.display = 'none';
        $('vs-filters').innerHTML = '';
        setState('<div class="vs-empty">外部源「' + esc(g.name || g.id || '') + '」标记为成人内容，' +
            '默认不加载。<br>' + esc(g.hint || '需显式开启后才会加载') + '<br>' +
            '<button class="vs-btn" id="vs-gate-btn" type="button">显式开启并加载</button></div>');
    }
    function renderSkeleton() {
        // 插件不存在时后端不下发任何源 —— 整块保持空白：
        // 不出说明文字、不渲染假骨架卡片。空状态本身就是"这里没有内容"。
        var grid = $('vs-grid');
        if (!grid) return;
        grid.innerHTML = '';
        $('vs-more').style.display = 'none';
        setState('');
    }
    function cardHtml(it) {
        var cover = it.cover && it.cover.url ? it.cover.url : '';
        return '<div class="vs-card" data-id="' + esc(it.id) + '">' +
            '<div class="vs-thumb">' +
            (cover ? '<img src="' + esc(cover) + '" alt="" loading="lazy">' : '') +
            (it.type ? '<span class="vs-badge">' + esc(it.type) + '</span>' : '') +
            '</div><div class="vs-title">' + esc(it.title || '') + '</div>' +
            '<div class="vs-meta">' + esc((it.badges || []).slice(0, 3).join(' · ')) + '</div></div>';
    }
    function renderGrid(items, append) {
        var grid = $('vs-grid');
        if (!grid) return;
        var html = (items || []).map(cardHtml).join('');
        grid.innerHTML = append ? grid.innerHTML + html : html;
        $('vs-more').style.display = st.cursor ? 'flex' : 'none';
    }
    function inpValue() {
        var i = $('vs-search-input');
        return i ? i.value.trim() : '';
    }
    function loadPage(q, append) {
        if (st.optIn) { renderGate(); return; }
        if (!st.available) { renderSkeleton(); return; }
        var my = ++st.seq;
        setState('加载中…');
        var url = API + '/search?plugin_id=' + encodeURIComponent(st.curId) +
            '&kw=' + encodeURIComponent(q || '') +
            '&filters=' + encodeURIComponent(JSON.stringify(st.filters)) +
            (append && st.cursor ? '&cursor=' + encodeURIComponent(st.cursor) : '');
        loadJSON(url).then(function (d) {
            if (my !== st.seq) return;
            st.cursor = (d && d.next_cursor) || null;
            var items = (d && d.items) || [];
            if (!items.length && !append) {
                setState('没有找到结果');
                $('vs-grid').innerHTML = '';
                $('vs-more').style.display = 'none';
                return;
            }
            setState('');
            renderGrid(items, !!append);
        }).catch(function (e) {
            if (my !== st.seq) return;
            setState('加载失败：' + esc(e.message));
        });
    }
    function loadFilters() {
        if (!st.available) return;
        loadJSON(API + '/filters?plugin_id=' + encodeURIComponent(st.curId)).then(function (d) {
            st.groups = (d && d.groups) || [];
            renderFilters();
        }).catch(function () { st.groups = []; renderFilters(); });
    }

    // ===== 详情 =====
    function openDetail(itemId) {
        st.curU = 'src://' + st.curId + '/' + itemId;
        showList(false);
        $('vs-detail').innerHTML = '<div class="vs-empty">加载详情…</div>';
        st.detail = null; st.preview = null; st.playing = '';
        var base = '/api/source/detail?u=' + encodeURIComponent(st.curU);
        Promise.all([
            loadJSON(base),
            loadJSON('/api/source/preview?u=' + encodeURIComponent(st.curU))
                .catch(function () { return {}; })
        ]).then(function (res) {
            st.detail = (res[0] || {}).detail || null;
            st.inLib = !!(res[0] || {}).in_library;
            st.preview = (res[1] || {}).preview || null;
            if (!st.detail) throw new Error('详情为空');
            renderDetail();
        }).catch(function (e) {
            $('vs-detail').innerHTML = '<div class="vs-empty">详情加载失败：' + esc(e.message) +
                '<br><button class="vs-btn ghost" id="vs-back" type="button">返回列表</button></div>';
        });
    }
    function renderDetail() {
        var d = st.detail, p = st.preview || {};
        var hero = (p.backdrops || [])[0] || (p.posters || [])[0] ||
            ((d.gallery || [])[0] || '');
        var meta = d.meta || {};
        var metaLine = Object.keys(meta).slice(0, 6).map(function (k) {
            var v = meta[k];
            return esc(k) + '：' + esc(Array.isArray(v) ? v.join('/') : v);
        }).join('　');
        var seasons = d.seasons || [];
        var epsHtml = seasons.map(function (sn) {
            var eps = (sn.episodes || []).map(function (ep) {
                var dur = ep.duration_sec ? Math.round(ep.duration_sec / 60) + ' 分钟' : '';
                return '<button type="button" class="vs-ep" data-vid="' + esc(ep.vid) + '">' +
                    '<span class="vs-ep-idx">' + esc(ep.index) + '</span>' +
                    '<span class="vs-ep-title">' + esc(ep.title || ('第 ' + ep.index + ' 集')) +
                    '</span><span class="vs-ep-dur">' + esc(dur) + '</span></button>';
            }).join('');
            return (seasons.length > 1 ? '<div class="vs-season">' + esc(sn.name) + '</div>' : '') +
                '<div class="vs-eps">' + eps + '</div>';
        }).join('');
        $('vs-detail').innerHTML =
            '<div class="vs-detail-bar">' +
            '<button class="vs-btn ghost" id="vs-back" type="button">‹ 返回列表</button>' +
            '<button class="vs-btn" id="vs-lib" type="button">' +
            (st.inLib ? '移出片库' : '加入片库') + '</button></div>' +
            '<div class="vs-hero">' +
            (hero ? '<img src="' + esc(hero) + '" alt="" class="vs-hero-img">' : '') +
            '<div class="vs-hero-body"><div class="vs-hero-title">' + esc(d.title || '') + '</div>' +
            (d.original_title ? '<div class="vs-hero-sub">' + esc(d.original_title) + '</div>' : '') +
            (metaLine ? '<div class="vs-hero-meta">' + metaLine + '</div>' : '') +
            '<div class="vs-tags">' + (d.tags || []).slice(0, 12).map(function (t) {
                return '<span class="vs-tag">' + esc(t) + '</span>';
            }).join('') + '</div></div></div>' +
            (d.synopsis ? '<div class="vs-synopsis">' + esc(d.synopsis) + '</div>' : '') +
            '<div class="vs-hint">点击下方剧集，在外部源播放页中打开（含宿主字幕样式、滤镜引擎、书签与续播进度）。</div>' +
            (epsHtml || '<div class="vs-empty">该条目没有剧集列表</div>');
    }

    // ===== 播放 =====
    // 播放交给**独立播放页**（/player/source）：HLS、宿主字幕样式、宿主滤镜引擎、
    // 书签与进度都在那边落地。本面板只负责"选到哪一集"。
    function playEpisode(vid) {
        var u = st.curU + (vid ? '#' + vid : '');
        location.href = '/player/source?u=' + encodeURIComponent(u);
    }

    // ===== 片库 =====
    // 只上报寻址信息与标题，封面由后端用插件详情补全 —— 前端手里的封面是
    // 带签名的**临时**代理地址（15 分钟过期），存进片库会在过期后集体裂图。
    function toggleLibrary() {
        var item = { id: st.detail.id, title: st.detail.title, type: 'other' };
        var p = st.inLib
            ? srcPost(API + '/library/remove', { plugin_id: st.curId, item_id: st.detail.id })
            : srcPost(API + '/library', { plugin_id: st.curId, item: item });
        p.then(function () {
            st.inLib = !st.inLib;
            var b = $('vs-lib');
            if (b) b.textContent = st.inLib ? '移出片库' : '加入片库';
            toast(st.inLib ? '已加入片库' : '已移出片库');
        }).catch(function (e) { toast('操作失败：' + e.message); });
    }

    // ===== 事件 =====
    function bindEvents() {
        var sbtn = $('vs-sbtn'), inp = $('vs-search-input'), more = $('vs-more-btn');
        if (sbtn) sbtn.addEventListener('click', function () {
            st.cursor = null; showList(true); loadPage(inpValue(), false);
        });
        if (inp) inp.addEventListener('keydown', function (e) {
            if (e.key === 'Enter') { st.cursor = null; showList(true); loadPage(inpValue(), false); }
        });
        if (more) more.addEventListener('click', function () { loadPage(inpValue(), true); });
        var ftoggle = $('vs-filter-toggle');
        if (ftoggle) ftoggle.addEventListener('click', function () {
            var app = $('vs-app');
            if (!app) return;
            var collapsed = app.classList.toggle('vs-filters-collapsed');
            ftoggle.textContent = collapsed ? '筛选 ▾' : '收起 ▴';
            ftoggle.setAttribute('aria-expanded', String(!collapsed));
        });
        $('vs-sources').addEventListener('click', function (e) {
            var b = e.target.closest('.vs-source');
            if (!b) return;
            st.curId = b.dataset.id || '';
            try { localStorage.setItem(LS_SRC, st.curId); } catch (err) {}
            st.cursor = null; st.groups = []; st.filters = {};
            showList(true);
            renderSources(); loadFilters(); loadPage(inpValue(), false);
        });
        $('vs-filters').addEventListener('click', function (e) {
            var chip = e.target.closest('.vs-chip');
            if (!chip) return;
            var key = chip.dataset.key, val = chip.dataset.value;
            if (st.filters[key] === val) delete st.filters[key];
            else st.filters[key] = val;
            st.cursor = null;
            renderFilters(); loadPage(inpValue(), false);
        });
        $('vs-state').addEventListener('click', function (e) {
            if (e.target.closest('#vs-gate-btn')) enableSource();
        });
        $('vs-grid').addEventListener('click', function (e) {
            var c = e.target.closest('.vs-card');
            if (c) openDetail(c.dataset.id || '');
        });
        $('vs-detail').addEventListener('click', function (e) {
            if (e.target.closest('#vs-back')) { showList(true); return; }
            if (e.target.closest('#vs-lib')) { toggleLibrary(); return; }
            var ep = e.target.closest('.vs-ep');
            if (ep) playEpisode(ep.dataset.vid || '');
        });
    }
    document.addEventListener('click', function (e) {
        var tab = e.target.closest('.video-mode-tab,.m-mode-tab');
        if (!tab || !tab.dataset.mode) return;
        if (tab.dataset.mode === 'source') activate();
        else deactivate();
    });

    // ===== 数据 =====
    function fetchInstalled(probe) {
        return loadJSON(API + '/installed' + (probe ? '?probe=1' : '')).then(function (d) {
            st.sources = (d && d.sources) || [];
            st.gated = (d && d.gated) || [];
            st.available = st.sources.length > 0;
            st.optIn = !st.available && st.gated.length > 0;
            if (st.available) {
                var ids = st.sources.map(function (s) { return s.id; });
                var saved = '';
                try { saved = localStorage.getItem(LS_SRC) || ''; } catch (e) { saved = ''; }
                st.curId = ids.indexOf(st.curId) >= 0 ? st.curId
                    : (ids.indexOf(saved) >= 0 ? saved : ids[0]);
            }
            // 只有真正探测到源才露出入口。
            // 以前用 (available || optIn)：optIn 只表示"有源但被标记为成人内容"，
            // 一旦后端残留任何 gated 记录，插件明明是空的入口却还在，
            // 点进去就是片空白 —— 干脆不显示。
            showEntry(st.available);
            if (st.activated) refreshPanel();
            return d;
        });
    }
    function refreshPanel() {
        if (!st.injected) return;
        if (st.optIn) { showList(true); renderGate(); return; }
        if (!st.available) { showList(true); renderSkeleton(); return; }
        showList(true);
        renderSources(); renderFilters();
        if (!$('vs-grid').childNodes.length) loadPage(inpValue(), false);
    }
    function enableSource() {
        setState('正在开启…');
        srcPost(API + '/settings', { allow_adult: true }).then(function () {
            toast('已开启，正在加载外部影视源…');
            st.cursor = null;
            return fetchInstalled(true);
        }).catch(function (e) { setState('开启失败：' + esc(e.message)); });
    }

    // ===== 对外 =====
    function activate() {
        if (!ensurePanel()) return;
        st.activated = true;
        setMode(true);
        markTabs(true);
        if (st.optIn) { showList(true); renderGate(); return; }
        if (!st.available) { showList(true); renderSkeleton(); return; }
        showList(true);
        renderSources();
        if (!st.groups.length) loadFilters(); else renderFilters();
        if (!$('vs-grid').childNodes.length) loadPage(inpValue(), false);
        loadJSON(API + '/installed?probe=1').catch(function () {});   // 后台预热
    }
    function deactivate() {
        st.activated = false;
        setMode(false);
        markTabs(false);
    }
    function init() {
        fetchInstalled(false).catch(function () {
            st.available = false; st.optIn = false;
            if (isPreview()) { showEntry(true); activate(); }
            else showEntry(false);
        });
    }

    window.VideoSource = {
        activate: activate,
        deactivate: deactivate,
        isAvailable: function () { return st.available; },
        isActivated: function () { return st.activated; },
        isGated: function () { return st.optIn; },
        refresh: function (probe) { return fetchInstalled(!!probe); },
        search: function (q) { activate(); st.cursor = null; loadPage(q || '', false); },
        sources: function () { return st.sources.slice(); }
    };

    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init);
    else init();
})();
