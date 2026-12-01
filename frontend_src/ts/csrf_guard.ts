/**
 * csrf_guard.js - 全域 CSRF 注入（必须在所有业务脚本之前加载）
 * 职责：为所有 fetch/XHR 写请求（POST/PUT/PATCH/DELETE）自动附加 X-CSRF-Token
 * token 来源：meta[name=csrf-token]（服务端渲染）→ 缺失时惰性 GET /api/auth/csrf_token
 * 注意：sendBeacon 无法携带 header，对应端点由服务端 CSRF_EXEMPT_PATHS 豁免
 *
 * ⚠️ 本文件是 `frontend/web/js/csrf_guard.js` 的 TypeScript 源（唯一事实源）。
 *    编译产物原地覆盖 `frontend/web/js/csrf_guard.js`，文件名/路径不变。
 *    逻辑与原 .js 100% 等价，仅做最小类型标注。
 *
 * ⚠️ 出口契约（globals.d.ts 已登记）：
 *    window._csrfHeaders()     → Record<string,string>（**函数**，非对象）
 *    window._ensureCsrfToken() → Promise<string>
 *    二者被 ai_proofread.js / hotword_manage.js / knowledge_base.js /
 *    mtxt_audio_fx.js / mtxt_reader_settings.js / mtxt/stream_sentence.js 依赖。
 */
(function () {
    'use strict';

    var _token = '';
    var _fetching: Promise<string> | null = null;

    try {
        var meta = document.querySelector('meta[name="csrf-token"]') as HTMLMetaElement | null;
        if (meta && meta.content) _token = meta.content;
    } catch (e) {}

    function ensureToken(): Promise<string> {
        if (_token) return Promise.resolve(_token);
        if (!_fetching) {
            _fetching = fetch('/api/auth/csrf_token')
                .then(function (r) { return r.json(); })
                .then(function (d) {
                    _token = (d && d.csrf_token) || '';
                    return _token;
                })
                .catch(function () {
                    _fetching = null;
                    return '';
                });
        }
        return _fetching;
    }

    function needsCsrf(method?: string): boolean {
        return !!method && !/^(GET|HEAD|OPTIONS)$/i.test(method);
    }

    function isTokenUrl(url: any): boolean {
        return typeof url === 'string' && url.indexOf('/api/auth/csrf_token') !== -1;
    }

    // 仅对「同源」写请求注入 X-CSRF-Token：
    // 跨源请求（如 WebRTC 信令 http://host:8090/offer）不属于本服务 CSRF 保护范围
    // （信令服务不读 cookie、靠 body token 鉴权）。若把自定义头 X-CSRF-Token 加到
    // 跨源请求上会触发 CORS 预检，而 8090 的 Allow-Headers 只有 Content-Type →
    // 浏览器拦截实际 POST → WebRTC 建连失败静默回退 raw。跨源一律不注入。
    function isSameOriginUrl(url: any): boolean {
        if (typeof url !== 'string' || !url) return false;
        // 以 / 开头的相对路径 → 同源
        if (url.charAt(0) === '/') return true;
        try {
            return new URL(url, window.location.href).origin === window.location.origin;
        } catch (e) {
            return false;
        }
    }

    // ---- fetch 补丁 ----
    if (typeof window.fetch === 'function') {
        var _origFetch = window.fetch;
        window.fetch = function (input: RequestInfo | URL, init?: RequestInit): Promise<Response> {
            var method = '';
            var url = '';
            if (typeof Request === 'function' && input instanceof Request) {
                method = (init && init.method) || input.method || '';
                url = input.url || '';
            } else {
                method = (init && init.method) || '';
                url = typeof input === 'string' ? input : String(input || '');
            }
            if (!needsCsrf(method) || isTokenUrl(url) || !isSameOriginUrl(url)) {
                return _origFetch.apply(this as any, arguments as any);
            }
            return ensureToken().then(function (tk) {
                if (tk) {
                    init = init || {};
                    try {
                        var headers = new Headers(init.headers || (input && (input as Request).headers) || {});
                        if (!headers.has('X-CSRF-Token')) headers.set('X-CSRF-Token', tk);
                        init.headers = headers;
                    } catch (e) {
                        init.headers = (init.headers && typeof init.headers === 'object')
                            ? init.headers : {};
                        (init.headers as Record<string, string>)['X-CSRF-Token'] = tk;
                    }
                }
                return _origFetch.call(this as any, input as any, init);
            });
        } as typeof window.fetch;
    }

    // ---- XHR 补丁（覆盖 $.ajax / 手写 XHR 上传等） ----
    if (typeof XMLHttpRequest === 'function') {
        var _origOpen = XMLHttpRequest.prototype.open;
        XMLHttpRequest.prototype.open = function (method: string, url: string | URL) {
            (this as any).__csrfMethod = method;
            (this as any).__csrfUrl = url;
            return _origOpen.apply(this as any, arguments as any);
        } as typeof XMLHttpRequest.prototype.open;
        var _origSend = XMLHttpRequest.prototype.send;
        XMLHttpRequest.prototype.send = function () {
            var self: any = this;
            var args: any = arguments;
            if (needsCsrf(self.__csrfMethod) && !isTokenUrl(self.__csrfUrl) && isSameOriginUrl(self.__csrfUrl)) {
                ensureToken().then(function (tk) {
                    if (tk) {
                        try { self.setRequestHeader('X-CSRF-Token', tk); } catch (e) {}
                    }
                    _origSend.apply(self, args);
                });
                return;
            }
            return _origSend.apply(this as any, args);
        } as typeof XMLHttpRequest.prototype.send;
    }

    // 供依赖 window._csrfHeaders 的既有脚本（hotword_manage/ai_proofread 等）兜底
    if (typeof (window as any)._csrfHeaders !== 'function') {
        (window as any)._csrfHeaders = function () {
            return _token ? { 'X-CSRF-Token': _token } : {};
        };
    }
    (window as any)._ensureCsrfToken = ensureToken;
})();
