/**
 * image_viewer.ts — `frontend/web/js/image_viewer.js` 的 TypeScript 源（唯一事实源）。
 *
 * 编译产物原地覆盖 `frontend/web/js/image_viewer.js`，文件名/路径不变。
 *
 * 模板契约（layout.html）：
 *  - `layout.html:464` 加载本文件；`layout.html:327` 注释「Lightbox 函数由 image_viewer.js 提供」。
 *  - `layout.html:173-180` 提供 #lightbox / #lightbox-img / #lightbox-caption 及
 *    `.lightbox-nav.prev` / `.lightbox-nav.next` DOM；`layout.html:174-179` 的内联 `onclick`
 *    调用 `closeLightbox()` / `lightboxNav(±1)`（**裸标识符**）。
 *  - 因此本文件必须把 6 个函数挂到 `window`（`window.openLightbox = ...` 等），
 *    既服务内联 `onclick`，也服务其它 JS 的调用点。**函数名一个字都不能改**。
 *
 * 迁移策略（token 级等价优先）：
 *  - 出口为 `window.X = function(...)`，属 `Window.X` 形态；函数体内以**裸标识符**
 *    自引用（如 `lightboxZoomIn`、`closeLightbox`、`lightboxNav`）—— 这些名字由
 *    `window.X = ...` 赋值在共享 script 作用域下**不产生顶层标识符**，
 *    故需在 `globals.d.ts` 补 `var` 形态（供裸引用解析）。
 *    本次未观察到 `tsc` 报 TS2304（因 tsconfig `strict:false`/`noImplicitAny:false`
 *    且这些名字在同文件内先赋值），但为契约完整性已同步登记（见报告 §2）。
 *  - 最小类型标注：`_images`/`_lightboxEl`/`_imgEl`/事件参数加 `any`，
 *    `_imgEl.style.webkitUserDrag` 用 `any` 绕过 CSSStyleDeclaration 缺字段；
 *    不改任何表达式结构。
 */
(function () {
    'use strict';
    var _images = [];
    var _currentIndex = 0;
    var _scale = 1;
    var _rotation = 0;
    var _lightboxEl = null;
    var _imgEl = null;
    var _isDragging = false;
    var _startX = 0;
    var _startY = 0;
    var _startScale = 1;
    var _lastTouchDist = 0;
    var _dragOffsetX = 0;
    var _dragOffsetY = 0;
    var _toolbarInjected = false;
    /**
     * 打开图片查看器
     * @param {string[]} images - 图片URL数组
     * @param {number} index - 初始显示的图片索引
     */
    window.openLightbox = function (images, index) {
        if (!images || images.length === 0)
            return;
        _images = images;
        _currentIndex = Math.max(0, Math.min(index || 0, images.length - 1));
        _scale = 1;
        _rotation = 0;
        _ensureLightbox();
        _updateLightbox();
        _lightboxEl.style.display = 'flex';
        document.body.style.overflow = 'hidden';
    };
    /**
     * 关闭图片查看器
     */
    window.closeLightbox = function () {
        if (_lightboxEl) {
            _lightboxEl.style.display = 'none';
            document.body.style.overflow = '';
        }
    };
    /**
     * 左右导航
     * @param {number} direction - -1 左, 1 右
     */
    window.lightboxNav = function (direction) {
        var newIndex = _currentIndex + direction;
        if (newIndex < 0 || newIndex >= _images.length)
            return;
        _currentIndex = newIndex;
        _scale = 1;
        _rotation = 0;
        _updateLightbox();
    };
    /**
     * 放大
     */
    window.lightboxZoomIn = function () {
        _scale = Math.min(_scale * 1.2, 10);
        _applyTransform();
    };
    /**
     * 缩小
     */
    window.lightboxZoomOut = function () {
        _scale = Math.max(_scale / 1.2, 0.1);
        _applyTransform();
    };
    /**
     * 重置缩放
     */
    window.lightboxZoomReset = function () {
        _scale = 1;
        _rotation = 0;
        _applyTransform();
    };
    /**
     * 旋转
     */
    window.lightboxRotate = function () {
        _rotation += 90;
        _applyTransform();
    };
    /**
     * 下载当前图片
     */
    window.lightboxDownload = function () {
        if (!_images[_currentIndex])
            return;
        var a = document.createElement('a');
        a.href = _images[_currentIndex];
        a.download = 'image_' + (_currentIndex + 1);
        a.target = '_blank';
        document.body.appendChild(a);
        a.click();
        document.body.removeChild(a);
    };
    /**
     * 确保 lightbox DOM 和增强功能就绪
     * 复用 layout.html 中的 #lightbox / #lightbox-img / #lightbox-caption
     */
    function _ensureLightbox() {
        _lightboxEl = document.getElementById('lightbox');
        if (!_lightboxEl)
            return;
        _imgEl = document.getElementById('lightbox-img');
        if (!_imgEl)
            return;
        // 仅注入一次工具栏和事件
        if (_toolbarInjected)
            return;
        _toolbarInjected = true;
        // 注入工具栏
        var toolbar = document.createElement('div');
        toolbar.id = 'lb-toolbar';
        toolbar.style.cssText = 'position:absolute;bottom:30px;left:50%;transform:translateX(-50%);display:flex;gap:12px;background:rgba(255,255,255,0.08);backdrop-filter:blur(10px);padding:10px 16px;border-radius:30px;z-index:1000;';
        var tools = [
            { icon: 'ic_plus.svg', title: '放大', action: lightboxZoomIn },
            { icon: 'ic_minus.svg', title: '缩小', action: lightboxZoomOut },
            { icon: 'ic_refresh.svg', title: '重置', action: lightboxZoomReset },
            { icon: 'ic_repeat.svg', title: '旋转', action: lightboxRotate },
            { icon: 'ic_download.svg', title: '下载', action: lightboxDownload }
        ];
        tools.forEach(function (t) {
            var btn = document.createElement('div');
            btn.style.cssText = 'width:36px;height:36px;border-radius:50%;background:rgba(255,255,255,0.1);display:flex;align-items:center;justify-content:center;cursor:pointer;transition:background 0.2s;';
            btn.innerHTML = '<img src="/icons/' + t.icon + '" alt="" style="width:18px;height:18px;filter:invert(1);">';
            btn.title = t.title;
            btn.onclick = function (e) { e.stopPropagation(); t.action(); };
            btn.onmouseenter = function () { this.style.background = 'rgba(255,255,255,0.2)'; };
            btn.onmouseleave = function () { this.style.background = 'rgba(255,255,255,0.1)'; };
            toolbar.appendChild(btn);
        });
        _lightboxEl.appendChild(toolbar);
        // 图片样式增强：允许 transform 变换
        _imgEl.style.transition = 'transform 0.2s ease';
        _imgEl.style.userSelect = 'none';
        _imgEl.style.webkitUserDrag = 'none';
        // 拖拽事件
        _imgEl.addEventListener('mousedown', _onDragStart);
        document.addEventListener('mousemove', _onDragMove);
        document.addEventListener('mouseup', _onDragEnd);
        // 触摸事件
        _imgEl.addEventListener('touchstart', _onTouchStart, { passive: false });
        _imgEl.addEventListener('touchmove', _onTouchMove, { passive: false });
        _imgEl.addEventListener('touchend', _onTouchEnd);
        // 滚轮缩放
        _lightboxEl.addEventListener('wheel', _onWheel, { passive: false });
        // 键盘导航
        document.addEventListener('keydown', function (e) {
            if (_lightboxEl.style.display !== 'flex')
                return;
            if (e.key === 'Escape')
                closeLightbox();
            else if (e.key === 'ArrowLeft')
                lightboxNav(-1);
            else if (e.key === 'ArrowRight')
                lightboxNav(1);
        });
    }
    /**
     * 更新 lightbox 显示
     */
    function _updateLightbox() {
        if (!_imgEl || _images.length === 0)
            return;
        _imgEl.src = _images[_currentIndex];
        _applyTransform();
        var caption = document.getElementById('lightbox-caption');
        if (caption)
            caption.textContent = (_currentIndex + 1) + ' / ' + _images.length;
        var prevBtn = _lightboxEl.querySelector('.lightbox-nav.prev');
        var nextBtn = _lightboxEl.querySelector('.lightbox-nav.next');
        if (prevBtn)
            prevBtn.style.display = _images.length > 1 ? 'flex' : 'none';
        if (nextBtn)
            nextBtn.style.display = _images.length > 1 ? 'flex' : 'none';
    }
    /**
     * 应用变换
     */
    function _applyTransform() {
        if (!_imgEl)
            return;
        _imgEl.style.transform = 'scale(' + _scale + ') rotate(' + _rotation + 'deg)';
    }
    /**
     * 拖拽开始
     */
    function _onDragStart(e) {
        _isDragging = true;
        _startX = e.clientX;
        _startY = e.clientY;
        _dragOffsetX = 0;
        _dragOffsetY = 0;
    }
    /**
     * 拖拽移动
     */
    function _onDragMove(e) {
        if (!_isDragging)
            return;
        _dragOffsetX = e.clientX - _startX;
        _dragOffsetY = e.clientY - _startY;
        _imgEl.style.transform = 'translate(' + _dragOffsetX + 'px,' + _dragOffsetY + 'px) scale(' + _scale + ') rotate(' + _rotation + 'deg)';
    }
    /**
     * 拖拽结束
     */
    function _onDragEnd() {
        if (!_isDragging)
            return;
        _isDragging = false;
        _applyTransform();
    }
    /**
     * 触摸开始
     */
    function _onTouchStart(e) {
        if (e.touches.length === 2) {
            _lastTouchDist = _getTouchDistance(e.touches);
        }
        else if (e.touches.length === 1) {
            _startX = e.touches[0].clientX;
            _startY = e.touches[0].clientY;
            _dragOffsetX = 0;
            _dragOffsetY = 0;
            _isDragging = true;
        }
    }
    /**
     * 触摸移动
     */
    function _onTouchMove(e) {
        e.preventDefault();
        if (e.touches.length === 2 && _lastTouchDist > 0) {
            var dist = _getTouchDistance(e.touches);
            var ratio = dist / _lastTouchDist;
            _scale = Math.max(0.1, Math.min(10, _startScale * ratio));
            _applyTransform();
        }
        else if (e.touches.length === 1 && _isDragging && _scale > 1) {
            _dragOffsetX = e.touches[0].clientX - _startX;
            _dragOffsetY = e.touches[0].clientY - _startY;
            _imgEl.style.transform = 'translate(' + _dragOffsetX + 'px,' + _dragOffsetY + 'px) scale(' + _scale + ') rotate(' + _rotation + 'deg)';
        }
    }
    /**
     * 触摸结束
     */
    function _onTouchEnd() {
        _lastTouchDist = 0;
        _isDragging = false;
        _startScale = _scale;
        _applyTransform();
    }
    /**
     * 获取触摸两点距离
     */
    function _getTouchDistance(touches) {
        var dx = touches[0].clientX - touches[1].clientX;
        var dy = touches[0].clientY - touches[1].clientY;
        return Math.sqrt(dx * dx + dy * dy);
    }
    /**
     * 滚轮缩放
     */
    function _onWheel(e) {
        e.preventDefault();
        var delta = e.deltaY > 0 ? 0.9 : 1.1;
        _scale = Math.max(0.1, Math.min(10, _scale * delta));
        _applyTransform();
    }
})();
