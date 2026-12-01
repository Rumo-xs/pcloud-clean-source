/* 漫画阅读器（/comic-reader）页面内联脚本。
   负责：分页图片按需懒加载（IntersectionObserver + 滚动兜底）、缩放、
   页码与进度同步、目录/缩略图面板、沉浸模式与全屏、键盘与手势翻页。
   出口函数挂在 window 上，供 comic_reader.html 的内联 onclick/oninput 调用。 */
(function () {
    var params = new URLSearchParams(location.search);
    var comicPath = params.get('comic');
    if (!comicPath) {
        document.getElementById('reader-title').textContent = '缺少漫画路径';
        return;
    }
    var totalPages = 0;
    window.currentPage = 0;
    var zoomLevel = 100;
    var pageImages = [];
    var observer = null;
    var pagesContainer = document.getElementById('comic-pages');
    var titleEl = document.getElementById('reader-title');
    var counterEl = document.getElementById('page-counter');
    var slider = document.getElementById('menu-page-slider');
    var zoomValEl = document.getElementById('menu-zoom-val');
    var zoomSlider = document.getElementById('menu-zoom-slider');
    var toolbar = document.getElementById('comic-toolbar');
    var menuOverlay = document.getElementById('comic-menu-overlay');
    var settingsCard = document.querySelector('.comic-menu-card');
    var chaptersCard = document.getElementById('comic-chapters-card');
    var chaptersBody = document.getElementById('comic-chapters-body');
    var chaptersData = null; // {chapters, flat, total}，init() 拿到 info 后填充，供目录面板复用
    var hideTimer = null;
    var touchStartX = 0, touchStartY = 0, touchMoved = false;
    function init() {
        fetch('/api/comic/info/' + encodeURIComponent(comicPath))
            .then(function (r) { return r.json(); })
            .then(function (data) {
            if (data.error) {
                titleEl.textContent = data.error;
                return;
            }
            document.title = data.name + ' - PyCloud';
            titleEl.textContent = data.name;
            totalPages = data.page_count;
            // 目录面板直接复用这份数据，避免打开目录时再请求一次 info
            chaptersData = {
                chapters: data.chapters || [],
                flat: !!data.flat,
                total: totalPages
            };
            slider.max = totalPages > 0 ? totalPages - 1 : 0;
            counterEl.textContent = '1 / ' + totalPages;
            buildPageSlots();
            initObserver();
            scheduleLoadAround(0);
        })
            .catch(function (e) { titleEl.textContent = '加载失败'; });
    }
    function buildPageSlots() {
        pageImages = [];
        pagesContainer.innerHTML = '';
        for (var i = 0; i < totalPages; i++) {
            var img = document.createElement('img');
            img.className = 'comic-img';
            img.dataset.index = i;
            img.dataset.state = 'idle';
            img.style.maxWidth = zoomLevel + '%';
            pagesContainer.appendChild(img);
            pageImages.push(img);
        }
    }
    function initObserver() {
        if (!('IntersectionObserver' in window)) {
            pagesContainer.addEventListener('scroll', onScroll);
            return;
        }
        observer = new IntersectionObserver(function (entries) {
            entries.forEach(function (entry) {
                if (entry.isIntersecting) {
                    scheduleLoadAround(parseInt(entry.target.dataset.index));
                }
            });
        }, { root: pagesContainer, rootMargin: '800px 0px 800px 0px', threshold: 0 });
        pageImages.forEach(function (img) { observer.observe(img); });
    }
    var scrollRaf = null;
    function onScroll() {
        if (scrollRaf)
            return;
        scrollRaf = requestAnimationFrame(function () {
            scrollRaf = null;
            updatePageFromScroll();
            scheduleLoadAround(currentPage);
        });
    }
    function scheduleLoadAround(index) {
        var start = Math.max(0, index - 6);
        var end = Math.min(totalPages - 1, index + 12);
        var indices = [];
        for (var i = start; i <= end; i++)
            indices.push(i);
        indices.sort(function (a, b) { return Math.abs(a - index) - Math.abs(b - index); });
        indices.forEach(function (i) { scheduleLoad(i); });
    }
    function scheduleLoad(index) {
        if (index < 0 || index >= totalPages)
            return;
        var img = pageImages[index];
        if (!img || img.dataset.state === 'loading' || img.dataset.state === 'loaded')
            return;
        loadPageImage(index, img);
    }
    function loadPageImage(index, img) {
        img.dataset.state = 'loading';
        img.classList.add('skeleton');
        var src = '/api/comic/page/' + encodeURIComponent(comicPath) + '?page=' + index;
        img.src = src;
        img.onload = function () {
            img.dataset.state = 'loaded';
            img.classList.remove('skeleton');
            img.classList.add('loaded');
        };
        img.onerror = function () {
            img.dataset.state = 'error';
            img.classList.remove('skeleton');
        };
    }
    window.scrollToPage = function (index) {
        index = Math.max(0, Math.min(totalPages - 1, index));
        currentPage = index;
        var img = pageImages[index];
        if (img)
            pagesContainer.scrollTo({ top: img.offsetTop, behavior: 'smooth' });
        updateUI();
    };
    function updatePageFromScroll() {
        var scrollTop = pagesContainer.scrollTop;
        var viewH = pagesContainer.clientHeight;
        var midPoint = scrollTop + viewH / 2;
        for (var i = 0; i < pageImages.length; i++) {
            var img = pageImages[i];
            var top = img.offsetTop;
            var bottom = top + (img.offsetHeight || 400);
            if (top <= midPoint && bottom >= midPoint) {
                if (i !== currentPage) {
                    currentPage = i;
                    updateUI();
                }
                break;
            }
        }
    }
    function updateUI() {
        counterEl.textContent = (currentPage + 1) + ' / ' + totalPages;
        document.getElementById('menu-page-text').textContent = (currentPage + 1) + ' / ' + totalPages;
        if (slider)
            slider.value = currentPage;
    }
    window.changeZoom = function (zl) {
        zoomLevel = typeof zl === 'number' ? zl : parseInt(zl);
        zoomLevel = Math.max(30, Math.min(300, zoomLevel));
        zoomValEl.textContent = zoomLevel + '%';
        zoomSlider.value = zoomLevel;
        pageImages.forEach(function (img) { img.style.maxWidth = zoomLevel + '%'; });
    };
    /* ===== 目录面板 =====
       设置菜单点「目录」呼出：设置卡隐藏、目录卡显示。章节由后端切好（连续页区间）。
       - 有子目录：每章一个可折叠标题，展开时才拉该章缩略图（省流量）
       - 无子目录：直接铺全部页缩略图
       缩略图走 /api/comic/thumbnails 的 offset/limit，单次上限 200（后端硬限制）。 */
    var CC_PAGE = 200;
    window.openComicChapters = function () {
        if (!chaptersCard)
            return;
        if (settingsCard)
            settingsCard.style.display = 'none';
        chaptersCard.style.display = 'flex';
        if (chaptersData) {
            renderChapters();
        }
        else {
            chaptersBody.innerHTML = '<div class="cc-empty">正在读取目录…</div>';
        }
    };
    window.closeComicChapters = function () {
        window.hideComicMenu();
    };
    function chapterIcon() {
        var NS = 'http://www.w3.org/2000/svg';
        var svg = document.createElementNS(NS, 'svg');
        svg.setAttribute('class', 'comic-ico');
        svg.setAttribute('viewBox', '0 0 24 24');
        svg.setAttribute('fill', 'none');
        svg.setAttribute('stroke', 'currentColor');
        svg.setAttribute('stroke-width', '2');
        svg.setAttribute('stroke-linecap', 'round');
        svg.setAttribute('stroke-linejoin', 'round');
        var p = document.createElementNS(NS, 'polyline');
        p.setAttribute('points', '9 18 15 12 9 6');
        svg.appendChild(p);
        return svg;
    }
    function renderChapters() {
        var chs = chaptersData.chapters || [];
        chaptersBody.innerHTML = '';
        if (!totalPages) {
            chaptersBody.innerHTML = '<div class="cc-empty">没有可显示的页面</div>';
            return;
        }
        if (chaptersData.flat || !chs.length) {
            // 无子目录 ⇒ 全量缩略图，不分章
            var flatGrid = document.createElement('div');
            flatGrid.className = 'cc-grid';
            chaptersBody.appendChild(flatGrid);
            loadSection(flatGrid, 0, totalPages);
            return;
        }
        chs.forEach(function (c) {
            var head = document.createElement('div');
            head.className = 'cc-chapter-head';
            head.appendChild(chapterIcon());
            var nm = document.createElement('span');
            nm.className = 'cc-chapter-name';
            nm.textContent = c.name || '未命名';
            var ct = document.createElement('span');
            ct.className = 'cc-chapter-count';
            ct.textContent = c.count + '页';
            head.appendChild(nm);
            head.appendChild(ct);
            var grid = document.createElement('div');
            grid.className = 'cc-grid';
            grid.style.display = 'none';
            head.addEventListener('click', function () {
                var open = head.classList.toggle('open');
                grid.style.display = open ? 'grid' : 'none';
                if (open && !grid.dataset.loaded) {
                    grid.dataset.loaded = '1';
                    loadSection(grid, c.start, c.count);
                }
            });
            chaptersBody.appendChild(head);
            chaptersBody.appendChild(grid);
        });
        // 默认展开当前阅读页所在的章节（找不到就展开第一章）
        var target = 0;
        for (var i = 0; i < chs.length; i++) {
            if (currentPage >= chs[i].start && currentPage < chs[i].start + chs[i].count) {
                target = i;
                break;
            }
        }
        var heads = chaptersBody.querySelectorAll('.cc-chapter-head');
        if (heads[target])
            heads[target].click();
    }
    function loadSection(grid, start, count) {
        var loaded = Math.min(count, CC_PAGE);
        loadThumbs(grid, start, loaded);
        if (count <= loaded)
            return;
        var btn = document.createElement('button');
        btn.className = 'cc-more';
        function sync() { btn.textContent = '加载更多（剩余 ' + (count - loaded) + ' 页）'; }
        sync();
        btn.addEventListener('click', function () {
            var n = Math.min(count - loaded, CC_PAGE);
            loadThumbs(grid, start + loaded, n);
            loaded += n;
            if (loaded >= count)
                btn.remove();
            else
                sync();
        });
        grid.appendChild(btn); // 放进 grid 内（grid-column:1/-1），跟着章节一起显隐
    }
    function loadThumbs(grid, offset, limit) {
        var holders = [];
        for (var i = 0; i < limit; i++) {
            var im = document.createElement('img');
            im.className = 'cc-thumb loading';
            im.alt = String(offset + i + 1);
            im.dataset.index = offset + i;
            if (offset + i === currentPage)
                im.classList.add('cur');
            im.addEventListener('click', function () {
                window.jumpToComicPage(parseInt(this.dataset.index, 10));
            });
            grid.appendChild(im);
            holders.push(im);
        }
        fetch('/api/comic/thumbnails/' + encodeURIComponent(comicPath)
            + '?offset=' + offset + '&limit=' + limit)
            .then(function (r) { return r.json(); })
            .then(function (d) {
            (d.thumbnails || []).forEach(function (t) {
                var im = holders[t.index - offset];
                if (!im)
                    return;
                im.classList.remove('loading');
                if (t.thumb)
                    im.src = 'data:image/jpeg;base64,' + t.thumb;
            });
        })
            .catch(function () { });
    }
    window.jumpToComicPage = function (index) {
        window.hideComicMenu();
        window.scrollToPage(index);
    };
    function showComicMenu() {
        // 目录卡是设置卡的「替换面板」，每次打开设置都先复位，避免残留上一次的目录视图
        if (chaptersCard)
            chaptersCard.style.display = 'none';
        if (settingsCard)
            settingsCard.style.display = '';
        menuOverlay.style.display = 'flex';
        updateUI();
        zoomSlider.value = zoomLevel;
        zoomValEl.textContent = zoomLevel + '%';
        toolbar.classList.add('hidden');
        // 菜单里有「退出沉浸模式」入口，打开时要同步它的显隐
        if (window.syncComicFullscreenUi)
            window.syncComicFullscreenUi();
    }
    window.hideComicMenu = function (e) {
        if (e && e.target !== menuOverlay)
            return;
        menuOverlay.style.display = 'none';
        if (chaptersCard)
            chaptersCard.style.display = 'none';
        if (settingsCard)
            settingsCard.style.display = '';
        toolbar.classList.remove('hidden');
    };
    function onContentTap(e) {
        if (e.target.closest('#comic-menu-overlay') || e.target.closest('.comic-menu-card')
            || e.target.closest('.comic-chapters-card'))
            return;
        var rect = pagesContainer.getBoundingClientRect();
        var cx = e.clientX, cy = e.clientY;
        var centerX = rect.left + rect.width / 2;
        var centerY = rect.top + rect.height / 2;
        var tap = Math.min(rect.width, rect.height) * 0.18;
        var dist = Math.sqrt(Math.pow(cx - centerX, 2) + Math.pow(cy - centerY, 2));
        if (dist < tap) {
            menuOverlay.style.display === 'flex' ? hideComicMenu() : showComicMenu();
        }
        else {
            if (menuOverlay.style.display === 'flex')
                hideComicMenu();
        }
    }
    window.onContentTap = onContentTap;
    pagesContainer.addEventListener('scroll', function () {
        if (scrollTimer)
            clearTimeout(scrollTimer);
        scrollTimer = setTimeout(function () {
            updatePageFromScroll();
            scheduleLoadAround(currentPage);
        }, 100);
    });
    var scrollTimer = null;
    pagesContainer.addEventListener('touchstart', function (e) {
        if (e.touches.length === 1) {
            touchStartX = e.touches[0].clientX;
            touchStartY = e.touches[0].clientY;
            touchMoved = false;
        }
    }, { passive: true });
    pagesContainer.addEventListener('touchmove', function (e) {
        if (e.touches.length === 1)
            touchMoved = true;
    }, { passive: true });
    pagesContainer.addEventListener('touchend', function (e) {
        if (!touchMoved)
            return;
        var dx = (e.changedTouches[0].clientX - touchStartX);
        var dy = Math.abs(e.changedTouches[0].clientY - touchStartY);
        if (Math.abs(dx) > 60 && Math.abs(dx) > dy * 2) {
            scrollToPage(dx < 0 ? currentPage + 1 : currentPage - 1);
        }
    });
    document.addEventListener('keydown', function (e) {
        if (e.key === 'ArrowLeft' || e.key === 'ArrowUp') {
            e.preventDefault();
            scrollToPage(currentPage - 1);
        }
        else if (e.key === 'ArrowRight' || e.key === 'ArrowDown') {
            e.preventDefault();
            scrollToPage(currentPage + 1);
        }
        else if (e.key === 'Home') {
            e.preventDefault();
            scrollToPage(0);
        }
        else if (e.key === 'End') {
            e.preventDefault();
            scrollToPage(totalPages - 1);
        }
    });
    pagesContainer.addEventListener('wheel', function (e) {
        if (e.ctrlKey || e.metaKey) {
            e.preventDefault();
            changeZoom(zoomLevel + (e.deltaY < 0 ? 10 : -10));
        }
    }, { passive: false });
    init();
})();
/* ===== 全屏阅读（漫画阅读器自带一份） =====
   漫画页不加载 reader.ts，故此处复刻主阅读器的全屏行为，供上栏右侧「全屏」按钮使用。
   独立 IIFE：即使缺少 ?comic= 参数（主 IIFE 会提前 return），按钮依然可用。

   平台差异（决定手机上真正可行的路径）：
     · Android Chrome / 桌面：有 Fullscreen API，可隐藏地址栏与系统栏；
     · iPhone Safari（含所有 iOS 内核）：**不支持任意元素全屏**（只支持 <video>），
       网页无法隐藏地址栏 —— 唯一途径是「分享 → 添加到主屏幕」以 standalone 启动；
     · 部分国产 Android 浏览器 / App 内 WebView：**根本没实现这个 API**，
       或实现了但会 reject（Permissions-Policy / 非可信手势）。

   ⇒ 因此这里做三件事：
     1. 把「没 API」和「有 API 但被拒绝」分开处理，**并且把拒绝原因弹出来**
        （原先 p.catch(function(){}) 把异常整个吞掉，表现就是"点了完全没反应"，无法排查）；
     2. 真正的系统全屏失败时，退到**沉浸模式**：收起我们自己的上栏，把可视区全部让给漫画；
     3. 暴露 window.comicFullscreenDiag() 供现场取证。 */
(function () {
    var FS_REQ = ['requestFullscreen', 'webkitRequestFullscreen', 'mozRequestFullScreen', 'msRequestFullscreen'];
    var FS_EXIT = ['exitFullscreen', 'webkitExitFullscreen', 'mozCancelFullScreen', 'msExitFullscreen'];
    function comicFsElement() {
        return document.fullscreenElement || document.webkitFullscreenElement ||
            document.mozFullScreenElement || document.msFullscreenElement || null;
    }
    // 返回 Promise / undefined；**返回 null 表示浏览器没有任何全屏 API**
    function comicFsRequest(el) {
        for (var i = 0; i < FS_REQ.length; i++) {
            var fn = el[FS_REQ[i]];
            if (typeof fn === 'function')
                return fn.call(el);
        }
        return null;
    }
    function comicFsExit() {
        for (var i = 0; i < FS_EXIT.length; i++) {
            var fn = document[FS_EXIT[i]];
            if (typeof fn === 'function')
                return fn.call(document);
        }
        return null;
    }
    function comicImmersive() {
        return document.documentElement.classList.contains('comic-immersive');
    }
    function errText(e) {
        if (!e)
            return '未知原因';
        if (e.name === 'NotAllowedError')
            return '浏览器要求全屏必须由用户手势直接触发';
        if (e.name === 'TypeError' && /permissions|policy/i.test(e.message || ''))
            return '被 Permissions-Policy 拦截';
        return e.message || String(e);
    }
    function syncComicFullscreenUi() {
        var imm = comicImmersive();
        var isFs = !!comicFsElement() || imm; // 沉浸模式也算"已全屏"态
        var btn = document.getElementById('comic-fs-btn');
        if (btn) {
            btn.classList.toggle('active', isFs);
            btn.title = isFs ? '退出全屏' : '进入全屏';
            btn.setAttribute('aria-label', btn.title);
            var enter = btn.querySelector('.comic-fs-icon-enter');
            var exit = btn.querySelector('.comic-fs-icon-exit');
            if (enter)
                enter.style.display = isFs ? 'none' : '';
            if (exit)
                exit.style.display = isFs ? '' : 'none';
        }
        // 沉浸模式下上栏是收起的，按钮点不到 ⇒ 退出入口放进设置菜单
        var row = document.getElementById('comic-immersive-row');
        if (row)
            row.style.display = imm ? '' : 'none';
    }
    // 轻量提示浮层（跟随主题；原先写死 rgba(0,0,0,.84)，在深色阅读页上几乎看不见）
    function comicFsToast(msg) {
        var t = document.getElementById('comic-fs-toast');
        if (!t) {
            t = document.createElement('div');
            t.id = 'comic-fs-toast';
            t.style.cssText = 'position:fixed;left:50%;bottom:34%;transform:translateX(-50%);' +
                'max-width:82%;padding:11px 16px;border-radius:12px;' +
                'background:var(--surface-card);color:var(--ink);' +
                'border:1px solid var(--border);box-shadow:var(--shadow-3);' +
                'font-size:13px;line-height:1.65;text-align:left;white-space:pre-line;' +
                'z-index:9999;transition:opacity .3s;opacity:0;pointer-events:none;';
            document.body.appendChild(t);
        }
        t.textContent = msg;
        t.style.opacity = '1';
        clearTimeout(comicFsToast._timer);
        comicFsToast._timer = setTimeout(function () { t.style.opacity = '0'; }, 5200);
    }
    var IMMERSIVE_HINT = '想要真正全屏（连浏览器地址栏一起隐藏）：用 Chrome 打开本页，' +
        '或点浏览器菜单里的「添加到主屏幕」，从桌面图标启动。';
    function enterComicImmersive(silent) {
        document.documentElement.classList.add('comic-immersive');
        syncComicFullscreenUi();
        if (!silent)
            comicFsToast('已进入沉浸模式：收起上栏，把可视区全部留给漫画。\n' +
                '（在页面正中轻点打开设置菜单，里面有「退出沉浸模式」）');
    }
    function exitComicImmersive(silent) {
        document.documentElement.classList.remove('comic-immersive');
        syncComicFullscreenUi();
        if (!silent)
            comicFsToast('已退出沉浸模式。');
    }
    window.toggleComicImmersive = function () {
        if (comicImmersive())
            exitComicImmersive();
        else
            enterComicImmersive();
    };
    function toggleComicFullscreen() {
        // —— 已在系统全屏 → 退出 ——
        if (comicFsElement()) {
            try {
                var pr = comicFsExit();
                if (pr && pr.catch)
                    pr.catch(function () { });
            }
            catch (e) {
                comicFsToast('退出全屏失败：' + errText(e));
            }
            return;
        }
        // —— 沉浸模式 → 直接退出 ——
        if (comicImmersive()) {
            exitComicImmersive();
            return;
        }
        // —— 尝试系统全屏 ——
        var p;
        try {
            p = comicFsRequest(document.documentElement);
        }
        catch (e) {
            comicFsToast('系统全屏调用失败：' + errText(e) + '\n已改用沉浸模式。\n' + IMMERSIVE_HINT);
            enterComicImmersive(true);
            return;
        }
        if (p === null) {
            comicFsToast('当前浏览器没有实现网页全屏接口，已改用沉浸模式。\n' + IMMERSIVE_HINT);
            enterComicImmersive(true);
            return;
        }
        if (p && p.catch) {
            p.catch(function (err) {
                // 关键修复：原先这里静默吞掉，导致"点了没反应"完全无法排查
                comicFsToast('系统全屏被浏览器拒绝：' + errText(err) + '\n已改用沉浸模式。\n' + IMMERSIVE_HINT);
                enterComicImmersive(true);
            });
        }
    }
    window.toggleComicFullscreen = toggleComicFullscreen;
    window.syncComicFullscreenUi = syncComicFullscreenUi;
    // 现场取证用：手机上打开控制台或地址栏执行 comicFullscreenDiag()
    window.comicFullscreenDiag = function () {
        var el = document.documentElement;
        var out = { ua: navigator.userAgent, immersive: comicImmersive(),
            fullscreenElement: !!comicFsElement() };
        FS_REQ.forEach(function (n) { out[n] = typeof el[n]; });
        out.fullscreenEnabled = document.fullscreenEnabled;
        out.webkitFullscreenEnabled = document.webkitFullscreenEnabled;
        out.standalone = !!(window.matchMedia && window.matchMedia('(display-mode: standalone)').matches);
        return out;
    };
    // 通过 Esc / 系统手势退出全屏时同步图标与高亮
    document.addEventListener('fullscreenchange', syncComicFullscreenUi);
    document.addEventListener('webkitfullscreenchange', syncComicFullscreenUi);
    // 键盘：F 切全屏（与文本阅读器一致）；Esc 退沉浸
    document.addEventListener('keydown', function (e) {
        var t = e.target;
        var typing = t && (t.tagName === 'INPUT' || t.tagName === 'TEXTAREA' || t.isContentEditable);
        if (e.key === 'Escape' && comicImmersive()) {
            exitComicImmersive();
            return;
        }
        if (e.key !== 'f' && e.key !== 'F')
            return;
        if (typing || e.ctrlKey || e.metaKey || e.altKey)
            return;
        e.preventDefault();
        toggleComicFullscreen();
    });
    syncComicFullscreenUi();
})();
