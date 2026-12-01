/* theme/theme-toggle.js  —  Vanilla JS, < 30 行,无依赖
   - 写 cookie pcloud_theme (一年有效)
   - 同时写 localStorage（兼容旧 layout.html 的 toggleTheme 函数）
   - 派发 window CustomEvent 'pcloud:theme'
   - 监听 OS prefers-color-scheme（仅当用户选 'system'）
================================================================ */

const COOKIE = 'pcloud_theme';
const STORAGE = 'pcloud:theme';                  // 新版 key,不和旧的 'theme' 冲突

function readPref () {
  // 优先读新版 cookie / storage,fallback 旧 storage
  const m = document.cookie.match(/(?:^|; )pcloud_theme=([^;]+)/);
  if (m) return m[1];
  const ls = localStorage.getItem('pcloud:theme') || localStorage.getItem('theme');
  return ls || 'light';                          // 默认 light
}

function resolve (pref) {
  if (pref !== 'system') return pref;
  return matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light';
}

export function applyTheme (pref) {
  const theme = resolve(pref);
  const html  = document.documentElement;
  html.classList.toggle('theme-dark',  theme === 'dark');
  html.classList.toggle('theme-light', theme === 'light');
  // 同步 <meta name="theme-color">（Android 地址栏 / 状态栏染色）。
  // 必须放在 class 切换之后：__pcloudThemeColor 从 --bg 读实际颜色，
  // 而 --bg 由 css/theme/{light,dark}.css 按 html 上的 class 决定。
  if (window.__pcloudThemeColor) window.__pcloudThemeColor(theme);
  // 写 cookie + 双重 storage(新 + 旧 key)
  document.cookie = `${COOKIE}=${pref}; max-age=31536000; path=/; SameSite=Lax`;
  localStorage.setItem(STORAGE, pref);
  localStorage.setItem('theme', theme);          // 兼容旧的 layout.html toggleTheme()
  // 全局通知
  window.dispatchEvent(new CustomEvent('pcloud:theme', { detail: { theme, pref } }));
  // 同步顶栏按钮图标 (Sun/Moon SVG 切换)
  const ico = document.getElementById('theme-toggle-icon');
  if (ico) {
    ico.src = (theme === 'dark') ? '/icons/ic_sun.svg' : '/icons/ic_moon.svg';
    ico.alt = (theme === 'dark') ? '切换到日间模式' : '切换到深色模式';
  }
}

export function toggleTheme () {
  const cur = readPref();
  const next = (resolve(cur) === 'dark') ? 'light' : 'dark';
  applyTheme(next);
}

// 早加载 —— index.js 启动时调用,业务脚本运行前 class 已就位
export function init () {
  applyTheme(readPref());
  // 系统主题变化时,若用户选了 'system' 则跟随
  matchMedia('(prefers-color-scheme: dark)').addEventListener('change', () => {
    if (readPref() === 'system') applyTheme('system');
  });
}

// 暴露给旧 layout.html 的 onclick="toggleTheme()" 兼容
window.toggleTheme = toggleTheme;
