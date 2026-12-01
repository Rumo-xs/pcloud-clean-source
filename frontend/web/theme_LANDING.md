# pcloud UI 主题系统 · 落地记录（2026-08-31）

## 一句话
默认 **Light** 主题。`html.theme-dark` 标记类继续沿用，新增 token-driven 的 CSS 变量系统，业务组件 **未来** 直接消费 `--bg / --ink / --accent` 等语义令牌而非写死颜色。

## 新增文件

### CSS（`<root>/frontend/web/css/theme/`）
| 文件 | 行数 | 职责 |
|---|---|---|
| `tokens.css` | 47 | raw 色板 / 字号 / 圆角 / 间距常量 |
| `light.css` | 58 | Light 主题的语义令牌（默认） |
| `dark.css` | 58 | `html.theme-dark` 时覆盖的语义令牌 |
| `components.css` | 140 | `.pc-btn` / `.pc-card` / `.pc-modal` / `.pc-chip` / `.pc-theme-toggle` |
| `index.css` | 7 | `@import` 聚合 |

### JS（`<root>/frontend/web/js/theme/`）
| 文件 | 行数 | 职责 |
|---|---|---|
| `theme-toggle.js` | 56 | `applyTheme / toggleTheme / init` · cookie + 双 localStorage |
| `index.js` | 18 | 立即 `init()` · 挂载 `window.pcloudTheme` |

### 测试 / 文档
| 文件 | 用途 |
|---|---|
| `frontend/web/templates/theme_smoke_test.html` | 浏览器内独立验证（不依赖 Flask） |
| `frontend/web/templates/layout.html` | 已 patch：默认 `theme-light` + 引入新 CSS + 引入新 JS + 内联反 FOUC 脚本 |

## 关键设计取舍

### 1. 不破坏存量
- `style.css` / `glass_global.css` / `mobile.css` / `aurora_interactive.css` 一个字没动
- 沿用 `html.theme-light` / `html.theme-dark` 类名（已有 layout.html 切换器在用）
- 旧的 `theme` localStorage key 被新的 `pcloud:theme` 兼容读取

### 2. 反 FOUC（首屏闪烁）
- `<head>` 内联一段 8 行同步 JS，读 cookie / localStorage 后立刻给 `<html>` 加上 `theme-*` 类
- 早于任何 CSS 加载执行 → 首屏无 flicker
- `theme-color` meta 也同步由 `#0a0e14` → `#FFFFFF`

### 3. 主题契约
- 业务代码若需要颜色/字号，必须消费语义令牌（`--bg`、`--accent` 等），不许写 `#FFFFFF`
- Light / Dark 两套都用同样的 token 名（只换值），避免命名分歧
- `components.css` 里的新 `.pc-*` 组件已经走 token

## 验证步骤

### 1. 浏览器单测（最快）
打开 `frontend/web/templates/theme_smoke_test.html`：
- 默认应是 Light：白底蓝按钮、Hero 56px、字号适中
- 点 `Dark` 段：背景瞬间变 `#0F1019`，按钮变琥珀，Hero 变 64px
- 点 `System` 段：跟随 OS（切到暗色 OS 后自动 Dark，反之亦然）

> 该模板不需要 Flask 直接 file:// 或静态服务器即可跑。

### 2. 生产集成测
启 `python web_main.py` → 访问任意带 `layout.html` 继承的页面（如 `/video`）：
- 首屏应是 Light（白底）
- 按顶栏的 🌙 按钮 → 平滑过渡到 Dark（粉饼式 transition 240ms）
- 关浏览器 → cookie `pcloud_theme=dark` 一年有效 → 重新打开仍 Dark
- 手动改 Cookie 或 localStorage → 刷新生效

### 3. 编程接口
```js
// 任何业务 JS 都可以：
window.pcloudTheme.set('dark');           // 切到 dark
window.pcloudTheme.set('light');          // 切到 light
window.pcloudTheme.set('system');         // 跟随系统
window.pcloudTheme.toggle();              // 二值翻转
window.pcloudTheme.pref();                // 当前 pref
window.addEventListener('pcloud:theme', e => console.log(e.detail));
```

### 4. CSS 类驱动（旧用法仍可用）
```js
document.documentElement.classList.add('theme-dark');   // 直接切 Dark
// 或在 HTML 模板里写：<html class="theme-dark">
```
只要 `<html>` 上有正确类、CSS 链 `/css/theme/index.css` 已加载，即自动生效。

## 已知限制 / 后续工作

1. **存量样式未迁移**：现有 `glass_global.css` 等仍是写死颜色，建议下一轮用 token 替换
2. **iOS Safari** 上 `<meta name="theme-color">` 仍接受 16 进制硬编码，可考虑用 `<meta name="theme-color" media="(prefers-color-scheme: dark)" content="#0F1019">`
3. **SSR 首屏**：Flask 后端可以根据 cookie 推断类，在响应 body 出 HTML 前注入，避免任何 FOUC（可选进阶项）
4. **Theme toggle 图标**：当前仍用 emoji `☀️/🌙`，未来换 SVG icon

## 图标主题适配修复（2026-08-31 补）

### 根因
pcloud 有 101 个 SVG 图标（`frontend/web/icons/`），其中 **89 个** 正确使用了 `stroke="currentColor"` 主题感知写法，但**全部通过 `<img src="...">` 加载**。根据 SVG 规范，`<img>` 元素加载的 SVG 是「图像模式」，浏览器**不会**响应父级 CSS 的 `color`/`var(--ink)`/`currentColor` —— 因此这些图标固定渲染为黑色（在亮色背景正合适，在暗色背景直接消失）。

### 修复方案
不动 SVG 本体，改在 CSS 加 **filter 兜底**。见 `frontend/web/css/theme/components.css` 末尾：

```css
/* 暗色模式：黑线图标 → 反相为白线 */
html.theme-dark img[src^="/icons/"],
html.theme-dark img[src^="icons/"] {
  filter: brightness(0) invert(1);
}
/* 彩色封面（book_cover_modern）排除 —— 自带色板 */
html.theme-dark img[src*="book_cover"] {
  filter: brightness(1.1) saturate(1.05);
}
```

覆盖效果：
- **Light** 下图标保持黑色（白底正合适，原行为）
- **Dark** 下图标自动反为白色（深底黑底反为白，对比足够）
- `book_cover_modern` 等装饰图按文件名匹配排除

### 备选方案（已评估，未采用）
| 方案 | 优劣 |
|---|---|
| 改 100+ 模板为内联 SVG | 最彻底但量大、易回归 |
| `mask-image` 把图标当 mask | 需把 `<img>` 改成 `<span>` + CSS mask，仍是大改 |
| 提供 light/dark 双套 SVG | 100+ 资产翻倍，运维成本陡增 |
| **CSS filter**（已采纳） | 零模板改动、零资产改动、按主题类切换 |

### 验证
打开 `frontend/web/templates/icon_theme_smoke_test.html`：
- 默认 Light：所有线框图标显示为黑色、book_cover 保持蓝色
- 点 `🌙 Dark` 按钮：所有线框图标自动反为白色、book_cover 略微提亮
- 切回 `☀️ Light` 平滑过渡（filter 240ms 缓动）

### 单 SVG 修复路径（不需要整体改）
个别极特殊图标如果不希望反相处理，给 `<img>` 加 `class="icon-color"` 即可。

## layout.html emoji → 自绘 SVG（2026-08-31 续）

layout.html 早期版本里有 5 处 emoji（🌙 ☀️ 🚪 ☰ ✕），现在统一替换为 SVG。

### 新增 5 个图标（前端仓库前端 web icons 目录）
| 文件 | 替换 | 形态 |
|---|---|---|
| `ic_sun.svg` | ☀️ | 圆心 + 8 条光线 |
| `ic_moon.svg` | 🌙 | 月牙 |
| `ic_menu.svg` | ☰ | 三横线 |
| `ic_close.svg` | ✕ | X 形 |
| `ic_logout.svg` | 🚪 | 门 + 出口箭头 |

全部采用 Lucide 24×24 viewBox · `fill="none" stroke="currentColor"` · 跟现有 89 个 `ic_*.svg` 完全一致的笔画风格，可被昨天加的 `filter: invert(1)` 一并接管（自动随主题反色）。

### layout.html 改动（共 4 处）
1. `nav-right` 区：3 个按钮 → 把 emoji 替换为 `<img class="icon-md" src="/icons/ic_*.svg">`，并给图标 img 加 id（`theme-toggle-icon` / `nav-hamburger-icon`）方便 JS 后续替换 src
2. 灯箱 `.lightbox-close` 按钮：✕ → `<img src="/icons/ic_close.svg">`
3. 内联 `toggleTheme()` 函数：把 `btn.textContent = ...` 改为 `ico.src = ...`
4. 内联 hamburger toggle 逻辑：☰ ↔ ✕ 切换由 `ico.src = '/icons/ic_menu.svg' : '/icons/ic_close.svg'`

### js/theme/theme-toggle.js 改动
- `applyTheme()` 末尾：把旧的 `btn.textContent = isDark ? '☀️' : '🌙'` 改成 `ico.src = /icons/ic_sun.svg / ic_moon.svg`（与 layout.html 行为一致）

### 后续 ergonomics
- 任何后续也想换 emoji 的模板，按 `class="icon-md" src="/icons/ic_*.svg"` 三件套即可
- 如果要做填充型（实心）图标，编辑 SVG 的 `fill="currentColor"` + `stroke="none"` 即可
- icon-xl/icon-lg 这些尺寸类会从 glass_global.css 自动继承宽度

## 落地的视觉参考

`pcloud UI 设计 - 双方案对比`（720866829490888）的方案 A 直接对应这里的 `light.css`，方案 B 对应 `dark.css`。所有 token 值都是从那个画布的 swatch 一对一抄来的。
