/* player_mobile_xg_inline.js - 移动端播放器模块加载器 */
/* 已拆分为 7 个独立模块文件于 player_mobile/ 目录下 */
/* 加载顺序：base → api → controls → playlist → subtitles → xg → init */
(function() {
    'use strict';

    // 子模块版本串 = 本脚本自身的 ?v=（模板 asset() 注入的 bundle 内容哈希，
    // 已涵盖 loader + js/player_mobile 全部子模块）。硬编码会导致改子模块后
    // 子模块 URL 不变、浏览器继续命中旧缓存。
    var version = (function() {
        var fb = '20260916a';
        try {
            var el = document.currentScript;
            if (!el && document.scripts) {
                for (var i = document.scripts.length - 1; i >= 0; i--) {
                    if (/\/js\/player_mobile_xg_inline\.js/.test(document.scripts[i].src || '')) {
                        el = document.scripts[i];
                        break;
                    }
                }
            }
            var v = el && new URL(el.src, location.href).searchParams.get('v');
            return v || fb;
        } catch (e) { return fb; }
    })();

    // 已加载则跳过（避免重复加载）
    if (window._playerMobileXgModulesLoaded) return;
    window._playerMobileXgModulesLoaded = true;

    var modules = ['base', 'api', 'controls', 'playlist', 'subtitles', 'xg', 'init'];
    for (var i = 0; i < modules.length; i++) {
        document.write('<script src="/js/player_mobile/' + modules[i] + '.js?v=' + version + '"><\/script>');
    }
})();
