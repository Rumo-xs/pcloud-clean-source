/**
 * 图库图片网格渲染（loadGallery）
 *
 * ⚠️ 本文件是 `frontend/web/js/gallery.js` 的 TypeScript 源（唯一事实源）。
 *    编译产物原地覆盖 `frontend/web/js/gallery.js`，文件名/路径不变。
 *    改 .ts → 跑 frontend_src\build_ts.bat → 手动重启服务。
 *    逻辑与原 .js 100% 等价（token 级），仅做最小类型标注。
 *
 * 迁移注意：
 *  - 原文件导出一个**全局函数** `loadGallery`（`module:"none"` 共享 script 作用域）。
 *    它读取 `/api/gallery/list` 并渲染到 `#gallery-container`。
 *  - 保留原样：不改 API 路径、不改 DOM 选择器、不改样式字面量（token 级等价要求）。
 *  - ⚠️ 未在 globals.d.ts 中登记 `loadGallery`：因为它由本文件自身的 `function`
 *    声明提供顶层标识符（与 shortcuts.ts 的 class 同理），无需 `var` 重复声明。
 */

/**
 * 拉取图库图片列表并在 `#gallery-container` 内渲染为 `<img>` 网格。
 *
 * 行为与原 JS 完全一致：
 *  1. `GET /api/gallery/list` → 解析 JSON 数组；
 *  2. 清空容器 `#gallery-container`；
 *  3. 逐张创建 `<img>`，`src` 指向 `/api/gallery/image?path=<encoded>`，
 *     固定 `width:200px` / `margin:5px`，追加进容器。
 *
 * @returns {Promise<void>} 无返回值；DOM 副作用为主。
 */
async function loadGallery(): Promise<void> {
    const res = await fetch('/api/gallery/list');
    const images = await res.json();
    const container = document.getElementById('gallery-container');
    container.innerHTML = '';
    images.forEach(img => {
        const el = document.createElement('img');
        el.src = `/api/gallery/image?path=${encodeURIComponent(img.path)}`;
        el.style.width = '200px';
        el.style.margin = '5px';
        container.appendChild(el);
    });
}
