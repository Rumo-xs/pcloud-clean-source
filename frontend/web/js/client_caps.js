/**
 * client_caps.ts — `frontend/web/js/client_caps.js` 的 TypeScript 源（唯一事实源）。
 *
 * 编译产物原地覆盖 `frontend/web/js/client_caps.js`，文件名/路径不变。
 * 改 .ts → 跑 `frontend_src\build_ts.bat` → 手动 `python manage.py restart`。
 *
 * 迁移策略（token 级等价优先）：
 *  - 源码是 IIFE，出口 `window.ClientCaps`（挂到 window，非顶层标识符）。
 *    故本文件**不产生**任何顶层 `var`/`function` 标识符 →
 *    `globals.d.ts` 只需保留既有的 `var ClientCaps: any`（裸标识符形态），
 *    **不补** `Window.ClientCaps`（原文件未以 `window.ClientCaps` 显式类型化访问；
 *    产物字节与 baseline 一致，故本批不动 globals.d.ts）。
 *  - 零跨文件读依赖（纯浏览器 API 调用）。
 *  - 最小类型标注：只给字面量数组/对象加 `any`/内联类型，不改任何表达式结构，
 *    避免 tsc 推导出与 baseline 不同的 token 流。
 */
(function (window) {
    'use strict';
    if (window.ClientCaps)
        return;
    var KEY = 'pcloud_client_caps';
    var TTL = 7 * 24 * 3600 * 1000; // 7 天
    var _cached = null; // 同步可用（来自 localStorage）
    var _probing = null; // 进行中的探测 Promise
    function _decodingInfo(cfg, w, h, fps, br) {
        return navigator.mediaCapabilities.decodingInfo({
            type: 'file',
            video: { contentType: cfg, width: w, height: h, bitrate: br, framerate: fps }
        });
    }
    function _probe() {
        // 每编码用代表性配置探测（1080p）；supported && smooth 才算"能播"
        var tasks = [
            ['h264', 'video/mp4; codecs="avc1.640028"', 1920, 1080, 30, 8000000],
            ['hevc8', 'video/mp4; codecs="hvc1.1.6.L93.B0"', 1920, 1080, 30, 10000000],
            ['hevc10', 'video/mp4; codecs="hvc1.2.4.L153.B0"', 1920, 1080, 30, 10000000],
            ['av1', 'video/mp4; codecs="av01.0.08M.08"', 1920, 1080, 30, 8000000],
            ['vp9', 'video/webm; codecs="vp09.00.10.08"', 1920, 1080, 30, 8000000],
            ['mpeg4', 'video/mp4; codecs="mp4v.20.8"', 640, 480, 30, 2000000]
        ];
        return Promise.all(tasks.map(function (t) {
            return _decodingInfo(t[1], t[2], t[3], t[4], t[5])
                .then(function (r) { return [t[0], !!(r.supported && r.smooth)]; })
                .catch(function () { return [t[0], false]; });
        })).then(function (rs) {
            var codecs = {};
            rs.forEach(function (r) { codecs[r[0]] = r[1]; });
            // 容器：原生 <video> 直连口径（mkv/avi 浏览器原生不认，remux 档上线前恒 false）
            var containers = { mp4: true, m4v: true, webm: true,
                mkv: false, avi: false, mov: false, ts: false };
            return { v: 1, codecs: codecs, containers: containers,
                ua: navigator.userAgent.slice(0, 80), ts: Date.now() };
        });
    }
    function _uaKey() {
        return String(navigator.userAgent.length) + ':' +
            (navigator.userAgent.match(/(Edg|Chrome|Firefox|Safari)\/[\d]+/) || [''])[0];
    }
    function _load() {
        try {
            var raw = localStorage.getItem(KEY);
            if (!raw)
                return null;
            var caps = JSON.parse(raw);
            if (!caps || caps.v !== 1)
                return null;
            if (Date.now() - caps.ts > TTL)
                return null;
            if (caps.uk !== _uaKey())
                return null; // 浏览器升级/更换即重探
            return caps;
        }
        catch (e) {
            return null;
        }
    }
    function _save(caps) {
        try {
            caps.uk = _uaKey();
            localStorage.setItem(KEY, JSON.stringify(caps));
        }
        catch (e) { }
    }
    /** 异步探测（带缓存）。超时保护：1.5s 内未完成返回 null（调用方走兜底决策） */
    function ensure(timeoutMs) {
        if (_cached)
            return Promise.resolve(_cached);
        if (_probing)
            return _probing;
        _probing = _probe().then(function (caps) {
            _cached = caps;
            _save(caps);
            _probing = null;
            return caps;
        }).catch(function () { _probing = null; return null; });
        var to = Math.max(300, timeoutMs || 1500);
        return Promise.race([_probing, new Promise(function (r) { setTimeout(function () { r(null); }, to); })]);
    }
    /** 同步取缓存（可能为 null；首次访问页面时后台 ensure 已开始填充） */
    function get() {
        if (_cached)
            return _cached;
        _cached = _load();
        if (_cached)
            ensure(); // 后台刷新（UA 过期时重探）
        return _cached;
    }
    /** 丢弃缓存强制重探（调试用） */
    function reset() {
        _cached = null;
        _probing = null;
        try {
            localStorage.removeItem(KEY);
        }
        catch (e) { }
        ensure();
    }
    window.ClientCaps = { ensure: ensure, get: get, reset: reset,
        probe: _probe, VERSION: '1.0' };
})(window);
// 脚本加载即后台探测（首次访问在用户点播放前通常已完成）
if (typeof navigator !== 'undefined' && navigator.mediaCapabilities) {
    try {
        window.ClientCaps.ensure();
    }
    catch (e) { }
}
