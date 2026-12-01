/**
 * player_source_m 模块同步加载器（外部源播放页）
 *
 * ⚠️ 本文件是 `frontend/web/js/player_source_m_inline.js` 的 TypeScript 源（唯一事实源）。
 *    编译产物原地覆盖 `frontend/web/js/player_source_m_inline.js`，文件名/路径不变。
 *    改 .ts → 跑 frontend_src\build_ts.bat → 手动重启服务。
 *
 * 迁移注意（loader 专属硬约束）：
 *  - **`document.write` 必须原样保留**（原因见 player_mobile_inline.ts 注记）：
 *    依赖解析阶段同步注入以保证 base → api → controls → playlist → subtitles
 *    → xg → init 的执行顺序。
 *  - **字符串路径模板原样保留**（形如「`/js/` + 子目录名 + `/` + 模块名 + `.js?v=` + 版本」）。
 *    这是子模块 URL 前缀，非 `assets.py` 管理资源，改写会导致运行期 404。
 *  - `<\/script>` 中的反斜杠必须保留。
 *  - ⚠️ 原文件**头部注释**写作 `player_mobile_xg_inline.js`（历史遗留笔误），
 *    但 `document.write` 的路径是 `/js/player_source_m/`，与**本文件名一致**。
 *    迁移按「行为」对齐，不改原注释（保持最小改动）。
 *
 * v4 修复（本批核心改动）：
 *  - **不再硬编码版本**。原 `var version = '20260916a';` 改为从**自身 `<script src>` 的
 *    `?v=` 动态透传**。该 `?v=` 由 `assets.py` 的 BUNDLES 合并哈希生成
 *    （本 loader + `js/player_source_m` 全部子模块），因此任一子模块内容变化都会
 *    让 `?v=` 变化 → 子模块 URL 变化 → 浏览器不再命中旧缓存。
 *  - loader 现已正式登记进 `assets.py` 的 BUNDLES（键 `js/player_source_m_inline.js`
 *    → `['js/player_source_m']`），这是动态透传能生效的前提。
 *  - 未在 globals.d.ts 中登记任何符号：本文件不产生全局出口。
 */
(function () {
    var modules = ['base', 'api', 'controls', 'playlist', 'subtitles', 'xg', 'init'];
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
                    if (/\/js\/player_source_m_inline\.js/.test(s.src || '')) {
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
        document.write('<script src="/js/player_source_m/' + modules[i] + '.js?v=' + version + '"><\/script>');
    }
})();
