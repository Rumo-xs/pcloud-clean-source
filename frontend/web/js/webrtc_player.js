/**
 * WebRTC 帧级直推播放器通用封装
 *
 * 独立于 xgplayer/hls：后端 NVDEC 硬解 → NVENC 硬编 → WebRTC(UDP) 帧级推送。
 * 供 PC/手机正式播放器与测试页共用；HLS/go2rtc/直出仍作回退通道。
 *
 * 能力：
 *  - play(opts)          申请 token → 建立 RTCPeerConnection（视频+音频）→ 播放
 *  - seek(position)      信令 /seek 会话内换源（强制 IDR、RTP 时间戳连续，浏览器无感）
 *  - switchQuality(opt)  带新参数重建会话（画质/码率/帧率切换）
 *  - getCurrentTime/getDuration/getMetadata/getFps 供播放器进度条/上报使用
 *  - 断线自动 onFallback；播放到末尾自动 onEnded
 */
(function (window) {
    'use strict';

    var P = {};

    var _pc = null;
    var _token = null;
    var _signalUrl = '';
    var _seekUrl = '';
    var _pauseUrl = '';   // 暂停/恢复信令（服务端冻结内容时钟，省 GPU/CPU/带宽）
    var _videoEl = null;
    var _metadata = null;
    var _params = {};
    var _videoPath = '';
    var _callbacks = {};
    var _endedFired = false;
    var _running = false;
    var _endTimer = null;
    var _logicalBase = 0; // 媒体逻辑时间基准（秒）：本次内容段的起点（会话起点 / seek 目标）
    var _nativeBase = 0;  // 逻辑基准对应的 video.currentTime 原生读数：
                          // 会话内 seek 不重建 MediaStream，原生时钟不归零，
                          // 逻辑时间 = _logicalBase + (原生时钟 - _nativeBase)

    // ===== 暂停/恢复（2026-09-15）=====
    // MediaStream 是**实时流**，与文件播放的语义完全不同：
    //   文件：pause() 保留位置，play() 从原处继续（因为有 buffered 数据兜底）
    //   实时流：pause() 只是停止渲染，**流仍在流动**；play() 渲染的是"当前"到达的帧
    //          → 暂停多久，就往前跳过多久，表现为"直接跳跃播放"。
    //
    // 两端配合才有正确语义：
    //   1) 前端暂停时**冻结逻辑时间**并通知服务端（/pause），恢复时解除冻结、把墙钟
    //      锚点重设到暂停点；
    //   2) 服务端收到暂停后冻结**内容时钟**并让解码线程背压停住（省 CPU），轨道继续
    //      重发末帧/静音帧维持 RTP 时间轴；恢复只是解除冻结，内容从暂停点无缝续播。
    // 缺了 2) 就会"恢复后卡一下再跳到卡顿之后的画面"（重建解码源要等秒级首帧）。
    var _pausedAt = null;      // 暂停时的逻辑时间（秒）；null 表示当前非暂停态
    var _frozenLogical = null; // 暂停期间冻结的逻辑时间（null = 未冻结）
    // 播放态的位置一律用**墙钟**推算（此锚点一直有效，直到下次暂停/seek/停止）。
    // 为什么不用原生 currentTime：暂停期间服务端在发末帧、浏览器不消费，恢复瞬间起
    // 浏览器会以数倍速度追赶积压（实测 ~4.7x 持续数秒），原生时间会虚增一个暂停时长
    // ——正是用户看到的"恢复后跳跃"。墙钟与服务端 RTP 时间轴同源（都由墙钟导出），
    // 且不受积压消费影响。锚点缺失时懒建立（见 getLogicalTime），不会退回裸用原生时间。
    var _recalAnchor = null;   // {position, t0}
    var _pausedWallMs = 0;   // 暂停时刻（墙钟）
    var _suppressUntil = 0;  // 内部临时 play/pause（seek 修复用）期间抑制事件处理
    var _boundEl = null;     // 已绑定 pause/resume 监听的 video 元素
    var _onPauseEvt = null;
    var _onPlayEvt = null;

    // ===== 无帧守望：卡顿期间进度不虚增 =====
    // getLogicalTime 播放态用墙钟推算，但**卡顿/网络抖动时浏览器没有新帧可渲染**，
    // 墙钟照走会让位置虚增（进度条超前画面；保存的续播位置一次比一次靠后，下次进来跳过头）。
    // 用 requestVideoFrameCallback 记录"画面真的更新了"的时刻，两次之间超过 _STALL_MS
    // 的部分从墙钟里扣掉。不支持的浏览器自动退回纯墙钟（原行为）。
    var _lastFrameAt = 0;      // 最近一次视频帧呈现（墙钟 ms）
    var _stallAccumMs = 0;     // 累计"无帧时间"（从墙钟里扣除）
    var _rvfcId = null;
    var _STALL_MS = 400;       // 无新帧超过此值即视为卡顿

    function _resetStallClock() {
        _lastFrameAt = Date.now();
        _stallAccumMs = 0;
    }

    function _stopVideoFrameWatch() {
        var v = _videoEl;
        if (v && _rvfcId !== null && v.cancelVideoFrameCallback) {
            try { v.cancelVideoFrameCallback(_rvfcId); } catch (e) { /* 忽略 */ }
        }
        _rvfcId = null;
    }

    function _watchVideoFrames() {
        var v = _videoEl;
        if (!v || !v.requestVideoFrameCallback) return;  // 不支持则退回纯墙钟
        _stopVideoFrameWatch();
        _resetStallClock();
        var step = function () {
            if (!_running || !v.requestVideoFrameCallback) return;
            _rvfcId = v.requestVideoFrameCallback(function () {
                var now = Date.now();
                var gap = now - _lastFrameAt;
                if (gap > _STALL_MS) _stallAccumMs += gap - _STALL_MS;  // 追上刚才那段无帧时间
                _lastFrameAt = now;
                if (_running) step();
            });
        };
        step();
    }

    function _suppressEvents(ms) {
        _suppressUntil = Date.now() + (ms || 600);
    }

    function _eventsSuppressed() {
        return Date.now() < _suppressUntil;
    }

    function _stopRecal() {
        _recalAnchor = null;
    }

    // 原生 currentTime getter：外部可能覆盖 videoEl.currentTime（如 seek 劫持转发），
    // getLogicalTime 必须读底层真实时间，否则与被覆盖 getter 互相递归爆栈。
    var _nativeCurrentTimeGet = null;
    try {
        var _vp = window.HTMLMediaElement || window.HTMLVideoElement;
        if (_vp) {
            _nativeCurrentTimeGet = Object.getOwnPropertyDescriptor(
                _vp.prototype, 'currentTime');
            if (_nativeCurrentTimeGet) _nativeCurrentTimeGet = _nativeCurrentTimeGet.get;
        }
    } catch (e) { /* ignore */ }

    function _readNativeTime(el) {
        if (!el || el === undefined) return 0;
        try {
            if (_nativeCurrentTimeGet) return _nativeCurrentTimeGet.call(el);
            return el.currentTime || 0;
        } catch (e) { return el.currentTime || 0; }
    }

    // ===== 能力检测 =====
    P.supported = function () {
        return typeof window.RTCPeerConnection !== 'undefined' &&
               typeof window.RTCSessionDescription !== 'undefined';
    };

    // ===== 内部工具 =====
    function _emit(name) {
        var cb = _callbacks[name];
        if (cb) {
            try { cb.apply(null, Array.prototype.slice.call(arguments, 1)); }
            catch (e) { console.warn('[WebRTC] 回调异常:', e); }
        }
    }

    function _log() {
        if (window.__WRT_DEBUG) console.log.apply(console, ['[WebRTC]'].concat(Array.prototype.slice.call(arguments)));
    }

    function _requestToken(videoPath, params) {
        // 注意：res 作用域仅限第一个 then，需先把 status 提出来，
        // 否则下面拼错误信息时会 ReferenceError（掩盖真实的失败原因）。
        var httpStatus = 0;
        return fetch('/api/video/webrtc/token', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(Object.assign({ video_path: videoPath }, params))
        }).then(function (res) {
            httpStatus = res.status;
            return res.json();
        }).then(function (data) {
            if (data && data.success === false) {
                throw new Error(data.error || ('token 申请失败 ' + httpStatus));
            }
            if (!data || !data.token) {
                throw new Error('token 响应异常' + (httpStatus ? ' (' + httpStatus + ')' : ''));
            }
            return data;
        });
    }

    function _signal(path, body) {
        return fetch(path, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(body)
        }).then(function (res) {
            if (!res.ok) {
                return res.json().catch(function () { return {}; }).then(function (err) {
                    var e = new Error(err.error || ('信令失败 ' + res.status));
                    e.code = err.code;
                    e.status = res.status;
                    throw e;
                });
            }
            return res.json();
        });
    }

    // 覆盖 duration getter：WebRTC 无 MediaSource，浏览器不知道总时长
    function _patchDuration() {
        if (!_videoEl || !_metadata) return;
        try {
            Object.defineProperty(_videoEl, 'duration', {
                configurable: true,
                get: function () { return _metadata.duration || 0; }
            });
        } catch (e) { /* 忽略 */ }
    }

    // ===== 暂停/恢复：恢复时回跳到暂停点 =====

    // 暂停/恢复信令串行化：用户快速 暂停→播放 会并发两个请求，串行执行保证服务端
    // 按正确顺序停源/建源（否则可能"先 resume 后 pause"，导致恢复后没有源）。
    var _pauseChain = Promise.resolve();

    function _queuePause(fn) {
        _pauseChain = _pauseChain.then(fn, fn);
        return _pauseChain;
    }

    /** 通知服务端冻结推流内容（内容时钟冻结 + 解码背压停住）。失败不影响本地播放。 */
    function _pauseServer() {
        if (!_token || !_pauseUrl) return Promise.resolve();
        var tk = _token, url = _pauseUrl;
        return _queuePause(function () {
            return _signal(url, { token: tk, paused: true }).catch(function (e) {
                _log('暂停信令失败（忽略）:', e && e.message);
            });
        });
    }

    /** 通知服务端解除暂停（内容从暂停点无缝续播，不换源）。 */
    function _resumeServer(position) {
        var tk = _token, url = _pauseUrl;
        if (!tk || !url) {
            // 无 pause 通道（旧服务端）→ 退回会话内 seek
            return P.seek(position);
        }
        _logicalBase = position;
        _nativeBase = _readNativeTime(_videoEl);
        _endedFired = false;
        // 恢复后位置仍用**墙钟**推算（_recalAnchor 持续有效，直到下次暂停/seek/停止）。
        //
        // 为什么不能用原生 currentTime：暂停期间服务端在发末帧、浏览器不消费，恢复瞬间
        // 起浏览器会以数倍速度"追赶"积压（实测 ~4.7x 持续数秒），这段时间原生
        // currentTime 跑得比墙钟快得多，直接拿它做基准会让逻辑时间虚增一个暂停时长 ——
        // 正是用户看到的"恢复后跳跃"。而服务端 RTP 时间戳本就是由墙钟导出的
        // （见 track.py），墙钟与内容天然一致，且不受积压消费影响。
        _stopRecal();
        _recalAnchor = { position: position, t0: Date.now() };
        // 重设基准的同时清掉无帧累计（暂停那段不算"卡顿"：暂停已由 _frozenLogical 冻结，
        // 若不清，恢复后第一帧到达时会把整个暂停时长当成无帧时间扣掉 → 位置倒退）
        _resetStallClock();
        // 注意：这里**不**调 _suppressEvents。解除暂停不做"临时 play 消费 IDR"
        // （那是 P.seek 的行为），因此不会自我触发 play/pause；若在此加抑制窗口，
        // 用户恢复后 1 秒内的再次暂停会被误吞（实测暴露）。
        return _queuePause(function () {
            return _signal(url, { token: tk, paused: false, position: position })
                .then(function () { _emit('seeked', position); })
                .catch(function (err) {
                    if (err && (err.status === 404 || err.status === 403 || err.status === 503)) {
                        _log('恢复信令失效，降级重建会话:', err.status);
                        return P.switchQuality({ position: position });
                    }
                    throw err;
                });
        });
    }

    function _onUserPause() {
        if (!_running || _eventsSuppressed()) return;
        // 注意：**不要**在此清除 _recalAnchor。getLogicalTime 会先看 _frozenLogical
        // （暂停态），所以锚点留着不影响暂停期间取值；反而一旦清掉，恢复时就会回落到
        // raw 基准，位置又被积压追赶带偏。
        _pausedAt = P.getCurrentTime();
        _frozenLogical = _pausedAt;   // 冻结逻辑时间（见变量区注释）
        _pausedWallMs = Date.now();
        _log('暂停，记录位置', _pausedAt.toFixed(2) + 's');
        // 通知服务端冻结推流内容：MediaStream 语义下浏览器暂停不会自动通知服务端，
        // 不显式通知则暂停期间服务端会一直白跑解码+编码+推流。
        _pauseServer();
    }

    function _onUserPlay() {
        if (!_running || _eventsSuppressed()) return;
        if (_pausedAt === null) return;         // 非"暂停→恢复"路径（首次起播等）
        var target = _pausedAt;
        var pausedSec = (Date.now() - _pausedWallMs) / 1000;
        _pausedAt = null;
        _frozenLogical = null;                  // 解冻（无论是否回跳，都必须解冻）
        _log('恢复播放', target.toFixed(2) + 's', '(暂停 ' + pausedSec.toFixed(1) + 's)');
        // 必须无条件发恢复信令：服务端在暂停期间处于"内容时钟冻结"态，不解除就永远
        // 停在暂停帧（早期实现用 1.5s 阈值跳过短暂停的恢复请求，在保持式暂停下会直接把
        // 服务端卡死）。解除本身不换源，毫秒级，无需顾虑频率。
        // catch 必加：_resumeServer 对非 404/403/503 错误会 throw，不接住就是
        // unhandled rejection（恢复静默失败且控制台报错）。
        var pr = _resumeServer(target);
        if (pr && pr.catch) {
            pr.catch(function (e) { _log('恢复信令失败:', e && e.message); });
        }
    }

    function _bindPauseResume() {
        var v = _videoEl;
        if (!v || _boundEl === v) return;
        _unbindPauseResume();
        _onPauseEvt = _onUserPause;
        _onPlayEvt = _onUserPlay;
        try {
            v.addEventListener('pause', _onPauseEvt);
            v.addEventListener('play', _onPlayEvt);
            _boundEl = v;
        } catch (e) { /* 忽略 */ }
    }

    function _unbindPauseResume() {
        if (_boundEl) {
            try {
                if (_onPauseEvt) _boundEl.removeEventListener('pause', _onPauseEvt);
                if (_onPlayEvt) _boundEl.removeEventListener('play', _onPlayEvt);
            } catch (e) { /* 忽略 */ }
        }
        _boundEl = null;
        _onPauseEvt = null;
        _onPlayEvt = null;
        _pausedAt = null;
        _frozenLogical = null;
        _stopRecal();
    }

    function _onTrack(e) {
        if (!_videoEl) return;
        // 只接受当前会话的轨道，拒绝已过期（被重建关闭）会话的迟到轨道
        if (_pc !== e.target) return;
        var kind = e.track ? e.track.kind : 'video';
        var stream = (e.streams && e.streams[0]) || null;

        if (kind === 'video') {
            if (stream) {
                _videoEl.srcObject = stream;
            } else if (_videoEl.srcObject && _videoEl.srcObject.addTrack) {
                _videoEl.srcObject.addTrack(e.track);
            } else {
                _videoEl.srcObject = new MediaStream([e.track]);
            }
            var p = _videoEl.play();
            if (p && p.catch) {
                p.catch(function (err) {
                    if (err && err.name === 'NotAllowedError') {
                        _emit('needInteraction');
                    }
                });
            }
            _emit('playing', _metadata);
            _log('视频轨道已挂载', _metadata);
            // 首帧到达 = 媒体时间轴从 _logicalBase 开始走，此刻建立墙钟基准。
            // 全部位置计算都改用墙钟（见 getLogicalTime 注释），不再依赖原生
            // currentTime —— 后者会因"暂停后消费积压"而数倍速追赶，导致位置虚增。
            _recalAnchor = { position: _logicalBase, t0: Date.now() };
            // 绑定暂停/恢复监听（幂等）：恢复播放需回跳暂停点，详见变量区注释
            _bindPauseResume();
            // 无帧守望（幂等）：卡顿期间不推进逻辑时间，见 _watchVideoFrames 注释
            _watchVideoFrames();
        } else if (kind === 'audio') {
            // aiortc 的 onTrack 是音视频各自独立事件（RTCTrackEvent 无 streams 字段），
            // 音频轨可能不在视频轨的 MediaStream 里 → 必须显式并入 srcObject 才有声
            var so = _videoEl.srcObject;
            if (so && so.addTrack) {
                try { so.addTrack(e.track); } catch (err) { /* 已存在则忽略 */ }
            } else if (stream) {
                _videoEl.srcObject = stream;
            } else {
                _videoEl.srcObject = new MediaStream([e.track]);
            }
            var pa = _videoEl.play();
            if (pa && pa.catch) pa.catch(function () { /* 忽略 */ });
            _log('音频轨道已挂载');
        }
        // 注意：此处不得强制 _videoEl.muted=false。
        // 音效引擎接管 srcObject 时会主动 muted=true 防止元素原生输出与
        // WebAudio 图双路出声；若每次轨道事件都强制解除，会与引擎静音状态
        // 互相打架（表现：随机无声/双声/音效失效）。静音恢复由引擎/用户控制。
    }

    function _onStateChange() {
        if (!_pc) return;
        var st = _pc.connectionState;
        _log('连接状态:', st);
        if (st === 'connected') {
            _clearDisconnectGrace();   // 抖动自愈：撤销待降级
            return;
        }
        if (st === 'failed') {
            _emit('fallback', '连接失败');
            P.stop();
            return;
        }
        if (st === 'disconnected') {
            // disconnected 是**可自愈**的中间态（ICE 抖动 / 短暂丢包 / 切网 / 网卡休眠）。
            // 立即降级会白丢 WebRTC 通道 → 回退 raw/转码（画质下降 + 重新缓冲 + 位置重来）。
            // 给 4 秒宽限：恢复 connected 即撤销，仍断开才降级。
            _startDisconnectGrace();
        }
    }

    var _graceTimer = null;
    var DISCONNECT_GRACE_MS = 4000;

    function _startDisconnectGrace() {
        if (_graceTimer) return;
        _log('连接中断，等待自愈（4s 未恢复才降级）');
        _graceTimer = setTimeout(function () {
            _graceTimer = null;
            if (!_running || !_pc) return;
            if (_pc.connectionState === 'disconnected') {
                _log('连接中断未自愈，降级');
                _emit('fallback', '连接中断');
                P.stop();
            }
        }, DISCONNECT_GRACE_MS);
    }

    function _clearDisconnectGrace() {
        if (_graceTimer) { clearTimeout(_graceTimer); _graceTimer = null; }
    }

    // 播放到末尾检测：逻辑时间达到时长即结束（MediaStream 无 EOS 事件）。
    // 用定时器而非 timeupdate：片尾流保持末帧时 timeupdate 可能停发，定时器必然触发。
    function _watchEnd() {
        _clearEndWatch();
        if (!_metadata || !_metadata.duration) return;
        var duration = _metadata.duration;
        _endTimer = setInterval(function () {
            if (!_running || _endedFired) return;
            if (P.getLogicalTime() >= duration - 0.5) {
                _endedFired = true;
                _emit('ended');
            }
        }, 500);
    }

    function _clearEndWatch() {
        if (_endTimer) { clearInterval(_endTimer); _endTimer = null; }
    }

    // 丢包监测：getStats 周期性采样 video/audio 丢包率。
    // WebRTC 走 UDP 物理上无法零丢包，抗丢包靠 NACK/Opus FEC 缓解；
    // 丢包仍超阈值（视频>5% 或音频>8% 持续 ~6 秒）→ 触发 fallback，
    // 由播放器降级到 HLS（HTTP/TCP，无损通道），实现"对丢包零容忍"。
    var _lossTimer = null;
    var _lossBadCount = 0;
    var _lossLastReport = 0;

    function _startLossWatch() {
        _clearLossWatch();
        _lossTimer = setInterval(function () {
            if (!_running || !_pc) { _clearLossWatch(); return; }
            _pc.getStats().then(function (stats) {
                var lostV = 0, recvV = 0, lostA = 0, recvA = 0;
                stats.forEach(function (r) {
                    if (r.type === 'inbound-rtp' || r.type === 'remote-inbound-rtp') {
                        if (r.kind === 'video') { lostV += r.packetsLost || 0; recvV += r.packetsReceived || 0; }
                        else if (r.kind === 'audio') { lostA += r.packetsLost || 0; recvA += r.packetsReceived || 0; }
                    }
                });
                var pv = (recvV + lostV) ? lostV / (recvV + lostV) : 0;
                var pa = (recvA + lostA) ? lostA / (recvA + lostA) : 0;
                // 丢包率是排障必需信息，无条件输出（不走 _log 的 debug 开关）
                console.log('[WebRTC] 丢包率 video=' + (pv * 100).toFixed(1) +
                    '% audio=' + (pa * 100).toFixed(1) + '%  ' +
                    '累计: vL=' + lostV + '/vR=' + recvV + ' aL=' + lostA + '/aR=' + recvA);
                // 上报后端写日志（手机端看不到 console；间隔 >=10s 或丢包超 3%/5% 立即上报）
                var now = Date.now();
                if (now - _lossLastReport >= 10000 || pv > 0.03 || pa > 0.05) {
                    _lossLastReport = now;
                    fetch('/api/video/webrtc/loss', {
                        method: 'POST',
                        headers: { 'Content-Type': 'application/json' },
                        body: JSON.stringify({
                            token: _token || '',
                            video_loss: +(pv * 100).toFixed(2),
                            audio_loss: +(pa * 100).toFixed(2),
                            video_lost: lostV, video_recv: recvV,
                            audio_lost: lostA, audio_recv: recvA
                        })
                    }).catch(function () { /* 上报失败忽略 */ });
                }
                if (pv > 0.05 || pa > 0.08) { _lossBadCount += 1; } else { _lossBadCount = 0; }
                if (_lossBadCount >= 3) {
                    _clearLossWatch();
                    _emit('fallback', '丢包严重(' + (pv * 100).toFixed(1) + '%/' +
                        (pa * 100).toFixed(1) + '%)，已切换无损通道');
                }
            }).catch(function (e) { console.warn('[WebRTC] 丢包采样失败:', e); });
        }, 2000);
    }

    function _clearLossWatch() {
        if (_lossTimer) { clearInterval(_lossTimer); _lossTimer = null; }
        _lossBadCount = 0;
        _lossLastReport = 0;
    }

    // ===== 对外 API =====
    /**
     * 开始 WebRTC 播放
     * @param {object} opts { videoPath, videoEl, maxWidth, bitrate, fps, startTime,
     *   onPlaying(meta), onEnded, onError(err), onFallback(reason), onSeeked, onNeedInteraction }
     * @returns {Promise<object>} token 响应（含 metadata）
     */
    P.play = function (opts) {
        P.stop();
        _running = true;
        _endedFired = false;
        _videoPath = opts.videoPath;
        _videoEl = opts.videoEl || null;
        // 本次会话的媒体基准：后端从该位置开始解码，新 MediaStream 原生时钟从 0 起
        _logicalBase = opts.startTime || 0;
        _nativeBase = 0;
        _params = {
            max_width: opts.maxWidth || 0,
            bitrate: opts.bitrate || 0,
            fps: opts.fps || 0,
            position: opts.startTime || 0
        };
        // 键名必须与 _emit(name) 传入的事件名一致（_emit 是 `_callbacks[name]` 直查）。
        // 历史 bug：这里曾写成 onPlaying/onEnded/... 而 _emit 传的是 'playing'/'ended'/...，
        // 于是除 needInteraction 外**所有回调都查不到、静默失效** —— 表现为：
        //   · 播放结束不通知 → 自动下一集/看完标记不生效；
        //   · 降级回退（丢包/断连）不触发 → 卡住也不切 raw；
        //   · 播放错误不上报、seeked/playing 事件丢失。
        _callbacks = {
            playing: opts.onPlaying,
            ended: opts.onEnded,
            error: opts.onError,
            fallback: opts.onFallback,
            seeked: opts.onSeeked,
            needInteraction: opts.onNeedInteraction
        };

        // 本次会话的局部状态：seek/画质切换会并发重建，旧会话的异步流程
        // 必须中止且不能操作新 pc（否则 setRemoteDescription 状态错乱）
        var sessionPc = new RTCPeerConnection({ iceServers: [] });
        _pc = sessionPc;
        var sessionToken = null;
        var sessionSignal = '';
        var sessionMeta = null;
        function isCurrent() { return _pc === sessionPc; }

        return _requestToken(_videoPath, _params).then(function (data) {
            if (!isCurrent()) { _log('会话已被新重建接管，忽略旧 token'); return null; }
            sessionToken = data.token;
            sessionSignal = data.signal_url;
            _token = data.token;
            _signalUrl = data.signal_url;
            _seekUrl = data.seek_url;
            _pauseUrl = data.pause_url || '';
            _metadata = data.metadata || {};
            sessionMeta = _metadata;
            _patchDuration();
            _watchEnd();

            sessionPc.addTransceiver('video', { direction: 'recvonly' });
            sessionPc.addTransceiver('audio', { direction: 'recvonly' });
            sessionPc.ontrack = _onTrack;
            sessionPc.onconnectionstatechange = function () {
                if (!isCurrent()) return; // 过期会话的状态变化不再处理
                _onStateChange();
            };

            return sessionPc.createOffer();
        }).then(function (offer) {
            if (offer === null || !isCurrent()) return null;
            return sessionPc.setLocalDescription(offer).then(function () {
                return _signal(sessionSignal, {
                    sdp: sessionPc.localDescription.sdp,
                    type: sessionPc.localDescription.type,
                    token: sessionToken
                });
            });
        }).then(function (answer) {
            if (answer === null || !isCurrent()) return null;
            return sessionPc.setRemoteDescription(new RTCSessionDescription(answer));
        }).then(function () {
            if (!isCurrent()) { _log('会话已被新重建接管，忽略建连完成'); return null; }
            _log('WebRTC 会话建立');
            _startLossWatch(); // 丢包监测：超阈值自动降级无损通道
            return { token: sessionToken, metadata: sessionMeta };
        }).catch(function (err) {
            if (!isCurrent()) {
                // 过期流程（被更新的重建覆盖）静默结束，不产生 unhandled rejection
                _log('旧会话被接管，忽略其错误:', err && err.message);
                return null;
            }
            P.stop();
            _emit('error', err);
            throw err;
        });
    };

    /**
     * 跳转到指定位置（秒）：会话内换源（信令 /seek）。
     * 后端重建解码源并强制 IDR，RTP 时间戳连续推进——不换 pc、不重新协商、
     * 浏览器无感，seek 延迟从整会话重建的秒级降到解码重定位的百毫秒级。
     * 这里只需把逻辑时间基准平移到目标位置；无 seek 通道时回退整会话重建。
     */
    P.seek = function (position) {
        if (!_running || !_videoPath) return Promise.resolve();
        var pos = Math.max(0, Number(position) || 0);
        if (_token && _seekUrl) {
            _logicalBase = pos;
            _nativeBase = _readNativeTime(_videoEl);
            _endedFired = false; // 允许片尾 seek 回来继续播
            // seek 期间抑制 pause/play 处理：下面的"临时播放消费 IDR"会触发这两个事件，
            // 若不抑制会被误判成"用户恢复播放"从而再次 seek（无限套娃）。
            _suppressEvents(1000);
            _pausedAt = null;    // 位置已被显式改变，旧的暂停点作废
            _frozenLogical = null;  // 解冻：显式 seek 后逻辑时间应由新基准推导
            // seek 后同样用墙钟：位置 = 目标位置，从此刻起计时（理由同 getLogicalTime）
            _recalAnchor = { position: pos, t0: Date.now() };
            _resetStallClock();   // 内容已跳变，旧的无帧累计不再适用
            _log('seek 会话内换源:', pos);
            return _signal(_seekUrl, { token: _token, position: pos }).then(function () {
                _emit('seeked', pos);
                // 暂停态 seek 修复：MediaStream 视频在 video.paused 时解码器不消费新帧，
                // 会话内换源后首个 IDR 会被丢弃 → 恢复播放时无解码基准，P 帧无法解码
                // → 画面卡住（音频无 GOP 概念不受影响）。
                // 强制短暂播放消费新 IDR 后恢复暂停，保证后续播放有解码基准。
                // play().then(pause) 间隔为微任务，远快于用户手动操作，误停概率极低。
                try {
                    var v = _videoEl;
                    if (v && v.paused) {
                        v.play().then(function () {
                            try { v.pause(); } catch (e) {}
                        }).catch(function () { /* play 被自动播放策略拒绝：保持暂停 */ });
                    }
                } catch (e) {}
            }).catch(function (err) {
                // 会话已被服务端回收（404）/token 失效（403）/并发满（503）：
                // 会话内 seek 失败，降级为整会话重建，保证进度条可拖
                if (err && (err.status === 404 || err.status === 403 || err.status === 503)) {
                    _log('seek 会话失效，降级重建:', err.status);
                    return P.switchQuality({ position: pos });
                }
                throw err;
            });
        }
        _log('seek 回退重建会话:', pos);
        return P.switchQuality({ position: pos });
    };

    /**
     * 切换画质/码率/帧率：带新参数重建整个会话（保留当前播放位置）
     * @param {object} opt { maxWidth, bitrate, fps, position }
     */
    P.switchQuality = function (opt) {
        if (!_running) return Promise.resolve();
        var cur = (opt && typeof opt.position === 'number') ? opt.position : P.getCurrentTime();
        var next = {
            videoPath: _videoPath,
            videoEl: _videoEl,
            startTime: cur,
            onPlaying: _callbacks.onPlaying,
            onEnded: _callbacks.onEnded,
            onError: _callbacks.onError,
            onFallback: _callbacks.onFallback,
            onSeeked: _callbacks.onSeeked,
            needInteraction: _callbacks.needInteraction
        };
        if (opt && opt.maxWidth) next.maxWidth = opt.maxWidth;
        if (opt && opt.bitrate) next.bitrate = opt.bitrate;
        if (opt && opt.fps) next.fps = opt.fps;
        _log('重建会话（画质切换）:', opt, '当前时间', cur);
        return P.play(next);
    };

    // ===== 状态查询 =====
    // 逻辑时间 = 内容段基准 + (原生时钟 - 基准时刻原生读数)
    P.getLogicalTime = function () {
        // 暂停期间返回冻结值：原生 currentTime 在暂停时仍会增长（流未停），
        // 不冻结就会让逻辑时间跟着走，造成"暂停后位置凭空前进"。
        if (_frozenLogical !== null) return _frozenLogical;
        // 播放态一律用**墙钟**推算（而非原生 currentTime）。
        //
        // 根因：暂停期间服务端持续发末帧、浏览器不消费，恢复后浏览器会以数倍速
        // 消费积压（实测 ~4.7x），原生 currentTime 因此跑得比墙钟快得多 —— 直接
        // 拿它做基准，位置会虚增一个暂停时长（= 用户看到的"恢复后跳跃"）。而且
        // 追赶的起止时机与速率都不稳定，无法"等它追平再锚定"（试过固定窗口/速率
        // 检测/连续确认，残差始终有数秒）。墙钟不受积压影响；服务端 RTP 时间戳
        // 本就由墙钟导出（见 track.py），二者天然一致。
        //
        // 锚点懒建立：P.stop()/seek 等路径会清掉它，这里发现缺失就用当前原生值
        // 折算一个基准立即补上，保证任何时刻都不会退回"裸用原生时间"的模式。
        if (_recalAnchor === null) {
            var pos = _logicalBase + (_readNativeTime(_videoEl) - _nativeBase);
            _recalAnchor = { position: pos, t0: Date.now() };
        }
        // 扣除"无帧时间"：卡顿时画面停在原处，位置也不该往前走（否则进度条超前，
        // 保存的续播位置虚增）。见 _watchVideoFrames 注释。
        var now = Date.now();
        var elapsed = now - _recalAnchor.t0 - _stallAccumMs;
        if (_lastFrameAt && now - _lastFrameAt > _STALL_MS) {
            elapsed -= (now - _lastFrameAt - _STALL_MS);   // 正处于卡顿中
        }
        return _recalAnchor.position + Math.max(0, elapsed) / 1000;
    };

    P.getCurrentTime = function () {
        return P.getLogicalTime();
    };

    P.getDuration = function () {
        return _metadata ? (_metadata.duration || 0) : 0;
    };

    P.getMetadata = function () {
        return _metadata;
    };

    P.getFps = function () {
        return _metadata ? (_metadata.fps || 0) : 0;
    };

    P.isRunning = function () {
        return _running;
    };

    P.getToken = function () {
        return _token;
    };

    // ===== 停止 =====
    P.stop = function () {
        _running = false;
        _clearEndWatch();
        _clearLossWatch();
        _clearDisconnectGrace();   // 撤销待降级定时器
        _stopVideoFrameWatch();    // 停止无帧守望（重启会话时由 ontrack 重新挂上）
        _unbindPauseResume();   // 解绑暂停/恢复监听，避免跨会话残留
        if (_pc) {
            try {
                _pc.onconnectionstatechange = null;
                _pc.ontrack = null;
                _pc.close();
            } catch (e) { /* 忽略 */ }
            _pc = null;
        }
        if (_videoEl) {
            try { _videoEl.srcObject = null; } catch (e) { /* 忽略 */ }
        }
        _token = null;
        _signalUrl = '';
        _seekUrl = '';
        _pauseUrl = '';
        _nativeBase = 0;
    };

    window.WebRTCPlayer = P;

})(window);
