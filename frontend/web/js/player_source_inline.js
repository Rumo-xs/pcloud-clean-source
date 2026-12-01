/**
 * player_source 模块同步加载器（外部源播放页，xgplayer 集成）
 *
 * ⚠️ 本文件是 `frontend/web/js/player_source_inline.js` 的 TypeScript 源（唯一事实源）。
 *    编译产物原地覆盖 `frontend/web/js/player_source_inline.js`，文件名/路径不变。
 *    改 .ts → 跑 frontend_src\build_ts.bat → 手动重启服务。
 *    逻辑与原 .js 100% 等价（token 级），仅做最小类型标注。
 *
 * 迁移注意（loader 专属硬约束）：
 *  - 本 loader 有**两个分支**：
 *      ① 页面解析中（`document.readyState === 'loading'`）→ 用 `document.write`
 *         在**解析阶段同步**注入 `<script>`，保证子模块按数组顺序执行；
 *      ② 页面已解析（动态加载场景）→ 用 `createElement` + `onload` 链式顺序注入。
 *    **两个分支结构均原样保留**，均引用同一 `VERSION` 变量。
 *  - **`document.write` 分支必须原样保留**：改成 `createElement` 会破坏解析阶段的同步顺序。
 *  - **字符串路径模板原样保留**（形如「`/js/` + 子目录名 + `/` + 模块名 + `.js?v=` + 版本」）。
 *    这是子模块 URL 前缀，非 `assets.py` 管理资源，改写会导致运行期 404。
 *  - `<\/script>` 中的反斜杠是为避免 HTML 解析提前闭合，**必须保留**。
 *  - 保留原样：`'use strict'`、`var MODULES` 大写变量名、`window._sourcePcModulesLoaded`
 *    去重标志、`function loadNext()` / `s.onload` / `s.onerror` 链式写法 ——
 *    均不得改写（token 级等价要求）。
 *  - 原文件的 `onerror` 日志前缀写作 `[player_pc_xg]`（历史复制遗留），
 *    迁移**按原样保留**，仅行为不变即可（token 级等价要求忠实原文）。
 *  - 已在 globals.d.ts 的 `interface Window` 增补 `_sourcePcModulesLoaded?: boolean`
 *    （`window.` 前缀访问的运行期哨兵；声明仅供类型检查，产物 JS 的 token 不变）。
 */
(function () {
    'use strict';
    var MODULES = ['xg', 'superres'];
    // v4 修复：不再硬编码版本；从自身 <script src> 的 ?v= 动态透传，
    // 该 ?v= 是 assets.py 的 bundle 合并哈希（涵盖本 loader + 全部子模块）。
    // 硬编码会导致改子模块后 URL 不变 → 浏览器吃旧缓存。
    // 两个分支（document.write / createElement）均引用本变量，自动继承。
    var VERSION = (function () {
        var fb = '20260918-source-1'; // ← fallback 取该 loader 原有的硬编码字面量，保底不炸
        try {
            var el = document.currentScript;
            if (!el && document.scripts) {
                for (var i = document.scripts.length - 1; i >= 0; i--) {
                    var s = document.scripts[i];
                    if (/\/js\/player_source_inline\.js/.test(s.src || '')) {
                        el = s;
                        break;
                    }
                }
            }
            var v = el && new URL(el.src, location.href).searchParams.get('v');
            return v || fb;
        }
        catch (e) {
            return fb;
        }
    })();
    // 已加载则跳过（避免重复加载）
    if (window._sourcePcModulesLoaded)
        return;
    window._sourcePcModulesLoaded = true;
    // 页面解析中：用 document.write 同步加载，保证子模块在后续脚本之前执行
    if (document.readyState === 'loading') {
        for (var i = 0; i < MODULES.length; i++) {
            document.write('<script src="/js/player_source/' + MODULES[i] + '.js?v=' + VERSION + '"><\/script>');
        }
        return;
    }
    // 页面已解析（动态加载场景）：顺序异步注入，保证依赖顺序
    var idx = 0;
    function loadNext() {
        if (idx >= MODULES.length)
            return;
        var name = MODULES[idx];
        var s = document.createElement('script');
        s.src = '/js/player_source/' + name + '.js?v=' + VERSION;
        s.onload = function () {
            idx++;
            loadNext();
        };
        s.onerror = function () {
            console.warn('[player_pc_xg] 子模块加载失败:', name);
        };
        document.head.appendChild(s);
    }
    loadNext();
})();
