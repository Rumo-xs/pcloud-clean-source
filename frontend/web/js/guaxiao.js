/**
 * guaxiao.ts — `frontend/web/js/guaxiao.js` 的 TypeScript 源（唯一事实源）。
 *
 * 编译产物原地覆盖 `frontend/web/js/guaxiao.js`，文件名/路径不变。
 *
 * ⚠️ 本文件是 **loader**（`assets.py:BUNDLES` 中 `'js/guaxiao.js': ['js/guaxiao']`），
 *    两条硬红线（改动即静默失效）：
 *    1. `document.write` 同步注入**严禁**改成 `appendChild` / `insertAdjacentHTML` 等
 *       异步注入方式 —— 会破坏子模块（common → list → workflow → poster →
 *       dynamic → table）的**同步加载顺序**（子模块间有顺序依赖）。
 *    2. 字符串路径（`'/js/guaxiao/' + name + '.js'` 形态）**原样保留** —— 这些是
 *       子模块 URL 模板，**不是**由 `assets.py` 管理的静态资源（不进 `asset()`），
 *       改写会在运行期 404。它们继承 loader 自身的 `?v=`（`__AV`）以复用 BUNDLES 合并哈希。
 *
 * 迁移策略（token 级等价优先）：
 *  - 纯副作用/顶层 `var __AV` 声明模块，**无 `window.X` 出口** →
 *    **不登记** `globals.d.ts`（既不补 `var`，也不补 `Window.X`）。
 *  - 仅给 `try/catch` 内局部变量加最小类型标注，不改任何表达式结构。
 */
/* === 资源版本（P3 资产版本机制）：继承本脚本自身的 ?v= ===
 * 模板用 {{ asset('/js/guaxiao.js') }} 注入该值，其内容哈希已涵盖本 loader 及其全部依赖
 * （见 backend/core/base/assets.py 的 BUNDLES），故动态注入的子资源直接复用它即可，
 * 无需再手写版本串，也不会出现"loader 换版但子资源没换"的缓存不一致。 */
var __AV = (function () {
    var FB = '20260913c';
    try {
        var el = document.currentScript;
        if (!el && document.scripts) {
            var ss = document.scripts, i;
            for (i = ss.length - 1; i >= 0; i--) {
                if (ss[i].src && ss[i].src.indexOf('/js/guaxiao.js') >= 0) {
                    el = ss[i];
                    break;
                }
            }
        }
        var v = el && new URL(el.src, location.href).searchParams.get('v');
        return v || FB;
    }
    catch (e) {
        return FB;
    }
})();
// guaxiao.js 已拆分为 guaxiao/ 目录下 6 个模块，由加载器按顺序加载
// 拆分文件：common.js / list.js / workflow.js / poster.js / dynamic.js / table.js
// 加载顺序：common → list → workflow → poster → dynamic → table
document.write('<script src="/js/guaxiao/common.js?v=' + __AV + '"></scr' + 'ipt>');
document.write('<script src="/js/guaxiao/list.js?v=' + __AV + '"></scr' + 'ipt>');
document.write('<script src="/js/guaxiao/workflow.js?v=' + __AV + '"></scr' + 'ipt>');
document.write('<script src="/js/guaxiao/poster.js?v=' + __AV + '"></scr' + 'ipt>');
document.write('<script src="/js/guaxiao/dynamic.js?v=' + __AV + '"></scr' + 'ipt>');
document.write('<script src="/js/guaxiao/table.js?v=' + __AV + '"></scr' + 'ipt>');
