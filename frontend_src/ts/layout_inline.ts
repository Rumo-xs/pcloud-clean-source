/**
 * 底部导航 active 态切换（全站每页生效）
 *
 * ⚠️ 本文件是 `frontend/web/js/layout_inline.js` 的 TypeScript 源（唯一事实源）。
 *    编译产物原地覆盖 `frontend/web/js/layout_inline.js`，文件名/路径不变。
 *    改 .ts → 跑 frontend_src\build_ts.bat → 手动重启服务。
 *    逻辑与原 .js 100% 等价（token 级），仅做最小类型标注。
 *
 * 迁移注意：
 *  - 原文件是 IIFE，无任何跨文件读依赖，也不向 window 导出符号。
 *  - 保留原样：`document.querySelectorAll('.mobile-bottom-nav-item')` 选择器、
 *    `item.dataset.path === path` 比较逻辑、`classList.toggle('active', ...)` 第二参
 *    布尔形态 —— 均为 token 级等价要求，不得改写。
 *  - `item` 为 `Element`；`dataset` 只在 `HTMLElement` 上存在，故标注为 `HTMLElement`
 *    以便 `tsc --noEmit` 通过（仅类型信息，产物零变化）。
 *  - 未在 globals.d.ts 中登记任何符号：本文件不产生全局出口。
 */

(function () {
    var path = window.location.pathname;
    document.querySelectorAll('.mobile-bottom-nav-item').forEach(function (item: HTMLElement) {
        item.classList.toggle('active', item.dataset.path === path);
    });
})();
