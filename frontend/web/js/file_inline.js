/**
 * file 页模块同步加载器（按顺序同步加载 6 个子模块）
 *
 * ⚠️ 本文件是 `frontend/web/js/file_inline.js` 的 TypeScript 源（唯一事实源）。
 *    编译产物原地覆盖 `frontend/web/js/file_inline.js`，文件名/路径不变。
 *    改 .ts → 跑 frontend_src\build_ts.bat → 手动重启服务。
 *
 * 迁移注意（loader 专属硬约束）：
 *  - **`document.write` 必须原样保留**：靠它在**页面解析阶段**同步写入 `<script>`，
 *    保证 6 个模块（common → list → upload → ops → transfer → download）按序执行，
 *    HTML 中 onclick 等内联事件才能直接调用全局函数。
 *  - **严禁给本 loader 添加 async/defer**（原注释已明示），否则顺序不可控。
 *  - **字符串路径数组原样保留**：6 条 `js/file/` 子模块 URL（common/list/upload/ops/transfer/download）
 *    为**子模块 URL**，运行期拼接 `?v=` 后注入，非 `assets.py` 管理资源，
 *    改写会导致运行期 404。
 *  - `<\/script>` 中的反斜杠必须保留。
 *  - 保留原样：`var MODULES` 大写变量名、`for (var i = 0; ...)` 计数式循环。
 *
 * v4 修复（本批核心改动）：
 *  - **不再硬编码版本**。原 `var VERSION = '20260922c';` 改为从**自身 `<script src>` 的
 *    `?v=` 动态透传**。该 `?v=` 由 `assets.py` 的 BUNDLES 合并哈希生成
 *    （本 loader + `js/file` 全部子模块），因此任一子模块内容变化都会
 *    让 `?v=` 变化 → 子模块 URL 变化 → 浏览器不再命中旧缓存。
 *    （修复前本 loader 恰好 fresh，但一旦改 `js/file/*` 就会 stale —— 属同一缺陷。）
 *  - loader 现已正式登记进 `assets.py` 的 BUNDLES（键 `js/file_inline.js`
 *    → `['js/file']`），这是动态透传能生效的前提。
 *  - 未在 globals.d.ts 中登记任何符号：本文件不产生全局出口。
 */
(function () {
    var MODULES = [
        '/js/file/common.js',
        '/js/file/list.js',
        '/js/file/upload.js',
        '/js/file/ops.js',
        '/js/file/transfer.js',
        '/js/file/download.js'
    ];
    // v4 修复：不再硬编码版本；从自身 <script src> 的 ?v= 动态透传，
    // 该 ?v= 是 assets.py 的 bundle 合并哈希（涵盖本 loader + 全部子模块）。
    // 硬编码会导致改子模块后 URL 不变 → 浏览器吃旧缓存。
    var VERSION = (function () {
        var fb = '20260922c'; // ← fallback 取该 loader 原有的硬编码字面量，保底不炸
        try {
            var el = document.currentScript;
            if (!el && document.scripts) {
                for (var i = document.scripts.length - 1; i >= 0; i--) {
                    var s = document.scripts[i];
                    if (/\/js\/file_inline\.js/.test(s.src || '')) {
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
    for (var i = 0; i < MODULES.length; i++) {
        document.write('<script src="' + MODULES[i] + '?v=' + VERSION + '"><\/script>');
    }
})();
