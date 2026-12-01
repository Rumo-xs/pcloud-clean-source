/**
 * player_pc_xg_inline.js - PC 播放器模块加载器（xgplayer 版本）
 * 加载 xgplayer 集成模块：xg → superres
 * 原单文件已拆分为 web/js/player_pc/ 目录下的独立模块
 */
(function() {
    'use strict';

    var MODULES = ['xg', 'superres'];

    // 子模块版本串 = 本脚本自身的 ?v=（由模板 {{ asset('js/player_pc_xg_inline.js') }}
    // 注入的 bundle 内容哈希，已涵盖 loader + js/player_pc 全部子模块）。
    // 旧写法硬编码 VERSION：改子模块后子模块 URL 不变 → 浏览器继续命中旧缓存，
    // 表现为"代码改了但页面行为不变"。
    var VERSION = (function() {
        var fb = '20260916a';
        try {
            var el = document.currentScript;
            if (!el && document.scripts) {
                for (var i = document.scripts.length - 1; i >= 0; i--) {
                    if (/\/js\/player_pc_xg_inline\.js/.test(document.scripts[i].src || '')) {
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
    if (window._playerPcXgModulesLoaded) return;
    window._playerPcXgModulesLoaded = true;

    // 页面解析中：用 document.write 同步加载，保证子模块在后续脚本之前执行
    if (document.readyState === 'loading') {
        for (var i = 0; i < MODULES.length; i++) {
            document.write('<script src="/js/player_pc/' + MODULES[i] + '.js?v=' + VERSION + '"><\/script>');
        }
        return;
    }

    // 页面已解析（动态加载场景）：顺序异步注入，保证依赖顺序
    var idx = 0;
    function loadNext() {
        if (idx >= MODULES.length) return;
        var name = MODULES[idx];
        var s = document.createElement('script');
        s.src = '/js/player_pc/' + name + '.js?v=' + VERSION;
        s.onload = function() {
            idx++;
            loadNext();
        };
        s.onerror = function() {
            // ⚠ 必须推进：否则单个模块失败会让后续模块与初始化永不执行
            console.warn('[player_pc_xg] 子模块加载失败，跳过继续:', name);
            idx++;
            loadNext();
        };
        document.head.appendChild(s);
    }
    loadNext();
})();
