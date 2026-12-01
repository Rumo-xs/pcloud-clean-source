/**
 * AudioFXEngine - 通用音效引擎
 * 支持五段EQ + 十段GEQ + 压缩器 + 限幅器 + 卷积混响 + 频谱可视化 + A/B切换 + Loudness补偿
 * 适用于 videojs / 原生 Audio / video 元素
 *
 * 用法：
 *   var fx = new AudioFXEngine({ storageKey: 'my_audio_fx' });
 *   fx.init();
 *   fx.attach(videoEl, function() { return player.volume(); });
 *   fx.bindVisualizer(canvasEl);
 *   fx.applyPreset('movie');
 */
(function (global) {
    'use strict';

    // 十段 GEQ 中心频率
    var GEQ_BANDS = [31, 62, 125, 250, 500, 1000, 2000, 4000, 8000, 16000];

    // 预设定义
    var PRESETS = {
        none:   { bass: 0,  vocal: 0,  treble: 0,  balance: 0, reverb: 'none', wet: 0,   comp: 'none' },
        vocal:  { bass: 0,  vocal: 75, treble: 40, balance: 0, reverb: 'none', wet: 0,   comp: 'vocal' },
        bass:   { bass: 100,vocal: 0,  treble: 15, balance: 0, reverb: 'none', wet: 0,   comp: 'bass' },
        clear:  { bass: 15, vocal: 55, treble: 60, balance: 0, reverb: 'none', wet: 0,   comp: 'clear' },
        movie:  { bass: 70, vocal: 40, treble: 30, balance: 0, reverb: 'cinema', wet: 0.15, comp: 'movie' },
        night:  { bass: 20, vocal: 60, treble: 20, balance: 0, reverb: 'none', wet: 0,   comp: 'night' },
        hall:   { bass: 30, vocal: 30, treble: 35, balance: 0, reverb: 'hall', wet: 0.3, comp: 'movie' }
    };

    // 压缩器参数预设
    var COMP_PROFILES = {
        none:  { threshold: -24, ratio: 3,  knee: 30 },
        vocal: { threshold: -30, ratio: 4,  knee: 25 },
        bass:  { threshold: -18, ratio: 2,  knee: 40 },
        clear: { threshold: -28, ratio: 3,  knee: 25 },
        movie: { threshold: -24, ratio: 4,  knee: 30 },
        night: { threshold: -36, ratio: 8,  knee: 20 }
    };

    // 混响预设（duration秒, decay衰减系数）
    var REVERB_PRESETS = {
        none:   { duration: 0,    decay: 1 },
        room:   { duration: 0.5,  decay: 2 },
        hall:   { duration: 1.8,  decay: 2.5 },
        cinema: { duration: 1.2,  decay: 2.2 },
        plate:  { duration: 2.5,  decay: 1.5 }
    };

    function AudioFXEngine(options) {
        this.options = options || {};
        this.storageKey = this.options.storageKey || 'audio_fx_settings';

        this.ctx = null;
        this.source = null;
        this.mediaEl = null;
        this.volumeGetter = null;
        this.attached = false;

        // 节点集合
        this.nodes = {};
        this.geqNodes = [];   // 十段 GEQ 节点数组

        // 状态
        this.enabled = false;
        this.bypassed = false;
        this.effects = { bass: 0, vocal: 0, treble: 0, balance: 0 };
        this.geq = new Array(10).fill(0);  // 十段 GEQ 增益（dB）
        this.baseGain = { subBass: 0, bass: 0, midLow: 0, vocal: 0, treble: 0, air: 0 };
        this.reverbPreset = 'none';
        this.wetGain = 0;     // 混响湿度 0-1
        this.compProfile = 'none';
        // 高级效果参数
        this.stereoWidth = 0;       // 立体声拓宽 -100~100
        this.karaoke = false;       // 卡拉OK（人声消除）
        this.delayTime = 0;         // 延迟时间 0~500ms
        this.delayFeedback = 0;     // 延迟反馈 0~100
        this.chorusDepth = 0;       // 合唱深度 0~100
        this.chorusRate = 0;        // 合唱速率 0~100
        // ⚠ 噪声门默认必须是 -60（=门全开）。-60~0 滑块语义：-60=关闭，0=压得最狠
        //（_updateNoiseGate：t=0 → gain=0.05）。旧版默认写成 0 ⇒ 每次接入成功后
        // update() 把效果链压到 5% 音量——「点击音效 → 声音消失、按 A/B(恢复) 有声」
        // 的真凶（2026-09-29 实锤；上轮修复前接入失败反而绕过了这个雷）。
        this.noiseGateThreshold = -60; // 噪声门阈值 -60~0 dB
        this.multiCompLow = 0;      // 多段压缩 低频 0~100
        this.multiCompMid = 0;      // 多段压缩 中频 0~100
        this.multiCompHigh = 0;     // 多段压缩 高频 0~100
        this.transientAttack = 0;   // 瞬态起音 0~100
        this.transientSustain = 0;  // 瞬态延音 0~100

        // 可视化
        this.analyser = null;
        this.visualizerCanvas = null;
        this.visualizerRAF = null;
        this.visualizerData = null;

        // Loudness 监听
        this.loudnessTimer = null;

        // MediaElementAudioSourceNode 终身缓存（元素 → 节点）。
        // ⚠ WebAudio 规范：一个 media 元素终身只能 createMediaElementSource 一次，
        // disconnect() 也不会解绑——此前 _nativeFallback/_detachSource 把节点丢弃后，
        // 对同一元素重挂必抛 InvalidStateError → 落入 captureStream 兜底（暂停时无音轨
        // 再失败）→ 表现为"音效时好时坏"（2026-09-29 排查视频端失效缺陷 B）。
        // 用 WeakMap 缓存：元素被 GC 时缓存自动清理；重挂时复用旧节点重新 connect 新图。
        this._mesCache = typeof WeakMap === 'function' ? new WeakMap() : null;

        // 静默看护的模式标记：MES（createMediaElementSource）接管时 true。
        // MES 模式重定向不可逆——"回退原生"物理上不存在，拆图=永久静音，
        // 所以看护策略不同：只做 ctx 挂起恢复，不做无声回退（缺陷 C）。
        // ⚠ 上述"MES 不做无声回退"的策略已在缺陷 G（2026-09-29 第四轮）被用户实测推翻：
        // MES 模式同样会彻底无声且永不自愈，现已纳入检测并改为【源重建】自愈。
        this._mesWatch = false;
        // 自愈/降级通知钩子：页面可选接入（签名 onSelfHeal(ok){...}），用于给用户可见提示。
        // 不设则本引擎只是静默自愈，不打扰用户。
        this.onSelfHeal = null;
        // 自愈尝试计数（每次成功发声后归零，避免无限重建）
        this._healTries = 0;

        // resume 防重入辅助：接入流程挂起时（ctx.resume 未落定）的时间戳
        this._resumePendingAt = 0;
    }

    // 创建 AudioContext
    AudioFXEngine.prototype.init = function () {
        if (this.ctx) return true;
        try {
            var AC = global.AudioContext || global.webkitAudioContext;
            if (!AC) return false;
            this.ctx = new AC();
            return true;
        } catch (e) {
            console.warn('AudioFXEngine: AudioContext 初始化失败', e);
            return false;
        }
    };

    // 接入媒体元素
    // mediaEl: <video> 或 <audio> 元素
    // volumeGetter: 函数，返回当前音量 0-1
    // onDone: 回调函数(attachSuccess)，attach 完成后调用
    // 返回值：true=已接入（同步完成），false=未接入或异步进行中
    // 断开当前音频源与图（供"换元素 / 换 MediaStream"时重建）
    AudioFXEngine.prototype._detachSource = function () {
        this._stopSilenceWatch();
        this._stopHandlers();
        try { if (this.source) this.source.disconnect(); } catch (e) {}
        this._clearNodes();
        // ⚠ srcObject/captureStream 接管时元素被 muted=true（声音全走图）。
        // 拆图后若不恢复，重建流程一旦失败/中断（WebRTC 音轨未到、captureStream
        // 失败、元素被换走），元素将悬挂在静音状态 = "有画面没声音"且无人再管
        // （2026-09-29「点击音效 → 声音消失」排查中的防御加固）。
        // 不变式：谁 muted 谁恢复——拆图必恢复引擎自己改过的 muted。
        if (this._captureStreamMuted && this.mediaEl) {
            try { this.mediaEl.muted = this.mediaEl._savedMuted || false; } catch (e) {}
        }
        this._captureStreamMuted = false;
        this.source = null;
        this.mediaEl = null;
        this._attachedStream = null;
        this.attached = false;
    };

    AudioFXEngine.prototype.attach = function (mediaEl, volumeGetter, onDone) {
        if (!mediaEl || !this.ctx) {
            console.warn('AudioFXEngine.attach: mediaEl 或 AudioContext 不存在');
            if (onDone) onDone(false);
            return false;
        }

        // WebRTC（srcObject）场景：换画质 / 重建会话会替换 srcObject 指向**新的
        // MediaStream**，但 mediaEl 仍是同一个 <video>。此时音频图还连着旧流（已关闭）
        // → 永久无声，旧实现只能等静音看门狗 10s 后回退原生（音效丢失）。
        // 故：接入状态必须同时比对"当前媒体的流对象"。
        //
        // ⚠★ 缺陷 E（2026-09-29 第三轮实锤，"打开音效 → 声音消失/滑块无效/波浪图消失"真凶）：
        // 原判据写成 `this._attachedStream && this._attachedStream !== curSrc` ——
        // MES（createMediaElementSource）接管时 _attachedStream 恒为 null（falsy），
        // 于是这个守卫在"null → 有流"的关键跃迁上【完全不成立】：
        //   ① 页面加载时 srcObject 尚空（WebRTC 未建连）→ 走 MES 接管，缓存节点、_attachedStream=null
        //   ② WebRTC 建连成功 → videoEl.srcObject 挂上有音轨的 MediaStream
        //      （xgplayer_helper.js:311 建连后 300ms 自动再 attach 一次）
        //   ③ attach 进来：流变更守卫不成立 → 落到下面"已接入同一元素，跳过" → onDone(true)
        //      ⇒ 但图里连的是 MES 老节点，其数据源随 src 被 srcObject 替换而失效
        //        ⇒ 图内峰值恒 0 = 彻底无声，而 attached 恒 true 把所有重试都挡掉
        //   ④ 用户点音效/点预设/拖滑块：ensureAudioAttached 见 attached && mediaEl===videoEl
        //      直接 return；引擎内 `if(!this.attached) return` 也不拦 ⇒ 改的是死图节点
        //      ⇒ 听感零变化（"滑块无效"）；analyser 也是死节点 ⇒ 全零（"波浪图消失"）
        //   ⑤ 点 A/B（bypass）时 applyPreset 内部 setBypass→_updateBypass 走 bypass 支路，
        //      而 bypass 支路是 source→inputGain→bypassGain→outputSwitch… ——
        //      该支路连接建立在旧图上，用户最终靠重建触发（或再次 attach）恢复
        // 修正：把"元素接管模式(MES)"本身作为一个可比较的接入态，与"流对象"同等对待。
        //   - 之前是 MES（_attachedStream=null）而现在有流 → 必须重建为 srcObject 模式
        //   - 之前是某条流而现在流被换掉/清空 → 必须重建
        var curSrc = mediaEl.srcObject || null;
        var _mesBefore = !this._attachedStream;      // 旧态是否为 MES（无独立流）
        var _srcChanged = _mesBefore ? !!curSrc : (this._attachedStream !== curSrc);
        if (this.attached && this.mediaEl === mediaEl && _srcChanged) {
            console.log('[AudioFXEngine] 接入态变更（MES↔MediaStream / 换流），重建音频源',
                'mesBefore=' + _mesBefore, 'hasNewStream=' + !!curSrc);
            this._detachSource();
            if (onDone) { /* 重建完成后由下面的流程回调 */ }
        }

        // 已接入同一元素（且流未变）：确保 context running 后回调 true
        if (this.attached && this.source && this.mediaEl === mediaEl &&
            this._attachedStream === curSrc) {
            if (this.ctx.state === 'suspended') {
                this.ctx.resume().then(function () {
                    if (onDone) onDone(true);
                }).catch(function () {
                    if (onDone) onDone(true);  // 即使 resume 失败，节点仍然存在
                });
                return true;  // 已接入，返回 true
            }
            if (onDone) onDone(true);
            return true;
        }

        // 防重入：同一元素正在接入中，跳过后续并行请求
        if (this._attachPending) {
            console.warn('[AudioFXEngine] 接入中，跳过重复请求');
            if (onDone) setTimeout(function() { onDone(false); }, 0);
            return false;
        }
        // 已接入同一元素且接入态一致，跳过（注意：此处同样要比对 _attachedStream，
        // 否则 MES 接管后 srcObject 出现时会被误判为"已接入"而永久跳过 —— 缺陷 E）
        if (this.attached && this.mediaEl === mediaEl && this._attachedStream === curSrc) {
            if (onDone) setTimeout(function() { onDone(true); }, 0);
            return true;
        }
        // 已存在 source（换元素 / 换流 / 换接入模式），先断开重建
        // 注意：一旦 createMediaElementSource 被调用过，该 mediaEl 无法再次被
        // createMediaElementSource 接管；但 MediaStreamSource 可以随时重建，
        // 所以"同一元素的流被更换"（WebRTC 换画质）也必须走这里重建。
        if (this.source && (this.mediaEl !== mediaEl ||
            this._attachedStream !== (mediaEl.srcObject || null))) {
            this._detachSource();
        }

        this._attachPending = true;
        this._resumePendingAt = Date.now();
        var self = this;
        var doAttach = function () {
            // 幂等守卫：resume 挂起期间锁被超时兜底释放、后继重试可能已先行接入。
            // 此时原 resume promise 落定又会跑一次 doAttach —— 不守卫会对同一元素
            // 走两遍接入（第二次 createMediaElementSource 抛 InvalidStateError 落入
            // captureStream 分支，把好好的 MES 接管搞成 captureStream）。
            if (self.attached && self.source && self.mediaEl === mediaEl) {
                self._attachPending = false;
                self._resumePendingAt = 0;
                if (onDone) onDone(true);
                return;
            }
            // 优先使用 createMediaElementSource（性能最优，零额外开销，自动跟随暂停/播放）
            if (!mediaEl.srcObject) {
                try {
                    // 元素终身绑定缓存：曾接入过的元素直接复用旧 MediaElementSourceNode
                    // （重挂时旧图已被 _detachSource/_nativeFallback disconnect，
                    //  下方 _buildGraph 会把缓存节点 connect 进新图 —— 节点可复用）
                    var cached = self._mesCache ? self._mesCache.get(mediaEl) : null;
                    if (cached) {
                        try { cached.disconnect(); } catch (e) {}
                        self.source = cached;
                        console.log('[AudioFXEngine] 复用已有 MediaElementSourceNode 重挂');
                    } else {
                        self.source = self.ctx.createMediaElementSource(mediaEl);
                        if (self._mesCache) self._mesCache.set(mediaEl, self.source);
                    }
                    self.mediaEl = mediaEl;
                    self._attachedStream = null;   // 元素接管模式：无独立流对象
                    self.volumeGetter = volumeGetter || function () { return mediaEl.volume !== undefined ? mediaEl.volume : 1; };
                    self._buildGraph();
                    self.attached = true;
                    self.enabled = true;
                    self.update();
                    self._startLoudnessWatch();
                    if (self.visualizerCanvas) self._startVisualizer();
                    console.log('[AudioFXEngine] 已接入媒体元素:', mediaEl.tagName, 'src=', (mediaEl.src || '').slice(0, 80));
                    self._mesWatch = true;         // MES 模式：重定向不可逆，看护只做挂起恢复
                    self._startSilenceWatch();
                    self._attachPending = false;
                    self._resumePendingAt = 0;
                    if (onDone) onDone(true);
                    return;
                } catch (e) {
                    // createMediaElementSource 失败且无缓存可用（罕见：非 WebAudio 支持的元素）
                    console.warn('[AudioFXEngine] MediaElementSource 接管失败，尝试流兜底:', e && e.message);
                    self.source = null;
                    /* fall through to srcObject 路径 */
                }
            }
            // srcObject 模式（WebRTC）：直接取 MediaStream 的音频轨道，不走 captureStream
            // captureStream 每帧要从渲染输出中抓取数据，高码率下 CPU 开销大
            // 音频轨可能在建连后稍晚才 add 进 MediaStream（本软件 WebRTC 推流即如此）：
            // 首次无音轨时不判失败，改轮询等待音轨出现再接管（否则视频原声直出、音效调了无效）
            var _doSrcObject = function (ms) {
                self.source = self.ctx.createMediaStreamSource(ms);
                self.mediaEl = mediaEl;
                self._attachedStream = ms;   // 记住所接的流：换流时必须重建（否则永久无声）
                self.volumeGetter = volumeGetter || function () { return mediaEl.volume !== undefined ? mediaEl.volume : 1; };
                // 直接接管 MediaStream 时元素原生音频仍会输出，手动静音
                if (!self._captureStreamMuted) mediaEl._savedMuted = mediaEl.muted;
                mediaEl.muted = true;
                self._captureStreamMuted = true;
                self._buildGraph();
                self.attached = true;
                self.enabled = true;
                self.update();
                self._startLoudnessWatch();
                if (self.visualizerCanvas) self._startVisualizer();
                // srcObject 模式：用 ctx.suspend/resume 替代 gain 控制
                // 原因：gain=0 时 MediaStreamSourceNode 仍在消费流数据，恢复播放时
                // 已消费的音频数据不可回退，导致视频 currentTime 被迫前跳对齐。
                // suspend 会完全停止 AudioContext 处理，SourceNode 不再拉取流数据。
                self._pauseHandler = function() { try { self.ctx.suspend(); } catch(e) {} };
                self._playHandler = function() {
                    try { self.ctx.resume().catch(function() {}); } catch(e) {}
                };
                mediaEl.addEventListener('pause', self._pauseHandler);
                mediaEl.addEventListener('play', self._playHandler);
                console.log('[AudioFXEngine] 已通过 MediaStream 直接接入（srcObject 模式）');
                self._mesWatch = false;
                self._attachPending = false;
                self._resumePendingAt = 0;
                self._startSilenceWatch();
                if (onDone) onDone(true);
            };
            try {
                var ms = mediaEl.srcObject;
                if (!ms || typeof ms.getAudioTracks !== 'function') throw new Error('无 MediaStream');
                var audioTracks = ms.getAudioTracks();
                if (!audioTracks.length) {
                    // WebRTC 音频轨尚未到位：轮询等待（最多 12s），到点仍无音轨才尝试 captureStream 兜底
                    console.log('[AudioFXEngine] 等待 MediaStream 音频轨就绪后接管…');
                    self._attachPending = false;            // 释放锁，允许后续重试
                    if (!self._waitAudioTimer) {
                        var _tries = 0;
                        self._waitAudioTimer = setInterval(function () {
                            _tries++;
                            try {
                                var m2 = mediaEl.srcObject;
                                if (m2 && typeof m2.getAudioTracks === 'function' &&
                                    m2.getAudioTracks().length) {
                                    clearInterval(self._waitAudioTimer);
                                    self._waitAudioTimer = null;
                                    if (self.mediaEl !== mediaEl || !self.attached) {
                                        self._attachPending = true;
                                        try { _doSrcObject(m2); } catch (e) {
                                            console.warn('[AudioFXEngine] 等待后接入失败:', e && e.message);
                                            self._attachPending = false;
                                            if (onDone) onDone(false);
                                        }
                                    }
                                } else if (_tries >= 24) {
                                    clearInterval(self._waitAudioTimer);
                                    self._waitAudioTimer = null;
                                    self._attachPending = true;
                                    tryCapture();          // 超时仍无音轨 → captureStream 兜底尝试
                                }
                            } catch (e) { /* ignore */ }
                        }, 500);
                    }
                    if (onDone) setTimeout(function () { onDone(false); }, 0);
                    return;
                }
                _doSrcObject(ms);
            } catch (e2) {
                // 最后的兜底：captureStream
                tryCapture();
            }
        };

        var tryCapture = function () {
            try {
                if (typeof mediaEl.captureStream !== 'function') throw new Error('captureStream 不支持');
                var st = mediaEl.captureStream();
                if (!st || !st.getAudioTracks || !st.getAudioTracks().length) throw new Error('captureStream 无音频轨道');
                self.source = self.ctx.createMediaStreamSource(st);
                self.mediaEl = mediaEl;
                self.volumeGetter = volumeGetter || function () { return mediaEl.volume !== undefined ? mediaEl.volume : 1; };
                mediaEl._savedMuted = mediaEl.muted;
                mediaEl.muted = true;
                self._captureStreamMuted = true;
                self._buildGraph();
                self.attached = true;
                self.enabled = true;
                self.update();
                self._startLoudnessWatch();
                if (self.visualizerCanvas) self._startVisualizer();
                self._pauseHandler = function () { try { self.ctx.suspend(); } catch (e) {} };
                self._playHandler = function () { try { self.ctx.resume().catch(function () {}); } catch (e) {} };
                mediaEl.addEventListener('pause', self._pauseHandler);
                mediaEl.addEventListener('play', self._playHandler);
                console.log('[AudioFXEngine] 已通过 captureStream 兜底接入');
                self._attachPending = false;
                self._startSilenceWatch();
                if (onDone) onDone(true);
            } catch (e3) {
                console.error('[AudioFXEngine] 接入失败:', e3 && e3.message ? e3.message : e3);
                self._stopSilenceWatch();
                self._stopHandlers();
                self.attached = false;
                self.source = null;
                self.mediaEl = null;
                if (mediaEl) { try { mediaEl.muted = mediaEl._savedMuted || false; } catch (e) {} }
                self._captureStreamMuted = false;
                self._attachPending = false;
                self._resumePendingAt = 0;
                if (onDone) onDone(false);
            }
        };
        // 关键：必须等 AudioContext 真正 resume 后再 createMediaElementSource，
        // 否则在 suspended 状态下接管 media 元素会导致视频静音
        if (this.ctx.state === 'suspended') {
            var resumed = false;
            this.ctx.resume().then(function () {
                resumed = true;
                console.log('[AudioFXEngine] AudioContext 已恢复 (state=' + self.ctx.state + ')，开始接入');
                doAttach();
            }).catch(function (err) {
                // ⚠ 缺陷 A 修复（2026-09-29）：resume 被拒绝（autoplay 策略/iOS interrupted）
                // 时此前不清 _attachPending —— 锁永久 true，之后所有重试（play 事件、面板、
                // 手势）全被"接入中，跳过重复请求"静默吞掉 ⇒ 视频端音效"失效也不报错"的主因。
                resumed = true;
                console.warn('[AudioFXEngine] AudioContext resume 失败，释放接入锁等待下次手势重试:', err);
                self._attachPending = false;
                self._resumePendingAt = 0;
                if (onDone) onDone(false);
            });
            // 挂起超时兜底：autoplay 策略阻塞时 resume promise 可能长时间 pending
            // （等用户手势才落定）。期间锁一直被占，后续手势内的重试 attach 会被吞。
            // 2.5s 未落定 → 先释放锁让重试能进来；原 promise 落定时 doAttach 有幂等守卫，
            // 先后两次接入只生效一次。
            setTimeout(function () {
                if (!resumed && self._attachPending && self.mediaEl !== mediaEl) {
                    console.log('[AudioFXEngine] resume 挂起超时，释放接入锁等待手势重试');
                    self._attachPending = false;
                }
            }, 2500);
            return false;
        } else {
            this._resumePendingAt = 0;
            doAttach();
            return this.attached;
        }
    };

    // 构建完整音频图
    // srcObject/captureStream 接管后无声健康看护：
    // 接管会把 mediaEl 静音并让声音完全走 AudioContext。若 ctx 处于 suspended（真实浏览器
    // 常见：auto-attach 的 resume 不在用户手势内被拒）或图内无信号，用户会"有画面没声音"。
    // 看护规则：视频正在播放(非用户暂停)时，若 ctx 挂起无法恢复、或图内持续无声超过阈值，
    // 自动断开接管并恢复元素原生静音状态 → 声音回到扬声器（音效暂时失效，下次操作音效面板会重新接入）。
    AudioFXEngine.prototype._startSilenceWatch = function () {
        this._stopSilenceWatch();
        var self = this;
        var suspendedCnt = 0;
        var silentCnt = 0;
        this._silenceTimer = setInterval(function () {
            // 看护两种模式：① srcObject/captureStream（元素被 muted，声音全走图）
            // ② MES（_mesWatch）——元素音频被重定向进图，ctx 挂起 = 无声且无人管
            //（缺陷 C 修复：此前 MES 模式根本不启动看护，切后台/蓝牙切换后 ctx 被
            //  系统挂起 → 视频播放中突然无声，无恢复无提示）
            if (!self.attached || (!self._captureStreamMuted && !self._mesWatch)) {
                self._stopSilenceWatch();
                return;
            }
            var el = self.mediaEl;
            if (!el) {
                self._stopSilenceWatch();
                return;
            }
            // MediaStream 被更换（WebRTC 换画质/重建会话）：旧图连的是已关闭的流 →
            // 画面有、声音无。这里主动重建源，比"等 10s 静音阈值回退原生"快且不丢音效。
            if (self._attachedStream && el.srcObject && el.srcObject !== self._attachedStream) {
                console.log('[AudioFXEngine] 检测到 MediaStream 更换，自动重建音频源');
                var getter = self.volumeGetter;
                self._detachSource();
                self.attach(el, getter, null);
                return;
            }
            if (el.paused) {          // 用户暂停：保持 ctx 挂起是预期的，不算故障
                suspendedCnt = 0;
                silentCnt = 0;
                return;
            }
            var ctx = self.ctx;
            if (ctx && ctx.state === 'suspended') {
                suspendedCnt++;
                // 尝试在可运行时机恢复；连续 3 次(3s)仍挂起 → 回退原生
                ctx.resume().catch(function () {});
                if (suspendedCnt >= 3) {
                    if (self._mesWatch) {
                        // MES 模式不能走 _nativeFallback：重定向不可逆，拆图 = 永久静音。
                        // 保持接入，持续低频重试 resume（用户任何手势/播放事件也会触发恢复）。
                        suspendedCnt = 0;
                        console.warn('[AudioFXEngine] MES 接管中 ctx 挂起，持续重试恢复（不可回退原生）');
                    } else {
                        console.warn('[AudioFXEngine] AudioContext 播放中持续挂起，回退原生播放');
                        self._nativeFallback();
                    }
                }
                return;
            }
            suspendedCnt = 0;
            // ctx 运行中但图内无声：用内联 analyser 检测（静音内容会误报，需连续多秒）。
            //
            // ⚠★ 缺陷 G（2026-09-29 第四轮）：此处原本是
            //        if (!self._mesWatch && ...)      ← MES 模式被完全排除在检测之外
            //    理由是注释里那句"MES 模式无声多半是视频本身没声" —— 用户实测推翻：
            //    原始文件播放走的正是 MES 模式，点预设后确实会彻底无声且【永不自愈】。
            //    再加上 suspended 分支对 MES 只 console.warn 不恢复 ⇒ MES 是一个
            //    "静了就没人管"的结构性盲区。
            //    修正：
            //      ① 检测不区分模式；
            //      ② MES 不采用拆图回退（重定向不可逆，拆图=永久静音），改为
            //         【源重建 + 图重建】自愈 —— _mesCache 会复用同一个
            //         MediaElementSourceNode，重建是安全的；
            //      ③ 自愈前后把完整状态写进 window.__fxDiag（环形，40 条），
            //         用户在现场 console 里 JSON.stringify(window.__fxDiag) 即可取证。
            if (self.analyser && el.readyState >= 2 && !self._isElIntentionallyQuiet(el)) {
                // ⚠★ 缺陷 H（2026-09-29 第四轮，由单元测试 G 暴露）：
                //   原判据用 getByteFrequencyData 求和并断言 `s === 0`，但该 analyser 的
                //   smoothingTimeConstant=0.8 —— 每次读取只把上一帧衰减 20%，而看护
                //   【每秒才读一次】⇒ 从有声到读数归零需要几十秒，期间 s 恒 > 0
                //   ⇒ "连续 10s 无声"永远不成立 ⇒ 看护存在但从不救人（与用户
                //      "点恢复按钮才有声"完全吻合：只能靠人手把它拉回）。
                //   修正：改用【无平滑】的线性时域数据 + 极小阈值，一次读取即可判定。
                var td = new Float32Array(self.analyser.fftSize);
                self.analyser.getFloatTimeDomainData(td);
                var pmax = 0;
                for (var i2 = 0; i2 < td.length; i2++) {
                    var a2 = Math.abs(td[i2]);
                    if (a2 > pmax) pmax = a2;
                }
                if (pmax < 5e-4) {          // ≈ -66 dBFS，远低于任何真实内容
                    silentCnt++;
                    if (silentCnt === 3) self._pushFxDiag('silent3s');   // 留证据，先不动手
                    if (silentCnt >= 8) {   // 连续 ~8s 播放中零输出 → 自愈
                        silentCnt = 0;
                        self._pushFxDiag('beforeHeal');
                        if (typeof self._healTries !== 'number') self._healTries = 0;
                        self._healTries++;
                        if (self._healTries > 3) {
                            // 连重建三次都救不回来：不再折腾，切直通并停止看护，
                            // 由 onSelfHeal 回调通知页面提示用户（避免出现"永久无声无人说"）
                            console.error('[AudioFXEngine] 连续自愈失败，降级为旁路直通');
                            try { self.setBypass(true); } catch (e) {}
                            self._pushFxDiag('healGiveUp');
                            self._stopSilenceWatch();
                            if (typeof self.onSelfHeal === 'function') {
                                try { self.onSelfHeal(false); } catch (e) {}
                            }
                            return;
                        }
                        console.warn('[AudioFXEngine] 接管后播放中持续无声(8s)，自愈重建音频源（' +
                            (self._mesWatch ? 'MES' : 'stream') + '模式，第 ' + self._healTries + ' 次）');
                        if (self._mesWatch) {
                            var getter = self.volumeGetter;
                            var elRef = el;
                            self._detachSource();
                            try {
                                if (self.ctx && self.ctx.state === 'suspended') {
                                    self.ctx.resume().catch(function () {});
                                }
                            } catch (e) {}
                            self.attach(elRef, getter, function (ok) {
                                self._pushFxDiag('afterHeal:' + ok);
                                try { if (ok) self.update(); } catch (e) {}
                                if (typeof self.onSelfHeal === 'function') {
                                    try { self.onSelfHeal(!!ok); } catch (e) {}
                                }
                            });
                        } else {
                            self._nativeFallback();
                            if (typeof self.onSelfHeal === 'function') {
                                try { self.onSelfHeal(true); } catch (e) {}
                            }
                        }
                    }
                } else {
                    silentCnt = 0;
                    self._healTries = 0;
                }
            }
        }, 1000);
    };

    // 元素自身被刻意静音/音量为 0 时，图内无声是预期行为，不算故障
    AudioFXEngine.prototype._isElIntentionallyQuiet = function (el) {
        try {
            // srcObject/captureStream 模式元素本来就被 muted=true（声音全走图），不算静音
            if (!this._captureStreamMuted && el.muted) return true;
            if (typeof el.volume === 'number' && el.volume === 0) return true;
        } catch (e) {}
        return false;
    };

    // 现场取证：把引擎全状态打进 window.__fxDiag（环形缓冲区）+ 控制台。
    // 用户在真机上复现「声音消失」后，只要执行
    //   JSON.stringify(window.__fxDiag)
    // 把结果发回来，就能精确定位是"接错元素 / ctx 挂起 / 增益被归零 / 源已死"中的哪一种。
    AudioFXEngine.prototype._pushFxDiag = function (stage) {
        try {
            if (typeof window === 'undefined') return;
            if (!window.__fxDiag) window.__fxDiag = [];
            var el = this.mediaEl;
            var n = this.nodes || {};
            var g = {};
            ['inputGain', 'bypassGain', 'processedGain', 'outputSwitch', 'noiseGate',
             'master', 'karaokeGain', 'swMid', 'swSide', 'dryGain', 'wetGain'].forEach(function (k) {
                try { g[k] = n[k] ? Math.round(n[k].gain.value * 1000) / 1000 : null; } catch (e) {}
            });
            var rec = {
                t: new Date().toISOString(),
                stage: stage,
                attached: this.attached,
                mesWatch: !!this._mesWatch,
                capMuted: !!this._captureStreamMuted,
                bypassed: this.bypassed,
                ctx: this.ctx ? this.ctx.state : null,
                ctxRate: this.ctx ? this.ctx.sampleRate : null,
                srcType: this.source ? this.source.constructor.name : null,
                hasAttachedStream: !!this._attachedStream,
                sameEl: el ? this.mediaEl === el : null,
                healTries: this._healTries || 0,
                el: el ? {
                    tag: el.tagName,
                    paused: el.paused,
                    muted: el.muted,
                    vol: el.volume,
                    readyState: el.readyState,
                    curTime: Math.round((el.currentTime || 0) * 10) / 10,
                    hasSrcObj: !!el.srcObject,
                    inDoc: document.contains ? document.contains(el) : null,
                    src: (el.currentSrc || '').slice(-70)
                } : null,
                gain: g
            };
            window.__fxDiag.push(rec);
            if (window.__fxDiag.length > 40) window.__fxDiag.shift();
            console.warn('[AudioFXEngine][FXDIAG] ' + stage + ' ' + JSON.stringify(rec));
        } catch (e) {}
    };

    AudioFXEngine.prototype._stopSilenceWatch = function () {
        if (this._silenceTimer) {
            clearInterval(this._silenceTimer);
            this._silenceTimer = null;
        }
    };

    // 断开接管、恢复元素原生静音状态（只恢复引擎自己改的 muted）
    AudioFXEngine.prototype._nativeFallback = function () {
        // ⚠ MES（createMediaElementSource）模式禁止走到下面的拆图逻辑：
        // 元素音频一旦被重定向进图就不可逆，source.disconnect() 后图内无下游 =
        // 永久静音（"恢复原生扬声器输出"物理上不存在）。正确姿势：图保持连接，
        // 切 bypass 直通（A/B 旁路），效果暂时失效但声音一定在；恢复交给
        // applyPreset/面板操作（内部 setBypass(false)）。
        if (this.source && !this._attachedStream) {
            this._stopSilenceWatch();
            this._stopHandlers();
            this.attached = true;          // 图还连着，元素还在接管中
            try { this.setBypass(true); } catch (e) {}
            console.warn('[AudioFXEngine] MES 接管降级为 bypass 直通（保持声音，等待恢复时机）');
            return;
        }
        this._stopSilenceWatch();
        this._stopHandlers();
        try { if (this.source) this.source.disconnect(); } catch (e) {}
        try { this._clearNodes(); } catch (e) {}
        if (this.mediaEl) {
            try {
                this.mediaEl.muted = this.mediaEl._savedMuted || false;
            } catch (e) {}
        }
        this.source = null;
        this.mediaEl = null;
        this.attached = false;
        this._captureStreamMuted = false;
        this.enabled = false;
    };

    AudioFXEngine.prototype._stopHandlers = function () {
        if (this.mediaEl) {
            try {
                if (this._pauseHandler) this.mediaEl.removeEventListener('pause', this._pauseHandler);
                if (this._playHandler) this.mediaEl.removeEventListener('play', this._playHandler);
            } catch (e) {}
        }
        this._pauseHandler = null;
        this._playHandler = null;
    };

    AudioFXEngine.prototype._buildGraph = function () {
        var ctx = this.ctx;
        var n = this.nodes = {};

        // ===== 输入切换（A/B bypass） =====
        n.inputGain = ctx.createGain(); n.inputGain.gain.value = 1;
        n.bypassGain = ctx.createGain(); n.bypassGain.gain.value = 0;
        n.processedGain = ctx.createGain(); n.processedGain.gain.value = 1;
        n.outputSwitch = ctx.createGain(); n.outputSwitch.gain.value = 1;

        // ===== 噪声门 =====
        n.noiseGate = ctx.createGain(); n.noiseGate.gain.value = 1;

        // ===== 五段 EQ =====
        n.subBass = ctx.createBiquadFilter();
        n.subBass.type = 'lowshelf'; n.subBass.frequency.value = 80; n.subBass.gain.value = 0;
        n.bass = ctx.createBiquadFilter();
        n.bass.type = 'peaking'; n.bass.frequency.value = 200; n.bass.Q.value = 0.9; n.bass.gain.value = 0;
        n.midLow = ctx.createBiquadFilter();
        n.midLow.type = 'peaking'; n.midLow.frequency.value = 500; n.midLow.Q.value = 0.8; n.midLow.gain.value = 0;
        n.vocal = ctx.createBiquadFilter();
        n.vocal.type = 'peaking'; n.vocal.frequency.value = 1500; n.vocal.Q.value = 0.7; n.vocal.gain.value = 0;
        n.treble = ctx.createBiquadFilter();
        n.treble.type = 'peaking'; n.treble.frequency.value = 4000; n.treble.Q.value = 0.8; n.treble.gain.value = 0;
        n.air = ctx.createBiquadFilter();
        n.air.type = 'highshelf'; n.air.frequency.value = 10000; n.air.gain.value = 0;

        // ===== 十段 GEQ =====
        this.geqNodes = [];
        for (var i = 0; i < GEQ_BANDS.length; i++) {
            var f = ctx.createBiquadFilter();
            f.type = 'peaking';
            f.frequency.value = GEQ_BANDS[i];
            f.Q.value = 1.41;
            f.gain.value = 0;
            this.geqNodes.push(f);
        }

        // ===== 多段压缩器（三分频） =====
        n.mcLowpass = ctx.createBiquadFilter(); n.mcLowpass.type = 'lowpass'; n.mcLowpass.frequency.value = 300;
        n.mcBandpass = ctx.createBiquadFilter(); n.mcBandpass.type = 'bandpass'; n.mcBandpass.frequency.value = 1500; n.mcBandpass.Q.value = 0.7;
        n.mcHighpass = ctx.createBiquadFilter(); n.mcHighpass.type = 'highpass'; n.mcHighpass.frequency.value = 4000;
        n.mcCompL = ctx.createDynamicsCompressor(); n.mcCompL.threshold.value = -24; n.mcCompL.ratio.value = 3;
        n.mcCompM = ctx.createDynamicsCompressor(); n.mcCompM.threshold.value = -24; n.mcCompM.ratio.value = 3;
        n.mcCompH = ctx.createDynamicsCompressor(); n.mcCompH.threshold.value = -24; n.mcCompH.ratio.value = 3;
        n.mcMerge = ctx.createGain(); n.mcMerge.gain.value = 1;

        // ===== 瞬态塑形器 =====
        n.tsAttack = ctx.createWaveShaper();
        n.tsAttack.curve = new Float32Array([0, 0.5, 1]); // 默认线性
        n.tsSustain = ctx.createGain(); n.tsSustain.gain.value = 1;
        n.tsMerge = ctx.createGain(); n.tsMerge.gain.value = 1;

        // ===== 压缩器 =====
        n.comp = ctx.createDynamicsCompressor();
        n.comp.threshold.value = -24; n.comp.knee.value = 30;
        n.comp.ratio.value = 3; n.comp.attack.value = 0.003; n.comp.release.value = 0.25;

        // ===== 合唱/镶边 =====
        n.chorusDelay = ctx.createDelay(0.1); n.chorusDelay.delayTime.value = 0.005;
        n.chorusLFO = ctx.createOscillator(); n.chorusLFO.frequency.value = 0.5; n.chorusLFO.type = 'sine';
        n.chorusDepth = ctx.createGain(); n.chorusDepth.gain.value = 0;
        n.chorusDry = ctx.createGain(); n.chorusDry.gain.value = 1;
        n.chorusWet = ctx.createGain(); n.chorusWet.gain.value = 0;
        n.chorusMerge = ctx.createGain(); n.chorusMerge.gain.value = 1;
        n.chorusLFO.connect(n.chorusDepth);
        n.chorusDepth.connect(n.chorusDelay.delayTime);
        n.chorusLFO.start();

        // ===== 延迟/回声 =====
        n.delayNode = ctx.createDelay(1); n.delayNode.delayTime.value = 0.2;
        n.delayFeedback = ctx.createGain(); n.delayFeedback.gain.value = 0;
        n.delayDry = ctx.createGain(); n.delayDry.gain.value = 1;
        n.delayWet = ctx.createGain(); n.delayWet.gain.value = 0;
        n.delayMerge = ctx.createGain(); n.delayMerge.gain.value = 1;

        // ===== 立体声拓宽 =====
        n.swSplitter = ctx.createChannelSplitter(2);
        n.swMid = ctx.createGain(); n.swMid.gain.value = 1;
        n.swSide = ctx.createGain(); n.swSide.gain.value = 0;
        n.swMerger = ctx.createChannelMerger(2);

        // ===== 卡拉OK =====
        n.karaokeGain = ctx.createGain(); n.karaokeGain.gain.value = 1;

        // ===== 卷积混响 =====
        n.reverb = ctx.createConvolver();
        n.reverb.buffer = this._generateIR('none');
        n.dryGain = ctx.createGain(); n.dryGain.gain.value = 1;
        n.wetGain = ctx.createGain(); n.wetGain.gain.value = 0;
        n.reverbMerge = ctx.createGain(); n.reverbMerge.gain.value = 1;

        // ===== 声道平衡 =====
        n.splitter = ctx.createChannelSplitter(2);
        n.leftGain = ctx.createGain(); n.leftGain.gain.value = 1;
        n.rightGain = ctx.createGain(); n.rightGain.gain.value = 1;
        n.merger = ctx.createChannelMerger(2);

        // ===== 主增益 + 限幅器 + 分析仪 =====
        n.master = ctx.createGain(); n.master.gain.value = 1;
        n.limiter = ctx.createDynamicsCompressor();
        n.limiter.threshold.value = -1; n.limiter.knee.value = 0;
        n.limiter.ratio.value = 20; n.limiter.attack.value = 0.001; n.limiter.release.value = 0.1;
        n.analyser = ctx.createAnalyser();
        n.analyser.fftSize = 256;
        n.analyser.smoothingTimeConstant = 0.8;
        this.analyser = n.analyser;

        // ===== 连接信号流 =====
        // 处理链顺序：
        // inputGain → noiseGate → EQ → GEQ → multiComp → transientShaper → comp
        // → chorus → delay → stereoWidener → karaoke → reverb → balance → processedGain
        this.source.connect(n.inputGain);
        n.inputGain.connect(n.bypassGain);
        n.bypassGain.connect(n.outputSwitch);

        // 处理链起点
        n.inputGain.connect(n.noiseGate);
        n.noiseGate.connect(n.subBass);
        n.subBass.connect(n.bass);
        n.bass.connect(n.midLow);
        n.midLow.connect(n.vocal);
        n.vocal.connect(n.treble);
        n.treble.connect(n.air);

        // GEQ
        var lastEq = n.air;
        for (var j = 0; j < this.geqNodes.length; j++) {
            lastEq.connect(this.geqNodes[j]);
            lastEq = this.geqNodes[j];
        }

        // 多段压缩：三分频后各自压缩再混合
        lastEq.connect(n.mcLowpass);
        lastEq.connect(n.mcBandpass);
        lastEq.connect(n.mcHighpass);
        n.mcLowpass.connect(n.mcCompL);
        n.mcBandpass.connect(n.mcCompM);
        n.mcHighpass.connect(n.mcCompH);
        n.mcCompL.connect(n.mcMerge);
        n.mcCompM.connect(n.mcMerge);
        n.mcCompH.connect(n.mcMerge);

        // 瞬态塑形
        n.mcMerge.connect(n.tsAttack);
        n.tsAttack.connect(n.tsMerge);
        n.mcMerge.connect(n.tsSustain);
        n.tsSustain.connect(n.tsMerge);

        // 压缩器
        n.tsMerge.connect(n.comp);

        // 合唱
        n.comp.connect(n.chorusDry);
        n.comp.connect(n.chorusDelay);
        n.chorusDelay.connect(n.chorusWet);
        n.chorusDry.connect(n.chorusMerge);
        n.chorusWet.connect(n.chorusMerge);

        // 延迟
        n.chorusMerge.connect(n.delayDry);
        n.chorusMerge.connect(n.delayNode);
        n.delayNode.connect(n.delayWet);
        // 反馈回路
        n.delayNode.connect(n.delayFeedback);
        n.delayFeedback.connect(n.delayNode);
        n.delayDry.connect(n.delayMerge);
        n.delayWet.connect(n.delayMerge);

        // 立体声拓宽（Mid/Side）
        n.delayMerge.connect(n.swSplitter);
        // M = L+R, S = L-R（通过增益矩阵实现）
        n.swSplitter.connect(n.swMid, 0);
        n.swSplitter.connect(n.swMid, 1);
        // Side: L 正相, R 反相
        n.swSplitter.connect(n.swSide, 0);
        var swInv = ctx.createGain(); swInv.gain.value = -1;
        n.swSplitter.connect(swInv, 1);
        swInv.connect(n.swSide);
        n.swSide.connect(n.swMerger, 0, 0);
        n.swMid.connect(n.swMerger, 0, 0);
        n.swMid.connect(n.swMerger, 0, 1);
        n.swSide.connect(n.swMerger, 0, 1);

        // 卡拉OK（可选：静音 Mid = 消除人声）
        n.swMerger.connect(n.karaokeGain);

        // 混响
        n.karaokeGain.connect(n.dryGain);
        n.karaokeGain.connect(n.reverb);
        n.reverb.connect(n.wetGain);
        n.dryGain.connect(n.reverbMerge);
        n.wetGain.connect(n.reverbMerge);

        // 声道平衡
        n.reverbMerge.connect(n.splitter);
        n.splitter.connect(n.leftGain, 0);
        n.splitter.connect(n.rightGain, 1);
        n.leftGain.connect(n.merger, 0, 0);
        n.rightGain.connect(n.merger, 0, 1);
        n.merger.connect(n.processedGain);

        // processedGain → outputSwitch
        n.processedGain.connect(n.outputSwitch);

        // outputSwitch → master → limiter → analyser → destination
        n.outputSwitch.connect(n.master);
        n.master.connect(n.limiter);
        n.limiter.connect(n.analyser);
        n.analyser.connect(ctx.destination);
    };

    // 清理节点
    AudioFXEngine.prototype._clearNodes = function () {
        Object.keys(this.nodes).forEach(function (k) {
            try { this.nodes[k].disconnect(); } catch (e) {}
        }.bind(this));
        this.geqNodes.forEach(function (n) { try { n.disconnect(); } catch (e) {} });
        if (this._pauseGain) { try { this._pauseGain.disconnect(); } catch (e) {} }
        this.nodes = {};
        this.geqNodes = [];
        this._pauseGain = null;
    };

    // 程序生成脉冲响应（无需外部文件）
    AudioFXEngine.prototype._generateIR = function (preset) {
        var p = REVERB_PRESETS[preset] || REVERB_PRESETS.none;
        if (p.duration === 0) return null;
        var ctx = this.ctx;
        var sampleRate = ctx.sampleRate;
        var length = Math.floor(sampleRate * p.duration);
        var ir = ctx.createBuffer(2, length, sampleRate);
        for (var ch = 0; ch < 2; ch++) {
            var data = ir.getChannelData(ch);
            for (var i = 0; i < length; i++) {
                // 指数衰减白噪声
                data[i] = (Math.random() * 2 - 1) * Math.pow(1 - i / length, p.decay);
            }
        }
        return ir;
    };

    // ===== 更新所有参数 =====
    AudioFXEngine.prototype.update = function () {
        if (!this.attached) return;
        this._updateEq();
        this._updateGEQ();
        this._updateBalance();
        this._updateBypass();
        this._applyCompProfile();
        this._applyReverb();
        this._updateNoiseGate();
        this._updateMultiComp();
        this._updateTransientShaper();
        this._updateChorus();
        this._updateDelay();
        this._updateStereoWidth();
        this._updateKaraoke();
    };

    // ===== 高级效果更新 =====
    AudioFXEngine.prototype._updateNoiseGate = function () {
        if (!this.attached) return;
        try {
            var t = this.noiseGateThreshold;
            var n = this.nodes;
            if (t <= -60) {
                n.noiseGate.gain.value = 1;
            } else {
                // 阈值越高（越接近0），增益越低（门限压得越狠）
                var gain = 1 - Math.pow(Math.abs(t + 60) / 60, 2) * 0.95;
                n.noiseGate.gain.value = Math.max(0.05, gain);
            }
        } catch (e) {}
    };

    AudioFXEngine.prototype._updateMultiComp = function () {
        if (!this.attached) return;
        try {
            var n = this.nodes;
            var l = this.multiCompLow / 100, m = this.multiCompMid / 100, h = this.multiCompHigh / 100;
            // 0 时 bypass（阈值极高 = 不压缩），100 时阈值 -60dB = 强压缩
            if (l === 0) { n.mcCompL.threshold.value = 0; } else { n.mcCompL.threshold.value = -l * 60; }
            if (m === 0) { n.mcCompM.threshold.value = 0; } else { n.mcCompM.threshold.value = -m * 60; }
            if (h === 0) { n.mcCompH.threshold.value = 0; } else { n.mcCompH.threshold.value = -h * 60; }
        } catch (e) {}
    };

    AudioFXEngine.prototype._updateTransientShaper = function () {
        if (!this.attached) return;
        try {
            var a = this.transientAttack / 100;
            var s = this.transientSustain / 100;
            // 瞬态放大：用 WaveShaper 曲线凸起
            var curve = new Float32Array(256);
            for (var i = 0; i < 256; i++) {
                var x = (i / 255) * 2 - 1; // -1 to 1
                var attackBoost = 1 + a * 2;  // 最大 3x
                curve[i] = Math.max(-1, Math.min(1, x * attackBoost * (1 - Math.abs(x) * s * 0.5)));
            }
            this.nodes.tsAttack.curve = curve;
            // 延音增益
            this.nodes.tsSustain.gain.value = 1 + s * 2;
        } catch (e) {}
    };

    AudioFXEngine.prototype._updateChorus = function () {
        if (!this.attached) return;
        try {
            var d = this.chorusDepth / 100;
            var r = this.chorusRate / 100;
            this.nodes.chorusDepth.gain.value = d * 0.005; // 最大 5ms 调制深度
            this.nodes.chorusLFO.frequency.value = 0.1 + r * 4; // 0.1-4.1 Hz
            // 干湿比
            var wet = d * 0.5;
            this.nodes.chorusWet.gain.value = wet;
            this.nodes.chorusDry.gain.value = 1 - wet * 0.5;
        } catch (e) {}
    };

    AudioFXEngine.prototype._updateDelay = function () {
        if (!this.attached) return;
        try {
            var t = this.delayTime / 1000; // ms to s
            var f = this.delayFeedback / 100;
            this.nodes.delayNode.delayTime.value = Math.max(0.001, t);
            this.nodes.delayFeedback.gain.value = f * 0.8;
            // 干湿比
            var wet = f * 0.5;
            this.nodes.delayWet.gain.value = wet;
            this.nodes.delayDry.gain.value = 1 - wet * 0.3;
        } catch (e) {}
    };

    AudioFXEngine.prototype._updateStereoWidth = function () {
        this._applyMidSide();
    };

    // ⚠ 缺陷 F（2026-09-29 第四轮实锤）：
    //   ① _updateKaraoke 原实现 `karaokeGain.gain.value = karaoke ? 0 : 1`
    //      —— karaokeGain 是串联在唯一主干上的单点增益，置 0 = 整条处理链掐断
    //      = 完全静音，与注释宣称的"静音 Mid 消人声"完全不符。
    //   ② _updateStereoWidth 也写 swMid/swSide，与卡拉OK 争抢同一批参数，
    //      两者分开写会互相覆盖。
    //   修正：Mid/Side 增益统一由 _applyMidSide 一处计算；
    //         卡拉OK = 压制 Mid（居中人声），Side 至少给 1 ⇒ 仍是"能听见的消人声"。
    AudioFXEngine.prototype._applyMidSide = function () {
        if (!this.attached) return;
        try {
            var n = this.nodes;
            var w = this.stereoWidth / 100;
            var side = Math.max(0, w);
            if (this.karaoke) {
                n.swMid.gain.value = 0;      // 居中人声道归零
                n.swSide.gain.value = Math.max(1, side);
            } else {
                n.swSide.gain.value = side;
                n.swMid.gain.value = 1 - Math.abs(w) * 0.3;
            }
        } catch (e) {}
    };

    AudioFXEngine.prototype._updateKaraoke = function () {
        if (!this.attached) return;
        try {
            // karaokeGain 保持直通（=1），消人声交给 Mid/Side 处理
            this.nodes.karaokeGain.gain.value = 1;
        } catch (e) {}
        this._applyMidSide();
    };

    // 五段 EQ 增益（含 Loudness 补偿）
    AudioFXEngine.prototype._updateEq = function () {
        var e = this.effects;
        var bs = e.bass / 100, vs = e.vocal / 100, ts = e.treble / 100;
        this.baseGain = {
            subBass: bs * 18, bass: bs * 12,
            midLow: vs * 8, vocal: vs * 12,
            treble: ts * 10, air: ts * 12
        };
        this._applyEqGains();
    };

    AudioFXEngine.prototype._applyEqGains = function () {
        if (!this.attached) return;
        var loud = this._getLoudness();
        var g = this.baseGain;
        var n = this.nodes;
        try {
            n.subBass.gain.value = g.subBass + loud.bass;
            n.bass.gain.value    = g.bass    + loud.bass * 0.5;
            n.midLow.gain.value  = g.midLow;
            n.vocal.gain.value   = g.vocal;
            n.treble.gain.value  = g.treble  + loud.treble * 0.5;
            n.air.gain.value     = g.air     + loud.treble;
        } catch (e) {}
    };

    // 十段 GEQ
    AudioFXEngine.prototype._updateGEQ = function () {
        if (!this.attached) return;
        for (var i = 0; i < this.geqNodes.length; i++) {
            try { this.geqNodes[i].gain.value = this.geq[i] || 0; } catch (e) {}
        }
    };

    AudioFXEngine.prototype.setGEQBand = function (idx, gainDb) {
        if (idx < 0 || idx >= 10) return;
        this.geq[idx] = gainDb;
        this._updateGEQ();
        this._save();
    };

    AudioFXEngine.prototype.setGEQ = function (bands) {
        this.geq = bands.slice(0, 10);
        while (this.geq.length < 10) this.geq.push(0);
        this._updateGEQ();
        this._save();
    };

    // 声道平衡
    AudioFXEngine.prototype._updateBalance = function () {
        if (!this.attached) return;
        var balance = this.effects.balance / 100;
        try {
            this.nodes.leftGain.gain.value  = balance < 0 ? 1 + balance : 1;
            this.nodes.rightGain.gain.value = balance > 0 ? 1 - balance : 1;
        } catch (e) {}
    };

    // A/B bypass 切换
    AudioFXEngine.prototype._updateBypass = function () {
        if (!this.attached) return;
        try {
            this.nodes.bypassGain.gain.value    = this.bypassed ? 1 : 0;
            this.nodes.processedGain.gain.value = this.bypassed ? 0 : 1;
            // 物理断开处理链连接，避免高码率下空转占 CPU（25+ 个节点）
            if (this.bypassed) {
                this.nodes.inputGain.disconnect(this.nodes.subBass);
            } else {
                this.nodes.inputGain.connect(this.nodes.subBass);
            }
        } catch (e) {}
    };

    AudioFXEngine.prototype.setBypass = function (on) {
        this.bypassed = !!on;
        this._updateBypass();
    };

    AudioFXEngine.prototype.toggleBypass = function () {
        this.setBypass(!this.bypassed);
        return this.bypassed;
    };

    // Loudness 补偿
    AudioFXEngine.prototype._getLoudness = function () {
        var vol = 1;
        try { if (this.volumeGetter) vol = this.volumeGetter(); } catch (e) {}
        if (vol > 1) vol = 1; if (vol < 0) vol = 0;
        var drop = 1 - vol;
        return { bass: drop * 6, treble: drop * 4 };
    };

    AudioFXEngine.prototype._startLoudnessWatch = function () {
        if (this.loudnessTimer) clearInterval(this.loudnessTimer);
        this.loudnessTimer = setInterval(function () {
            if (this.attached) this._applyEqGains();
        }.bind(this), 500);
    };

    // ===== 设置单项效果 =====
    AudioFXEngine.prototype.setEffect = function (type, value) {
        this.effects[type] = parseInt(value);
        this._updateEq();
        this._updateBalance();
        this._save();
    };

    // ===== 预设 =====
    AudioFXEngine.prototype.applyPreset = function (name) {
        var p = PRESETS[name];
        if (!p) return;
        this.effects = { bass: p.bass, vocal: p.vocal, treble: p.treble, balance: p.balance };
        this.reverbPreset = p.reverb;
        this.wetGain = p.wet;
        this.compProfile = p.comp;
        this._applyCompProfile();
        this._applyReverb();
        this.update();
        // 选预设=要听处理效果：解除绕过（否则若此前切过 A/B 对比或本地记忆 bypassed=true，
        // 点任意预设都会"没声音变化"——这是多个播放器音效"不起作用"的共性根因）
        this.bypassed = false;
        this._save();
        this._updateBypass();
    };

    AudioFXEngine.prototype._applyCompProfile = function () {
        if (!this.attached) return;
        var p = COMP_PROFILES[this.compProfile];
        if (!p) return;
        var c = this.nodes.comp;
        try {
            c.threshold.value = p.threshold;
            c.ratio.value = p.ratio;
            c.knee.value = p.knee;
        } catch (e) {}
    };

    // ===== 混响 =====
    AudioFXEngine.prototype._applyReverb = function () {
        if (!this.attached) return;
        try {
            this.nodes.reverb.buffer = this._generateIR(this.reverbPreset);
            this.nodes.wetGain.gain.value = this.wetGain;
            this.nodes.dryGain.gain.value = 1 - this.wetGain * 0.5;  // 保留干声主体
        } catch (e) {}
    };

    AudioFXEngine.prototype.setReverb = function (preset, wet) {
        this.reverbPreset = preset;
        this.wetGain = wet;
        this._applyReverb();
        this._save();
    };

    // ⚠ JS 布尔强转陷阱：`!!'0' === true`（非空字符串一律 truthy）。
    // 调用处 player_pc/xg.js+player_source/xg.js 的 resetAudioFx() 传的是字符串 '0'，
    // 原实现 `this.karaoke = !!value` 会把"关闭卡拉OK"解析成【开启卡拉OK】并持久化，
    // 再叠加上面的"karaoke=整链静音" ⇒ 用户点一次「重置」就永久静音。
    function _toBool(v) {
        if (typeof v === 'string') v = v.trim().toLowerCase();
        if (v === false || v === 0 || v === null || v === undefined) return false;
        if (v === '0' || v === 'false' || v === 'off' || v === 'no' || v === '') return false;
        return true;
    }

    // ===== 高级效果设置器 =====
    AudioFXEngine.prototype.setAdvancedFx = function (key, value) {
        var changed = false;
        switch (key) {
            case 'stereoWidth': this.stereoWidth = parseFloat(value); this._updateStereoWidth(); changed = true; break;
            case 'karaoke': this.karaoke = _toBool(value); this._updateKaraoke(); changed = true; break;
            case 'delayTime': this.delayTime = parseFloat(value); this._updateDelay(); changed = true; break;
            case 'delayFeedback': this.delayFeedback = parseFloat(value); this._updateDelay(); changed = true; break;
            case 'chorusDepth': this.chorusDepth = parseFloat(value); this._updateChorus(); changed = true; break;
            case 'chorusRate': this.chorusRate = parseFloat(value); this._updateChorus(); changed = true; break;
            case 'noiseGateThreshold': this.noiseGateThreshold = parseFloat(value); this._updateNoiseGate(); changed = true; break;
            case 'multiCompLow': this.multiCompLow = parseFloat(value); this._updateMultiComp(); changed = true; break;
            case 'multiCompMid': this.multiCompMid = parseFloat(value); this._updateMultiComp(); changed = true; break;
            case 'multiCompHigh': this.multiCompHigh = parseFloat(value); this._updateMultiComp(); changed = true; break;
            case 'transientAttack': this.transientAttack = parseFloat(value); this._updateTransientShaper(); changed = true; break;
            case 'transientSustain': this.transientSustain = parseFloat(value); this._updateTransientShaper(); changed = true; break;
        }
        if (changed) this._save();
    };

    // ===== 频谱可视化 =====
    AudioFXEngine.prototype.bindVisualizer = function (canvas) {
        this.visualizerCanvas = canvas;
        if (!canvas) return;
        this._startVisualizer();
    };

    AudioFXEngine.prototype._startVisualizer = function () {
        if (this.visualizerRAF) cancelAnimationFrame(this.visualizerRAF);
        if (!this.analyser || !this.visualizerCanvas) return;
        var canvas = this.visualizerCanvas;
        var ctx2d = canvas.getContext('2d');
        var bufferLength = this.analyser.frequencyBinCount;
        var dataArray = new Uint8Array(bufferLength);

        var self = this;
        function draw() {
            self.visualizerRAF = requestAnimationFrame(draw);
            self.analyser.getByteFrequencyData(dataArray);
            var w = canvas.width, h = canvas.height;
            ctx2d.clearRect(0, 0, w, h);

            // 背景渐变
            var bgGrad = ctx2d.createLinearGradient(0, 0, 0, h);
            bgGrad.addColorStop(0, 'rgba(11,14,20,0.6)');
            bgGrad.addColorStop(1, 'rgba(19,23,34,0.6)');
            ctx2d.fillStyle = bgGrad;
            ctx2d.fillRect(0, 0, w, h);

            // 柱状图
            var barCount = 48;
            var barWidth = w / barCount;
            var step = Math.floor(bufferLength / barCount);
            for (var i = 0; i < barCount; i++) {
                var v = dataArray[i * step] / 255;
                var barH = v * h * 0.9;
                // 颜色渐变：低频青色 → 高频品红
                var hue = 180 + (i / barCount) * 160;
                ctx2d.fillStyle = 'hsl(' + hue + ',80%,' + (40 + v * 30) + '%)';
                ctx2d.fillRect(i * barWidth + 1, h - barH, barWidth - 2, barH);
            }
        }
        draw();
    };

    AudioFXEngine.prototype.stopVisualizer = function () {
        if (this.visualizerRAF) cancelAnimationFrame(this.visualizerRAF);
        this.visualizerRAF = null;
    };

    // ===== 持久化 =====
    AudioFXEngine.prototype._save = function () {
        try {
            var s = {
                effects: this.effects,
                geq: this.geq,
                reverbPreset: this.reverbPreset,
                wetGain: this.wetGain,
                compProfile: this.compProfile,
                bypassed: this.bypassed,
                stereoWidth: this.stereoWidth,
                karaoke: this.karaoke,
                delayTime: this.delayTime,
                delayFeedback: this.delayFeedback,
                chorusDepth: this.chorusDepth,
                chorusRate: this.chorusRate,
                noiseGateThreshold: this.noiseGateThreshold,
                multiCompLow: this.multiCompLow,
                multiCompMid: this.multiCompMid,
                multiCompHigh: this.multiCompHigh,
                transientAttack: this.transientAttack,
                transientSustain: this.transientSustain
            };
            localStorage.setItem(this.storageKey, JSON.stringify(s));
        } catch (e) {}
        // 异步保存到服务端
        this._saveToServer(s);
    };

    // 噪声门旧默认值迁移：旧版构造器默认 0（=压到 5% 音量）会被 save() 全量持久化，
    // 用户本地/服务端存着 noiseGateThreshold:0 的坏默认。UI 滑块 min=-60、默认 -60，
    // 用户主动拉满到 0 的场景远少于污染面 —— 统一迁回 -60（2026-09-29 噪声门静音修复）。
    function _migrateNoiseGate(v) { return (v === 0 || v === '0') ? -60 : v; }

    AudioFXEngine.prototype.load = function () {
        // 优先从 localStorage 加载（缓存），然后从服务端同步
        try {
            var s = JSON.parse(localStorage.getItem(this.storageKey));
            // ⚠ 不能写成 `if (!s) return null`：那样会把下面的 _loadFromServer() 一起跳过，
            // 用户换设备/清缓存后【永远拉不回服务端已存的音效设置】（2026-09-29 排障时发现：
            // 正是这条早退让"灌用户真实状态"的实验完全无效）。
            if (s) {
            if (s.effects) this.effects = s.effects;
            if (s.geq && s.geq.length === 10) this.geq = s.geq;
            if (s.reverbPreset) this.reverbPreset = s.reverbPreset;
            if (s.wetGain !== undefined) this.wetGain = s.wetGain;
            if (s.compProfile) this.compProfile = s.compProfile;
            if (s.bypassed !== undefined) this.bypassed = s.bypassed;
            if (s.stereoWidth !== undefined) this.stereoWidth = s.stereoWidth;
            if (s.karaoke !== undefined) this.karaoke = s.karaoke;
            if (s.delayTime !== undefined) this.delayTime = s.delayTime;
            if (s.delayFeedback !== undefined) this.delayFeedback = s.delayFeedback;
            if (s.chorusDepth !== undefined) this.chorusDepth = s.chorusDepth;
            if (s.chorusRate !== undefined) this.chorusRate = s.chorusRate;
            if (s.noiseGateThreshold !== undefined) this.noiseGateThreshold = _migrateNoiseGate(s.noiseGateThreshold);
            if (s.multiCompLow !== undefined) this.multiCompLow = s.multiCompLow;
            if (s.multiCompMid !== undefined) this.multiCompMid = s.multiCompMid;
            if (s.multiCompHigh !== undefined) this.multiCompHigh = s.multiCompHigh;
            if (s.transientAttack !== undefined) this.transientAttack = s.transientAttack;
            if (s.transientSustain !== undefined) this.transientSustain = s.transientSustain;
            }
        } catch (e) {}
        // 从服务端同步最新数据（无条件执行）
        this._loadFromServer();
        return null;
    };

    // 服务端存取方法
    AudioFXEngine.prototype._getServerKey = function () {
        // storageKey 如 'pc_audio_fx' -> 'pc'
        var m = this.storageKey.match(/^(\w+)_audio_fx$/);
        return m ? m[1] : 'default';
    };

    AudioFXEngine.prototype._saveToServer = function (data) {
        var key = this._getServerKey();
        fetch('/api/user/audio_fx/' + key, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(data)
        }).catch(function () {});
    };

    AudioFXEngine.prototype._loadFromServer = function () {
        var self = this;
        var key = this._getServerKey();
        fetch('/api/user/audio_fx/' + key).then(function (r) { return r.json(); }).then(function (data) {
            if (data && data.success && data.settings) {
                var s = data.settings;
                if (s.effects) self.effects = s.effects;
                if (s.geq && s.geq.length === 10) self.geq = s.geq;
                if (s.reverbPreset) self.reverbPreset = s.reverbPreset;
                if (s.wetGain !== undefined) self.wetGain = s.wetGain;
                if (s.compProfile) self.compProfile = s.compProfile;
                if (s.bypassed !== undefined) self.bypassed = s.bypassed;
                if (s.stereoWidth !== undefined) self.stereoWidth = s.stereoWidth;
                if (s.karaoke !== undefined) self.karaoke = s.karaoke;
                if (s.delayTime !== undefined) self.delayTime = s.delayTime;
                if (s.delayFeedback !== undefined) self.delayFeedback = s.delayFeedback;
                if (s.chorusDepth !== undefined) self.chorusDepth = s.chorusDepth;
                if (s.chorusRate !== undefined) self.chorusRate = s.chorusRate;
                if (s.noiseGateThreshold !== undefined) self.noiseGateThreshold = _migrateNoiseGate(s.noiseGateThreshold);
                if (s.multiCompLow !== undefined) self.multiCompLow = s.multiCompLow;
                if (s.multiCompMid !== undefined) self.multiCompMid = s.multiCompMid;
                if (s.multiCompHigh !== undefined) self.multiCompHigh = s.multiCompHigh;
                if (s.transientAttack !== undefined) self.transientAttack = s.transientAttack;
                if (s.transientSustain !== undefined) self.transientSustain = s.transientSustain;
                // 更新 localStorage 缓存
                localStorage.setItem(self.storageKey, JSON.stringify(s));
            }
        }).catch(function () {});
    };

    // ===== 销毁 =====
    AudioFXEngine.prototype.destroy = function () {
        this.stopVisualizer();
        if (this.loudnessTimer) clearInterval(this.loudnessTimer);
        // 移除 pause/play 事件监听
        if (this.mediaEl) {
            if (this._pauseHandler) try { this.mediaEl.removeEventListener('pause', this._pauseHandler); } catch (e) {}
            if (this._playHandler) try { this.mediaEl.removeEventListener('play', this._playHandler); } catch (e) {}
        }
        this._clearNodes();
        if (this._pauseGain) { try { this._pauseGain.disconnect(); } catch (e) {} }
        if (this.source) { try { this.source.disconnect(); } catch (e) {} }
        // 恢复 captureStream 降级的元素静音状态
        if (this._captureStreamMuted && this.mediaEl) {
            try { this.mediaEl.muted = this.mediaEl._savedMuted || false; } catch (e) {}
        }
        this.attached = false;
        this.enabled = false;
        this._attachPending = false;
        this._captureStreamMuted = false;
        this._pauseGain = null;
        this._pauseHandler = null;
        this._playHandler = null;
        this.mediaEl = null;
    };

    // 暴露 GEQ 频率常量
    AudioFXEngine.GEQ_BANDS = GEQ_BANDS;
    AudioFXEngine.PRESETS = Object.keys(PRESETS);
    AudioFXEngine.REVERB_PRESETS = Object.keys(REVERB_PRESETS);

    global.AudioFXEngine = AudioFXEngine;
})(window);
