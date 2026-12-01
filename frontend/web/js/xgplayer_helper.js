/**
 * xgplayer 播放器辅助模块
 * 提供统一的播放器初始化、流分流、书签、进度记忆、字幕、错误降级等功能
 * 供 player_xg / player_pc_xg / player_mobile_xg / player_swipe_xg 共用
 */
(function (window) {
    'use strict';

    // 兜底：拦截 HTMLMediaElement.play() 的 AbortError 未捕获拒绝。
    // xgplayer-hls 在快速定位/缓冲时可能先 play() 再立刻 pause()，导致 play() 的 promise
    // 以 AbortError 拒绝并冒泡为 "Uncaught (in promise) AbortError"。这里统一吞掉该错误（不影响播放）。
    const _origPlay = HTMLMediaElement.prototype.play;
    HTMLMediaElement.prototype.play = function () {
        const p = _origPlay.call(this);
        if (p && typeof p.catch === 'function') {
            p.catch(function (err) {
                if (err && err.name === 'AbortError') return; // 播放被中断，忽略
                if (err && err.name === 'NotAllowedError') return; // 自动播放被浏览器策略拦截，忽略
                if (err && err.name === 'NotSupportedError') return; // WebRTC 建连期空 src 触发，忽略
                console.warn('[XgPlayer] play() rejected:', (err && err.name) || err);
            });
        }
        return p;
    };

    const XgHelper = {};

    // ===== 事件名称兼容层 =====
    // xgplayer 不同版本的事件常量可能不同，统一使用字符串名称
    const EVT = {
        LOADED_DATA: 'loadeddata',
        TIME_UPDATE: 'timeupdate',
        ENDED: 'ended',
        ERROR: 'error',
        PLAY: 'play',
        PAUSE: 'pause',
        CAN_PLAY: 'canplay'
    };

    // ===== 状态管理 =====
    let _player = null;
    let _currentVideoPath = '';
    let _currentVideoName = '';
    let _mpegtsInstance = null;  // mpegts.js 实例（HLS 停用后仅保留销毁兜底）
    let _transcodeTried = false;
    let _progressTimer = null;
    let _bookmarkMarkers = [];
    let _availableQualities = [];
    let _pollingTimer = null;
    let _currentToken = null;  // HLS 流媒体 token，供画质菜单查询状态使用
    let _currentQuality = '';  // 当前实际使用的 HLS 档位（供画质菜单高亮）
    let _webrtcActive = false; // 当前是否为 WebRTC 帧级直推播放
    let _webrtcSeekHooked = false;
    // 已计过播放次数的视频路径（避免同一次播放重复计数；切到别的视频会重新计）
    let _playCountedPath = '';
    // 播放位置快照：会话销毁前拍下，供"最后一次进度上报"与"切后台回来续播"使用
    let _lastKnown = { position: 0, duration: 0, at: 0, playing: false };
    let _interruptedAt = 0;    // 因页面隐藏/卸载被强制静音的时间戳（0 = 未中断）

    // ===== 常量 =====
    const PREFERENCE_QUALITIES = ['原画', '4K', '1080p', '高清', '标清'];
    // WebRTC 档位 → 后端播放参数映射（maxWidth=目标宽度 0 不缩放 / bitrate bps）
    // ⚠ 实测（2026-09-27）：「原画」不传 bitrate 时，后端用的是 default_bitrate(6Mbps)
    //   （webrtc_test.py: `params.get('bitrate') or mgr.default_bitrate`）——
    //   并非本注释早先所写的"源视频码率"。原画档的实际含义 = 不缩放 + 6Mbps/30fps。
    const WEBRTC_QUALITY_MAP = {
        '原画': { maxWidth: 0 },
        '4K': { maxWidth: 3840, bitrate: 12000000 },
        '1080p': { maxWidth: 1920, bitrate: 6000000 },
        '高清': { maxWidth: 1280, bitrate: 4000000 },
        '标清': { maxWidth: 854, bitrate: 2000000 }
    };

    // ===== 播放器初始化 =====

    /**
     * 初始化 xgplayer 播放器
     * @param {string} domId - 播放器容器 DOM ID
     * @param {string} videoPath - 视频路径
     * @param {object} options - 额外配置
     * @returns {Promise<object>} 播放器实例
     */
    XgHelper.initPlayer = async function (domId, videoPath, options) {
        options = options || {};
        _currentVideoPath = videoPath;
        _currentVideoName = options.videoName || videoPath.split('/').pop();
        _transcodeTried = false;

        // 全局播放模式：auto（默认，能力感知：客户端能原生解码就直连，不能才推流）/
        // direct（强制 raw 直出）/ webrtc（强制 WebRTC 推流优先）。HLS 已停用，'hls' 归入 auto。
        const playbackMode = (function() {
            const m = localStorage.getItem('pcloud_playback_mode');
            if (m === 'direct' || m === 'webrtc') return m;
            return 'auto';
        })();
        options._playbackMode = playbackMode;

        // 客户端解码能力探测（client_caps.js，mediaCapabilities 实测，缓存 7 天）
        // 1.5s 超时保护：探测未完成时 _caps=null，后端走黑名单兜底，不阻塞起播
        options._caps = null;
        try {
            if (window.ClientCaps) {
                options._caps = await window.ClientCaps.ensure(1500);
            }
        } catch (e) { /* 探测失败走兜底决策 */ }

        // Smedia Android App 环境：直接调起原生 VLC/IJK 播放器播放
        if (window.PcloudApp && window.PcloudApp.playVideo) {
            try {
                window.PcloudApp.playVideo(JSON.stringify({
                    videoPath: videoPath,
                    title: _currentVideoName,
                    startTime: options.startTime || 0
                }));
                // 返回特殊标记对象：调用方识别后不显示"无法加载视频"错误
                return { __nativeHandled: true, videoPath: videoPath };
            } catch (e) {
                console.error('[XgPlayer] 调起原生播放器失败:', e);
            }
        }

        // 从系列进入播放时跳过转码流程
        const urlParams = new URLSearchParams(window.location.search);
        const fromSeries = !!options.fromSeries || urlParams.get('from_series') === '1';
        options.fromSeries = fromSeries;

        if (!window.Player) {
            console.error('[XgPlayer] xgplayer 库未加载');
            XgHelper.showError(domId, '播放器库加载失败，请刷新页面');
            return null;
        }

        // 按全局播放模式分流（HLS 已停用，仅 WebRTC + raw 两种通道）：
        // webrtc -> 优先 WebRTC 帧级直推；失败回退 raw 原始文件流。
        // direct -> 跳过 WebRTC，强制返回原文件地址直出。
        // 刷视频(swipe)模式同样启用：快速切换由 destroyPlayer()+WebRTCPlayer.stop()
        // 与 WebRTCPlayer.play() 的会话隔离（isCurrent 判活）保证旧会话被安全接管，不产生建连竞态。
        if (playbackMode === 'webrtc' && !options.forceNoWebRTC &&
            window.WebRTCPlayer && WebRTCPlayer.supported()) {
            const wr = await XgHelper.tryWebRtc(domId, videoPath, options);
            if (wr) return wr;
            console.warn('[XgPlayer] WebRTC 不可用，回退 raw 原始文件流');
        }

        try {
            const hlsPlayBody = { video_path: videoPath, from_series: fromSeries };
            if (playbackMode === 'direct') hlsPlayBody.force_raw = true;
            if (options._caps) hlsPlayBody.caps = options._caps;   // 能力探测结果 → 服务端决策

            let resp = await fetch('/api/video/hls_play', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(hlsPlayBody)
            });
            // 会话竞态兜底：页面首载并发请求下偶发 401（未登录），
            // 等待 Cookie 落定后自动重试一次，避免"刷新播放界面才能播放"
            if (resp.status === 401 && !options._authRetried) {
                options._authRetried = true;
                console.warn('[XgPlayer] 播放请求未登录，等待会话落定后重试');
                await new Promise(r => setTimeout(r, 400));
                resp = await fetch('/api/video/hls_play', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify(hlsPlayBody)
                });
            }
            const data = await resp.json();

            if (data.type === 'unsupported_codec' || (data.error && data.codec)) {
                // auto 模式：客户端实测不支持直连 ⇒ 回退 WebRTC 转码推流（仅一次，防递归）
                if (playbackMode === 'auto' && !options._webrtcFallbackTried &&
                    window.WebRTCPlayer && WebRTCPlayer.supported()) {
                    options._webrtcFallbackTried = true;
                    console.warn('[XgPlayer] 客户端不支持直连(%s)，回退 WebRTC 转码推流', data.codec || '');
                    const wr = await XgHelper.tryWebRtc(domId, videoPath, options);
                    if (wr) return wr;
                    console.warn('[XgPlayer] WebRTC 也不可用，展示转码引导');
                }
                // 刷视频模式下不显示转码引导对话框，直接返回 null 让调用方自动跳过
                if (window.location.pathname === '/player/swipe' || window.location.pathname === '/player/swipe/xg') {
                    return null;
                }
                XgHelper.showUnsupportedCodecDialog(domId, data.codec || '未知', videoPath, data.transcode_url);
                return null;
            }

            if (data.error) {
                XgHelper.showError(domId, data.error);
                return null;
            }

            // 销毁旧播放器
            XgHelper.destroyPlayer();

            // 记录当前 token（raw 类型为空，直连播放时画质菜单据此禁用）
            _currentToken = data.token || null;

            // 根据类型分流（HLS 已停用：后端只可能返回 raw / unsupported_codec）
            if (data.type === 'raw') {
                // 原始文件流直连播放
                return await XgHelper.showRawPlayer(domId, data.url, options);
            } else if (data.type === 'mpegts') {
                // mpegts.js 通道已随 HLS 停用，回退 raw（浏览器可能无法原生解码）
                console.warn('[XgPlayer] mpegts 通道已停用，回退 raw');
                return await XgHelper.showRawPlayer(domId, data.url, options);
            } else if (data.type === 'go2rtc' || data.type === 'streaming' || data.type === 'hls') {
                // go2rtc/HLS 通道已停用：有原始地址则回退 raw，否则提示错误
                console.warn('[XgPlayer] ' + data.type + ' 通道已停用，回退 raw 播放');
                if (data.url) return await XgHelper.showRawPlayer(domId, data.url, options);
                XgHelper.showError(domId, 'HLS 已停用，该视频暂无法播放');
                return null;
            } else {
                XgHelper.showError(domId, '不支持的视频类型: ' + data.type);
                return null;
            }
        } catch (err) {
            console.error('[XgPlayer] 初始化失败:', err);
            XgHelper.showError(domId, '播放初始化失败: ' + err.message);
            return null;
        }
    };

    /**
     * WebRTC 帧级直推播放（优先通道；失败/不可用返回 null 由调用方回退 HLS）
     */
    XgHelper.tryWebRtc = async function (domId, videoPath, options) {
        if (!window.WebRTCPlayer || !WebRTCPlayer.supported()) return null;
        options = options || {};

        // 先轻量探测：token 申请失败（服务未启动/并发上限等）直接回退 raw；
        // 源文件损坏/不完整（422 SOURCE_INVALID）则展示后端文案并终止初始化——
        // 这类文件解码端一帧都产不出，放行进播放器只会"黑屏无提示"
        let probe = null;
        let probeStatus = 0;
        try {
            const r = await fetch('/api/video/webrtc/token', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ video_path: videoPath })
            });
            probeStatus = r.status;
            probe = await r.json();
        } catch (e) {
            return null;
        }
        if (probeStatus === 422 || (probe && probe.code === 'SOURCE_INVALID')) {
            XgHelper.showError(domId, (probe && probe.error) || '视频文件已损坏或不完整，无法解码');
            console.warn('[XgPlayer] 源文件不可播放，终止初始化:', probe && probe.detail);
            return { __sourceInvalid: true, videoPath: videoPath };
        }
        if (!probe || !probe.success) return null;

        const startTime = options.startTime || 0;
        // 起点由 token 的 position 承载，播放器内部不再恢复 startTime（避免二次 seek）
        const wopts = Object.assign({}, options, { startTime: 0, rateControl: false });
        // 创建 xgplayer（url 留空稍后接管 srcObject）
        const player = XgHelper._createPlayer(domId, {
            url: '',
            type: 'mp4',
            startTime: 0
        }, wopts);

        // WebRTC 建连期（track 未挂载/无数据）会误触发 xgplayer 错误 UI
        // （"不支持的视频/音频格式，请刷新"），拦截隐藏，数据到达后自然播放
        XgHelper._suppressWebRtcErrorUi(domId, player);

        await new Promise(function (resolve) { setTimeout(resolve, 50); });

        let videoEl = null;
        try {
            videoEl = player.video || document.querySelector('#' + domId + ' video');
        } catch (e) { /* ignore */ }
        if (!videoEl) {
            try { player.destroy(); } catch (e) { /* ignore */ }
            return null;
        }

        _webrtcActive = true;
        XgHelper._hookWebRtcSeek(player);

        try {
            await WebRTCPlayer.play({
                videoPath: videoPath,
                videoEl: videoEl,
                startTime: startTime,
                onEnded: function () {
                    XgHelper.reportProgress(true);
                    XgHelper.stopProgressReport();
                    if (options.onEnded) options.onEnded();
                },
                onFallback: function (reason) {
                    XgHelper._webrtcFallback(domId, videoPath, options, reason);
                },
                onError: function () {
                    XgHelper._webrtcFallback(domId, videoPath, options, '播放错误');
                }
            });

            // 无帧保护：建连后长时间无解码数据（后端偶发"建连不推流"）→ 自动重建一次，
            // 避免用户看到"不支持的视频/音频格式，请刷新"
            _startNoDataGuard(videoEl);

            // WebRTC 建连成功、srcObject 已挂真实媒体流后再接入音效引擎：
            // createMediaElementSource 在元素有音频流时接管才可靠，初始化时的自动
            // 接入发生在建连完成前（videoEl 尚无流），WebRTC 的 MediaStream 音频
            // 可能未被接管 → 音效设置不生效。此处建连后重试一次。
            setTimeout(function () {
                try {
                    if (window.attachAudioEffectsToXgPlayer) {
                        var p = XgPlayerHelper.getPlayer();
                        if (p) window.attachAudioEffectsToXgPlayer(p);
                    } else if (window.ensureAudioAttached) {
                        window.ensureAudioAttached();
                    }
                } catch (e) { console.warn('[XgPlayer] WebRTC 建连后接入音效失败:', e); }
            }, 300);

            // 播放次数统计：WebRTC 为主链路时不会走 /api/video/hls_play，
            // 而后端的 increment_play_count 只写在那条路由里 → 主链路播放从不计数。
            // 这里在建连成功（真正开始播放）后补记一次。
            // raw 回退路径仍由后端 hls_play 计数，两条链路互斥，不会重复累加。
            _countPlayOnce(videoPath);

            return player;
        } catch (err) {
            console.warn('[XgPlayer] WebRTC 播放启动失败:', err);
            _webrtcActive = false;
            try { WebRTCPlayer.stop(); } catch (e) { /* ignore */ }
            try { player.destroy(); } catch (e) { /* ignore */ }
            _player = null;
            return null;
        }
    };

    /**
     * 上报一次播放次数（WebRTC 链路专用）。
     * 以「上一次已计数的路径」去重：同一次播放重复调用只计一次，
     * 切到不同视频时路径变化，会自然重新计数。
     */
    function _countPlayOnce(videoPath) {
        if (!videoPath || _playCountedPath === videoPath) return;
        _playCountedPath = videoPath;
        try {
            fetch('/api/play_count/increment', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ video_path: videoPath })
            }).catch(function () { /* 计数失败不影响播放 */ });
        } catch (e) { /* 忽略：计数是旁路能力，绝不阻断播放 */ }
    }

    // WebRTC 建连后 10s 内无解码数据 → 自动重建一次（只重试一次，仍失败交给回退）
    function _startNoDataGuard(videoEl) {
        if (!videoEl) return;
        const startT = Date.now();
        let rebuilt = false;
        const timer = setInterval(function () {
            if (!_webrtcActive || !window.WebRTCPlayer || !WebRTCPlayer.isRunning()) {
                clearInterval(timer);
                return;
            }
            const hasData = videoEl.readyState >= 2 || videoEl.currentTime > 0;
            if (hasData) {
                clearInterval(timer);
                return;
            }
            if (Date.now() - startT > 10000 && !rebuilt) {
                rebuilt = true;
                clearInterval(timer);
                console.warn('[XgPlayer] WebRTC 建连无数据，自动重建一次');
                WebRTCPlayer.switchQuality({}).catch(function () { /* 交给回退 */ });
            }
        }, 2000);
    }

    // WebRTC 模式压制 xgplayer 的"不支持视频/音频格式，请刷新"错误 UI：
    // 建连/首帧缓冲期 video 无数据会误触发 error 显示，数据到达后自然播放。
    // 仅在 WebRTC 建连期拦截，非 WebRTC 模式不影响原有错误处理。
    XgHelper._suppressWebRtcErrorUi = function (domId, player) {
        if (!player) return;
        let errUi = null;
        try {
            errUi = document.querySelector('#' + domId + ' .xgplayer-error');
        } catch (e) { /* ignore */ }
        const hide = function () {
            if (errUi && errUi.style) errUi.style.display = 'none';
        };
        player.on(EVT.ERROR, function (ev) {
            if (!_webrtcActive) return; // 非 WebRTC 模式交给默认错误处理
            hide();
            console.warn('[XgPlayer] WebRTC 建连期忽略错误提示(等待首帧):', ev && ev.error || '');
        });
        // 数据到达后兜底隐藏一次
        player.on(EVT.CAN_PLAY, function () { setTimeout(hide, 100); });
        player.on(EVT.TIME_UPDATE, function () { setTimeout(hide, 100); });
    };

    /**
     * 劫持 WebRTC 模式下所有 seek 入口：player.currentTime / video.currentTime /
     * player.seek() / seeked 事件。统一防抖后重建会话（信令 /offer）。
     *
     * 说明：xsplayer 进度条拖拽不一定走被劫持的 player.currentTime，可能直接写底层
     * video 元素的 currentTime 或内部通道，故需把所有写入入口都收口到这个防抖 seek。
     */
    XgHelper._hookWebRtcSeek = function (player) {
        if (_webrtcSeekHooked || !player) return;

        let seekTimer = null;
        let bypass = false;

        // 统一 seek 入口：WebRTC 模式下重建会话，其余路径走原始实现。
        // xgplayer progress 拖拽调用的是 player.seek(Number(...).toFixed(1))，
        // 传入的是字符串数字（如 "17.3"）。用 parseFloat 统一转数字；不能用
        // typeof === 'number' 判断（字符串被踢出 → NaN，而 typeof NaN === 'number'
        // 仍为真 → 误入 WebRTC 分支 → seek(NaN) → 位置变 0，从片头重播）。
        function _forwardSeek(target, origFn, context, args) {
            const v = parseFloat(target);
            if (!isNaN(v) && window.WebRTCPlayer && WebRTCPlayer.isRunning()) {
                // 防抖：拖动/连续 seek 合并为最后一次重建
                clearTimeout(seekTimer);
                seekTimer = setTimeout(function () {
                    const p = WebRTCPlayer.seek(v);
                    if (p && p.catch) p.catch(function (e) {
                        console.warn('[XgPlayer] WebRTC seek 失败:', e);
                    });
                }, 300);
                return;
            }
            if (origFn) return origFn.apply(context, args);
            return undefined;
        }

        try {
            // 1) 劫持 player.currentTime：WebRTC 返回逻辑时间，写入转发为 seek
            const proto = Object.getPrototypeOf(player);
            const pDesc = Object.getOwnPropertyDescriptor(proto, 'currentTime') ||
                          Object.getOwnPropertyDescriptor(player, 'currentTime');
            const pOrigSet = pDesc ? pDesc.set : null;
            const pOrigGet = pDesc ? pDesc.get : null;
            Object.defineProperty(player, 'currentTime', {
                configurable: true,
                get: function () {
                    if (window.WebRTCPlayer && WebRTCPlayer.isRunning() &&
                        typeof WebRTCPlayer.getLogicalTime === 'function') {
                        return WebRTCPlayer.getLogicalTime();
                    }
                    return pOrigGet ? pOrigGet.call(this) : (this.video ? this.video.currentTime : 0);
                },
                set: function (v) {
                    if (bypass) {
                        if (pOrigSet) pOrigSet.call(this, v);
                        return;
                    }
                    _forwardSeek(v, pOrigSet, this, arguments);
                }
            });

            // 2) 劫持 player.seek()：拖拽常经此方法定位
            const pProto = Object.getPrototypeOf(player);
            if (pProto && typeof pProto.seek === 'function') {
                const origSeek = pProto.seek;
                player.seek = function (position) {
                    if (bypass) return origSeek.apply(this, arguments);
                    return _forwardSeek(position, origSeek, this, arguments);
                };
            }

            // 3) 劫持底层 video 元素 currentTime（xsplayer 拖拽可能直写 video）
            let videoEl = null;
            try { videoEl = player.video || (player.el && player.el.querySelector('video')); } catch (e) { /* ignore */ }
            if (videoEl && videoEl.currentTime !== undefined) {
                try {
                    const vDesc = Object.getOwnPropertyDescriptor(HTMLVideoElement.prototype, 'currentTime');
                    const vOrigSet = vDesc ? vDesc.set : null;
                    Object.defineProperty(videoEl, 'currentTime', {
                        configurable: true,
                        get: function () {
                            if (window.WebRTCPlayer && WebRTCPlayer.isRunning()) {
                                return WebRTCPlayer.getLogicalTime();
                            }
                            return vDesc ? vDesc.get.call(this) : 0;
                        },
                        set: function (v) {
                            if (bypass) { if (vOrigSet) vOrigSet.call(this, v); return; }
                            _forwardSeek(v, vOrigSet, this, arguments);
                        }
                    });
                } catch (e) { /* video 劫持失败不阻断 */ }
            }

            // 4) seeked 事件兜底：暂不启用。原因：拖拽写 player.currentTime/seek 已触发
            // 一次会话重建，重建后 video.currentTime 归 0、逻辑时间回到基准，此时再读
            // player.currentTime 会拿到"从 0 起"的新逻辑时间，引发二次 seek 跳到 0。
            // 已覆盖 player.currentTime / player.seek / video.currentTime 三个写入入口，
            // 不需要事件兜底。

            // 内部（恢复位置等）需要直接写 currentTime 时调用此方法绕过转发
            player.__webrtcBypassSeek = function (v) {
                bypass = true;
                try {
                    if (pProto && typeof pProto.seek === 'function' &&
                        player.seek !== pProto.seek) {
                        player.seek = pProto.seek; // 还原原始 seek
                    }
                    if (pOrigSet) pOrigSet.call(player, v);
                } finally { bypass = false; }
            };

            _webrtcSeekHooked = true;
        } catch (e) {
            console.warn('[XgPlayer] WebRTC seek 劫持失败:', e);
        }
    };

    /**
     * WebRTC 回退 raw（销毁当前播放器，重新走 raw 原始文件流流程）
     */
    XgHelper._webrtcFallback = function (domId, videoPath, options, reason) {
        console.warn('[XgPlayer] WebRTC 回退 raw:', reason);
        _webrtcActive = false;
        _webrtcSeekHooked = false;
        try { if (window.WebRTCPlayer) WebRTCPlayer.stop(); } catch (e) { /* ignore */ }
        try { if (_player) _player.destroy(); } catch (e) { /* ignore */ }
        _player = null;
        const o = Object.assign({}, options, { forceNoWebRTC: true });
        XgHelper.initPlayer(domId, videoPath, o);
    };

    /**
     * 原文件直连播放
     */
    XgHelper.showRawPlayer = async function (domId, url, options) {
        const startTime = options.startTime || 0;
        const player = XgHelper._createPlayer(domId, {
            url: url,
            type: 'mp4',
            startTime: startTime
        }, options);

        // 错误降级：HLS 已停用（无实时转码通道），无法解码时直接提示
        player.on(EVT.ERROR, function (err) {
            console.warn('[XgPlayer] 原生播放失败（HLS 已停用，无转码通道）:', err);
            XgHelper.showError(domId, '当前视频编码/格式浏览器无法解码');
        });

        return player;
    };

    // ======================================================================
    // HLS 已全面停用（2026-08-30 起仅 WebRTC + raw）。
    // 以下通道已停用并整体注释，避免死代码误入：
    //   - showMpegtsPlayer：mpegts.js 直放 TS（随 HLS 停用）
    //   - showGo2rtcPlayer：go2rtc HLS remux（m3u8 属 HLS，已停用）
    //   - showHlsPlayer   ：FFmpeg HLS 转码播放（已停用）
    //   - tryTranscodeFallback：实时转码降级（已停用）
    // ======================================================================

    /**
     * 创建 xgplayer 实例（内部方法）
     */
    XgHelper._createPlayer = function (domId, config, options) {
        options = options || {};

        const playerConfig = {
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
            ignores: options.ignores || [],
            closeVideoClick: options.closeVideoClick || false,
            closeVideoDblclick: options.closeVideoDblclick || false
        };

        // WebRTC 帧级直推不接受换速：Chrome 会静默忽略（并重置回 1）挂在
        // MediaStream 上的 playbackRate，档位点击无任何效果。直接不注册倍速
        // 插件（ignores 按插件名 playbackRate 跳过），避免"点了没反应"的假 UI；
        // raw 直出分支不传 rateControl，菜单保持可用。
        if (options.rateControl === false) {
            delete playerConfig.playbackRate;
            playerConfig.ignores = playerConfig.ignores.concat(['playbackRate']);
        }

        // 流类型配置（HLS 已停用：hls/flv 分支不再使用，仅保留 mp4 直连）
        // 注意：xgplayer UMD 暴露的全局变量名
        //   xgplayer.min.js     -> window.Player
        //   xgplayer-hls.min.js -> window.HlsPlayer  （不是 HlsPlugin！）
        //   xgplayer-flv.min.js -> window.FlvPlayer

        _player = new Player(playerConfig);

        // 绑定通用事件
        XgHelper._bindCommonEvents(_player, options);

        return _player;
    };

    /**
     * 绑定通用播放器事件
     */
    XgHelper._bindCommonEvents = function (player, options) {
        // 进度记忆：恢复播放位置
        player.on(EVT.LOADED_DATA, function () {
            if (options.startTime && options.startTime > 0) {
                try {
                    player.currentTime = options.startTime;
                } catch (e) {
                    console.warn('[XgPlayer] 恢复播放位置失败:', e);
                }
            }
        });

        // 进度记忆：定时上报
        if (options.enableHistory !== false) {
            XgHelper.startProgressReport();
        }

        // 播放结束
        player.on(EVT.ENDED, function () {
            XgHelper.reportProgress(true);
            XgHelper.stopProgressReport();
            if (options.onEnded) {
                options.onEnded();
            }
        });

        // 暂停 / 用户主动 seek 时立即上报一次进度，避免进度丢失
        player.on(EVT.PAUSE, function () {
            XgHelper.reportProgress(false);
        });
        player.on('seeked', function () {
            XgHelper.reportProgress(false);
        });

        // 书签标记渲染
        player.on(EVT.TIME_UPDATE, function () {
            XgHelper._updateBookmarkMarkers(player.currentTime, player.duration);
        });

        // 页面卸载上报
        window.addEventListener('beforeunload', function () {
            XgHelper.reportProgress(true);
        });
    };

    // ===== 画质管理 =====

    // 说明：HLS 已停用，pickBestQuality / buildHlsUrl / startPolling 仅被已停用的
    // HLS 通道调用。此处保留为安全空实现（对外 API 兼容），不再产生任何 HLS 请求。
    XgHelper.pickBestQuality = function (qualities) {
        if (!qualities || !qualities.length) return '标清';
        for (const q of PREFERENCE_QUALITIES) {
            if (qualities.indexOf(q) >= 0) return q;
        }
        return qualities[0];
    };

    XgHelper.buildHlsUrl = function (token, quality) {
        // HLS 已停用：返回空串，调用方应走 raw
        return '';
    };

    XgHelper.startPolling = function (token) {
        // HLS 已停用：不做画质轮询
    };

    XgHelper.stopPolling = function () {
        if (_pollingTimer) {
            clearInterval(_pollingTimer);
            _pollingTimer = null;
        }
    };

    /**
     * 切换画质
     */
    XgHelper.switchQuality = async function (quality) {
        if (!_player) return;

        // WebRTC 模式：档位映射为后端参数（maxWidth/bitrate/fps）重建会话，保留当前位置
        if (_webrtcActive && window.WebRTCPlayer && WebRTCPlayer.isRunning()) {
            // quality 可能是 variant（如 "高清_3000k_30fps"）：解析用户设置的码率/帧率
            const parts = String(quality).split('_');
            const baseQ = parts[0];
            _currentQuality = baseQ;
            let bitrate = null, fps = null;
            parts.slice(1).forEach(function (p) {
                if (/^\d+k$/.test(p)) bitrate = parseInt(p, 10) * 1000;   // 3000k -> 3_000_000 bps
                else if (/^\d+fps$/.test(p)) fps = parseInt(p, 10);
            });
            const map = WEBRTC_QUALITY_MAP[baseQ];
            if (map) {
                try {
                    const next = { maxWidth: map.maxWidth };
                    if (bitrate) next.bitrate = bitrate;
                    if (fps) next.fps = fps;
                    await WebRTCPlayer.switchQuality(next);
                } catch (e) {
                    console.warn('[XgPlayer] WebRTC 画质切换失败:', e);
                }
            }
            return;
        }

        // 非 WebRTC（raw）模式：HLS 已停用，无在线画质切换
        console.warn('[XgPlayer] raw 模式不支持在线画质切换（HLS 已停用）');
    };

    // ===== 进度记忆 =====

    /**
     * 获取播放进度
     */
    XgHelper.getProgress = async function (videoPath) {
        try {
            const resp = await fetch('/api/video/history/progress', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ video_path: videoPath })
            });
            const data = await resp.json();
            // 后端已判定"不应续播"（进度在视频末尾/时长缺失）时不恢复起点，
            // 否则 seek 到 EOF 附近解码器产不出帧，WebRTC 永远"等待首帧"黑屏
            if (!data || data.continue_watch === false) return 0;
            return data.progress || 0;
        } catch (e) {
            return 0;
        }
    };

    /**
     * 启动进度定时上报
     */
    XgHelper.startProgressReport = function () {
        XgHelper.stopProgressReport();
        _progressTimer = setInterval(() => {
            XgHelper.reportProgress(false);
        }, 15000);
    };

    /**
     * 停止进度上报
     */
    XgHelper.stopProgressReport = function () {
        if (_progressTimer) {
            clearInterval(_progressTimer);
            _progressTimer = null;
        }
    };

    /**
     * 上报播放进度
     */
    XgHelper.reportProgress = function (useBeacon) {
        if (!_player || !_currentVideoPath) return;

        let currentTime = _player.currentTime || 0;
        let duration = _player.duration || 0;
        // 兜底：页面卸载时 forceSilence 会先 stop() WebRTC，此时 currentTime getter 已回落到
        // 原生值（srcObject 已清，≈0）→ 直接 return 会把**最后一次进度静默丢掉**（最多丢 15s）。
        // 用 stop 之前拍下的快照补上。
        if (currentTime <= 0 && _lastKnown.position > 0) {
            currentTime = _lastKnown.position;
            if (duration <= 0) duration = _lastKnown.duration;
        }
        if (currentTime <= 0) return;

        // 字段名与后端 /api/video/history/record 一致：progress 为当前播放秒数
        const payload = JSON.stringify({
            video_path: _currentVideoPath,
            video_name: _currentVideoName || '',
            progress: currentTime,
            duration: duration
        });

        if (useBeacon && navigator.sendBeacon) {
            const blob = new Blob([payload], { type: 'application/json' });
            navigator.sendBeacon('/api/video/history/record', blob);
        } else {
            fetch('/api/video/history/record', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: payload
            }).catch(() => {});
        }
    };

    /**
     * 拍下当前播放位置的快照（播放位置必须在会话被销毁前取，销毁后就取不到了）。
     * 同时记录 duration 与时间戳，供"切后台回来继续播"使用。
     */
    XgHelper.snapshotPosition = function () {
        try {
            if (!_player || !_currentVideoPath) return _lastKnown;
            const pos = _player.currentTime || 0;
            if (pos > 0) {
                _lastKnown.position = pos;
                _lastKnown.duration = _player.duration || _lastKnown.duration;
                _lastKnown.at = Date.now();
                _lastKnown.playing = _player.paused === false;
            }
        } catch (e) { /* 静默 */ }
        return _lastKnown;
    };

    /**
     * 中断（页面被隐藏/卸载导致播放会话被销毁）后是否需要恢复播放。
     * 仅当"被打断时正在播放、且当前播放器已不再运行"才返回真，避免暂停态被误恢复。
     */
    XgHelper.needsResume = function () {
        if (!_currentVideoPath || !_lastKnown.position) return false;
        if (!_lastKnown.playing) return false;
        try {
            if (window.WebRTCPlayer && window.WebRTCPlayer.isRunning &&
                window.WebRTCPlayer.isRunning()) return false;
        } catch (e) { /* 静默 */ }
        return !!_interruptedAt;
    };

    /** 取得"中断前的位置"（秒）。 */
    XgHelper.getResumePosition = function () {
        return _lastKnown.position || 0;
    };

    /** 恢复逻辑已接管，清掉中断标记，避免重复恢复。 */
    XgHelper.clearResumeFlag = function () {
        _interruptedAt = 0;
    };

    // ===== 书签功能 =====

    /**
     * 加载视频书签
     */
    XgHelper.loadBookmarks = async function (videoPath) {
        try {
            const resp = await fetch('/api/video/bookmarks?path=' + encodeURIComponent(videoPath));
            const data = await resp.json();
            _bookmarkMarkers = data.bookmarks || [];
            return _bookmarkMarkers;
        } catch (e) {
            console.error('[XgPlayer] 加载书签失败:', e);
            return [];
        }
    };

    /**
     * 取最近一次 loadBookmarks 的结果。
     *
     * 存在的意义：`_bookmarkMarkers` 是模块私有变量，此前手机端播放器直接读
     * `XgPlayerHelper._bookmarkMarkers`（恒为 undefined）→ 手机端书签列表永远是空的，
     * 而 PC 端用的是 loadBookmarks() 的返回值所以正常（用户反馈"手机与电脑不是同一套书签"）。
     * 统一走这个 getter，避免再踩。
     */
    XgHelper.getBookmarks = function () {
        return _bookmarkMarkers || [];
    };

    /**
     * 创建书签
     * @param {string} videoPath - 视频路径
     * @param {number} time - 起点（秒）
     * @param {string} title - 名称
     * @param {number} [end] - 区间终点（秒）；传了且 > time 则为区间（章节）书签
     */
    XgHelper.createBookmark = async function (videoPath, time, title, end) {
        try {
            const body = { path: videoPath, time: time, title: title };
            if (end != null && end > time) body.end = end;
            const resp = await fetch('/api/video/bookmarks', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(body)
            });
            const data = await resp.json();
            if (data.success !== false) {
                await XgHelper.loadBookmarks(videoPath);
            }
            return data;
        } catch (e) {
            console.error('[XgPlayer] 创建书签失败:', e);
            return { success: false, error: e.message };
        }
    };

    /**
     * 删除书签
     */
    XgHelper.deleteBookmark = async function (bookmarkId, videoPath) {
        try {
            const resp = await fetch('/api/video/bookmarks/' + encodeURIComponent(bookmarkId), {
                method: 'DELETE'
            });
            const data = await resp.json();
            if (data.success !== false) {
                await XgHelper.loadBookmarks(videoPath);
            }
            return data;
        } catch (e) {
            console.error('[XgPlayer] 删除书签失败:', e);
            return { success: false, error: e.message };
        }
    };

    /**
     * 更新书签（标题/时间）
     * @param {string} bookmarkId - 书签 ID
     * @param {string} videoPath - 当前视频路径（用于刷新列表）
     * @param {object} fields - { time?: number, title?: string }
     */
    XgHelper.updateBookmark = async function (bookmarkId, videoPath, fields) {
        try {
            const resp = await fetch('/api/video/bookmarks/' + encodeURIComponent(bookmarkId), {
                method: 'PUT',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(fields || {})
            });
            const data = await resp.json();
            if (data.success !== false) {
                await XgHelper.loadBookmarks(videoPath);
            }
            return data;
        } catch (e) {
            console.error('[XgPlayer] 更新书签失败:', e);
            return { success: false, error: e.message };
        }
    };

    /**
     * 跳转到书签位置
     */
    XgHelper.seekToBookmark = function (time) {
        if (_player) {
            _player.currentTime = time;
            _player.play();
        }
    };

    /**
     * 更新书签标记（内部，供子类覆盖渲染）
     */
    XgHelper._updateBookmarkMarkers = function (currentTime, duration) {
        // 由各模板自行实现标记渲染
    };

    /**
     * 设置书签标记渲染回调
     */
    XgHelper.setBookmarkRenderer = function (callback) {
        XgHelper._updateBookmarkMarkers = callback;
    };

    // ===== 字幕功能 =====

    XgHelper.loadSubtitles = async function (videoPath) {
        try {
            const resp = await fetch('/api/video/subtitle/status', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ video_path: videoPath })
            });
            return await resp.json();
        } catch (e) {
            return { available: false };
        }
    };

    XgHelper.requestSubtitle = async function (videoPath, sourceLang) {
        try {
            const payload = { video_path: videoPath };
            if (sourceLang) payload.source_lang = sourceLang;
            const resp = await fetch('/api/video/subtitle/request', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(payload)
            });
            return await resp.json();
        } catch (e) {
            return { success: false, error: e.message };
        }
    };

    XgHelper.checkSubtitle = async function (videoPath) {
        try {
            // 后端 /api/video/subtitle/check 是 GET，参数 video_path 通过 query 传递
            const resp = await fetch('/api/video/subtitle/check?video_path=' + encodeURIComponent(videoPath));
            return await resp.json();
        } catch (e) {
            return { available: false };
        }
    };

    // ===== 收藏功能 =====

    XgHelper.toggleFavorite = async function (videoPath) {
        try {
            const resp = await fetch('/api/favorites/toggle', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ type: 'video', path: videoPath })
            });
            return await resp.json();
        } catch (e) {
            return { success: false, error: e.message };
        }
    };

    XgHelper.checkFavorite = async function (videoPath) {
        try {
            const resp = await fetch('/api/favorites/check?type=video&path=' + encodeURIComponent(videoPath));
            return await resp.json();
        } catch (e) {
            return { favorited: false };
        }
    };

    // ===== 工具方法 =====

    /**
     * 获取当前播放器实例
     */
    XgHelper.getPlayer = function () {
        return _player;
    };

    /**
     * 销毁播放器
     */
    XgHelper.destroyPlayer = function () {
        XgHelper.stopProgressReport();
        XgHelper.stopPolling();
        if (_mpegtsInstance) {
            try {
                _mpegtsInstance.pause();
                _mpegtsInstance.detachMediaElement();
                _mpegtsInstance.destroy();
            } catch (e) {
                // 静默处理
            }
            _mpegtsInstance = null;
        }
        if (_player) {
            try {
                _player.destroy();
            } catch (e) {
                // 静默处理
            }
            _player = null;
        }
        _currentToken = null;
        // WebRTC 会话清理
        _webrtcActive = false;
        _webrtcSeekHooked = false;
        try { if (window.WebRTCPlayer) WebRTCPlayer.stop(); } catch (e) { /* 静默 */ }
        // 销毁音效引擎：断开音效图 + 停止音轨 + 挂起 AudioContext，避免退出后残留声音
        try { if (window.destroyAllAudioFX) window.destroyAllAudioFX(); } catch (e) { /* 静默 */ }
    };

    // ===== 全局退出兜底 =====
    // 手机端安卓返回键 / 浏览器后退按钮直接 history.back()，不经过各播放器的 goBack()，
    // 且用户未开过音效面板时 __AUDIO_FX_REGISTRY 为空（destroyAllAudioFX 空转）——
    // 此时若 RTCPeerConnection 未 stop，WebRTC 音轨可能继续输出（尤其 bfcache 场景）。
    // 这里在页面卸载（pagehide/beforeunload）时无条件兜底：停 WebRTC + 销毁音效引擎。
    // 注意：不监听 visibilitychange（切后台/锁屏应继续播放，不能销毁）。
    var _silenceBound = false;
    function _bindGlobalSilence() {
        if (_silenceBound) return;
        _silenceBound = true;
        function forceSilence() {
            // 顺序要紧：① 先拍快照（此后 WebRTC 会话被销毁，位置就取不到了）
            //          ② 立刻补一次进度上报（手机端常只触发 pagehide 不触发 beforeunload，
            //             各播放器自己的上报钩子可能根本不会跑）
            //          ③ 再停流
            try { XgHelper.snapshotPosition(); } catch (e) { /* 静默 */ }
            try { XgHelper.reportProgress(true); } catch (e) { /* 静默 */ }
            _interruptedAt = Date.now();
            try { if (window.WebRTCPlayer) WebRTCPlayer.stop(); } catch (e) {}
            try { if (window.destroyAllAudioFX) window.destroyAllAudioFX(); } catch (e) {}
        }
        window.addEventListener('pagehide', forceSilence);
        window.addEventListener('beforeunload', forceSilence);
    }
    _bindGlobalSilence();

    /**
     * 获取当前 HLS token
     * @returns {string|null} 当前 token，raw 直连时为 null
     */
    XgHelper.getToken = function () {
        return _currentToken;
    };

    /**
     * 当前是否为 WebRTC 帧级直推播放
     * @returns {boolean}
     */
    XgHelper.isWebRTC = function () {
        return _webrtcActive;
    };

    /**
     * 获取当前实际使用的 HLS 档位
     * @returns {string} 当前档位（如 '高清'），raw 直连时为空串
     */
    XgHelper.getQuality = function () {
        return _currentQuality;
    };

    /**
     * 获取当前播放的视频路径（对外可读，给超分等其它模块用）
     * @returns {string} 当前视频路径，未初始化时为空串
     */
    XgHelper.getCurrentVideoPath = function () {
        return _currentVideoPath || '';
    };

    /**
     * 获取当前播放的视频显示名（对外可读）
     * @returns {string} 当前视频名（basename）
     */
    XgHelper.getCurrentVideoName = function () {
        return _currentVideoName || '';
    };

    /**
     * 显示加载中
     */
    XgHelper.showLoading = function (domId, text) {
        const el = document.getElementById(domId);
        if (el) {
            el.innerHTML = `
                <div style="display:flex;align-items:center;justify-content:center;height:100%;background:#000;color:#fff;flex-direction:column;gap:16px;">
                    <div style="width:40px;height:40px;border:3px solid rgba(255,255,255,0.2);border-top-color:#22d3ee;border-radius:50%;animation:xg-spin 0.8s linear infinite;"></div>
                    <div style="font-size:14px;color:#8b93a7;">${text || '加载中...'}</div>
                </div>
                <style>@keyframes xg-spin{to{transform:rotate(360deg)}}</style>
            `;
        }
    };

    /**
     * 显示错误
     */
    XgHelper.showError = function (domId, message) {
        const el = document.getElementById(domId);
        if (el) {
            el.innerHTML = `
                <div style="display:flex;align-items:center;justify-content:center;height:100%;background:#000;color:#f85149;flex-direction:column;gap:12px;">
                    <div style="font-size:48px;"><img src="/icons/ic_warning.svg" alt="" style="width:48px;height:48px;"></div>
                    <div style="font-size:14px;max-width:80%;text-align:center;">${message}</div>
                </div>
            `;
        }
    };

    /**
     * 显示不支持编码提示，引导用户前往转码任务
     */
    XgHelper.showUnsupportedCodecDialog = function (domId, codec, videoPath, transcodeUrl) {
        const el = document.getElementById(domId);
        if (!el) return;
        const safeCodec = XgHelper._escapeHtml(codec);
        const safePath = XgHelper._escapeHtml(videoPath);
        const targetUrl = (transcodeUrl || '/settings/video-mgr?tab=transcode-jobs&open_transcode=1') +
                          '&video_path=' + encodeURIComponent(videoPath);
        el.innerHTML = `
            <div style="display:flex;align-items:center;justify-content:center;height:100%;background:#000;color:#fff;flex-direction:column;gap:14px;padding:20px;text-align:center;">
                <div style="font-size:48px;"><img src="/icons/ic_warning.svg" alt="" style="width:48px;height:48px;"></div>
                <div style="font-size:16px;font-weight:600;">当前视频编码不支持直接播放</div>
                <div style="font-size:13px;max-width:80%;color:#aaa;line-height:1.6;">
                    检测到视频编码为 <b>${safeCodec}</b>，浏览器无法原生解码该编码。<br>
                    已将该视频标记为不支持编码，请先前往“转码任务”转码后再播放。
                </div>
                <div style="display:flex;gap:12px;margin-top:8px;">
                    <button id="xg-go-transcode-${domId}" style="padding:8px 18px;border-radius:6px;border:none;background:linear-gradient(135deg,#3b82f6,#22d3ee);color:#000;font-size:13px;font-weight:600;cursor:pointer;">前往转码任务</button>
                    <button id="xg-close-codec-${domId}" style="padding:8px 18px;border-radius:6px;border:1px solid rgba(255,255,255,0.2);background:transparent;color:#fff;font-size:13px;cursor:pointer;">取消</button>
                </div>
                <div style="font-size:11px;color:#666;max-width:90%;word-break:break-all;margin-top:4px;">${safePath}</div>
            </div>
        `;
        const goBtn = document.getElementById('xg-go-transcode-' + domId);
        const closeBtn = document.getElementById('xg-close-codec-' + domId);
        if (goBtn) {
            goBtn.addEventListener('click', function () {
                window.location.href = targetUrl;
            });
        }
        if (closeBtn) {
            closeBtn.addEventListener('click', function () {
                el.innerHTML = '';
            });
        }
    };

    /**
     * HTML 转义辅助
     */
    XgHelper._escapeHtml = function (text) {
        if (typeof text !== 'string') return text;
        const div = document.createElement('div');
        div.textContent = text;
        return div.innerHTML;
    };

    // ===== 暴露到全局 =====
    window.XgPlayerHelper = XgHelper;

})(window);
