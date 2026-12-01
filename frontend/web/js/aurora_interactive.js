/**
 * aurora_interactive.ts — `frontend/web/js/aurora_interactive.js` 的 TypeScript 源（唯一事实源）。
 *
 * 编译产物原地覆盖同名 `.js`，文件名/路径不变。
 *
 * ⚠️ 本文件被 `layout.html:199` 以 **`defer`** 加载（`{{ asset(...) }}` 注入真实路径）。
 *    `defer` 意味着「HTML 解析完成后、DOMContentLoaded 之前、按文档顺序执行」。
 *    因此：
 *    1. **不得**给整个 IIFE 外包 `DOMContentLoaded` 监听 —— 那会在 defer 已保证
 *       DOM 就绪的前提下**再延迟一个事件周期**，改变执行时点。
 *    2. **不得**改动文件末尾的 `document.readyState === 'loading'` 分支结构 ——
 *       它正是为「defer（readyState 多为 interactive，直接 init）」
 *       与「非 defer 提前执行（readyState=loading，退化为 DOMContentLoaded）」
 *       两种情形准备的。改动即改变 defer 下的初始化时点。
 *
 * 迁移策略（token 级等价优先）：
 *  - 纯副作用模块，出口只有一个 `window.auroraToast = function(...)`。
 *    `auroraToast` 的 `Window` / `var` 形态**已在 `globals.d.ts` 中登记**
 *    （`function auroraToast(...)` + `Window.auroraToast(...)`）→ 本文件不改 globals.d.ts。
 *  - 最小类型标注：只给 `createRipple` 的事件参数、`el._rippleAttached` /
 *    `card._mouseTracked` 这类**自定义 DOM 扩展属性**加 `any`（否则 TS2339），
 *    不改任何表达式结构。
 */
(function () {
    'use strict';
    var topnav = document.querySelector('.topnav');
    var subnav = document.querySelector('.subnav');
    var lastScrollY = window.scrollY;
    var scrollThreshold = 50;
    var scrollTopBtn = null;
    function initScrollTopBtn() {
        scrollTopBtn = document.createElement('button');
        scrollTopBtn.className = 'nav-btn';
        scrollTopBtn.id = 'scroll-top-btn';
        scrollTopBtn.title = '回到顶部';
        scrollTopBtn.innerHTML = '↑';
        scrollTopBtn.style.cssText = 'position:fixed;right:20px;bottom:20px;z-index:500;width:40px;height:40px;opacity:0;pointer-events:none;transition:opacity 0.3s var(--ease);box-shadow:var(--shadow);';
        document.body.appendChild(scrollTopBtn);
        scrollTopBtn.addEventListener('click', function () {
            window.scrollTo({ top: 0, behavior: 'smooth' });
        });
    }
    function handleScroll() {
        var currentScrollY = window.scrollY;
        var scrollDelta = currentScrollY - lastScrollY;
        if (topnav) {
            if (currentScrollY > 80)
                topnav.classList.add('nav-scrolled');
            else
                topnav.classList.remove('nav-scrolled');
        }
        // 子页头（如视频页 .video-header）与顶栏联动收起/展开。
        // 视频页自身的 <style> 里已用 :has(.topnav.scrolled-down) 表达同一条件；
        // 这里再同步一个 .header-hidden 类，作为不支持 :has() 的浏览器的等价降级。
        var pageHeader = document.querySelector('.video-header');
        if (currentScrollY < 50) {
            if (topnav)
                topnav.classList.remove('scrolled-down', 'nav-hidden');
            if (subnav)
                subnav.classList.remove('scrolled-down');
        }
        else if (scrollDelta > scrollThreshold && currentScrollY > 100) {
            // 顶栏固定常显：不再随下滑隐藏（原 add('scrolled-down','nav-hidden') 会让导航消失，
            // 用户反馈"滚动后找不到顶部导航"）。只保留 nav-scrolled 的收缩态。
            if (topnav)
                topnav.classList.remove('scrolled-down', 'nav-hidden');
            if (subnav)
                subnav.classList.add('scrolled-down');
        }
        else if (scrollDelta < -scrollThreshold) {
            if (topnav)
                topnav.classList.remove('scrolled-down', 'nav-hidden');
            if (subnav)
                subnav.classList.remove('scrolled-down');
        }
        // 页面子头跟随顶栏可见性（幂等，与顶栏状态一致）
        if (pageHeader && topnav) {
            pageHeader.classList.toggle('header-hidden', topnav.classList.contains('nav-hidden'));
        }
        if (scrollTopBtn) {
            if (currentScrollY > 400) {
                scrollTopBtn.style.opacity = '1';
                scrollTopBtn.style.pointerEvents = 'auto';
            }
            else {
                scrollTopBtn.style.opacity = '0';
                scrollTopBtn.style.pointerEvents = 'none';
            }
        }
        lastScrollY = currentScrollY;
    }
    function createRipple(e) {
        var target = e.currentTarget;
        var rect = target.getBoundingClientRect();
        var size = Math.max(rect.width, rect.height);
        var x = (e.clientX || (e.touches && e.touches[0].clientX) || rect.left + rect.width / 2) - rect.left - size / 2;
        var y = (e.clientY || (e.touches && e.touches[0].clientY) || rect.top + rect.height / 2) - rect.top - size / 2;
        var ripple = document.createElement('span');
        ripple.className = 'ripple';
        ripple.style.width = ripple.style.height = size + 'px';
        ripple.style.left = x + 'px';
        ripple.style.top = y + 'px';
        target.appendChild(ripple);
        setTimeout(function () { if (ripple.parentNode)
            ripple.parentNode.removeChild(ripple); }, 700);
    }
    function attachRipple() {
        var selectors = '.btn, .nav-link, .nav-btn, .filter-pill, .pill-btn, .episode-btn, .preset-chip, .filter-tab, .settings-nav-item, .grid-card';
        document.querySelectorAll(selectors).forEach(function (el) {
            if (el._rippleAttached)
                return;
            el._rippleAttached = true;
            el.addEventListener('click', createRipple);
        });
    }
    function attachMouseTrack() {
        document.querySelectorAll('.grid-card').forEach(function (card) {
            if (card._mouseTracked)
                return;
            card._mouseTracked = true;
            card.addEventListener('mousemove', function (e) {
                var rect = card.getBoundingClientRect();
                card.style.setProperty('--mx', (e.clientX - rect.left) + 'px');
                card.style.setProperty('--my', (e.clientY - rect.top) + 'px');
            });
        });
    }
    function staggerItems() {
        document.querySelectorAll('.grid-container, .book-grid, .comic-grid, .image-grid, .masonry-grid, .recent-list, .jobs-list, .file-table-container').forEach(function (container) {
            container.querySelectorAll('.grid-card, .book-card, .comic-card, .image-card, .masonry-item, .recent-card, .job-card, .file-row').forEach(function (el) {
                el.classList.add('stagger-item');
            });
        });
    }
    function ensureToastContainer() {
        var c = document.querySelector('.toast-container');
        if (!c) {
            c = document.createElement('div');
            c.className = 'toast-container';
            document.body.appendChild(c);
        }
        return c;
    }
    window.auroraToast = function (msg, type, duration) {
        type = type || 'info';
        duration = duration || 2800;
        var c = ensureToastContainer();
        var t = document.createElement('div');
        t.className = 'toast toast-' + type;
        var icons = { success: '✓', error: '✕', warning: '!', info: 'i' };
        t.innerHTML = '<span class="toast-icon">' + (icons[type] || 'i') + '</span><span class="toast-msg"></span>';
        t.querySelector('.toast-msg').textContent = msg;
        c.appendChild(t);
        setTimeout(function () {
            t.classList.add('removing');
            setTimeout(function () { if (t.parentNode)
                t.parentNode.removeChild(t); }, 320);
        }, duration);
    };
    function init() {
        attachRipple();
        attachMouseTrack();
        staggerItems();
        initScrollTopBtn();
        document.addEventListener('submit', function (e) {
            var btn = e.target.querySelector('button[type="submit"], input[type="submit"]');
            if (btn && !btn.dataset.submitting) {
                btn.dataset.submitting = '1';
                setTimeout(function () { delete btn.dataset.submitting; }, 1500);
            }
        }, true);
        document.addEventListener('error', function (e) {
            if (e.target.tagName === 'IMG' && !e.target._placeholder) {
                e.target._placeholder = true;
                e.target.style.background = 'var(--gradient-soft)';
                e.target.style.opacity = '0.5';
            }
        }, true);
        var originalToggle = window.toggleTheme;
        if (typeof originalToggle === 'function') {
            window.toggleTheme = function () {
                document.documentElement.style.transition = 'background-color 0.5s var(--ease), color 0.5s var(--ease)';
                originalToggle();
                setTimeout(function () { document.documentElement.style.transition = ''; }, 600);
            };
        }
        document.addEventListener('keydown', function (e) {
            if (e.key === 'Tab')
                document.body.classList.add('kbd-nav');
        });
        document.addEventListener('mousedown', function () {
            document.body.classList.remove('kbd-nav');
        });
        window.addEventListener('scroll', handleScroll, { passive: true });
    }
    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', init);
    }
    else {
        init();
    }
})();
