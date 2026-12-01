/* theme/index.js — entry
   由于浏览器不支持原生 ES module <script> 内联,业务页面用 <script type="module" src="/js/theme/index.js">
   早于 main.js 加载,class 在 DOM 解析完前就位 → 首屏不闪烁
================================================================ */

import { init } from './theme-toggle.js';

// 立即执行,不 await
init();

// 公开 API 供 settings 页调用
window.pcloudTheme = {
  set: (pref) => import('./theme-toggle.js').then(m => m.applyTheme(pref)),
  toggle: () => import('./theme-toggle.js').then(m => m.toggleTheme()),
  pref: () => document.cookie.match(/(?:^|; )pcloud_theme=([^;]+)/)?.[1]
          || localStorage.getItem('pcloud:theme')
          || 'light',
};
