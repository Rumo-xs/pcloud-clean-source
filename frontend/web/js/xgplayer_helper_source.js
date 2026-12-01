/**
 * xgplayer_helper_source.js — 外部影视源播放页的数据层（复刻自 xgplayer_helper.js）
 *
 * 版本：20260918-source-1    对账基准：x gplayer_helper.js（宿主原件不动）
 *
 * 为什么要有这一份：宿主播放器界面（player_source/xg.js，2039 行）**逐字节复刻未改**，
 * 它对数据层的全部依赖就是 `XgPlayerHelper` 这个全局对象上的 19 个方法
 * （initPlayer / getPlayer / destroyPlayer / getProgress / reportProgress / loadBookmarks /
 *  createBookmark / updateBookmark / deleteBookmark / seekToBookmark / setBookmarkRenderer /
 *  checkFavorite / toggleFavorite / getToken / getQuality / switchQuality / isWebRTC /
 *  showError / getCurrentVideoPath）。所以**换掉这一个对象**就能把整套 UI 搬到外部源上，
 * 不必碰宿主任何文件，也不必重新适配浏览器（xgplayer 自己负责）。
 *
 * 与宿主的差异（只有两处，其余行为一律对齐）：
 *   ① **取流**：宿主 `initPlayer` 走 `/api/video/hls_play`（本地文件 + WebRTC/raw），
 *      这里改成 `POST /api/source/resolve` 拿宿主机签发的**同源**播放地址
 *      （远端 URL 与 headers 封装在 HMAC 令牌里，不出网）。
 *   ② **数据归属**：书签/进度/收藏一律落 `/api/source/*`（表带 `owner='external:<plugin>'`），
 *      **绝不写** `video_bookmarks` / `user_progress` / `unified_files`（那些是本地媒体的表）。
 *
 * HLS 通道：宿主已于 2026-08-30 停用 HLS（`showHlsPlayer` 整体注释），本页是**全站唯一**
 * 放开 HLS 的地方 —— 外部源多为 HLS，而自建播放内核等于重新适配各浏览器。实现见
 * `showHlsPlayer()`，插件全局名是 `window.HlsPlayer`（**不是** HlsPlugin）。
 */
(function (window) {
    'use strict';

    var SOURCE_HELPER_VERSION = '20260918-source-1';
    var API = '/api/source';

    // 与宿主同款：吞掉 play() 的 AbortError / NotAllowedError，避免 xgplayer-hls
    // 在快速定位时先 play() 再 pause() 产生的未捕获拒绝刷控制台
    var _origPlay = HTMLMediaElement.prototype.play;
    HTMLMediaElement.prototype.play = function () {
        var p = _origPlay.call(this);
        if (p && typeof p.catch === 'function') {
            p.catch(function (err) {
                if (err && (err.name === 'AbortError' || err.name === 'NotAllowedError'
                    || err.name === 'NotSupportedError')) return;
                console.warn('[SourceXg] play() rejected:', (err && err.name) || err);
            });
        }
        return p;
    };

    var XgHelper = {};
    var EVT = {
        LOADED_DATA: 'loadeddata', TIME_UPDATE: 'timeupdate', ENDED: 'ended',
        ERROR: 'error', PLAY: 'play', PAUSE: 'pause', CAN_PLAY: 'canplay'
    };

    // ===== 状态 =====
    var _player = null;
    var _ref = '';                 // 当前 src:// 引用（形如 src://<插件id>/<item>#<vid>）
    var _pluginId = '';
    var _itemId = '';
    var _vid = '';
    var _title = '';
    var _playable = null;          // resolve 返回的 primary
    var _bookmarkMarkers = [];
    var _bookmarkRenderer = null;
    var _availableQualities = [];
    var _progressTimer = null;
    var _csrf = '';

    // ===== 基础工具 =====
    function parseRef(ref) {
        var text = String(ref || '').trim();
        var vid = '';
        if (text.indexOf('#') >= 0) { var cut = text.split('#'); text = cut[0]; vid = cut[1] || ''; }
        if (text.indexOf('://') >= 0) text = text.split('://')[1];
        var slash = text.indexOf('/');
        if (slash < 0) return { pluginId: '', itemId: text, vid: vid };
        return { pluginId: text.slice(0, slash), itemId: text.slice(slash + 1), vid: vid };
    }

    /** 取引用：显式传入的 src:// 优先（xg.js 会在 initPlayer 之前就调 getProgress(path)）。 */
    function refOf(arg) {
        var a = arg && String(arg);
        return (a && a.indexOf('src://') === 0) ? a : _ref;
    }

    function encRef(arg) { return encodeURIComponent(refOf(arg)); }

    function ensureCsrf() {
        if (_csrf) return Promise.resolve(_csrf);
        var m = document.querySelector('meta[name="csrf-token"]');
        if (m && m.content) { _csrf = m.content; return Promise.resolve(_csrf); }
        return fetch('/api/auth/csrf_token').then(function (r) { return r.json(); })
            .then(function (d) { _csrf = (d && d.csrf_token) || ''; return _csrf; })
            .catch(function () { return ''; });
    }

    function postJSON(url, body, method) {
        return ensureCsrf().then(function (t) {
            return fetch(url, {
                method: method || 'POST',
                headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': t },
                body: body === undefined ? undefined : JSON.stringify(body)
            }).then(function (r) {
                return r.json().catch(function () { return {}; }).then(function (d) {
                    if (!r.ok) throw new Error((d && d.error) || ('HTTP ' + r.status));
                    return d;
                });
            });
        });
    }

    function getJSON(url) {
        return fetch(url).then(function (r) {
            return r.json().catch(function () { return {}; }).then(function (d) {
                if (!r.ok) throw new Error((d && d.error) || ('HTTP ' + r.status));
                return d;
            });
        });
    }

    // ===== 播放器创建（配置逐字对齐宿主 _createPlayer）=====
    XgHelper._createPlayer = function (domId, config, options) {
        options = options || {};
        var playerConfig = {
            id: domId,
            url: config.url,
            width: '100%',
            height: '100%',
            autoplay: options.autoplay !== false,
            playbackRate: [0.5, 0.75, 1, 1.25, 1.5, 2],
            fullscreen: { useCssFullscreen: false },
            poster: options.poster || '',
            startTime: config.startTime || 0,
            lang: 'zh-cn',
            ignores: (options.ignores || []).slice(),
            closeVideoClick: options.closeVideoClick || false,
            closeVideoDblclick: options.closeVideoDblclick || false
        };
        // HLS：这是与宿主唯一的通道差异。xgplayer-hls 的全局名是 HlsPlayer
        if (config.type === 'hls') {
            if (typeof window.HlsPlayer === 'undefined') {
                console.error('[SourceXg] xgplayer-hls 未加载，HLS 无法播放');
                XgHelper.showError(domId, '播放组件缺失（xgplayer-hls 未加载）');
                return null;
            }
            playerConfig.plugins = [window.HlsPlayer];
            playerConfig.isLive = false;
            // 与 cili_inline.js 同款：hls 选项顶层放 hls.js 缓冲配置
            playerConfig.hls = {
                maxBufferLength: 30,
                maxMaxBufferLength: 60
            };
            // 🔴 AES-128 分片解密：xgplayer-hls 默认走 WebCrypto，而 `crypto.subtle`
            // 只在**安全上下文**（https / localhost）才有 —— 局域网明文 http://192.168.x.x:5000
            // 下它是 undefined，会抛 "crypto is not defined"，整条 HLS 链路直接断开。
            // 扩展点：`_decryptData()` **优先**调 config.decryptor —— 由插件通过
            // `source_decryptor` 槽位注入（window.SourceAes），主程序不内置解密实现。
            // ⚠ 关键：翻过 xgplayer-hls 源码确认 —— 引擎只在
            //    `Object.assign({}, default, playerConfig.hls, {media})` 里读 `r.decryptor`，
            //    全文件**没有任何 `config.config` 引用**，即插件把 `playerConfig.hls` **整体**
            //    当引擎 config。所以 decryptor **必须写在 `playerConfig.hls` 顶层**；
            //    上一版写成 `playerConfig.hls.config.decryptor` 等于塞进了一个普通嵌套对象，
            //    `t.config.decryptor` 始终是 undefined → 解密器不生效 → 回退 subtle → 报错。
            //    为兼容不同打包版本，底层 `.config` 子层也镜像一份。
            if (window.SourceAes && window.SourceAes.decryptor) {
                playerConfig.hls.decryptor = window.SourceAes.decryptor;
                playerConfig.hls.config = {
                    maxBufferLength: 30, maxMaxBufferLength: 60,
                    decryptor: window.SourceAes.decryptor
                };
                console.info('[SourceXg] 已注入纯 JS AES-128 解密器 v' + window.SourceAes.version);
            } else {
                // 没有解密器时若上游是 AES 加密片，播放会失败；提前喊出来而不是等它静默报错
                playerConfig.hls.config = { maxBufferLength: 30, maxMaxBufferLength: 60 };
                console.warn('[SourceXg] 未加载分片解密适配：若该源分片为 AES-128 加密将无法播放');
            }
        }
        if (options.rateControl === false) {
            delete playerConfig.playbackRate;
            playerConfig.ignores = playerConfig.ignores.concat(['playbackRate']);
        }
        _player = new window.Player(playerConfig);
        XgHelper._bindCommonEvents(_player, options);
        return _player;
    };

    XgHelper._bindCommonEvents = function (player, options) {
        player.on(EVT.LOADED_DATA, function () {
            if (options.startTime && options.startTime > 0) {
                try { player.currentTime = options.startTime; } catch (e) {}
            }
        });
        if (options.enableHistory !== false) XgHelper.startProgressReport();
        player.on(EVT.ENDED, function () {
            XgHelper.reportProgress(true);
            XgHelper.stopProgressReport();
            if (options.onEnded) options.onEnded();
        });
        player.on(EVT.PAUSE, function () { XgHelper.reportProgress(false); });
        player.on('seeked', function () { XgHelper.reportProgress(false); });
        player.on(EVT.TIME_UPDATE, function () {
            XgHelper._updateBookmarkMarkers(player.currentTime, player.duration);
        });
        window.addEventListener('beforeunload', function () { XgHelper.reportProgress(true); });
    };

    // ===== 取流（与宿主的唯一实质差异）=====
    XgHelper.initPlayer = async function (domId, videoPath, options) {
        options = options || {};
        _ref = String(videoPath || '').trim();
        var parts = parseRef(_ref);
        _pluginId = parts.pluginId; _itemId = parts.itemId; _vid = parts.vid;
        _title = options.videoName || _itemId;

        if (!_pluginId || !_itemId) {
            XgHelper.showError(domId, '缺少外部源寻址参数（u=src://plugin/item#vid）');
            return null;
        }
        if (!window.Player) {
            XgHelper.showError(domId, '播放器库加载失败，请刷新页面');
            return null;
        }

        try {
            var d = await postJSON(API + '/resolve', { u: _ref });
            _playable = (d && d.primary) || null;
            if (!_playable || !_playable.play_url) {
                XgHelper.showError(domId, '该源未返回可播放的片源');
                return null;
            }
            XgHelper.destroyPlayer();
            // 标题/片名用源站详情覆盖（xg.js 只能从 URL 末段取值）
            XgHelper._applySourceTitle();
            var startTime = options.startTime || 0;
            if (startTime <= 0) {
                var resumed = await XgHelper.getProgress(_ref).catch(function () { return 0; });
                if (resumed > 0) startTime = resumed;
            }
            var opts = Object.assign({}, options, { startTime: startTime });
            var container = (_playable.container || 'other').toLowerCase();
            if (container === 'hls') return XgHelper.showHlsPlayer(domId, _playable.play_url, opts);
            if (container === 'dash') {
                XgHelper.showError(domId, '该源为 DASH 流，当前播放页暂未启用 DASH 通道');
                return null;
            }
            return XgHelper.showRawPlayer(domId, _playable.play_url, opts);
        } catch (e) {
            XgHelper.showError(domId, '取播放地址失败：' + ((e && e.message) || e));
            return null;
        }
    };

    XgHelper._applySourceTitle = function () {
        getJSON(API + '/detail?u=' + encodeURIComponent(_ref)).then(function (d) {
            var det = d && d.detail;
            if (!det) return;
            _title = det.title || _title;
            try { localStorage.setItem('source_player_title:' + _ref, _title); } catch (e) {}
            var a = document.getElementById('player-name');
            var b = document.getElementById('video-title');
            if (a) a.textContent = _title;
            if (b) b.textContent = _title;
            document.title = _title + ' · 外部影视源';
        }).catch(function () {});
        // 首屏先用缓存标题顶上，避免闪烁成 item id
        try {
            var cached = localStorage.getItem('source_player_title:' + _ref);
            if (cached) {
                var pn = document.getElementById('player-name');
                var vt = document.getElementById('video-title');
                if (pn) pn.textContent = cached;
                if (vt) vt.textContent = cached;
            }
        } catch (e) {}
    };

    /** 原文件/同源代理直出（复刻宿主 showRawPlayer，错误提示改为源站口径） */
    XgHelper.showRawPlayer = async function (domId, url, options) {
        var player = XgHelper._createPlayer(domId, {
            url: url, type: 'mp4', startTime: (options && options.startTime) || 0
        }, options || {});
        if (player) {
            player.on(EVT.ERROR, function (err) {
                console.warn('[SourceXg] 直出播放失败:', err);
                XgHelper.showError(domId, '该片源的编码/封装当前浏览器无法直接解码，请换源或改用支持该封装的方式播放');
            });
        }
        return player;
    };

    /**
     * HLS 通道 —— 宿主已停用、本页唯一启用。
     * 播放地址由宿主签发，指的是 `/api/source/play?token=…`（同源）；
     * 播放列表里的分片与 AES-128 密钥也都被宿主改写成了同源子引用，
     * 因此 xgplayer-hls 拿到的就是一个"普通的同源 m3u8"，跨域与防盗链都在宿主侧解决。
     */
    XgHelper.showHlsPlayer = async function (domId, url, options) {
        // 前置判据：把"哪一层缺"分开报，避免又出现"一句模糊文案，只能靠用户复述"
        if (typeof window.Hls === 'undefined') {
            XgHelper.showError(domId, '播放组件缺失：lib/hls.min.js 未加载');
            return null;
        }
        var player = XgHelper._createPlayer(domId, {
            url: url, type: 'hls', startTime: (options && options.startTime) || 0
        }, options || {});
        if (player) {
            player.on(EVT.ERROR, function (err) {
                console.error('[SourceXg] HLS 播放失败:', err);
                // 把真实原因带出来（原先前端只能靠猜，排查全靠用户复述）
                var d = shortErr(err);
                XgHelper.showError(domId, 'HLS 播放失败' + (d ? '（' + d + '）' : '')
                    + '：可点「重新取流」重试');
            });
        }
        return player;
    };

    XgHelper.getCurrentVideoPath = function () { return _ref || ''; };

    /** 把播放器错误压成一句可读的原因，便于用户直接复述给开发者 */
    function shortErr(err) {
        if (!err) return '';
        var d = err.details || err.errorType || err.msg || err.message || err.reason || '';
        if (typeof d === 'object') { try { d = JSON.stringify(d); } catch (e) { d = ''; } }
        d = String(d || '');
        return d.length > 60 ? d.slice(0, 60) + '…' : d;
    }

    // ===== 进度（→ /api/source/progress，带 owner 归属）=====
    XgHelper.getProgress = async function (videoPath) {
        try {
            var d = await getJSON(API + '/progress?u=' + encRef(videoPath));
            var p = d && d.progress;
            if (!p || !p.continue_watch) return 0;
            return p.position || 0;
        } catch (e) { return 0; }
    };

    XgHelper.reportProgress = function (useBeacon) {
        if (!_player || !_ref) return;
        var currentTime = _player.currentTime || 0;
        var duration = _player.duration || 0;
        if (!duration || !isFinite(duration)) return;
        var payload = { u: _ref, position: currentTime, duration: duration, title: _title };
        try {
            if (useBeacon && navigator.sendBeacon) return;   // 见下：beacon 带不了 CSRF，改用 keepalive fetch
            ensureCsrf().then(function (t) {
                return fetch(API + '/progress', {
                    method: 'POST', keepalive: !!useBeacon,
                    headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': t },
                    body: JSON.stringify(payload)
                });
            }).catch(function () {});
        } catch (e) {}
    };

    XgHelper.startProgressReport = function () {
        XgHelper.stopProgressReport();
        _progressTimer = setInterval(function () { XgHelper.reportProgress(false); }, 15000);
    };
    XgHelper.stopProgressReport = function () {
        if (_progressTimer) { clearInterval(_progressTimer); _progressTimer = null; }
    };

    // ===== 书签（→ /api/source/bookmarks）=====
    XgHelper.loadBookmarks = async function (videoPath) {
        try {
            var d = await getJSON(API + '/bookmarks?u=' + encRef(videoPath));
            _bookmarkMarkers = (d && d.bookmarks) || [];
            return _bookmarkMarkers;
        } catch (e) {
            console.error('[SourceXg] 加载书签失败:', e);
            return [];
        }
    };

    XgHelper.createBookmark = async function (videoPath, time, title, end) {
        try {
            var body = { u: refOf(videoPath), time: time, title: title };
            if (end != null && end > time) body.end = end;
            var d = await postJSON(API + '/bookmarks', body);
            if (d && d.success !== false) {
                await XgHelper.loadBookmarks();
                return { success: true, bookmark: d.bookmark };
            }
            return { success: false, error: (d && d.error) || '创建失败' };
        } catch (e) { return { success: false, error: e.message }; }
    };

    XgHelper.updateBookmark = async function (bookmarkId, videoPath, fields) {
        // 本域书签是 (item, vid, time) 唯一键的 upsert：改标题 = 用原时间重发一次
        var hit = (_bookmarkMarkers || []).filter(function (b) { return b.id === bookmarkId; })[0];
        if (!hit) return { success: false, error: '书签不存在' };
        try {
            var body = {
                u: refOf(videoPath), time: hit.time, end: hit.end_time || 0,
                title: (fields && fields.title != null) ? fields.title : hit.title,
                kind: (fields && fields.kind) || hit.kind
            };
            var d = await postJSON(API + '/bookmarks', body);
            await XgHelper.loadBookmarks();
            return { success: !!(d && d.success !== false) };
        } catch (e) { return { success: false, error: e.message }; }
    };

    XgHelper.deleteBookmark = async function (bookmarkId, videoPath) {
        try {
            var d = await postJSON(API + '/bookmarks/' + encodeURIComponent(bookmarkId),
                undefined, 'DELETE');
            await XgHelper.loadBookmarks();
            return { success: !!(d && d.success !== false) };
        } catch (e) { return { success: false, error: e.message }; }
    };

    XgHelper.seekToBookmark = function (time) {
        if (_player && time != null) {
            try { _player.currentTime = time; } catch (e) {}
        }
    };

    XgHelper.setBookmarkRenderer = function (callback) { _bookmarkRenderer = callback; };

    XgHelper._updateBookmarkMarkers = function (currentTime, duration) {
        if (!_bookmarkRenderer) return;
        try { _bookmarkRenderer(_bookmarkMarkers, currentTime, duration); } catch (e) {}
    };

    // ===== 收藏（→ /api/source/library，同样带 owner 归属）=====
    XgHelper.checkFavorite = async function (videoPath) {
        try {
            var pid = parseRef(refOf(videoPath)).pluginId || _pluginId;
            var d = await getJSON(API + '/library?plugin_id=' + encodeURIComponent(pid));
            var hit = ((d && d.items) || []).filter(function (i) { return i.id === _itemId; });
            return { favorited: hit.length > 0 };
        } catch (e) { return { favorited: false }; }
    };

    XgHelper.toggleFavorite = async function () {
        try {
            var cur = await XgHelper.checkFavorite();
            var d = cur.favorited
                ? await postJSON(API + '/library/remove', { plugin_id: _pluginId, item_id: _itemId })
                : await postJSON(API + '/library', {
                    plugin_id: _pluginId, item: { id: _itemId, title: _title, type: 'other' }
                });
            return { success: !!(d && d.success !== false), favorited: !cur.favorited };
        } catch (e) { return { success: false, error: e.message }; }
    };

    // ===== 画质 / 令牌（外部源是单一同源流，这里一律返回中性值）=====
    XgHelper.getToken = function () { return null; };
    XgHelper.isWebRTC = function () { return false; };
    XgHelper.getQuality = function () {
        return (_playable && _playable.quality && _playable.quality.label) || '原画';
    };
    XgHelper.switchQuality = async function () {
        // 单一同源流没有档位可切：返回 false 让菜单不做无意义的请求
        return false;
    };
    XgHelper.getAvailableQualities = function () { return _availableQualities; };

    // ===== 生命周期 / 错误 =====
    XgHelper.getPlayer = function () { return _player; };

    XgHelper.destroyPlayer = function () {
        XgHelper.stopProgressReport();
        if (_player) {
            try { if (typeof _player.destroy === 'function') _player.destroy(); } catch (e) {}
            _player = null;
        }
    };

    XgHelper.showError = function (domId, message) {
        var box = document.getElementById(domId);
        if (box) {
            box.innerHTML = '<div style="display:flex;align-items:center;justify-content:center;'
                + 'height:100%;color:#bbb;font-size:14px;text-align:center;padding:24px;'
                + 'line-height:1.8;">' + String(message || '播放失败') + '</div>';
        }
        console.warn('[SourceXg] ' + message);
    };

    XgHelper.showUnsupportedCodecDialog = function (domId, codec) {
        XgHelper.showError(domId, '该片源的编码（' + (codec || '未知') + '）浏览器无法解码');
    };

    // 版本标识（与模板里的 window.__SOURCE_PLAYER__ 对账）
    XgHelper.SOURCE_HELPER_VERSION = SOURCE_HELPER_VERSION;
    window.__SOURCE_HELPER__ = { version: SOURCE_HELPER_VERSION, api: API };

    window.XgPlayerHelper = XgHelper;
})(window);
