/**
 * 登录页内联脚本（验证码渲染 + CSRF token 出口 + 主题预应用）
 *
 * ⚠️ 本文件是 `frontend/web/js/login_inline.js` 的 TypeScript 源（唯一事实源）。
 *    编译产物原地覆盖 `frontend/web/js/login_inline.js`，文件名/路径不变。
 *    改 .ts → 跑 frontend_src\build_ts.bat → 手动重启服务。
 *    逻辑与原 .js 100% 等价（token 级），仅做最小类型标注。
 *
 * 迁移注意（本文件是「顶层 var/function」型，不是 IIFE）：
 *  - `var _captchaSiteKey` / `var _captchaId` / `var _csrfToken` 是**顶层声明**，
 *    在 `module:"none"` 的共享 script 作用域下天然成为全局标识符。
 *  - `function _onCaptchaReady` 是 recaptcha 的 `onload` 回调（login.html:166
 *    `...&onload=_onCaptchaReady`），`function getCsrfToken` 是页面内联脚本的出口
 *    （login.html:292 读取 `_csrfToken`），二者都**必须保持顶层 function 形态**。
 *  - 这些符号亦被 login.html 的**内联 `<script>`** 跨作用域读写，故须在
 *    globals.d.ts 中以 `Window.X` 形态登记（`var X` 形态由本文件自身声明提供，
 *    若 globals.d.ts 再写 `var X` 会触发 TS2300 重复声明 —— 见 globals.d.ts 注记）。
 *  - 保留原样：`grecaptcha.render('login-captcha', {...})` 的 sitekey/theme 字面量、
 *    `localStorage.getItem('theme') === 'light'` 判断、`classList.replace('theme-dark',
 *    'theme-light')` 均不得改写（token 级等价要求）。
 *  - `grecaptcha` 未在本项目内定义，由 recaptcha 的 `api.js` 运行期注入，故在
 *    globals.d.ts 中登记为可选全局。
 */

var _captchaSiteKey = null;
var _captchaId = null;
var _csrfToken = '';
function _onCaptchaReady() {
    if (_captchaSiteKey) {
        _captchaId = grecaptcha.render('login-captcha', {
            sitekey: _captchaSiteKey,
            theme: 'dark'
        });
    }
}
function getCsrfToken() {
    return _csrfToken;
}
// 提前应用主题，避免闪烁
(function () {
    var saved = localStorage.getItem('theme');
    if (saved === 'light') {
        document.documentElement.classList.replace('theme-dark', 'theme-light');
    }
})();
