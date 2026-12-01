/* settings_mobile.js - 设置子页按需说明 */
(function () {
    'use strict';
    function init() {
        if (!window.matchMedia('(max-width: 768px)').matches) return;
        document.querySelectorAll('.setting-info').forEach(function (info) {
            var desc = info.querySelector('.setting-desc');
            if (!desc || info.querySelector('.setting-help-btn')) return;
            var btn = document.createElement('button');
            btn.type = 'button';
            btn.className = 'setting-help-btn';
            btn.textContent = '?';
            btn.title = '查看说明';
            btn.setAttribute('aria-label', '查看说明');
            btn.setAttribute('aria-expanded', 'false');
            if (!desc.id) desc.id = 'setting-desc-' + Math.random().toString(36).slice(2, 8);
            btn.setAttribute('aria-controls', desc.id);
            btn.addEventListener('click', function () {
                var open = info.classList.toggle('desc-open');
                btn.setAttribute('aria-expanded', String(open));
                btn.title = open ? '收起说明' : '查看说明';
            });
            var name = info.querySelector('.setting-name');
            (name || info).appendChild(btn);
        });
    }
    document.addEventListener('DOMContentLoaded', init);
    if (document.readyState !== 'loading') setTimeout(init, 0);
    var query = window.matchMedia('(max-width: 768px)');
    if (query.addEventListener) query.addEventListener('change', init);
    else if (query.addListener) query.addListener(init);
})();
