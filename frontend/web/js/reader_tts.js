/**
 * reader_tts.js — 主阅读器 /reader「听书」（多引擎 TTS，热切换）
 *
 * 依赖：
 *  - reader.html 内 reader.js（经 window.__readerState/__readerGo 桥接章节状态）
 *  - audio_fx.js（AudioFXEngine，统一音效系统；storageKey=reader_tts_audio_fx）
 *
 * 引擎：后端下发的任意 TTS 插件引擎（可**播放中热切换**，列表与能力见 /api/plugin/tts/engines）。
 *  - 引擎能力（音色表 / 分段字数 / 预取深度 / 就绪状态）全部由后端下发
 *    （GET /api/plugin/tts/engines，单一来源 backend/api/plugin/plugins/tts_engines.py），
 *    本文件不得硬编码引擎 id、音色或分段字数。
 *  - 切换引擎即时生效：作废旧预取 → 按新引擎分段字数重切本章 → 从当前段落续播。
 *
 * 行为（参考主流阅读 App 听书形态）：
 *  - 检测到任一 TTS 引擎可用后，在阅读器顶栏加入「听书」按钮；不可用则完全无痕。
 *  - 进入听书：底部浮出迷你控制条；从「当前阅读位置」所在段落开始逐段朗读；
 *  - 正在朗读的段落高亮 + 自动滚动居中；支持 播放/暂停、上一句/下一句、
 *    倍速(0.75~2x)、引擎切换、音色（随引擎）、本章预读、定时停止、音效。
 *  - 单段即时合成（服务端缓存命中即秒回）；本章读完自动切下一章续读。
 *  - 段落过长按当前引擎建议字数切子句，子句连续播、段落级高亮跟随。
 */
(function () {
    'use strict';
    if (window.ReaderTTS)
        return;
    var API = '/api/plugin/tts';
    var LS = 'reader_tts_prefs_v2'; // {engine, voices:{引擎id:音色id}, rate}
    // 旧版偏好 {vcn, rate} 的迁移源；下面的引擎键是**历史数据格式**，改了老用户的音色会丢
    var LS_OLD = 'reader_tts_prefs_v1';
    var available = false;
    var active = false; // 听书模式开关
    var playing = false;
    var units = []; // 当前章节 [{p, subs:[{text}]}]
    var ui = null; // 迷你条根元素
    var pop = null; // 音色/定时/音效共用浮层
    var audio = null; // 播放 audio
    var fx = null; // AudioFXEngine
    var curU = -1; // 当前段落下标（跨章=units 下标）
    var curS = 0; // 段内子句下标
    var timerId = null;
    var timerEnd = 0;
    var prefs = { engine: '', voices: {}, rate: 1, roleEnabled: false, roleVoices: {} };
    var engineCaps = null; // /engines 结果（能力表，含各引擎音色）
    var enginesPromise = null; // 能力表加载去重
    var chapterSeq = 0;
    var wantNextChapter = false; // 本段播完自动跨章
    var observer = null;
    var startTime = 0; // 本段起播 wall-clock
    var queue = []; // 预取队列 [{key,url}]（blob objectURL，按 vcn|text 去重）
    var queueSeq = 0; // 队列代次：purge 后递增，迟到 fetch 作废
    var playSeq = 0; // 播放代次：切句/切引擎/退出后作废迟到的合成结果
    var filling = false; // 预取串行闸门：同一时刻只发一个合成请求
    var synthFail = 0; // 连续合成失败计数（成功即清零）
    var curBlobUrl = null; // 当前 audio 正使用的 blob url（换句时 revoke）
    var voiceSel = null; // 音色面板当前选中（未确认前），null=用当前引擎音色
    var preSeq = 0; // 本章预读轮询代次（切换引擎/重复提交即作废）
    var demoAudio = null; // 音色试听用独立 audio
    // ===== 分角色朗读状态 =====
    // roleSegments：当前章 {段落idx -> {role, speaker, voice}}（idx 与 collectParagraphs 同步）
    // roleList：去重后的角色清单 [{key,label,voice}]（含手动覆盖）
    // roleCache：按 bookPath#index 持久化，跨会话复用，避免重复调 LLM
    var roleEnabled = false;
    var roleSegments = {};
    var roleList = [];
    var roleChapterKey = '';
    var roleCache = {};
    var analyzing = false;
    var ROLE_CACHE_KEY = 'reader_tts_role_cache_v1';
    var contentTapBound = false; // 段落点击委托是否已绑定
    var _tapSuppress = 0, _tapX = 0, _tapY = 0, _tapT = 0, _tapEl = null;
    var _touchOn = ('ontouchstart' in window) || navigator.maxTouchPoints > 0;
    function $id(x) { return document.getElementById(x); }
    function esc(s) {
        return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) {
            return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
        });
    }
    function loadJSON(url, opts) {
        return fetch(url, opts).then(function (r) {
            if (!r.ok)
                throw new Error('HTTP ' + r.status);
            return r.json();
        });
    }
    function toast(msg) {
        var t = $id('reader-tts-toast');
        if (!t) {
            t = document.createElement('div');
            t.id = 'reader-tts-toast';
            t.style.cssText = 'position:fixed;left:50%;bottom:70px;transform:translateX(-50%);background:rgba(10,14,22,.92);color:#fff;padding:8px 16px;border-radius:99px;font-size:13px;z-index:20020;transition:opacity .2s;pointer-events:none;white-space:nowrap;max-width:86vw;overflow:hidden;text-overflow:ellipsis';
            document.body.appendChild(t);
        }
        t.textContent = msg;
        t.style.opacity = '1';
        clearTimeout(t._tm);
        t._tm = setTimeout(function () { t.style.opacity = '0'; }, 2200);
    }
    // toast 的 z-index(20020) 高于音色弹层(20010)，虽然 pointer-events:none 不挡点击，
    // 但会**视觉遮住**弹层下部几行（实测：刚分析完立刻点角色，toast 盖住第 3/4 行约 2 秒）。
    // 打开选择器时把它收掉 —— 此时用户已进入下一步操作，提示不再需要。
    function hideToast() {
        var t = $id('reader-tts-toast');
        if (t) {
            clearTimeout(t._tm);
            t.style.opacity = '0';
        }
    }
    function readPrefs() {
        try {
            var s = JSON.parse(localStorage.getItem(LS) || 'null');
            if (s && typeof s === 'object')
                return s;
            // v1 → v2 迁移：旧版只有一个引擎，其历史 id 作为 voices 的键（数据格式，勿随插件改名）
            var old = JSON.parse(localStorage.getItem(LS_OLD) || 'null');
            if (old && typeof old === 'object') {
                return { voices: { vivo_tts: old.vcn || '' }, rate: old.rate || 1 };
            }
        }
        catch (e) { }
        return {};
    }
    function savePrefs() {
        try {
            localStorage.setItem(LS, JSON.stringify(prefs));
        }
        catch (e) { }
    }
    // ================= 引擎能力（唯一来源：后端 /engines） =================
    function ensureEngines(force) {
        if (engineCaps && !force)
            return Promise.resolve(engineCaps);
        if (enginesPromise && !force)
            return enginesPromise;
        enginesPromise = loadJSON(API + '/engines').then(function (d) {
            engineCaps = (d && d.engines) || [];
            enginesPromise = null;
            if (!prefs.engine)
                prefs.engine = d && d.default_engine || '';
            // 未知/失效引擎 → 回退到第一个可用
            if (!capOf(prefs.engine) || !capOf(prefs.engine).available) {
                var first = availEngines()[0];
                if (first)
                    prefs.engine = first.id;
            }
            ensureVoice();
            return engineCaps;
        }).catch(function (e) { enginesPromise = null; throw e; });
        return enginesPromise;
    }
    function availEngines() {
        return (engineCaps || []).filter(function (e) { return e.available; });
    }
    function capOf(id) {
        if (!id)
            return null;
        var list = engineCaps || [];
        for (var i = 0; i < list.length; i++)
            if (list[i].id === id)
                return list[i];
        return null;
    }
    function curCap() { return capOf(prefs.engine) || availEngines()[0] || null; }
    function engineName(id) {
        var c = capOf(id || prefs.engine);
        return c ? (c.short || c.name || c.id) : (id || '引擎');
    }
    function voicesOf(id) {
        var c = capOf(id || prefs.engine);
        return (c && c.voices) || [];
    }
    function defaultVoiceOf(id) {
        var c = capOf(id || prefs.engine);
        return (c && c.default_voice) || '';
    }
    function segChars() {
        var c = curCap();
        return (c && c.suggest_chars) || 200;
    }
    // 播放单元聚合目标字数（0=逐段落）。慢引擎必须聚合：单次合成有 ~7.5s 固定开销，
    // 短段落单独成单元时「合成耗时 > 音频时长」，预取队列每轮净亏、永远被追平。
    function aggChars() {
        var c = curCap();
        return (c && c.agg_chars) || 0;
    }
    function prefetchDepth() {
        var c = curCap();
        return (c && c.prefetch) || 2;
    }
    // 当前引擎选中的音色（未设置/失效 → 引擎默认音色）
    function voiceOf(id) {
        id = id || prefs.engine;
        var v = (prefs.voices || {})[id] || '';
        var list = voicesOf(id);
        for (var i = 0; i < list.length; i++)
            if (list[i].id === v)
                return v;
        return defaultVoiceOf(id) || (list[0] ? list[0].id : '');
    }
    // 播放/预取时某个单元该用哪个音色。
    // - 分角色开启且该单元有「角色专用音色」→ 用它（角色音色是稳定的）；
    // - 否则一律**实时**取当前选中音色（voiceOf()）。
    // 🔴 不能用采集时就固定的 u.voice：用户在音色面板改选后，只 purgeQueue + restartSegment，
    //    不会重建 units ⇒ 固定 u.voice 会让「切换音色后仍用旧音色合成」（reader 验收 B12d/B15b 曾因此假失败）。
    function unitVoice(u) {
        if (roleEnabled && u && u.roleVoice)
            return u.roleVoice;
        return voiceOf();
    }
    function ensureVoice() {
        var v = voiceOf();
        if (v) {
            prefs.voices = prefs.voices || {};
            prefs.voices[prefs.engine] = v;
        }
        return v;
    }
    function voiceLabel(id, voiceId) {
        var list = voicesOf(id);
        for (var i = 0; i < list.length; i++) {
            if (list[i].id === voiceId)
                return list[i].name || voiceId;
        }
        return '';
    }
    // ================= DOM / UI =================
    function ensureUI() {
        if (ui)
            return true;
        var div = document.createElement('div');
        div.innerHTML =
            '<div id="reader-tts-bar">' +
                '<div class="tts-rowA">' +
                '<button class="tts-btn" id="tts-close" title="退出听书">✕</button>' +
                '<button class="tts-btn" id="tts-prev" title="上一句">⏮</button>' +
                '<button class="tts-btn primary" id="tts-play">▶</button>' +
                '<button class="tts-btn" id="tts-next" title="下一句">⏭</button>' +
                '<div class="tts-title" id="tts-title">听书</div>' +
                '<button class="tts-btn icon" id="tts-ui" title="呼出阅读器顶/底栏">☰</button>' +
                '<button class="tts-btn icon" id="tts-collapse" title="收起为浮标（继续朗读）">⌄</button>' +
                '</div>' +
                '<div class="tts-rowB">' +
                '<div class="tts-track" id="tts-track"><i id="tts-track-i"></i></div>' +
                '<span class="tts-time" id="tts-time">0:00</span>' +
                '</div>' +
                '<div class="tts-scroll" id="tts-scroll">' +
                '<button class="tts-btn" id="tts-engine" title="朗读引擎（可热切换）">引擎</button>' +
                '<button class="tts-btn" id="tts-voice" title="音色">声</button>' +
                '<button class="tts-btn" id="tts-speed" title="倍速">1.0x</button>' +
                '<button class="tts-btn" id="tts-pre" title="预读本章（后台预合成，播放更流畅）">预读</button>' +
                '<button class="tts-btn" id="tts-timer" title="定时">◷ 定时</button>' +
                '<button class="tts-btn" id="tts-cache" title="朗读缓存">缓存</button>' +
                '<button class="tts-btn" id="tts-fx" title="音效">fx 音效</button>' +
                '<button class="tts-btn" id="tts-role" title="分角色朗读设置">角色</button>' +
                '</div></div>' +
                '<div id="tts-float" title="展开听书条">▲</div>';
        ui = div.firstChild;
        document.body.appendChild(ui);
        var fl = div.querySelector('#tts-float');
        if (fl)
            document.body.appendChild(fl);
        bindUI();
        return true;
    }
    // 听书条是 position:fixed 的浮层（z-index 20000），会盖住「更多设置」面板最底部那一项。
    // 实测 390x844：面板最后一个选项「听书分角色」的开关与 #tts-close 矩形几乎完全重合，
    // 用户点不到（命中测试落到关闭按钮）。所以条可见时把面板整体上移「条高 + 间隙」。
    // 条高用 offsetHeight + 自身计算出的 bottom 实测，不写死像素 —— 以后改样式不会静默失效。
    function syncMorePanel() {
        try {
            var on = !!(ui && ui.classList.contains('show'));
            document.body.classList.toggle('tts-on', on);
            if (!on)
                return;
            var cs = getComputedStyle(ui);
            var off = ui.offsetHeight + (parseFloat(cs.bottom) || 0) + 6;
            document.body.style.setProperty('--tts-more-offset', Math.round(off) + 'px');
        }
        catch (e) { }
    }
    function setBar(visible) {
        ensureUI();
        ui.classList.toggle('show', visible);
        var fl = $id('tts-float');
        if (fl)
            fl.classList.toggle('show', visible ? false : active);
        applyTtsTheme();
        syncMorePanel();
    }
    // 折叠：只隐藏主条，保留浮标可随时展开（朗读不中断）
    function collapseBar() {
        ui.classList.remove('show');
        var fl = $id('tts-float');
        if (fl)
            fl.classList.add('show');
        if (pop)
            pop.classList.remove('show');
        syncMorePanel();
    }
    function expandBar() {
        ui.classList.add('show');
        var fl = $id('tts-float');
        if (fl)
            fl.classList.remove('show');
        syncMorePanel();
    }
    // 主题契合：跟随阅读器正文主题（浅色/深色两套玻璃配色）
    var _themeObserver = null;
    function applyTtsTheme() {
        var light = true;
        try {
            var c = document.querySelector('.reader-content');
            var cls = c ? (c.className || '') : '';
            light = !/theme-dark/.test(cls);
        }
        catch (e) { }
        ['reader-tts-bar', 'tts-float'].forEach(function (id) {
            var el = $id(id);
            if (el)
                el.setAttribute('data-tts-theme', light ? 'light' : 'dark');
        });
    }
    function startThemeWatch() {
        if (_themeObserver)
            return;
        var c = document.querySelector('.reader-content');
        if (!c)
            return;
        _themeObserver = new MutationObserver(applyTtsTheme);
        _themeObserver.observe(c, { attributes: true, attributeFilter: ['class'] });
        applyTtsTheme();
    }
    function openPop(html, title) {
        if (!pop) {
            pop = document.createElement('div');
            pop.className = 'tts-pop';
            pop.id = 'tts-pop';
            document.body.appendChild(pop);
            pop.addEventListener('click', function () { });
            document.addEventListener('click', function (e) {
                var keep = ['tts-voice', 'tts-engine', 'tts-timer', 'tts-fx', 'tts-pre'];
                if (pop.classList.contains('show') &&
                    !pop.contains(e.target) && keep.indexOf(e.target.id) < 0) {
                    pop.classList.remove('show');
                }
            });
        }
        pop.innerHTML = (title ? '<h4>' + esc(title) + '</h4>' : '') + html;
        pop.classList.add('show');
        return pop;
    }
    function bindUI() {
        $id('tts-close').onclick = function () { exitTTS(); };
        $id('tts-prev').onclick = function () { step(-1); };
        $id('tts-next').onclick = function () { step(1); };
        $id('tts-play').onclick = function () { togglePlay(); };
        $id('tts-engine').onclick = function () { enginePop(); };
        $id('tts-voice').onclick = function () { voicePop(); };
        $id('tts-speed').onclick = function () { cycleSpeed(); };
        $id('tts-pre').onclick = function () { prePop(); };
        $id('tts-timer').onclick = function () { timerPop(); };
        $id('tts-cache').onclick = function () { cachePop(); };
        $id('tts-fx').onclick = function () { fxPop(); };
        $id('tts-role').onclick = function () { openRolePanel(); };
        // 呼出阅读器顶/底栏（含返回/目录/章节切换），避免听书条挡屏时无法退出
        var uib = $id('tts-ui');
        if (uib)
            uib.onclick = function (e) {
                e.stopPropagation();
                if (typeof window.showMenu === 'function') {
                    window.showMenu();
                    toast('已呼出阅读器菜单（点正文空白处可隐藏）');
                }
                else {
                    toast('呼出阅读器菜单不可用');
                }
            };
        var cib = $id('tts-collapse');
        if (cib)
            cib.onclick = function (e) { e.stopPropagation(); collapseBar(); };
        var fl = $id('tts-float');
        if (fl)
            fl.onclick = function () { expandBar(); };
        var track = $id('tts-track');
        if (track)
            track.onclick = function (e) {
                var r = track.getBoundingClientRect();
                var frac = (e.clientX - r.left) / Math.max(1, r.width);
                seekFrac(frac);
            };
        // 次控横滑区：桌面滚轮横向
        var sc = $id('tts-scroll');
        if (sc)
            sc.addEventListener('wheel', function (e) {
                if (Math.abs(e.deltaX) < Math.abs(e.deltaY)) {
                    e.preventDefault();
                    sc.scrollLeft += e.deltaY;
                }
            }, { passive: false });
    }
    function updatePlayIcon() {
        var b = $id('tts-play');
        if (b)
            b.textContent = playing ? '⏸' : '▶';
    }
    function updateSpeedLabel() {
        var b = $id('tts-speed');
        if (b)
            b.textContent = prefs.rate.toFixed(2).replace(/0$/, '') + 'x';
    }
    function updateEngineBtn() {
        var b = $id('tts-engine');
        if (!b)
            return;
        var c = curCap();
        b.textContent = c ? engineName(c.id) : '引擎';
        b.title = c ? ('朗读引擎：' + (c.name || c.id) + (c.ready ? '' : '（未就绪）'))
            : '朗读引擎';
        b.classList.toggle('active', availEngines().length > 1);
    }
    // ================= 章节文本收集 =================
    // 从当前章 DOM 收集 <p> 段落（含换行），与阅读所见一致
    // 可朗读实义字符（数字/拉丁/西里尔/假名/汉字）——与后端 tts_text._MEANINGFUL_RE 同规则
    var MEANINGFUL = /[0-9A-Za-z\u00c0-\u02ff\u0370-\u04ff\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff]/;
    // 当前章稳定签名（bookPath#index），用于角色分析结果按章缓存
    function chapterKey() {
        var st = window.__readerState;
        if (!st)
            return '';
        return (st.book || 'book') + '#' + (st.index || 0);
    }
    // 收集本章「实义段落」原始列表（带 idx）。idx 仅统计被采集的段落，
    // 与 collectUnits 的遍历顺序/跳过规则完全一致 → 两侧 idx 一一对应，
    // 后端返回的 segments[idx] 才能正确回填到对应段落。
    function collectParagraphs() {
        var st = window.__readerState;
        if (!st)
            return [];
        var chEl = st.chapterEl;
        if (!chEl)
            return [];
        var out = [];
        chEl.querySelectorAll('p').forEach(function (p) {
            var text = (p.textContent || '').replace(/\u00a0/g, ' ').trim();
            if (!text)
                return;
            if (/^(\[图|图\d|插图|（图）|\(图\))/.test(text))
                return;
            if (!MEANINGFUL.test(text))
                return;
            out.push({ el: p, text: text, idx: out.length });
        });
        return out;
    }
    function loadRoleCache() {
        try {
            roleCache = JSON.parse(localStorage.getItem(ROLE_CACHE_KEY) || '{}') || {};
        }
        catch (e) {
            roleCache = {};
        }
    }
    function saveRoleCache() {
        try {
            localStorage.setItem(ROLE_CACHE_KEY, JSON.stringify(roleCache));
        }
        catch (e) { }
    }
    // 段落 → 播放单元。**相邻短段落会聚合**到目标字数（能力表 agg_chars）：
    // 合成一次有 ~7.5s 固定开销，若一段只有几十字，合成耗时（9s）会超过音频时长
    // （6s）→ 预取队列每轮净亏，表现就是「每段之间都要等」。聚合后每单元音频远长于
    // 合成耗时，预取才真正形成缓冲。
    // 规则必须与后端 plugins/tts_text.split_segments 逐字一致（否则缓存键对不上）。
    function collectUnits() {
        var st = window.__readerState;
        if (!st)
            return [];
        var chEl = st.chapterEl;
        if (!chEl)
            return [];
        var agg = aggChars();
        var out = [];
        var buf = null;
        var paraIdx = 0; // 与 collectParagraphs 同步的序号（同一套跳过规则）
        var flush = function () {
            if (!buf || !buf.text) {
                buf = null;
                return;
            }
            var subs = splitSubs(buf.text, segChars());
            if (subs.length) {
                out.push({
                    p: buf.paras[0], // 首段落：滚动定位 / 章节位置比较用
                    paras: buf.paras, // 本单元覆盖的全部段落：高亮用
                    voice: buf.voice, // 采集时的音色（仅用于聚合边界判定）
                    roleVoice: buf.roleVoice, // 角色专用音色（无则空 → 播放时回退实时选中音色）
                    subs: subs.map(function (s) { return { text: s }; }),
                });
            }
            buf = null;
        };
        chEl.querySelectorAll('p').forEach(function (p) {
            var text = (p.textContent || '').replace(/\u00a0/g, ' ').trim();
            // 跳过图片说明 / 空段 / 纯装饰
            if (!text)
                return;
            if (/^(\[图|图\d|插图|（图）|\(图\))/.test(text))
                return;
            // 纯标点/符号段（`……`、`————`、`***`）：云端没有可朗读内容，会返回
            // no-audio 让整段失败 —— 直接不采集（与后端 tts_text.has_meaningful 同一规则）
            if (!MEANINGFUL.test(text))
                return;
            // 本段角色音色（仅「分角色已分析」时非空）；为空 → 播放/预取时用实时选中音色
            var seg = roleEnabled ? roleSegments[paraIdx] : null;
            var rv = (seg && seg.voice) ? seg.voice : '';
            var v = rv || voiceOf();
            // 角色边界即聚合边界：音色变化必须先 flush，保证单段单音色
            if (buf && buf.voice !== v)
                flush();
            if (!buf)
                buf = { paras: [], text: '', voice: v, roleVoice: rv };
            buf.paras.push(p);
            buf.text += text;
            paraIdx++;
            if (!agg || buf.text.length >= agg)
                flush();
        });
        flush();
        return out;
    }
    // ================= 点段落播放（事件委托，防移动端滑动误触） =================
    // 委托挂在 .reader-content 上：单击任意自然段 = 从该段开始朗读。
    // 移动端用 touch 位移+时长判定「tap」，滚动/拖选不算；并抑制合成 click 双触发。
    // 段落内的点击同时 stopPropagation，避免触发阅读器自身的「点屏幕呼菜单」。
    function _isTextP(target) {
        if (!target || !target.closest)
            return false;
        if (target.closest('button, a, #reader-tts-bar, .tts-pop, #reader-toc, #reader-more-panel, #tts-pop'))
            return false;
        var p = target.closest('p');
        return p || null;
    }
    function locateStartUnit(pEl) {
        if (!pEl)
            return -1;
        // 一个单元可能聚合了多个段落 → 命中其中任意一个都算命中该单元
        for (var i = 0; i < units.length; i++) {
            if ((units[i].paras || [units[i].p]).indexOf(pEl) >= 0)
                return i;
        }
        // 章节重绘后旧 units 失效：重建一次再定位
        var nu = collectUnits();
        units = nu;
        for (var j = 0; j < nu.length; j++) {
            if ((nu[j].paras || [nu[j].p]).indexOf(pEl) >= 0)
                return j;
        }
        return -1;
    }
    function handleParagraphTap(pEl) {
        // 仅在「听书已激活」时段落点击=播放该段；未开启听书时放行阅读器原本行为
        if (!available || !active)
            return;
        // 拖选文字后不触发
        try {
            if (window.getSelection && String(window.getSelection()).length)
                return;
        }
        catch (e) { }
        var idx = locateStartUnit(pEl);
        if (idx < 0) {
            toast('本章暂无可朗读内容');
            return;
        }
        toast('从本段开始朗读');
        startPlaybackAt(idx);
    }
    function bindContentTap() {
        if (contentTapBound)
            return;
        var bind = function () {
            var content = document.querySelector('.reader-content');
            if (!content)
                return false;
            contentTapBound = true;
            // 桌面/混合：捕获阶段处理；仅听书激活时拦截段落点击（否则放行 reader 的菜单逻辑）
            content.addEventListener('click', function (e) {
                if (Date.now() < _tapSuppress) {
                    if (active) {
                        e.stopPropagation();
                        e.preventDefault();
                    }
                    return;
                }
                if (!active)
                    return;
                var p = _isTextP(e.target);
                if (!p)
                    return;
                e.stopPropagation();
                handleParagraphTap(p);
            }, true);
            if (_touchOn) {
                content.addEventListener('touchstart', function (e) {
                    _tapEl = null;
                    if (!active)
                        return;
                    var p = _isTextP(e.target);
                    if (!p)
                        return;
                    var c = (e.touches && e.touches[0]) || {};
                    _tapX = c.clientX || 0;
                    _tapY = c.clientY || 0;
                    _tapT = Date.now();
                    _tapEl = p;
                }, { passive: true, capture: true });
                content.addEventListener('touchend', function (e) {
                    if (!_tapEl)
                        return;
                    var c = (e.changedTouches && e.changedTouches[0]) || {};
                    var dx = (c.clientX || 0) - _tapX, dy = (c.clientY || 0) - _tapY;
                    var dt = Date.now() - _tapT;
                    var p = _tapEl;
                    _tapEl = null;
                    // 位移 ≤10px 且时长 ≤350ms 才算 tap（滚动/拖选被排除）
                    if (Math.abs(dx) <= 10 && Math.abs(dy) <= 10 && dt <= 350 && p && document.contains(p)) {
                        _tapSuppress = Date.now() + 700; // 抑制随后的合成 click 双触发
                        if (e.cancelable)
                            e.preventDefault();
                        handleParagraphTap(p);
                    }
                }, { passive: false, capture: true });
            }
            return true;
        };
        if (!bind()) {
            var tries = 0;
            var iv = setInterval(function () {
                tries++;
                if (bind() || tries > 30)
                    clearInterval(iv);
            }, 250);
        }
    }
    // 断句字符集与阈值必须与后端 plugins/tts_text 的 _BREAKS / _BREAK_MIN 一致 ——
    // 两侧段边界差一个字，算出的缓存键就不同，预取与服务端整章预读会互相落空。
    // 断句字符集与阈值必须与后端 plugins/tts_text 的 _BREAKS / _BREAK_MIN 一致 ——
    // 两侧段边界差一个字，算出的缓存键就不同，预取与服务端整章预读会互相落空。
    var BREAKS = '。！？…；\n，、；： ';
    var BREAK_MIN = 20;
    function cutOne(pa, limit) {
        // 在 ≤limit 的窗口内按最后一个断点截一段（断点太靠前就硬切）
        var win = pa.slice(0, limit);
        var cut = -1;
        for (var k = 0; k < BREAKS.length; k++) {
            var ix = win.lastIndexOf(BREAKS[k]);
            if (ix > cut)
                cut = ix;
        }
        if (cut <= BREAK_MIN)
            cut = limit - 1;
        return pa.slice(0, cut + 1);
    }
    function splitSubs(pa, max) {
        // 与后端 tts_text.cut_unit 同规则：每段 ≤MAX 且**尽量均匀**（贪心装满会把
        // 300 字切成 290+10，那 10 字碎片要单独合成一次 ≈7.5s，等于白聚合）。
        var MAX = max > 0 ? max : 200;
        if (!pa)
            return [];
        if (pa.length <= MAX)
            return pa.trim() ? [pa] : [];
        var n = Math.ceil(pa.length / MAX);
        var target = Math.ceil(pa.length / n);
        var out = [];
        while (pa) {
            if (pa.length <= MAX) {
                if (pa.trim())
                    out.push(pa);
                break;
            }
            var piece = cutOne(pa, Math.min(MAX, target));
            if (!piece)
                piece = pa.slice(0, MAX); // 兜底：绝不让游标停住
            out.push(piece);
            pa = pa.slice(piece.length);
        }
        return out;
    }
    function totalSubs() {
        var n = 0;
        units.forEach(function (u) { n += u.subs.length; });
        return n;
    }
    function globalSubIndex() {
        var n = 0;
        for (var i = 0; i < curU; i++)
            n += units[i].subs.length;
        return n + curS;
    }
    // ================= 音效（视频同款 AudioFXEngine） =================
    function ensureFx() {
        if (fx) {
            if (fx.ctx && fx.ctx.state === 'suspended')
                fx.ctx.resume().catch(function () { });
            return fx;
        }
        if (!window.AudioFXEngine)
            return null;
        try {
            fx = new AudioFXEngine({ storageKey: 'reader_tts_audio_fx' });
            if (!fx.init()) {
                fx = null;
                return null;
            }
            fx.load();
        }
        catch (e) {
            fx = null;
            return null;
        }
        return fx;
    }
    function attachFx() {
        if (!audio)
            return;
        var eng = ensureFx();
        if (!eng)
            return;
        if (eng.attached && eng.mediaEl === audio) {
            try {
                eng.update();
            }
            catch (e) { }
            return;
        }
        // 用户手势内懒接入；attach 回调成功后把图设为「原声直通」，避免残留效果干扰听书
        eng.attach(audio, function () { return audio.volume || 1; }, function (ok) {
            if (!ok)
                return;
            try {
                eng.setBypass(false);
                eng.applyPreset('none');
                if (eng.setGEQ)
                    eng.setGEQ([0, 0, 0, 0, 0, 0, 0, 0, 0, 0]);
                eng.update();
            }
            catch (e) { }
            refreshFxBtn();
        });
    }
    function fxActive() { return !!(fx && !fx.bypassed); }
    function refreshFxBtn() {
        var b = $id('tts-fx');
        if (b)
            b.classList.toggle('active', fxActive());
    }
    function fxPop() {
        var eng = ensureFx();
        if (!eng) {
            toast('音效引擎不可用');
            return;
        }
        var presets = ['none', 'vocal', 'bass', 'clear', 'movie', 'night', 'hall'];
        var names = { none: '原声', vocal: '人声', bass: '低音', clear: '清澈', movie: '影院', night: '夜间', hall: '大厅' };
        var chips = presets.map(function (p) {
            return '<button class="tts-chip" data-preset="' + p + '">' + (names[p] || p) + '</button>';
        }).join('');
        var cur = '';
        if (eng.effects)
            cur = eng.effects.preset || 'none';
        var html = '<div class="tts-grid" id="fx-presets">' + chips + '</div>' +
            '<div class="tts-row"><label>开关</label>' +
            '<button class="tts-chip" id="fx-toggle">' + (fxActive() ? '关闭音效' : '开启音效') + '</button>' +
            '<button class="tts-chip" id="fx-reset">重置</button></div>';
        openPop(html, '音效（与视频播放音效通用）');
        var grid = pop.querySelector('#fx-presets');
        grid.querySelectorAll('.tts-chip').forEach(function (b) {
            var name = b.dataset.preset;
            b.classList.toggle('active', name === cur);
            b.onclick = function () {
                attachFx();
                if (fx) {
                    fx.setBypass(false);
                    fx.applyPreset(name);
                }
                grid.querySelectorAll('.tts-chip').forEach(function (x) { x.classList.toggle('active', x === b); });
                refreshFxBtn();
                toast('音效：' + (names[name] || name));
            };
        });
        var tg = $id('fx-toggle');
        if (tg)
            tg.onclick = function () {
                attachFx();
                if (!fx)
                    return;
                // 正确翻转：bypassed=true(绕过/原声) ⇄ false(处理中)
                fx.setBypass(!fx.bypassed);
                refreshFxBtn();
                var on = fxActive();
                tg.textContent = on ? '关闭音效' : '开启音效';
                toast(on ? '音效已开启' : '音效已关闭（原声直通）');
            };
        var rs = $id('fx-reset');
        if (rs)
            rs.onclick = function () {
                attachFx();
                if (!fx)
                    return;
                fx.applyPreset('none');
                if (fx.setGEQ)
                    fx.setGEQ([0, 0, 0, 0, 0, 0, 0, 0, 0, 0]);
                fx.setBypass(false);
                refreshFxBtn();
                toast('音效已重置');
            };
    }
    // ================= 引擎 / 音色 / 预读 / 定时 / 倍速 =================
    // 参考主流听书：音色面板 = 试听 + 确认两步；点击音色先「试听」，「用此音色」才生效
    function voiceName(v) { return voiceLabel(prefs.engine, v) || ''; }
    function updateVoiceBtn() {
        var b = $id('tts-voice');
        if (!b)
            return;
        var v = voiceOf();
        var nm = voiceName(v) || '';
        b.textContent = nm ? nm.slice(0, 2) : '声';
        b.title = '音色：' + (nm || v || '默认') + '（点击切换）';
    }
    function playDemo(v, name) {
        try {
            if (demoAudio) {
                demoAudio.pause();
                demoAudio = null;
            }
        }
        catch (e) { }
        var nm = name || voiceName(v) || v;
        var text = '你好，我是' + nm + '，接下来由我为您朗读。';
        var d = new Audio();
        demoAudio = d;
        d.src = synthUrl(text, v);
        d.play().catch(function () { });
        d.onended = function () { try {
            if (demoAudio === d)
                demoAudio = null;
        }
        catch (e) { } };
    }
    // ---- 引擎热切换：作废旧预取 → 按新引擎分段重切本章 → 从当前段落续播 ----
    // 分段字数随引擎变化（vivo 360 / DeepSeek 200），已切好的 units 必须重切，
    // 否则超长段会被新引擎拒收。
    function rebuildUnits() {
        var keepP = (units[curU] && units[curU].p) || null;
        var nu = collectUnits();
        units = nu;
        var idx = 0;
        if (keepP) {
            for (var i = 0; i < nu.length; i++) {
                if ((nu[i].paras || []).indexOf(keepP) >= 0) {
                    idx = i;
                    break;
                }
            }
        }
        curU = nu.length ? Math.min(idx, nu.length - 1) : -1;
        curS = 0;
        return curU;
    }
    function switchEngine(id) {
        if (!id || id === prefs.engine) {
            if (pop)
                pop.classList.remove('show');
            return;
        }
        var c = capOf(id);
        if (!c || !c.available) {
            toast('该朗读引擎当前不可用');
            return;
        }
        prefs.engine = id;
        voiceSel = null;
        preSeq++; // 旧引擎的预读轮询作废
        ensureVoice();
        savePrefs();
        purgeQueue();
        updateEngineBtn();
        updateVoiceBtn();
        if (pop)
            pop.classList.remove('show');
        var label = engineName(id);
        if (units.length && active)
            rebuildUnits();
        if (playing) {
            playSub();
        }
        else if (audio) {
            // 暂停态切引擎：必须丢掉旧引擎的音频，否则点播放会继续放上一引擎的声音
            try {
                if (audio.src && audio.src.indexOf('blob:') === 0)
                    URL.revokeObjectURL(audio.src);
            }
            catch (e) { }
            audio.removeAttribute('src');
            curBlobUrl = null;
        }
        toast(c.ready ? ('已切换到 ' + label + '，重新朗读本段')
            : ('已切换到 ' + label + '（尚未就绪，可能无法合成）'));
    }
    function enginePop() {
        var open = function () {
            var list = availEngines();
            if (!list.length) {
                toast('没有可用的朗读引擎');
                return;
            }
            var html = '<div class="tts-grid">' + list.map(function (e) {
                return '<button class="tts-chip' + (e.id === prefs.engine ? ' active' : '') +
                    (e.ready ? '' : ' dim') + '" data-engine="' + esc(e.id) + '">' +
                    esc(e.short || e.name) +
                    '<small style="opacity:.7"> · ' + ((e.voices || []).length) + ' 音色</small>' +
                    '</button>';
            }).join('') + '</div>' +
                '<div class="tts-row" style="display:block;opacity:.75;font-size:12px">' +
                esc((curCap() && curCap().note) || '') + '</div>';
            openPop(html, '朗读引擎（切换即时生效）');
            pop.querySelectorAll('[data-engine]').forEach(function (b) {
                b.onclick = function () { switchEngine(b.dataset.engine); };
            });
        };
        var run = function () { open(); updateEngineBtn(); };
        if (engineCaps)
            run();
        else
            ensureEngines().then(run).catch(function () { toast('获取引擎能力失败'); });
    }
    // ---- 本章预读（后台整章预合成，DeepSeek 这类逐段合成引擎尤其受益） ----
    function currentChapterText() {
        return units.map(function (u) {
            return (u.paras || [u.p]).map(function (el) {
                return el ? (el.textContent || '').replace(/\u00a0/g, ' ').trim() : '';
            }).filter(function (t) { return !!t; }).join('\n\n');
        }).filter(function (t) { return !!t; }).join('\n\n');
    }
    function prePop() {
        if (!active || !units.length) {
            toast('请先进入听书');
            return;
        }
        var text = currentChapterText();
        if (!text) {
            toast('本章无可朗读内容');
            return;
        }
        var eng = prefs.engine, v = voiceOf();
        toast('已提交本章预读（' + engineName(eng) + '）');
        ttsPost(API + '/chapter_task', { text: text, engine: eng, voice: v })
            .then(function (d) {
            if (!d || !d.success)
                throw new Error((d && d.error) || '提交失败');
            var t = d.task || {};
            toast('预读中 0/' + (t.segments || 0));
            pollPre(t.id, t.segments || 0);
        })
            .catch(function (e) { toast('预读提交失败：' + (e.message || e)); });
    }
    function pollPre(tid, total) {
        var seq = ++preSeq;
        var tick = function () {
            if (seq !== preSeq)
                return;
            loadJSON(API + '/chapter_task/' + tid).then(function (d) {
                if (seq !== preSeq)
                    return;
                var t = (d && d.task) || {};
                if (t.status === 'done') {
                    toast('本章预读完成（' + (t.segments || total) + ' 段，命中缓存 '
                        + (t.cache_hits || 0) + '）');
                    return;
                }
                if (t.status === 'error' || t.status === 'cancelled') {
                    toast('预读结束：' + (t.error || t.status));
                    return;
                }
                toast('预读中 ' + (t.done || 0) + '/' + (t.segments || total));
                setTimeout(tick, 3000);
            }).catch(function () { if (seq === preSeq)
                setTimeout(tick, 5000); });
        };
        setTimeout(tick, 1500);
    }
    // 大音色表（多厂商引擎可达 600+ 条）的展示上限：超过就「每组折叠 + 给搜索框」。
    // 折叠与搜索都是**数据驱动**的，不针对任何引擎 id —— vivo/DeepSeek 那种小表行为不变。
    var VOICE_COLLAPSE_AT = 60; // 超过这么多条才启用折叠/搜索
    var VOICE_GROUP_CAP = 12; // 每组默认先露几个
    function voicePop() {
        var open = function () {
            var vs = voicesOf();
            if (!vs.length) {
                toast('当前引擎没有可用音色');
                return;
            }
            var cur = voiceSel || voiceOf();
            // 按 group 分区展示（官方音色 / 超拟人 / 小V 角色）。
            // 三组存在**同名**音色（如「甜美依格」经典版 x2_yige 与 超拟人版 yige），
            // 不分区会让用户在弹窗里看到两个一模一样的名字而无从选择。
            var order = [], gmap = {};
            vs.forEach(function (v) {
                var g = v.group || '';
                if (!gmap[g]) {
                    gmap[g] = { name: v.group_name || '', items: [] };
                    order.push(g);
                }
                gmap[g].items.push(v);
            });
            var many = vs.length > VOICE_COLLAPSE_AT;
            var cap = many ? VOICE_GROUP_CAP : 0;
            var st = { q: '', revealed: {} }; // 本次面板的展示状态（搜索词 / 已展开的组）
            var grid = function (items, g) {
                return '<div class="tts-grid">' + items.map(function (v, i) {
                    // title 给出「名称 · 官方描述 · vcn」——三组存在同名音色，靠描述才能分辨；
                    // 按钮内只挂性别，避免长描述撑坏网格布局
                    var tip = [v.name || v.id, v.desc || '', v.id].filter(function (s) { return s; }).join(' · ');
                    // data-s：搜索用的归一化索引串，避免过滤时反复拼串
                    var s = [v.name, v.id, v.desc, v.gender].filter(function (x) { return x; })
                        .join(' ').toLowerCase();
                    var hide = (cap && i >= cap) ? ' style="display:none" data-capped="1"' : '';
                    return '<button class="tts-chip" data-vcn="' + esc(v.id) + '" data-g="' + esc(g) +
                        '" data-s="' + esc(s) + '"' + hide + ' title="' + esc(tip) + '">' +
                        esc(v.name || v.id) + (v.gender ? '<small style="opacity:.7"> · ' + esc(v.gender) + '</small>' : '') +
                        '</button>';
                }).join('') + '</div>';
            };
            var multi = order.length > 1;
            var body = order.map(function (g) {
                var grp = gmap[g];
                return '<div class="tts-vblock" data-g="' + esc(g) + '">' +
                    (multi && grp.name ? '<div class="tts-vgroup" data-g="' + esc(g) + '">' + esc(grp.name) + '</div>' : '') +
                    grid(grp.items, g) +
                    (cap && grp.items.length > cap
                        ? '<div class="tts-grid" style="margin:4px 0 0"><button class="tts-chip tts-expand" data-exp="' +
                            esc(g) + '">展开其余 ' + (grp.items.length - cap) + ' 个</button></div>'
                        : '') +
                    '</div>';
            }).join('');
            var html = '<div class="tts-vhead">' +
                '<div class="tts-row tts-vbar">' +
                '<button class="tts-chip primary-chip" id="tts-v-play">▶ 试听</button>' +
                '<button class="tts-chip primary-chip" id="tts-v-ok">✓ 用此音色朗读</button>' +
                '</div>' +
                (many ? '<input class="tts-search" id="tts-v-search" type="search" autocomplete="off" ' +
                    'placeholder="搜索 ' + vs.length + ' 个音色（名称 / 描述）">' : '') +
                '</div>' + body;
            openPop(html, '朗读音色 · ' + engineName() + (many ? ' · 共 ' + vs.length + ' 个' : '') +
                ' · 点选后先试听');
            voiceSel = null;
            // 高亮当前
            pop.querySelectorAll('[data-vcn]').forEach(function (b) {
                var v = b.dataset.vcn;
                b.classList.toggle('active', v === cur);
                b.onclick = function () {
                    voiceSel = v;
                    pop.querySelectorAll('[data-vcn]').forEach(function (x) { x.classList.toggle('active', x === b); });
                    playDemo(v);
                };
            });
            // 折叠 / 展开 / 搜索：只在「大表」时挂载（小表完全走原路径）
            if (many) {
                var apply = function () {
                    var q = (st.q || '').trim().toLowerCase();
                    pop.querySelectorAll('[data-vcn]').forEach(function (b) {
                        var hit = !q || (b.dataset.s || '').indexOf(q) >= 0;
                        var capped = b.getAttribute('data-capped') === '1';
                        // 搜索命中时无视折叠上限：否则 400 多条里的目标永远翻不到
                        var reveal = q ? true : (st.revealed[b.dataset.g] === true);
                        b.style.display = (hit && (!capped || reveal)) ? '' : 'none';
                    });
                    pop.querySelectorAll('.tts-vblock').forEach(function (blk) {
                        var any = false;
                        blk.querySelectorAll('[data-vcn]').forEach(function (b) {
                            if (b.style.display !== 'none')
                                any = true;
                        });
                        blk.style.display = any ? '' : 'none'; // 整组无命中 → 连分组标题一起收起
                    });
                    pop.querySelectorAll('[data-exp]').forEach(function (b) {
                        if (b.parentNode) {
                            b.parentNode.style.display = (q || st.revealed[b.dataset.exp]) ? 'none' : '';
                        }
                    });
                };
                pop.querySelectorAll('[data-exp]').forEach(function (b) {
                    b.onclick = function () { st.revealed[b.dataset.exp] = true; apply(); };
                });
                var inp = $id('tts-v-search');
                if (inp) {
                    inp.oninput = function () { st.q = inp.value || ''; apply(); };
                    inp.onkeydown = function (e) {
                        if (e.key === 'Escape') {
                            inp.value = '';
                            st.q = '';
                            apply();
                            e.stopPropagation();
                            e.preventDefault();
                        }
                    };
                }
                apply();
            }
            var pb = $id('tts-v-play');
            if (pb)
                pb.onclick = function () { playDemo(voiceSel || voiceOf()); };
            var ob = $id('tts-v-ok');
            if (ob)
                ob.onclick = function () {
                    var v = voiceSel || voiceOf();
                    if (!v)
                        return;
                    prefs.voices = prefs.voices || {};
                    prefs.voices[prefs.engine] = v; // 每个引擎各记各的音色
                    savePrefs();
                    purgeQueue(); // 旧音色预取作废
                    updateVoiceBtn();
                    pop.classList.remove('show');
                    toast('音色已切换，重新朗读本段');
                    restartSegment();
                };
        };
        // 入口按钮同步展示当前音色名（能力表懒加载完成后刷新）
        var run = function () { open(); updateVoiceBtn(); };
        if (engineCaps)
            run();
        else
            ensureEngines().then(run).catch(function () { toast('获取引擎能力失败'); });
    }
    function cycleSpeed() {
        var seq = [0.75, 1, 1.25, 1.5, 2];
        var i = seq.indexOf(prefs.rate);
        prefs.rate = seq[(i + 1) % seq.length];
        savePrefs();
        if (audio) {
            try {
                audio.playbackRate = prefs.rate;
            }
            catch (e) { }
        }
        updateSpeedLabel();
        if (playing)
            restartSegment();
        else
            toast('倍速 ' + prefs.rate + 'x');
    }
    function cachePop() {
        loadJSON(API + '/cache/stats').then(function (d) {
            var mb = ((d.file_bytes || 0) / 1048576).toFixed(1);
            var html = '<div class="tts-row" style="justify-content:space-between"><span>朗读缓存（用户目录 .temp/tts，SQL 索引）</span></div>' +
                '<div class="tts-row"><b>' + (d.file_count || 0) + '</b>&nbsp;个音频 · ' + mb + ' MB</div>' +
                '<div class="tts-row"><button class="tts-chip primary-chip" id="tts-cache-clear">清空朗读缓存</button></div>';
            openPop(html, '朗读缓存');
            var b = $id('tts-cache-clear');
            if (b) {
                b._armed = false;
                b.onclick = function () {
                    if (!b._armed) {
                        b._armed = true;
                        b.textContent = '确认清空？将删除全部已合成音频';
                        setTimeout(function () { b._armed = false; b.textContent = '清空朗读缓存'; }, 5000);
                        return;
                    }
                    // 清除前先暂停（避免播放中的句因文件被删而报错跳句）
                    if (playing) {
                        if (audio)
                            audio.pause();
                        playing = false;
                        updatePlayIcon();
                    }
                    ttsPost(API + '/cache/clear').then(function (dd) {
                        toast(dd && dd.success ? ('已清除 ' + (dd.removed || 0) + ' 个缓存（' + fmtMB(dd.freed || 0) + '）') : '清除失败');
                        purgeQueue();
                        if (pop)
                            pop.classList.remove('show');
                        restartSegment();
                    }).catch(function (e) { toast('清除失败：' + e.message); });
                };
            }
        }).catch(function () { toast('读取缓存信息失败'); });
    }
    function fmtMB(b) { return (b / 1048576).toFixed(1) + ' MB'; }
    // 带 CSRF 的 POST（项目全局写守卫要求 X-CSRF-Token）
    var _csrf = '';
    function ttsPost(url, body) {
        var doIt = function () {
            var opt = {
                method: 'POST',
                headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': _csrf },
            };
            if (body !== undefined)
                opt.body = JSON.stringify(body);
            return fetch(url, opt).then(function (r) { return r.json(); });
        };
        if (_csrf)
            return doIt();
        return fetch('/api/auth/csrf_token').then(function (r) { return r.json(); }).then(function (d) {
            _csrf = d.csrf_token || '';
            return doIt();
        });
    }
    function timerPop() {
        var opts = [
            { v: 0, t: '关闭定时' }, { v: 15, t: '15 分钟' }, { v: 30, t: '30 分钟' },
            { v: 45, t: '45 分钟' }, { v: 60, t: '60 分钟' }
        ];
        var html = '<div class="tts-grid">' + opts.map(function (o) {
            var activeCls = (!timerId && o.v === 0) ? ' active' : '';
            return '<button class="tts-chip' + activeCls + '" data-min="' + o.v + '">' + o.t + '</button>';
        }).join('') + '</div>';
        openPop(html, '定时停止朗读');
        pop.querySelectorAll('[data-min]').forEach(function (b) {
            b.onclick = function () {
                var mins = parseInt(b.dataset.min, 10);
                setTimer(mins);
                pop.classList.remove('show');
            };
        });
    }
    function setTimer(mins) {
        if (timerId) {
            clearTimeout(timerId);
            timerId = null;
        }
        if (mins > 0) {
            timerEnd = Date.now() + mins * 60000;
            timerId = setTimeout(function () {
                timerId = null;
                if (playing) {
                    togglePlay();
                    toast('定时结束，已暂停');
                }
                var b = $id('tts-timer');
                if (b)
                    b.classList.remove('active');
            }, mins * 60000);
            toast('将在 ' + mins + ' 分钟后停止');
            var b = $id('tts-timer');
            if (b)
                b.classList.add('active');
        }
        else {
            var bb = $id('tts-timer');
            if (bb)
                bb.classList.remove('active');
            toast('已关闭定时');
        }
    }
    // ================= 分角色朗读：角色分析 + 音色分配 =================
    function roleKeyOf(role, speaker) {
        role = role || 'narration';
        var sp = (speaker || '').trim();
        if (role === 'dialogue')
            return 'spk:' + (sp || '?');
        if (role === 'thought')
            return 'thought:' + (sp || '?');
        if (role === 'os')
            return 'os';
        return 'narration';
    }
    // 调后端做整章角色结构化（仅手动触发）。结果按章缓存，重进本章/跨章秒回。
    function analyzeRoles(force) {
        if (analyzing)
            return;
        var ck = chapterKey();
        if (!force && roleCache[ck] && roleCache[ck].segments) {
            applyRoleResult(ck, roleCache[ck], false, true);
            return;
        }
        var paras = collectParagraphs();
        if (!paras.length) {
            toast('本章无可朗读内容');
            return;
        }
        analyzing = true;
        toast('正在分析本章角色（调用云模型，请稍候）');
        ttsPost(API + '/role/analyze', {
            engine: prefs.engine,
            paragraphs: paras.map(function (p) { return { idx: p.idx, text: p.text }; })
        }).then(function (d) {
            analyzing = false;
            if (!d || !d.success)
                throw new Error((d && d.error) || '分析失败');
            applyRoleResult(ck, { segments: d.segments, roles: d.roles }, true, false);
        }).catch(function (e) {
            analyzing = false;
            toast('角色分析失败：' + (e.message || e));
        });
    }
    // 把分析结果落到 roleSegments / roleList（应用手动覆盖），并重建 units。
    // save=写缓存；silent=不弹 toast（跨章复用缓存时静默）。
    function applyRoleResult(ck, res, save, silent) {
        var segs = res.segments || [];
        var roles = res.roles || [];
        roleSegments = {};
        segs.forEach(function (s) {
            var key = roleKeyOf(s.role, s.speaker);
            var v = (prefs.roleVoices && prefs.roleVoices[key]) || s.voice || '';
            roleSegments[s.idx] = { role: s.role, speaker: s.speaker || '', voice: v };
        });
        roleList = roles.map(function (r) {
            var v = (prefs.roleVoices && prefs.roleVoices[r.key]) || r.voice || '';
            return { key: r.key, label: r.label || r.key, voice: v };
        });
        roleChapterKey = ck;
        if (save) {
            roleCache[ck] = { segments: segs, roles: roles, ts: Date.now() };
            saveRoleCache();
        }
        renderRolePanel();
        if (units.length && active)
            rebuildUnits();
        if (!silent && active && playing)
            playSub();
        else if (!silent && active)
            toast('已应用分角色音色（' + roleList.length + ' 个角色）');
    }
    function reapplyRoleOverrides() {
        var ck = roleChapterKey;
        if (ck && roleCache[ck])
            applyRoleResult(ck, roleCache[ck], false, true);
    }
    // ---- 分角色音色选择器（替代原生 select：按厂商折叠 + 性别标签 + 搜索，移动端更好点） ----
    function roleVoiceId(key, fallback) {
        if (prefs.roleVoices && prefs.roleVoices[key])
            return prefs.roleVoices[key];
        return fallback || '';
    }
    function voiceById(id) {
        if (!id)
            return null;
        var vs = voicesOf();
        for (var i = 0; i < vs.length; i++)
            if (vs[i].id === id)
                return vs[i];
        return null;
    }
    function genderTag(g) {
        var s = { '女声': '女', '男声': '男' }[(g || '').trim()] || '';
        if (!s)
            return '';
        return '<span class="rp-g rp-g-' + (s === '女' ? 'female' : 'male') + '">' + s + '</span>';
    }
    // 音色所属「厂商」：group 形如 `provider/model`（featured 无斜杠）。厂商中文名从
    // group_name 的「厂商 · 型号」前半段取（数据驱动，不硬编码厂商表）。
    function vendorOf(v) { return String((v && v.group) || '').split('/')[0] || ''; }
    function vendorLabelOf(v, p) {
        var gn = String((v && v.group_name) || '');
        return gn.split(' · ')[0].replace(/（.*?）|\(.*?\)/g, '').trim() || p || '其它';
    }
    function modelTagOf(v) { return String((v && v.group) || '').split('/')[1] || ''; }
    function roleVoicePop(rkey, rlabel) {
        var vs = voicesOf();
        if (!vs.length) {
            toast('当前引擎没有可用音色');
            return;
        }
        hideToast();
        var fallback = '';
        for (var i = 0; i < roleList.length; i++)
            if (roleList[i].key === rkey)
                fallback = roleList[i].voice || '';
        var override = (prefs.roleVoices && prefs.roleVoices[rkey]) || '';
        var curId = override || fallback;
        // 按厂商分区（保持音色表原顺序）
        var order = [], gmap = {}, vlabel = {};
        vs.forEach(function (v) {
            var p = vendorOf(v);
            if (!gmap[p]) {
                gmap[p] = [];
                order.push(p);
                vlabel[p] = vendorLabelOf(v, p);
            }
            gmap[p].push(v);
        });
        var curVendor = '';
        vs.forEach(function (v) { if (v.id === curId)
            curVendor = vendorOf(v); });
        var st = { collapsed: {} };
        order.forEach(function (p) { st.collapsed[p] = (p !== curVendor); }); // 仅当前音色所在厂商默认展开
        var many = vs.length > 12;
        var body = order.map(function (p) {
            var items = gmap[p], curName = '';
            var rows = items.map(function (v) {
                var act = (v.id === curId);
                if (act)
                    curName = v.name || v.id;
                var model = modelTagOf(v);
                var s = [v.name, v.id, v.desc, v.gender, model, vlabel[p]]
                    .filter(function (x) { return x; }).join(' ').toLowerCase();
                return '<button class="rp-voice' + (act ? ' active' : '') + '" data-v="' + esc(v.id) +
                    '" data-s="' + esc(s) + '"><span class="rp-vname">' + esc(v.name || v.id) + '</span>' +
                    genderTag(v.gender) +
                    (model ? '<span class="rp-vmodel">' + esc(model) + '</span>' : '') +
                    (act ? '<span class="rp-vchk">✓</span>' : '') + '</button>';
            }).join('');
            return '<div class="rp-sec' + (st.collapsed[p] ? ' collapsed' : '') + '" data-p="' + esc(p) + '">' +
                '<button class="rp-sec-head" data-p="' + esc(p) + '">' +
                '<span class="rp-sec-name">' + esc(vlabel[p]) + '</span>' +
                '<span class="rp-sec-count">' + items.length + '</span>' +
                (curName ? '<span class="rp-sec-cur">' + esc(curName) + '</span>' : '') +
                '<span class="rp-chev">▾</span></button>' +
                '<div class="rp-sec-body">' + rows + '</div></div>';
        }).join('');
        var head = '<div class="tts-vhead">' +
            (many ? '<input class="tts-search" id="rp-search" type="search" autocomplete="off" ' +
                'placeholder="搜索 ' + vs.length + ' 个音色（名称 / 厂商 / 描述）">' : '') +
            '</div>';
        var defRow = '<button class="rp-voice rp-default' + (override ? '' : ' active') + '" data-v="">' +
            '<span class="rp-vname">默认音色（跟随当前朗读音色）</span>' +
            (!override ? '<span class="rp-vchk">✓</span>' : '') + '</button>';
        openPop(head + defRow + body + '<div class="rp-empty" id="rp-empty" style="display:none">没有匹配的音色</div>', '选择音色 · ' + rlabel);
        // 选一个音色（含「默认」）→ 记住覆盖并立即生效
        pop.querySelectorAll('.rp-voice').forEach(function (b) {
            b.onclick = function () {
                var v = b.dataset.v;
                prefs.roleVoices = prefs.roleVoices || {};
                if (v)
                    prefs.roleVoices[rkey] = v;
                else
                    delete prefs.roleVoices[rkey];
                savePrefs();
                pop.classList.remove('show');
                reapplyRoleOverrides();
                renderRolePanel();
            };
        });
        // 厂商折叠
        pop.querySelectorAll('.rp-sec-head').forEach(function (b) {
            b.onclick = function () { b.parentNode.classList.toggle('collapsed'); };
        });
        // 搜索：命中即自动展开该分区，清空则恢复原折叠状态
        var inp = $id('rp-search');
        if (inp) {
            var apply = function () {
                var q = (inp.value || '').trim().toLowerCase();
                var anyTotal = false;
                pop.querySelectorAll('.rp-sec').forEach(function (sec) {
                    var any = false;
                    sec.querySelectorAll('.rp-voice').forEach(function (b) {
                        var hit = !q || (b.dataset.s || '').indexOf(q) >= 0;
                        b.style.display = hit ? '' : 'none';
                        if (hit)
                            any = true;
                    });
                    sec.style.display = any ? '' : 'none';
                    if (q)
                        sec.classList.remove('collapsed');
                    else
                        sec.classList.toggle('collapsed', !!st.collapsed[sec.dataset.p]);
                    if (any)
                        anyTotal = true;
                });
                var dr = pop.querySelector('.rp-default');
                if (dr)
                    dr.style.display = q ? 'none' : '';
                var em = $id('rp-empty');
                if (em)
                    em.style.display = (q && !anyTotal) ? '' : 'none';
            };
            inp.oninput = apply;
            inp.onkeydown = function (e) {
                if (e.key === 'Escape') {
                    inp.value = '';
                    apply();
                    e.stopPropagation();
                    e.preventDefault();
                }
            };
        }
    }
    // 「更多设置」面板本身可滚动，但角色行是面板里最后一块 —— 分析出 4 行后最后一行会落到
    // 面板可视底之下（移动端实测越界 103px、点下去命中的是听书条按钮），看起来像「没分析出来」。
    // 只滚面板自己的 .reader-more-body（直接改 scrollTop，不用 scrollIntoView，
    // 避免连带滚动 body/main-area 这类祖先滚动容器）。
    function revealRoleList() {
        var panel = $id('reader-more-panel');
        var list = $id('tts-role-list');
        if (!panel || !list || !panel.classList.contains('show'))
            return;
        var body = panel.querySelector('.reader-more-body');
        if (!body)
            return;
        var over = list.getBoundingClientRect().bottom - body.getBoundingClientRect().bottom;
        if (over <= 0)
            return;
        body.scrollTop = body.scrollTop + over + 8;
    }
    function renderRolePanel() {
        var opt = $id('tts-role-option');
        if (!opt)
            return;
        opt.style.display = available ? '' : 'none';
        var en = $id('tts-role-enabled');
        if (en)
            en.classList.toggle('active', !!roleEnabled);
        var list = $id('tts-role-list');
        if (!list)
            return;
        if (!roleList.length) {
            list.innerHTML = '<div class="reader-more-hint">未分析。开启后点「分析本章」，用云模型标注旁白/对话/OS/内心独白并自动分配音色（LLM 需在「设置→AI管理」配置）。</div>';
            return;
        }
        var html = roleList.map(function (r) {
            var vid = roleVoiceId(r.key, r.voice);
            var v = voiceById(vid);
            var nm = v ? (v.name || vid) : (vid || '默认音色');
            return '<div class="tts-role-row"><span class="tts-role-name">' + esc(r.label) + '</span>' +
                '<button class="tts-role-pick" data-key="' + esc(r.key) + '">' +
                '<span class="rp-main">' + esc(nm) + '</span>' +
                (v ? genderTag(v.gender) : '') +
                '<span class="rp-chev">▾</span></button></div>';
        }).join('');
        list.innerHTML = html;
        list.querySelectorAll('.tts-role-pick').forEach(function (b) {
            b.onclick = function (e) {
                e.stopPropagation(); // 防止冒泡到 openPop 的「点外关闭」监听
                var key = b.dataset.key, label = key;
                for (var i = 0; i < roleList.length; i++)
                    if (roleList[i].key === key)
                        label = roleList[i].label;
                roleVoicePop(key, label);
            };
        });
        revealRoleList();
    }
    function openRolePanel() {
        var panel = $id('reader-more-panel');
        var mb = $id('more-settings-btn');
        if (panel && mb && !panel.classList.contains('show'))
            mb.click();
        var opt = $id('tts-role-option');
        if (opt) {
            opt.style.display = available ? '' : 'none';
            try {
                opt.scrollIntoView({ behavior: 'smooth', block: 'center' });
            }
            catch (e) { }
        }
        renderRolePanel();
    }
    function bindRolePanel() {
        var enb = $id('tts-role-enabled');
        if (enb)
            enb.onclick = function () {
                roleEnabled = !roleEnabled;
                prefs.roleEnabled = roleEnabled;
                savePrefs();
                enb.classList.toggle('active', roleEnabled);
                toast(roleEnabled ? '分角色已开启：点「分析本章」标注角色' : '已关闭分角色（恢复单音色）');
                if (units.length && active)
                    rebuildUnits();
                if (active && playing)
                    playSub();
                renderRolePanel();
            };
        var anb = $id('tts-role-analyze');
        if (anb)
            anb.onclick = function () { analyzeRoles(true); };
    }
    // ================= 播放控制 =================
    function ensureAudio() {
        if (audio)
            return audio;
        audio = new Audio();
        audio.preload = 'auto';
        audio.addEventListener('ended', onEnded);
        audio.addEventListener('error', onError);
        audio.addEventListener('timeupdate', onTime);
        audio.addEventListener('loadedmetadata', onMeta);
        return audio;
    }
    function synthUrl(text, voice, prio) {
        // 不传 fmt：输出格式由后端按引擎能力收敛。两条引擎的出口在服务端
        // （tts_audio）已统一重采样为 44.1k wav —— 24k 源经 WebAudio 会变调/空耳。
        // prio=1 标记「预取」（可以让路）；不传表示用户正在等这一句，会被优先合成。
        return API + '/synth?engine=' + encodeURIComponent(prefs.engine) +
            '&text=' + encodeURIComponent(text) +
            '&voice=' + encodeURIComponent(voice || voiceOf()) +
            (prio ? '&prio=' + prio : '');
    }
    // 合成接口在未命中缓存时返回 202（后端把慢引擎的合成放进后台队列，见 tts_jobs）：
    // 这里按 retry_after 轮询，直到拿到音频为止，返回 blob objectURL。
    var SYNTH_MAX_WAIT = 120000; // 单段轮询累计上限（ms）
    var MAX_SYNTH_FAIL = 3; // 连续合成失败几次就停（防系统性故障时无限跳过）
    function sleep(ms) {
        return new Promise(function (res) { setTimeout(res, ms); });
    }
    function retryAfter() {
        var c = curCap();
        return (c && c.retry_after) || 0.5;
    }
    function failResp(r) {
        return r.json().catch(function () { return {}; }).then(function (d) {
            throw new Error(d.error || ('HTTP ' + r.status));
        });
    }
    function fetchAudioBlob(text, voice, prio) {
        var deadline = Date.now() + SYNTH_MAX_WAIT;
        var tries = 0;
        var attempt = function () {
            return fetch(synthUrl(text, voice, prio)).then(function (r) {
                if (r.status !== 202) {
                    if (!r.ok)
                        return failResp(r);
                    return r.blob().then(function (b) {
                        return URL.createObjectURL(b);
                    });
                }
                if (Date.now() > deadline)
                    throw new Error('合成超时（云端未返回）');
                return r.json().catch(function () { return {}; }).then(function (d) {
                    // 逐步退避：合成越久轮询越稀（上限 3s）。固定间隔会把请求与日志
                    // 刷爆（vivo 0.4s 固定间隔 = 每秒 2.5 次请求，而合成只要 ~1s）。
                    var base = Math.max(200, (d.retry_after || retryAfter()) * 1000);
                    var wait = Math.min(base * (1 + 0.5 * tries), 3000);
                    tries++;
                    return sleep(wait).then(attempt);
                });
            });
        };
        return attempt();
    }
    function playSub() {
        if (curU < 0 || !units.length)
            return;
        var u = units[curU];
        if (!u || curS >= u.subs.length) {
            onUnitDone();
            return;
        }
        ensureAudio();
        playing = true;
        startTime = Date.now();
        highlight();
        updateTitle();
        updatePlayIcon();
        var text = u.subs[curS].text;
        var voice = unitVoice(u);
        var key = subKey(voice, text);
        // ① 预取队列命中 → 零等待直接播
        for (var i = 0; i < queue.length; i++) {
            if (queue[i].key === key) {
                startPlay(queue.splice(i, 1)[0].url);
                return;
            }
        }
        // ② 未命中 → 取 blob（可能要轮询若干轮）
        var seq = ++playSeq;
        fetchAudioBlob(text, voice).then(function (url) {
            if (seq !== playSeq) { // 期间已切句/切引擎/退出：作废
                try {
                    URL.revokeObjectURL(url);
                }
                catch (e) { }
                return;
            }
            synthFail = 0;
            startPlay(url);
        }).catch(function (e) {
            if (seq !== playSeq)
                return;
            // 单句失败不该把整章卡死（如残留的纯符号段被云端拒）→ 跳过继续；
            // 但连续失败说明是系统性问题（凭据/网络），停下来提示。
            synthFail++;
            if (synthFail >= MAX_SYNTH_FAIL) {
                playing = false;
                updatePlayIcon();
                toast('连续 ' + synthFail + ' 句合成失败，已暂停：' + (e.message || e));
                return;
            }
            toast('本段合成失败，已跳过：' + (e.message || e));
            curS += 1;
            if (curU >= 0 && curU < units.length && curS < units[curU].subs.length) {
                playSub();
            }
            else {
                onUnitDone();
            }
        });
    }
    function startPlay(url) {
        // 换 src 前释放上一个 blob URL（避免内存堆积）
        try {
            if (audio.src && audio.src.indexOf('blob:') === 0 && audio.src !== url) {
                URL.revokeObjectURL(audio.src);
            }
        }
        catch (e) { }
        curBlobUrl = url;
        audio.src = url;
        audio.playbackRate = prefs.rate;
        if (!playing)
            return; // 等待期间用户已暂停：只备好 src
        audio.play().catch(function () {
            toast('点击播放开始听书'); // 自动播放被拦：等待手势
        });
        // 预取下 N 句（含跨段落边界），保证段间无缝；N 由引擎能力下发
        fillQueue(prefetchDepth());
    }
    // ===== 预取队列（分段音频 objectURL，按 引擎|音色|文本 去重） =====
    function subKey(voice, text) { return prefs.engine + '|' + voice + '|' + text; }
    function purgeQueue() {
        queueSeq++;
        filling = false;
        queue.forEach(function (q) {
            try {
                URL.revokeObjectURL(q.url);
            }
            catch (e) { }
        });
        queue = [];
        // curBlobUrl（当前正在播的 blob）不在此释放：由 startPlay 换 src / exitTTS 负责
    }
    // 预取**串行**拉取。慢引擎单段 5~15s 且后端是串行合成，并发预取只会让请求
    // 互相排队、白占服务端线程（严重时打满 waitress 线程池）——串行推进才正确。
    function fillQueue(depth) {
        var want = depth || 2;
        if (filling || queue.length >= want)
            return;
        filling = true;
        var seq = queueSeq;
        var next = function () {
            if (seq !== queueSeq) {
                filling = false;
                return;
            }
            if (queue.length >= want) {
                filling = false;
                return;
            }
            var it = nextSubToFetch(seq);
            if (!it) {
                filling = false;
                return;
            }
            fetchAudioBlob(it.text, it.voice, 1).then(function (url) {
                if (seq !== queueSeq) { // 队列已作废：blob 由 GC 回收
                    try {
                        URL.revokeObjectURL(url);
                    }
                    catch (e) { }
                    filling = false;
                    return;
                }
                if (queue.some(function (q) { return q.key === it.key; })) {
                    try {
                        URL.revokeObjectURL(url);
                    }
                    catch (e) { }
                }
                else {
                    queue.push({ key: it.key, url: url });
                }
                next();
            }).catch(function () { filling = false; });
        };
        next();
    }
    function nextSubToFetch(seq) {
        var u = curU, s = curS + 1, guard = 0;
        if (s >= units[u].subs.length) {
            u += 1;
            s = 0;
        }
        while (guard++ < 200) {
            if (seq !== queueSeq)
                return null;
            if (u >= units.length || !units[u])
                return null;
            if (s >= units[u].subs.length) {
                u += 1;
                s = 0;
                continue;
            }
            var text = units[u].subs[s].text;
            var v = unitVoice(units[u]);
            s += 1;
            var key = subKey(v, text);
            if (queue.some(function (q) { return q.key === key; }))
                continue;
            return { key: key, text: text, voice: v };
        }
        return null;
    }
    function onEnded() {
        curS += 1;
        playSub();
    }
    function onError() {
        if (!audio)
            return;
        var err = audio.error;
        if (err && err.code === 4 && audio.currentSrc) {
            toast('音频加载失败，尝试下一句');
        }
        curS += 1;
        // 防止连续报错死循环
        var guard = (curS < units[curU].subs.length) ? 1 : 0;
        if (guard)
            playSub();
        else
            onUnitDone();
    }
    function onTime() {
        var b = $id('tts-time');
        if (b && audio && !isNaN(audio.duration)) {
            b.textContent = fmtTime(audio.currentTime) + ' / ' + fmtTime(audio.duration);
            var tr = $id('tts-track-i');
            if (tr)
                tr.style.width = Math.min(100, (audio.currentTime / audio.duration) * 100) + '%';
        }
    }
    function onMeta() {
        // 开始播后将 AudioContext 恢复（音效需要）
        if (fx && fx.ctx && fx.ctx.state === 'suspended')
            fx.ctx.resume().catch(function () { });
    }
    function onUnitDone() {
        // 段落播完 → 下一段落；整章播完 → 下一章
        if (curU + 1 < units.length) {
            curU += 1;
            curS = 0;
            playSub();
        }
        else {
            var st = window.__readerState;
            if (st && st.nav && st.index < st.nav.length - 1) {
                wantNextChapter = true;
                window.__readerGo(st.index + 1);
                // renderChapter 会重绘，等 MutationObserver 后 playNextChapter
            }
            else {
                playing = false;
                updatePlayIcon();
                toast('全本朗读完毕');
                setBar(false);
            }
        }
    }
    function step(delta) {
        if (!units.length)
            return;
        purgeQueue(); // 跳句后旧预取作废
        if (delta < 0) {
            // 上一句：回到句首 or 上一段末
            if (curS > 0)
                curS -= 1;
            else if (curU > 0) {
                curU -= 1;
                curS = units[curU].subs.length - 1;
            }
            playSub();
        }
        else {
            curS += 1;
            if (curS >= units[curU].subs.length) {
                if (curU + 1 < units.length) {
                    curU += 1;
                    curS = 0;
                }
                else {
                    curS = units[curU].subs.length - 1;
                    return;
                }
            }
            playSub();
        }
    }
    function togglePlay() {
        if (!units.length)
            return;
        if (playing) {
            if (audio)
                audio.pause();
            playing = false;
            updatePlayIcon();
        }
        else {
            if (audio && audio.src) {
                audio.play().catch(function () { });
                playing = true;
                updatePlayIcon();
            }
            else if (curU >= 0) {
                playSub(); // 保留当前句位置（可能正等合成，不回到章首）
            }
            else {
                startPlaybackAt(currentPosUnit());
            }
        }
    }
    function seekFrac(frac) {
        if (!audio || isNaN(audio.duration))
            return;
        try {
            audio.currentTime = frac * audio.duration;
        }
        catch (e) { }
    }
    function restartSegment() {
        if (curU < 0)
            return;
        playSub();
    }
    function fmtTime(s) {
        s = Math.floor(s || 0);
        var m = Math.floor(s / 60), r = s % 60;
        return m + ':' + (r < 10 ? '0' : '') + r;
    }
    var followScroll = true; // 自动滚动跟随（用户手动滚动后暂停 5s）
    var lastUserScroll = 0;
    function highlight() {
        if (!units.length || curU < 0)
            return;
        units.forEach(function (u, i) {
            var on = (i === curU);
            (u.paras || [u.p]).forEach(function (el) {
                if (el)
                    el.classList.toggle('tts-playing', on);
            });
        });
        var u = units[curU];
        if (u.p && u.p.scrollIntoView && followScroll &&
            Date.now() - lastUserScroll > 4000) {
            try {
                u.p.scrollIntoView({ behavior: 'smooth', block: 'center' });
            }
            catch (e) {
                try {
                    u.p.scrollIntoView();
                }
                catch (e2) { }
            }
        }
    }
    function updateTitle() {
        var el = $id('tts-title');
        if (!el)
            return;
        var st = window.__readerState;
        var u = units[curU];
        var txt = u ? (u.subs[curS] || {}).text : '';
        var brief = (txt || '').slice(0, 18);
        var total = totalSubs();
        var idx = globalSubIndex() + 1;
        var chap = st && st.nav && st.nav[st.index] ? st.nav[st.index].label || ('第' + (st.index + 1) + '章') : '';
        el.innerHTML = '<b>' + esc(chap || '朗读') + '</b> · ' + esc(brief) + '…' +
            '<span style="opacity:.7"> [' + idx + '/' + total + ']</span>';
    }
    // 起点：当前阅读位置（视口内首段落或滚动位置附近），滚动模式才精确
    function currentPosUnit() {
        var st = window.__readerState;
        if (!st || !units.length)
            return 0;
        if (st.paginated)
            return 0; // 翻页模式从章首
        var content = document.querySelector('.reader-content');
        if (!content)
            return 0;
        var viewTop = content.getBoundingClientRect().top + 30;
        for (var i = 0; i < units.length; i++) {
            var r = units[i].p.getBoundingClientRect();
            if (r.bottom >= viewTop && r.top <= viewTop + 400)
                return i;
        }
        // fallback: 找第一个在视口内的
        for (var j = 0; j < units.length; j++) {
            var rr = units[j].p.getBoundingClientRect();
            if (rr.bottom > content.getBoundingClientRect().top)
                return j;
        }
        return 0;
    }
    // ================= 模式开关 / 跨章 =================
    function startPlaybackAt(startU) {
        // 音效不在此自动接入：createMediaElementSource 对 <audio> 只能成功一次，
        // 播放器刚建/换 src 时接入容易让声音走坏图（表现为空耳/异音）。
        // 默认原声播放；用户主动点开「音效」时才 attach（懒接入，参照移动阅读器）。
        purgeQueue();
        curU = Math.max(0, Math.min(startU, units.length - 1));
        curS = 0;
        playSub();
    }
    function enterTTS() {
        var st = window.__readerState;
        if (!st)
            return;
        units = collectUnits();
        if (!units.length) {
            toast('本章无可朗读内容');
            return;
        }
        // 当前引擎不可用（如账号被禁言）→ 提前告知，别等第一句失败才发现
        var c = curCap();
        if (c && !c.ready) {
            var other = availEngines().filter(function (e) { return e.ready; })[0];
            toast((c.short || c.name) + ' 当前不可用'
                + (other ? '，可在「引擎」里切到 ' + (other.short || other.name) : ''));
        }
        active = true;
        startThemeWatch();
        setBar(true);
        // 顶栏自动呼出状态提示
        var start = currentPosUnit();
        toast('从当前位置开始朗读');
        startPlaybackAt(start);
        startObserver();
    }
    function exitTTS() {
        active = false;
        playing = false;
        playSeq++; // 作废仍在等待的合成结果
        purgeQueue();
        if (audio) {
            audio.pause();
            if (audio.src && audio.src.indexOf('blob:') === 0) {
                try {
                    URL.revokeObjectURL(audio.src);
                }
                catch (e) { }
            }
            audio.removeAttribute('src');
        }
        curBlobUrl = null;
        units.forEach(function (u) {
            (u.paras || [u.p]).forEach(function (el) {
                if (el)
                    el.classList.remove('tts-playing', 'tts-sentence');
            });
        });
        setBar(false);
        wantNextChapter = false;
        if (timerId) {
            clearTimeout(timerId);
            timerId = null;
        }
        stopObserver();
        if (pop)
            pop.classList.remove('show');
    }
    // MutationObserver：跨章重绘后收集新章段落并续播
    function startObserver() {
        var content = document.querySelector('.reader-content');
        if (!content)
            return;
        // 滚动介入监听只需绑一次（常驻无妨）
        if (!content._ttsScrollBound) {
            content._ttsScrollBound = true;
            content.addEventListener('scroll', function () {
                lastUserScroll = Date.now();
            }, { passive: true });
            content.addEventListener('touchstart', function () { lastUserScroll = Date.now(); }, { passive: true });
        }
        if (observer)
            return;
        observer = new MutationObserver(function () {
            if (!active)
                return;
            var st = window.__readerState;
            if (!st)
                return;
            // reader.js 每次 renderChapter 都重建 innerHTML → 旧 units 失效
            if (wantNextChapter) {
                wantNextChapter = false;
                var seq = ++chapterSeq;
                setTimeout(function () {
                    if (seq !== chapterSeq || !active)
                        return;
                    units = collectUnits();
                    if (!units.length) {
                        playing = false;
                        updatePlayIcon();
                        return;
                    }
                    purgeQueue();
                    curU = 0;
                    curS = 0;
                    var ck = chapterKey();
                    // 跨章：若已分析过本章（缓存命中）且分角色开启 → 静默套用，无需重调 LLM
                    if (roleEnabled && roleCache[ck] && roleCache[ck].segments) {
                        applyRoleResult(ck, roleCache[ck], false, true);
                    }
                    if (playing)
                        playSub();
                }, 60);
            }
        });
        observer.observe(content, { childList: true, subtree: true });
    }
    function stopObserver() {
        if (observer) {
            observer.disconnect();
            observer = null;
        }
    }
    // 顶栏「听书」按钮注入
    function injectToolbarBtn() {
        var host = document.getElementById('reader-toolbar');
        if (!host)
            return;
        var btn = document.createElement('button');
        btn.id = 'tts-toolbar-btn';
        btn.className = 'reader-tool-btn';
        btn.title = '听书';
        btn.innerHTML = '<svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M3 18v-6a9 9 0 0 1 18 0v6"/><path d="M21 19a2 2 0 0 1-2 2h-1a2 2 0 0 1-2-2v-3a2 2 0 0 1 2-2h3zM3 19a2 2 0 0 0 2 2h1a2 2 0 0 0 2-2v-3a2 2 0 0 0-2-2H3z"/></svg>';
        btn.onclick = function () {
            if (active)
                exitTTS();
            else
                enterTTS();
        };
        host.appendChild(btn);
    }
    function init() {
        prefs = Object.assign(prefs, readPrefs());
        if (!prefs.voices || typeof prefs.voices !== 'object')
            prefs.voices = {};
        // 先探可用性（轻量），再拉引擎能力表（含音色），最后挂 UI
        loadJSON(API + '/status').then(function (d) {
            if (!d || !d.success || !d.available)
                return null;
            return ensureEngines().then(function () {
                if (!availEngines().length)
                    return;
                available = true;
                loadRoleCache();
                roleEnabled = !!prefs.roleEnabled;
                ensureUI();
                injectToolbarBtn();
                bindContentTap();
                updateEngineBtn();
                updateVoiceBtn();
                updateSpeedLabel();
                bindRolePanel();
                renderRolePanel();
            });
        }).catch(function () { });
    }
    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', init);
    }
    else {
        init();
    }
    window.ReaderTTS = {
        enter: enterTTS,
        exit: exitTTS,
        switchEngine: switchEngine,
        get engine() { return prefs.engine; },
        get engines() { return engineCaps || []; },
        get active() { return active; },
    };
})();
