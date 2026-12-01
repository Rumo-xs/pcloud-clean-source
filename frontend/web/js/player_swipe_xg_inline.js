/**
 * player_swipe 模块同步加载器（滑动播放页，xgplayer 覆盖实现）
 *
 * ⚠️ 本文件是 `frontend/web/js/player_swipe_xg_inline.js` 的 TypeScript 源（唯一事实源）。
 *    编译产物原地覆盖 `frontend/web/js/player_swipe_xg_inline.js`，文件名/路径不变。
 *    改 .ts → 跑 frontend_src\build_ts.bat → 手动重启服务。
 *
 * 迁移注意（loader 专属硬约束）：
 *  - **`document.write` 必须原样保留**：依赖解析阶段同步注入以保证
 *    base → gestures → transition → api → bookmarks 的执行顺序。
 *  - **字符串路径模板原样保留**（形如「`/js/` + 子目录名 + `/` + 模块名 + `.js?v=` + 版本」）。
 *    ⚠️ 本 loader 注入的是同一个 `player_swipe` 子目录下的模块（与
 *    `player_swipe_inline.js` **同目录**，仅多加载 `bookmarks`）。
 *  - `<\/script>` 中的反斜杠必须保留。
 *
 * v4 修复（本批核心改动）：
 *  - **不再硬编码版本**。原 `var version = '20260916a';` 改为从**自身 `<script src>` 的
 *    `?v=` 动态透传**。该 `?v=` 由 `assets.py` 的 BUNDLES 合并哈希生成
 *    （本 loader + `js/player_swipe` 全部子模块），因此任一子模块内容变化都会
 *    让 `?v=` 变化 → 子模块 URL 变化 → 浏览器不再命中旧缓存。
 *  - loader 现已正式登记进 `assets.py` 的 BUNDLES（键 `js/player_swipe_xg_inline.js`
 *    → `['js/player_swipe']`）。⚠️ 与 `player_swipe_inline.js` **同指**
 *    `js/player_swipe` 目录 —— 两个键**各自独立算哈希**，互不干扰。
 *    （原 .ts 曾注记「本文件未被 BUNDLES 登记，这是缺陷」——该表述**已作废**：
 *     当时不登记是因为它硬编码、不读自己的 `?v=`；本批改为动态透传后即正式登记。）
 *  - 未在 globals.d.ts 中登记任何符号：本文件不产生全局出口。
 */
(function () {
    var modules = ['base', 'gestures', 'transition', 'api', 'bookmarks'];
    // v4 修复：不再硬编码版本；从自身 <script src> 的 ?v= 动态透传，
    // 该 ?v= 是 assets.py 的 bundle 合并哈希（涵盖本 loader + 全部子模块）。
    // 硬编码会导致改子模块后 URL 不变 → 浏览器吃旧缓存。
    var version = (function () {
        var fb = '20260916a'; // ← fallback 取该 loader 原有的硬编码字面量，保底不炸
        try {
            var el = document.currentScript;
            if (!el && document.scripts) {
                for (var i = document.scripts.length - 1; i >= 0; i--) {
                    var s = document.scripts[i];
                    if (/\/js\/player_swipe_xg_inline\.js/.test(s.src || '')) {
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
    for (var i = 0; i < modules.length; i++) {
        document.write('<script src="/js/player_swipe/' + modules[i] + '.js?v=' + version + '"><\/script>');
    }
})();
