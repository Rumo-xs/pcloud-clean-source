/**
 * 移动端有声小说阅读器（v1）
 *
 * 职责（单一前端交互，数据全部走 /api/mtxt/* 接口）：
 *  1. 文本区 : 底部声音控件 = 11:1（布局由 CSS 保证）
 *  2. 点击文字 → 定位到该句播放（音频同步高亮）
 *  3. 底部栏：返回 / 目录 / 播放暂停 / 设置(Aa) / 下一集
 *  4. 底部菜单：目录（分集+章节）、显示（字体/字号/背景色）、音效
 *  5. 音效统一复用「视频播放集成音效系统」audio_fx.js(AudioFXEngine)
 *  6. 记忆阅读位置、自动连播（目录书）、Media Session 锁屏控制
 */
(function () {
'use strict';

// ================= 图标（内联 SVG，随主题变色） =================
var IC: any = {
    back: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M15 18l-6-6 6-6"/></svg>',
    toc: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><line x1="8" y1="6" x2="21" y2="6"/><line x1="8" y1="12" x2="21" y2="12"/><line x1="8" y1="18" x2="21" y2="18"/><line x1="3" y1="6" x2="3.01" y2="6"/><line x1="3" y1="12" x2="3.01" y2="12"/><line x1="3" y1="18" x2="3.01" y2="18"/></svg>',
    settings: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><text x="3.5" y="19" font-size="17" font-weight="700" stroke="none" fill="currentColor">Aa</text></svg>',
    play: '<svg viewBox="0 0 24 24" fill="currentColor"><path d="M8 5.14v13.72c0 .9.98 1.45 1.74.98l10.4-6.86a1.15 1.15 0 0 0 0-1.96L9.74 4.16A1.15 1.15 0 0 0 8 5.14z"/></svg>',
    pause: '<svg viewBox="0 0 24 24" fill="currentColor"><rect x="6" y="5" width="4" height="14" rx="1.2"/><rect x="14" y="5" width="4" height="14" rx="1.2"/></svg>',
    next: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M5 6l7 6-7 6"/><line x1="13" y1="6" x2="20" y2="6"/><line x1="13" y1="18" x2="20" y2="18"/></svg>',
    prev: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M19 6l-7 6 7 6"/><line x1="11" y1="6" x2="4" y2="6"/><line x1="11" y1="18" x2="4" y2="18"/></svg>',
    close: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><line x1="6" y1="6" x2="18" y2="18"/><line x1="18" y1="6" x2="6" y2="18"/></svg>',
    list: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><line x1="8" y1="6" x2="21" y2="6"/><line x1="8" y1="12" x2="21" y2="12"/><line x1="8" y1="18" x2="21" y2="18"/><line x1="3" y1="6" x2="3.01" y2="6"/><line x1="3" y1="12" x2="3.01" y2="12"/><line x1="3" y1="18" x2="3.01" y2="18"/></svg>',
    font: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><text x="2.5" y="19" font-size="17" font-weight="700" stroke="none" fill="currentColor">字</text></svg>',
    eq: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><line x1="4" y1="9" x2="4" y2="15"/><line x1="9" y1="6" x2="9" y2="18"/><line x1="14" y1="11" x2="14" y2="19"/><line x1="19" y1="4" x2="19" y2="16"/></svg>'
};
function ico(name: any, cls: any) {
    return '<span class="' + (cls || '') + '">' + (IC[name] || '') + '</span>';
}

// ================= 工具 =================
function $(id: any) { return document.getElementById(id); }
function esc(s: any) {
    if (s == null) return '';
    return String(s).replace(/[&<>"']/g, function (c) {
        return ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' } as any)[c];
    });
}
function fmt(sec: any) {
    sec = Math.max(0, Math.floor(sec || 0));
    var h = Math.floor(sec / 3600), m = Math.floor((sec % 3600) / 60), s = sec % 60;
    function p(n: any) { return n < 10 ? '0' + n : '' + n; }
    return h > 0 ? (h + ':' + p(m) + ':' + p(s)) : (m + ':' + p(s));
}
function fmtMin(sec: any) {
    sec = Math.max(0, Math.floor(sec || 0));
    var m = Math.floor(sec / 60);
    return (m < 60 ? (m + ' 分钟') : (Math.floor(m / 60) + ' 小时' + (m % 60 ? ' ' + (m % 60) + ' 分' : '')));
}
function clamp(v: any, a: any, b: any) { return Math.max(a, Math.min(b, v)); }
var toastTimer: any = null;
function toast(msg: any, ms?: any) {
    var el = $('arm-toast');
    if (!el) {
        el = document.createElement('div');
        el.id = 'arm-toast';
        document.body.appendChild(el);
    }
    el.textContent = msg;
    el.classList.add('show');
    clearTimeout(toastTimer);
    toastTimer = setTimeout(function () { el!.classList.remove('show'); }, ms || 1800);
}
function loadJSON(url: any) {
    return fetch(url).then(function (r) {
        if (!r.ok) throw new Error('HTTP ' + r.status);
        return r.json();
    });
}

// ================= 阅读位置记忆 =================
var POS_KEY = 'mtxtm_positions_v1';
function readPosAll() {
    try { var s = JSON.parse(localStorage.getItem(POS_KEY) || 'null'); return s && typeof s === 'object' ? s : {}; }
    catch (e) { return {}; }
}
function savePosNow() {
    var audio = $('audio-el') as any;
    if (!R.rel) return;
    var t = (audio && isFinite(audio.currentTime) && audio.currentTime > 0) ? Math.floor(audio.currentTime) : 0;
    var all: any = readPosAll();
    if (R.mode === 'book') {
        all[R.dirname] = { ep: R.epIdx, t: t, at: Date.now() };
    } else {
        all[R.rel] = { t: t, at: Date.now() };
    }
    try { localStorage.setItem(POS_KEY, JSON.stringify(all)); } catch (e) {}
}
var _posTimer: any = null;
function armSaveSchedule() {
    if (_posTimer) clearInterval(_posTimer);
    _posTimer = setInterval(savePosNow, 5000);
}
window.addEventListener('pagehide', savePosNow);
document.addEventListener('visibilitychange', function () { if (document.hidden) savePosNow(); });

// ================= 显示设置（主题/字体/字号，风格同普通小说阅读器） =================
var LS_DISP = 'mtxtm_display_v1';
var THEMES: any = {
    white:     { name: '极简白', bg: '#ffffff', fg: '#33383e' },
    eyecare:   { name: '护眼绿', bg: '#cce8cf', fg: '#2c5630' },
    parchment: { name: '羊皮纸', bg: '#f4ecd8', fg: '#57432c' },
    dark:      { name: '夜间黑', bg: '#191b20', fg: '#dfe3ea' },
    blue:      { name: '淡雅蓝', bg: '#e3ecf7', fg: '#27374f' }
};
var FONTS: any[] = [
    { id: 'sys',   name: '系统默认', css: '-apple-system,BlinkMacSystemFont,"Segoe UI","PingFang SC","Hiragino Sans GB","Microsoft YaHei",sans-serif' },
    { id: 'yahei', name: '微软雅黑', css: '"Microsoft YaHei","PingFang SC",sans-serif' },
    { id: 'song',  name: '宋体', css: 'SimSun,STSong,serif' },
    { id: 'hei',   name: '黑体', css: 'SimHei,STHeiti,sans-serif' },
    { id: 'kai',   name: '楷体', css: 'KaiTi,STKaiti,serif' },
    { id: 'fang',  name: '仿宋', css: 'FangSong,STFangsong,serif' }
];
var P: any = {
    theme: 'white', customBg: '#f7f2ea', customFg: '',
    font: 'sys', size: 19, lh: 1.95, indent: true, follow: true
};
function loadP() {
    try {
        var s = JSON.parse(localStorage.getItem(LS_DISP) || 'null');
        if (s && typeof s === 'object') { for (var k in P) { if (s[k] !== undefined) P[k] = s[k]; } }
    } catch (e) {}
}
function saveP() { try { localStorage.setItem(LS_DISP, JSON.stringify(P)); } catch (e) {} }

function hexRgb(hex: any) {
    var h = String(hex || '').replace('#', '');
    if (h.length === 3) h = h.replace(/(.)/g, '$1$1');
    var n = parseInt(h, 16);
    if (isNaN(n)) return null;
    return { r: (n >> 16) & 255, g: (n >> 8) & 255, b: n & 255 };
}
function lumOf(hex: any) {
    var c = hexRgb(hex);
    if (!c) return 1;
    return (0.299 * c.r + 0.587 * c.g + 0.114 * c.b) / 255;
}
function rgbaOf(hex: any, a: any) {
    var c = hexRgb(hex);
    if (!c) return 'rgba(0,0,0,' + a + ')';
    return 'rgba(' + c.r + ',' + c.g + ',' + c.b + ',' + a + ')';
}
function curColors() {
    var bg, fg;
    if (P.theme === 'custom') {
        bg = P.customBg || '#ffffff';
        fg = P.customFg || (lumOf(bg) > 0.55 ? '#33383e' : '#e8eaef');
    } else {
        var t = THEMES[P.theme] || THEMES.white;
        bg = t.bg; fg = t.fg;
    }
    var dark = lumOf(bg) < 0.35;
    var accent = dark ? '#5b9dff' : '#2f6fed';
    return {
        bg: bg, fg: fg, dark: dark,
        accent: accent,
        hl: rgbaOf(accent, dark ? 0.3 : 0.2),
        bar: dark ? 'rgba(22,24,30,.93)' : 'rgba(252,252,253,.95)',
        soft: dark ? 'rgba(255,255,255,.07)' : 'rgba(35,50,75,.06)',
        stroke: dark ? 'rgba(255,255,255,.13)' : 'rgba(15,25,45,.1)',
        muted: dark ? '#98a2b3' : '#79818d'
    };
}
function applyDisplay() {
    var c = curColors();
    var root = document.documentElement.style;
    root.setProperty('--r-bg', c.bg);
    root.setProperty('--r-fg', c.fg);
    root.setProperty('--r-accent', c.accent);
    root.setProperty('--r-hl', c.hl);
    root.setProperty('--r-bar', c.bar);
    root.setProperty('--r-soft', c.soft);
    root.setProperty('--r-stroke', c.stroke);
    root.setProperty('--r-muted', c.muted);
    var font = FONTS.find(function (f) { return f.id === P.font; }) || FONTS[0];
    root.setProperty('--r-font', font.css);
    root.setProperty('--r-size', P.size + 'px');
    root.setProperty('--r-lh', String(P.lh));
    var meta = document.querySelector('meta[name="theme-color"]');
    if (meta) meta.setAttribute('content', c.bg);
    // 进度/滑杆等由 CSS var 驱动；重绘滑杆填充
    updateRangeFills();
    syncDisplayUI();
}

// ================= 全局状态 =================
var R: any = {
    mode: null,          // 'book' | 'file' | null
    dirname: '',         // 目录书目录名
    rel: '',             // 当前音频/文字目标 rel（含子文件）
    eps: [], epIdx: -1,
    bookName: '', narrator: '',
    meta: {}, chapters: [], track: null, dur: 0,
    sentences: [], activeId: null,
    loadingSeq: 0,
    pendingResume: 0,    // 待恢复秒
    resumeApplied: false,
    playOnReady: false,  // 目标就绪后自动开播（下一集/跳集）
    autoNext: true,
    speed: 1,
    seekDrag: false,
    lastUserScroll: 0,
    hudTimer: null,
    sheetTab: 'toc'
};

// ================= 顶层：URL 解析与入口 =================
function init() {
    // 读取参数：目录书 ?book=_mtxt_书名 | 单文件 ?file=rel
    var params = new URLSearchParams(location.search);
    var book = params.get('book') || '';
    var file = params.get('file') || '';
    var back = params.get('back') || '/books';
    sessionStorage.setItem('arm_back', back);

    R.mode = book ? 'book' : (file ? 'file' : null);
    if (R.mode === null) {
        renderState('empty');
        return;
    }
    renderState('loading');
    if (R.mode === 'book') loadBook(book);
    else openTarget(file);
}

function renderState(kind: any) {
    var c: any = $('content');
    if (!c) return;
    var cls = 'state-box';
    if (kind === 'loading') {
        c.innerHTML = '<div class="' + cls + '"><div class="spinner"></div><div>正在加载有声书…</div></div>';
    } else if (kind === 'empty') {
        c.innerHTML = '<div class="' + cls + '"><div class="big">尚未选择有声书</div><div>请从「书城 - 有声」书库中选择书籍或单本开始收听</div>' +
            '<button class="opt-chip" style="margin-top:6px" onclick="armBack()">返回有声书库</button></div>';
    } else if (kind === 'error') {
        c.innerHTML = '<div class="' + cls + '"><div class="big">加载失败</div><div id="err-msg"></div>' +
            '<button class="opt-chip" style="margin-top:6px" onclick="armRetry()">重试</button><button class="opt-chip" onclick="armBack()">返回</button></div>';
    }
}

// ================= 目录书模式 =================
function loadBook(dirname: any) {
    R.dirname = dirname;
    loadJSON('/api/mtxt/book/' + encodeURIComponent(dirname) + '/meta').then(function (d: any) {
        if (!d.success) throw new Error(d.error || '目录书加载失败');
        R.eps = d.episodes || [];
        R.bookName = (d.meta && d.meta.title) || dirname;
        R.narrator = (d.meta && d.meta.narrator) || '';
        document.title = R.bookName + ' · 有声阅读';
        if (!R.eps.length) {
            toast('目录书暂无已转写集', 'error');
            renderState('empty');
            return;
        }
        var pos = readPosAll()[dirname];
        var idx = (pos && typeof pos.ep === 'number' && pos.ep >= 0 && pos.ep < R.eps.length) ? pos.ep : 0;
        var t = (pos && typeof pos.t === 'number') ? pos.t : 0;
        openEp(idx, t);
    }).catch(function (e: any) {        renderState('error');
        var m = $('err-msg');
        if (m) m.textContent = e.message || String(e);
    });
}

function curEp() { return R.eps[R.epIdx] || null; }

function openEp(idx: any, resumeSec: any, autoPlay?: any) {
    if (!R.eps.length) return;
    idx = clamp(idx, 0, R.eps.length - 1);
    var ep = R.eps[idx];
    R.epIdx = idx;
    var rel = R.dirname + '/' + ep.file;
    var epName = epLabel(idx);
    updateMetaLine(epName);
    // 阅读记忆：从本集历史恢复（无传入参数时）
    var pos = readPosAll()[R.dirname];
    var rsec = (typeof resumeSec === 'number') ? resumeSec : 0;
    if (rsec <= 0 && pos && pos.ep === idx && typeof pos.t === 'number' && pos.t > 0) rsec = pos.t;
    openTarget(rel, rsec);
    if (autoPlay) R.playOnReady = true;
}

function epLabel(idx: any) {
    var ep = R.eps[idx];
    if (!ep) return '';
    return '第 ' + ep.no + ' 集' + ((ep.title && ep.title !== ep.no) ? ' · ' + ep.title : '');
}

// ================= 打开单一目标文件（单本 or 目录书子文件） =================
function openTarget(rel: any, resumeSec?: any) {
    var seq = ++R.loadingSeq;
    R.rel = rel;
    R.playOnReady = false;
    R.pendingResume = (resumeSec && resumeSec > 5) ? resumeSec : 0;
    R.resumeApplied = false;
    R.sentences = [];
    R.activeId = null;
    R.dur = 0;
    renderState('loading');

    loadJSON('/api/mtxt/read/' + encodeURIComponent(rel) + '/meta').then(function (d: any) {
        if (seq !== R.loadingSeq) return;
        if (!d.success) throw new Error(d.error || '加载失败');
        R.meta = d.meta || {};
        R.chapters = d.chapters || [];
        var tracks = d.tracks || [];
        R.track = tracks.find(function (t: any) { return t.is_primary; }) || tracks[0] || null;
        R.dur = (R.track && R.track.duration_ms) ? R.track.duration_ms / 1000 : 0;
        if (!R.mode) R.mode = 'file';

        // 标题
        var title = R.meta.title || rel;
        document.title = title + ' · 有声阅读';
        if (R.mode === 'book') {
            updateMetaLine(epLabel(R.epIdx));
        } else {
            R.bookName = title;
            updateMetaLine(title);
        }
        // 加载句子全文（懒拉取，与音频并行）
        fetch('/api/mtxt/read/' + encodeURIComponent(rel) + '/all_sentences')
            .then(function (r) { return r.json(); })
            .then(function (sd: any) {
                if (seq !== R.loadingSeq) return;
                if (sd.success) {
                    R.sentences = sd.sentences || [];
                } else {
                    R.sentences = [];
                    toast(sd.error || '正文加载失败', 2600);
                }
                renderContent();
                tryApplyResume(true);
            })
            .catch(function () {
                R.sentences = [];
                renderContent();
            });
        // 音频源
        if (R.track) {
            var audio: any = $('audio-el');
            audio.src = '/api/mtxt/read/' + encodeURIComponent(rel) + '/audio/' + R.track.id + '/0';
            audio.load();
        }
        setMediaSession();
        updateUiNav();
    }).catch(function (e: any) {
        if (seq !== R.loadingSeq) return;
        renderState('error');
        var m = $('err-msg');
        if (m) m.textContent = e.message || String(e);
    });
}

function updateUiNav() {
    // 单本模式隐藏「下一集」；目录书模式按边界禁用
    var nextBtn: any = $('ctl-next');
    var backHud: any = $('hud-speed');
    if (nextBtn) nextBtn.classList.toggle('hidden-ctl', R.mode !== 'book' || R.epIdx >= R.eps.length - 1);
    if (backHud) backHud.style.display = '';
    var prev = $('hud-title-book'), pe = $('hud-title-ep'), pb = $('st-book'), pe2 = $('st-ep');
    var main = R.mode === 'book' ? (R.bookName) : (R.bookName || '有声书');
    var sub = R.mode === 'book' ? epLabel(R.epIdx) : ((R.meta.title && R.meta.title !== main) ? R.meta.title : fmtMin(R.dur));
    if (prev) prev.textContent = main;
    if (pe) pe.textContent = sub;
    if (pb) pb.textContent = main;
    if (pe2) pe2.textContent = sub;
    if (R.mode !== 'book' && $('row-autonext')) ($('row-autonext') as any).style.display = 'none';
    var an: any = $('tg-autonext');
    if (an) an.classList.toggle('on', !!R.autoNext);
}

// ================= 正文渲染 =================
function renderContent() {
    var box: any = $('content');
    if (!box) return;
    if (!R.sentences.length) {
        box.innerHTML = '<div class="state-box"><div>本集暂无文字内容</div><div style="font-size:12px">可以正常收听音频，或切换其它集</div></div>';
        return;
    }
    var chMap: any = {};
    R.chapters.forEach(function (c: any) { chMap[c.id] = c; });
    var html = '', curCh = -1, curPara = -1, paraOpen = false;
    R.sentences.forEach(function (s: any) {
        if (s.chapter_id !== curCh) {
            if (paraOpen) { html += '</div>'; paraOpen = false; }
            var ch = chMap[s.chapter_id];
            var chTitle = (ch && ch.title) ? ch.title : ('第 ' + s.chapter_id + ' 章');
            html += '<div class="chap-anchor" data-ch="' + s.chapter_id + '" data-start="' + (s.start_ms || 0) + '">' +
                '<span class="cidx">第' + s.chapter_id + '章</span>' + esc(chTitle) + '</div>';
            curCh = s.chapter_id;
            curPara = -1;
        }
        if (s.paragraph_id !== curPara) {
            if (paraOpen) html += '</div>';
            html += '<div class="para' + (P.indent ? ' indent' : '') + '">';
            paraOpen = true;
            curPara = s.paragraph_id;
        }
        html += '<span class="sen" data-id="' + s.id + '" data-start="' + (s.start_ms || 0) + '">' + esc(s.text) + '</span>';
    });
    if (paraOpen) html += '</div>';
    box.innerHTML = html;
    var sc: any = $('scroll');
    if (sc) sc.scrollTop = 0;
    // 恢复时定位当前句
    if (R.pendingResume > 0) tryApplyResume(true);
    updateFollowUI();
}

function setActive(id: any, scroll: any) {
    var changed = (id !== R.activeId);
    R.activeId = id;
    var prev = document.querySelector('.sen.active');
    if (prev) prev.classList.remove('active');
    if (id == null) return;
    var el: any = document.querySelector('.sen[data-id="' + id + '"]');
    if (el) {
        el.classList.add('active');
        if (scroll && P.follow && isPlaying()) {
            if (Date.now() - R.lastUserScroll > 4000 && !($('sheet') as any).classList.contains('show')) {
                centerSen(el);
            }
        }
    }
    // 目录当前章节高亮
    if (changed) updateTocActive();
}

function centerSen(el: any) {
    try {
        R._autoTs = Date.now();
        var sc: any = $('scroll');
        var r = el.getBoundingClientRect(), sr = sc.getBoundingClientRect();
        if (r.top < sr.top + 8 || r.bottom > sr.bottom - 8) {
            el.scrollIntoView({ behavior: 'smooth', block: 'center' });
        }
    } catch (e) {}
}

function idxAt(ms: any) {
    var a = R.sentences;
    if (!a.length) return -1;
    var lo = 0, hi = a.length - 1, best = -1;
    while (lo <= hi) {
        var mid = (lo + hi) >> 1;
        if ((a[mid].start_ms || 0) <= ms) { best = mid; lo = mid + 1; }
        else hi = mid - 1;
    }
    // 允许局部乱序（如切章后时间回退）：在命中附近做有限窗口校验
    if (best >= 0) {
        var n = a.length, from = Math.max(0, best - 150), to = Math.min(n - 1, best + 150);
        for (var i = from; i <= to; i++) {
            if ((a[i].start_ms || 0) <= ms && ms <= (a[i].end_ms || 0)) return i;
        }
    }
    return best;
}
function tryApplyResume(scroll: any) {
    if (R.resumeApplied || !R.pendingResume) return;
    var audio: any = $('audio-el');
    if (!audio || !audio.duration) return; // 等 loadedmetadata
    R.resumeApplied = true;
    var idx = idxAt(R.pendingResume * 1000);
    if (idx >= 0) setActive(R.sentences[idx].id, scroll);
}
function isPlaying() {
    var a: any = $('audio-el');
    return !!(a && !a.paused && !a.ended);
}

// ================= 文本点击 → 定位播放 =================
function armSeekSent(startMs: any) {
    var audio: any = $('audio-el');
    if (!audio || !audio.duration) { toast('音频尚未就绪'); return; }
    var sec = (startMs || 0) / 1000;
    audio.currentTime = Math.min(sec, audio.duration);
    var idx = idxAt(startMs || 0);
    if (idx >= 0) { setActive(R.sentences[idx].id, true); R.follow = true; updateFollowUI(); }
    if (audio.paused) { var pr = audio.play(); if (pr && pr.catch) pr.catch(function () {}); }
    if (P.follow) { R.lastUserScroll = 0; }
    savePosNow();
}

// ================= 音频事件 =================
function bindAudio() {
    var audio: any = $('audio-el');
    audio.volume = 1;
    audio.addEventListener('loadedmetadata', function () {
        if (R.dur <= 0 && audio.duration) R.dur = audio.duration;
        if (R.pendingResume > 0) {
            var t = Math.min(R.pendingResume, (audio.duration || R.dur) - 1);
            if (t > 0) { try { audio.currentTime = t; } catch (e) {} }
            tryApplyResume(true);
        }
        if (R.playOnReady) {
            R.playOnReady = false;
            var pr = audio.play();
            if (pr && pr.catch) pr.catch(function () { setPlayIcon(false); });
        }
        syncTrUI();
    });
    audio.addEventListener('timeupdate', function () {
        syncTrUI();
        var ms = audio.currentTime * 1000;
        var idx = idxAt(ms);
        if (idx >= 0) {
            var s = R.sentences[idx];
            if (s.id !== R.activeId) setActive(s.id, true);
        }
    });
    audio.addEventListener('play', function () {
        setPlayIcon(true);
        hideHud();
        if (P.follow) R.lastUserScroll = 0;
        if ((navigator as any).mediaSession) (navigator as any).mediaSession.playbackState = 'playing';
    });
    audio.addEventListener('pause', function () {
        setPlayIcon(false);
        showHud(false);
        savePosNow();
        if ((navigator as any).mediaSession) (navigator as any).mediaSession.playbackState = 'paused';
    });
    audio.addEventListener('ended', function () {
        setPlayIcon(false);
        savePosNow();
        if (R.mode === 'book' && R.autoNext && R.epIdx < R.eps.length - 1) {
            toast('本集结束，自动播放下一集');
            setTimeout(function () { openEp(R.epIdx + 1, 0, true); }, 350);
        } else {
            showHud(false);
        }
    });
    audio.addEventListener('error', function () {
        if (!audio.src) return;
        // 只在当前目标尚未就绪时报一次
        if (!R.resumeApplied && !audio.duration) toast('音频加载失败，请稍后重试', 2600);
    });
}

// ================= 底部栏 =================
function setPlayIcon(playing: any) {
    var disc: any = $('play-disc');
    if (disc) disc.innerHTML = playing ? IC.pause : IC.play;
    var tb = $('ctl-toc');
}
function armPlay() {
    var audio: any = $('audio-el');
    if (!audio || !audio.src) { toast('音频未就绪'); return; }
    ensureAudioEngine();
    if (audio.paused) {
        var pr = audio.play();
        if (pr && pr.catch) pr.catch(function (e) { toast('播放被阻止，请再次点击', 2200); });
    } else {
        audio.pause();
    }
}
function armNextEp() {
    if (R.mode === 'book') {
        if (R.epIdx < R.eps.length - 1) openEp(R.epIdx + 1, 0, true);
        else toast('已是最后一集');
    }
}
function armPrevEp() {
    if (R.mode === 'book' && R.epIdx > 0) openEp(R.epIdx - 1, 0, true);
}
function armBack() {
    savePosNow();
    var b = sessionStorage.getItem('arm_back') || '/books';
    if (history.length > 1) { history.back(); }
    else { location.href = b; }
}
function armRetry() {
    if (R.mode === 'book') openEp(R.epIdx, 0);
    else if (R.rel) openTarget(R.rel, 0);
    else init();
}

// 顶部悬浮条
function showHud(autoHide: any) {
    var h: any = $('top-hud');
    if (h) h.classList.add('show');
    clearTimeout(R.hudTimer);
    if (autoHide !== false) R.hudTimer = setTimeout(hideHud, 3600);
}
function hideHud() {
    var h: any = $('top-hud');
    if (h) h.classList.remove('show');
    clearTimeout(R.hudTimer);
}
function toggleHud() { var h: any = $('top-hud'); if (h && h.classList.contains('show')) hideHud(); else showHud(false); }
function armToggleHud() { toggleHud(); }
function updateMetaLine(sub: any) {
    var b: any = $('hud-title-book'), e: any = $('hud-title-ep');
    if (b) b.textContent = R.bookName || (R.meta.title || '');
    if (e) e.textContent = sub || R.meta.title || '';
}

// ================= 菜单面板 =================
function openSheet(tab: any) {
    R.sheetTab = tab || 'toc';
    refreshSheetMeta();
    syncSheetTab();
    syncDisplayUI();
    syncFxUI();
    renderTocPane();
    ($('sheet') as any).classList.add('show');
    ($('sheet-mask') as any).classList.add('show');
    showHud(false);
}
function closeSheet() {
    ($('sheet') as any).classList.remove('show');
    ($('sheet-mask') as any).classList.remove('show');
    if (isPlaying()) hideHud();
}
function switchTab(tab: any) {
    R.sheetTab = tab;
    syncSheetTab();
    if (tab === 'toc') renderTocPane();
    if (tab === 'fx') { fxAttach(); syncFxUI(); }
}
function syncSheetTab() {
    var tabs = document.querySelectorAll('.stab');
    tabs.forEach(function (t: any) { t.classList.toggle('active', t.dataset.tab === R.sheetTab); });
    var panes = document.querySelectorAll('.tab-pane');
    panes.forEach(function (p: any) { p.classList.toggle('active', p.id === 'pane-' + R.sheetTab); });
}
function refreshSheetMeta() {
    var b: any = $('st-book'), e: any = $('st-ep');
    if (b) b.textContent = R.mode === 'book' ? R.bookName : (R.bookName || '有声书');
    if (e) e.textContent = R.mode === 'book' ? epLabel(R.epIdx) : (R.meta.title || R.rel || '');
}

// 目录 pane
function renderTocPane() {
    var box: any = $('toc-body');
    if (!box) return;
    if (R.mode === 'book') {
        var html = '';
        var showAn: any = $('row-autonext'); if (showAn) showAn.style.display = '';
        // 上一/下一集
        html += '<div class="ep-switch"><button id="ep-prev" ' + (R.epIdx <= 0 ? 'disabled' : '') + '>' + IC.prev + '</button>' +
            '<div class="cur" id="ep-cur"></div>' +
            '<button id="ep-next" ' + (R.epIdx >= R.eps.length - 1 ? 'disabled' : '') + '>' + IC.next + '</button></div>';
        html += '<div class="list">';
        R.eps.forEach(function (ep: any, i: any) {
            var dur = ep.duration_ms ? fmtMin(ep.duration_ms / 1000) : '';
            var act = i === R.epIdx;
            var nm = '第 ' + ep.no + ' 集' + ((ep.title && ep.title !== ep.no) ? ' · ' + ep.title : '');
            html += '<div class="list-item' + (act ? ' active' : '') + '" data-ep="' + i + '">' +
                (act ? '<span class="playdot">▶</span>' : '') +
                '<span class="nm">' + esc(nm) + '</span>' +
                (dur ? '<span class="dur">' + dur + '</span>' : '') + '</div>';
        });
        html += '</div>';
        // 本集章节（若有且多于一章）
        var chs = R.chapters.filter(function (c: any) { return c.id !== undefined; });
        if (chs.length > 1) {
            html += '<div class="sec-head"><span>本集章节</span><span class="ln"></span></div>';
            html += '<div class="list" id="toc-chlist">';
            chs.forEach(function (c: any) {
                html += '<div class="list-item" data-ch="' + c.id + '" data-start="' + (c.start_ms || 0) + '">' +
                    '<span class="nm">' + esc(c.title || ('第 ' + c.ord + ' 章')) + '</span></div>';
            });
            html += '</div>';
        }
        box.innerHTML = html;
        var cur: any = $('ep-cur');
        if (cur) cur.textContent = epLabel(R.epIdx);
        bindEpSwitch();
    } else {
        var sAn: any = $('row-autonext'); if (sAn) sAn.style.display = 'none';
        var chs2 = R.chapters.filter(function (c: any) { return c.id !== undefined; });
        if (chs2.length) {
            var h2 = '';
            if (chs2.length > 1) h2 += '<div class="pane-title">章节列表（点击跳转）</div>';
            h2 += '<div class="list">';
            chs2.forEach(function (c: any, i: any) {
                var act = c.id === activeChapterId();
                h2 += '<div class="list-item' + (act ? ' active' : '') + '" data-ch="' + c.id + '" data-start="' + (c.start_ms || 0) + '">' +
                    '<span class="nm">' + esc(c.title || ('第 ' + (i + 1) + ' 章')) + '</span></div>';
            });
            h2 += '</div>';
            box.innerHTML = h2;
        } else {
            box.innerHTML = '<div class="state-box" style="position:static;padding:30px 0"><div>暂无章节</div></div>';
        }
    }
    updateTocActive();
}
function activeChapterId() {
    if (R.activeId == null) return null;
    for (var i = 0; i < R.sentences.length; i++) {
        if (R.sentences[i].id === R.activeId) return R.sentences[i].chapter_id;
    }
    return null;
}
function bindEpSwitch() {
    var p: any = $('ep-prev'), n: any = $('ep-next');
    if (p) p.onclick = function () { armPrevEp(); closeSheet(); };
    if (n) n.onclick = function () { armNextEp(); closeSheet(); };
}
function updateTocActive() {
    // 单文件章节高亮
    if (R.mode !== 'book' && $('toc-body')) {
        var curCh = activeChapterId();
        var items = document.querySelectorAll('#toc-body .list-item[data-ch]');
        items.forEach(function (it: any) {
            it.classList.toggle('active', String(it.dataset.ch) === String(curCh));
        });
    }
}

// ===== 目录跳转（文本点击已绑定：句子）=====
function scrollToChapter(cid: any) {
    var el: any = document.querySelector('.chap-anchor[data-ch="' + cid + '"]');
    if (el) {
        var sc: any = $('scroll');
        sc.scrollTo({ top: el.offsetTop - 8, behavior: 'smooth' });
    }
}

// ================= 显示设置 UI =================
function syncDisplayUI() {
    // 主题
    var chips = document.querySelectorAll('#theme-chips .theme-chip');
    chips.forEach(function (ch: any) {
        var t = ch.dataset.theme;
        ch.classList.toggle('active', P.theme === t || (t === 'custom' && P.theme === 'custom'));
    });
    if ($('cc-bg')) ($('cc-bg') as any).value = P.customBg;
    if ($('cc-fg')) ($('cc-fg') as any).value = P.customFg || (lumOf(P.customBg) > 0.55 ? '#33383e' : '#e8eaef');
    // 字体
    var fchips = document.querySelectorAll('#font-chips .opt-chip');
    fchips.forEach(function (f: any) { f.classList.toggle('active', f.dataset.font === P.font); });
    // 字号/行距
    if ($('sz-range')) ($('sz-range') as any).value = P.size;
    if ($('sz-val')) ($('sz-val') as any).textContent = P.size + 'px';
    if ($('lh-range')) ($('lh-range') as any).value = P.lh;
    if ($('lh-val')) ($('lh-val') as any).textContent = P.lh.toFixed(2);
    var tgI: any = $('tg-indent'); if (tgI) tgI.classList.toggle('on', !!P.indent);
    var tgF: any = $('tg-follow'); if (tgF) tgF.classList.toggle('on', !!P.follow);
    updateRangeFills();
}
function updateFollowUI() {
    var tgF: any = $('tg-follow'); if (tgF) tgF.classList.toggle('on', !!P.follow);
}
function updateRangeFills() {
    ['sz-range', 'lh-range'].forEach(function (id) {
        var el: any = $(id);
        if (!el) return;
        var min = parseFloat(el.min || 0), max = parseFloat(el.max || 100);
        var pct = max > min ? ((el.value - min) / (max - min)) * 100 : 0;
        el.style.setProperty('--fill', pct + '%');
    });
}
function armFont(id: any) { P.font = id; applyDisplay(); saveP(); }
function armSize(v: any) {
    v = clamp(parseInt(v, 10) || P.size, 13, 34);
    P.size = v; applyDisplay(); saveP();
}
function armSizeDelta(d: any) { armSize(P.size + d); }
function armLh(v: any) {
    v = clamp(parseFloat(v) || P.lh, 1.3, 3.0);
    P.lh = v; applyDisplay(); saveP();
}
function armTheme(name: any) {
    P.theme = name;
    applyDisplay(); saveP();
    if (name === 'custom') {
        var c = curColors();
        // 自定义时打开选取器所在区域
        toast('已切换自定义背景，可左右选择颜色');
    }
}
function armBgColor(v: any) {
    P.theme = 'custom';
    P.customBg = v;
    if (!P.customFg) { P.customFg = lumOf(v) > 0.55 ? '#33383e' : '#e8eaef'; }
    applyDisplay(); saveP();
}
function armFgColor(v: any) {
    P.theme = 'custom';
    P.customFg = v;
    applyDisplay(); saveP();
}
function armIndentToggle() { P.indent = !P.indent; applyDisplay(); saveP(); if (R.sentences.length) renderContent(); }
function armFollowToggle() {
    P.follow = !P.follow;
    updateFollowUI(); saveP();
    if (P.follow && R.activeId != null && isPlaying()) {
        var el: any = document.querySelector('.sen.active');
        if (el) centerSen(el);
    }
}

// ================= 音效（统一使用视频播放集成音效系统 audio_fx.js） =================
var fx: any = null;
function ensureAudioEngine() {
    if (fx) { if (fx.ctx && fx.ctx.state === 'suspended') fx.ctx.resume().catch(function () {}); return fx; }
    if (!window.AudioFXEngine) { console.warn('[有声阅读] AudioFXEngine 未加载'); return null; }
    try {
        fx = new AudioFXEngine({ storageKey: 'mtxtm_audio_fx' });
        if (!fx.init()) { fx = null; return null; }
        fx.load();
    } catch (e) { fx = null; return null; }
    return fx;
}
function fxAttach() {
    var eng = ensureAudioEngine();
    var audio = $('audio-el') as any;
    if (!eng || !audio) return null;
    if (eng.attached && eng.mediaEl === audio) {
        if (eng.ctx.state === 'suspended') eng.ctx.resume().catch(function () {});
        try { eng.update(); } catch (e) {}
        return eng;
    }
    eng.attach(audio, function () { return audio.volume || 1; }, function (ok: any) {
        if (ok) { try { eng.update(); } catch (e) {} syncFxUI(); }
    });
    return eng;
}
function armFxEnabled(on: any) {
    var eng = fxAttach();
    if (!eng) { toast('音效引擎不可用'); return; }
    if (on) {
        eng.setBypass(false);
        eng.applyPreset('none');
    } else {
        eng.setBypass(true);
    }
    syncFxUI();
    toast(on ? '音效已开启' : '音效已关闭（原声）');
}
function armFxPreset(name: any) {
    var eng = fxAttach();
    if (!eng) return;
    eng.applyPreset(name);
    if (name === 'none') eng.setBypass(false);
    else { eng.setBypass(false); }
    syncFxUI();
}
function armFxParam(key: any, val: any) {
    var eng = fxAttach();
    if (!eng) return;
    eng.setEffect(key, parseFloat(val));
    var ve: any = $('fx-' + key + '-val');
    if (ve) {
        if (key === 'balance') ve.textContent = val;
        else ve.textContent = val + '%';
    }
}
function armFxReverb(name: any) {
    var eng = fxAttach();
    if (!eng) return;
    var wetMap: any = { none: 0, room: 0.2, cinema: 0.2, hall: 0.3, plate: 0.25 };
    eng.setReverb(name, name === 'none' ? 0 : (wetMap[name] || 0.2));
    syncFxUI();
}
function armFxWet(v: any) {
    var eng = fxAttach();
    if (!eng) return;
    var wet = parseInt(v, 10) / 100;
    eng.setReverb(eng.reverbPreset || 'none', wet);
    var ve: any = $('fx-wet-val'); if (ve) ve.textContent = v + '%';
}
function armFxReset() {
    var eng = fxAttach();
    if (!eng) return;
    eng.applyPreset('none');
    if (eng.setGEQ) eng.setGEQ([0, 0, 0, 0, 0, 0, 0, 0, 0, 0]);
    eng.setBypass(false);
    syncFxUI();
    toast('音效已重置');
}
function syncFxUI() {
    var eng = fx || null;
    if (!eng) {
        var tg: any = $('tg-fx'); if (tg) tg.classList.remove('on');
        return;
    }
    var on = !eng.bypassed;
    var tg: any = $('tg-fx'); if (tg) tg.classList.toggle('on', on);
    var presets = document.querySelectorAll('#fx-presets .fx-chip');
    presets.forEach(function (b: any) { b.classList.toggle('active', b.dataset.preset === 'none' && !on ? false : false); });
    // 预设高亮由当前 effects 组合判断太复杂，这里按上次预设名展示
    var curPreset = 'none';
    // 简化：检查常用预设参数近似（对比存储）；否则按当前滑块归零判原始
    presets.forEach(function (b: any) {
        var p = b.dataset.preset;
        var hit = false;
        if (p === 'none') { hit = !eng.effects.bass && !eng.effects.vocal && !eng.effects.treble && eng.wetGain === 0; }
        else {
            var map: any = { vocal: [0, 75, 40, 0], bass: [100, 0, 15, 0], clear: [15, 55, 60, 0], movie: [70, 40, 30, 0], night: [20, 60, 20, 0], hall: [30, 30, 35, 0] };
            var m = map[p];
            if (m) {
                var e = eng.effects || {};
                hit = e.bass === m[0] && e.vocal === m[1] && e.treble === m[2] && (e.balance || 0) === m[3];
            }
        }
        b.classList.toggle('active', !!hit);
    });
    // 滑杆
    var e = eng.effects || {};
    [['bass', '低音'], ['vocal', '人声'], ['treble', '高音'], ['balance', '平衡']].forEach(function (kv: any) {
        var key = kv[0], valEl: any = $('fx-' + key + '-val');
        var v = e[key] !== undefined ? e[key] : 0;
        var el: any = $('fx-' + key);
        if (el) el.value = v;
        if (valEl) valEl.textContent = key === 'balance' ? v : v + '%';
    });
    var wet = Math.round((eng.wetGain || 0) * 100);
    var ws: any = $('fx-wet'); if (ws) ws.value = wet;
    var wv: any = $('fx-wet-val'); if (wv) wv.textContent = wet + '%';
    var reverbBtns = document.querySelectorAll('#fx-reverbs .fx-chip');
    reverbBtns.forEach(function (b: any) { b.classList.toggle('active', b.dataset.rev === (eng.reverbPreset || 'none')); });
}

// ================= 播放进度 UI / 变速 =================
function syncTrUI() {
    var audio: any = $('audio-el');
    if (!audio) return;
    var cur = audio.currentTime || 0, dur = audio.duration || R.dur || 0;
    if ($('tr-cur')) ($('tr-cur') as any).textContent = fmt(cur);
    if ($('tr-total')) ($('tr-total') as any).textContent = fmt(dur);
    var pct = dur > 0 ? (cur / dur) * 100 : 0;
    if (!R.seekDrag) {
        var fill: any = $('prog-fill'); if (fill) fill.style.width = clamp(pct, 0, 100) + '%';
        var rng: any = $('tr-seek');
        if (rng) {
            rng.value = dur > 0 ? (cur / dur) * 1000 : 0;
            rng.style.setProperty('--fill', (dur > 0 ? (cur / dur) * 100 : 0) + '%');
        }
    }
    if ($('top-time')) ($('top-time') as any).textContent = fmt(cur) + ' / ' + fmt(dur);
}
function armSeekDragStart() { R.seekDrag = true; }
function armSeekDragEnd() {
    R.seekDrag = false;
    var audio: any = $('audio-el');
    var rng: any = $('tr-seek');
    if (audio && audio.duration && rng) {
        audio.currentTime = (parseFloat(rng.value) / 1000) * audio.duration;
    }
    syncTrUI();
}
function armSeekPct(v: any) {
    var rng: any = $('tr-seek');
    var audio: any = $('audio-el');
    if (rng) rng.style.setProperty('--fill', (parseFloat(v) / 10) + '%');
    if (audio && audio.duration) {
        var t = (parseFloat(v) / 1000) * audio.duration;
        if ($('tr-cur')) ($('tr-cur') as any).textContent = fmt(t);
    }
    R.seekDrag = true;
}
function armSeekRel(deltaMs: any) {
    var audio: any = $('audio-el');
    if (!audio || !audio.duration) return;
    audio.currentTime = clamp(audio.currentTime + deltaMs / 1000, 0, audio.duration);
    syncTrUI();
}
var SPEEDS = [0.75, 1, 1.25, 1.5, 2];
function armSetSpeed(v: any) {
    v = parseFloat(v) || 1;
    R.speed = v;
    var a: any = $('audio-el'); if (a) a.playbackRate = v;
    if ($('hud-speed')) ($('hud-speed') as any).textContent = v + 'x';
    if ($('tr-speed-btn')) ($('tr-speed-btn') as any).textContent = v + 'x';
}
function armSpeedCycle() {
    var i = SPEEDS.indexOf(R.speed);
    armSetSpeed(SPEEDS[(i + 1) % SPEEDS.length]);
}
function armAutoNextToggle() {
    R.autoNext = !R.autoNext;
    var t: any = $('tg-autonext'); if (t) t.classList.toggle('on', !!R.autoNext);
    toast(R.autoNext ? '目录书自动连播已开启' : '已关闭自动连播');
}

// ================= 用户滚动（阅读优先，暂停跟随） =================
function bindScroll() {
    var sc: any = $('scroll');
    if (!sc) return;
    var touching = false;
    function userScrolled() {
        var now = Date.now();
        R.lastUserScroll = now;
        if (P.follow) {
            P.follow = false;
            saveP();
            updateFollowUI();
            if (now - (R._followNote || 0) > 8000) {
                R._followNote = now;
                toast('已暂停跟随播放（阅读优先），可在显示菜单重新开启');
            }
        }
    }
    sc.addEventListener('touchstart', function () { touching = true; R.lastUserScroll = Date.now(); }, { passive: true });
    sc.addEventListener('touchmove', function () { if (touching) userScrolled(); }, { passive: true });
    sc.addEventListener('touchend', function () { touching = false; }, { passive: true });
    // 桌面/鼠标滚轮（调试用）
    sc.addEventListener('wheel', function () { userScrolled(); }, { passive: true });
}

// ================= Media Session =================
function setMediaSession() {
    if (!('mediaSession' in navigator)) return;
    try {
        var title = R.mode === 'book' ? (R.bookName + ' · ' + epLabel(R.epIdx)) : (R.meta.title || R.rel);
        var artist = R.narrator || (R.mode === 'book' ? R.bookName : '有声书');
        (navigator as any).mediaSession.metadata = new MediaMetadata({ title: title || '有声书', artist: artist, album: 'PyCloud 有声' });
        var self = this;
        (navigator as any).mediaSession.setActionHandler('play', function () { armPlay(); });
        (navigator as any).mediaSession.setActionHandler('pause', function () { armPlay(); });
        if (R.mode === 'book') {
            (navigator as any).mediaSession.setActionHandler('previoustrack', function () { if (R.epIdx > 0) { armPrevEp(); armPlay(); } });
            (navigator as any).mediaSession.setActionHandler('nexttrack', function () { if (R.epIdx < R.eps.length - 1) { armNextEp(); armPlay(); } });
        } else {
            try { (navigator as any).mediaSession.setActionHandler('previoustrack', null); } catch (e) {}
            try { (navigator as any).mediaSession.setActionHandler('nexttrack', null); } catch (e) {}
        }
    } catch (e) {}
}

// ================= 事件绑定 =================
function bindEvents() {
    // 文本区：句子/章节点击跳转
    ($('scroll') as any).addEventListener('click', function (e: any) {
        var sen = e.target.closest('.sen');
        if (sen) { armSeekSent(parseInt(sen.dataset.start, 10)); return; }
        var ch = e.target.closest('.chap-anchor');
        if (ch && ch.dataset.ch) {
            closeSheet();
            scrollToChapter(ch.dataset.ch);
            armSeekSent(parseInt(ch.dataset.start, 10));
        }
    });
    // 顶栏
    ($('hud-back') as any).onclick = armBack;
    ($('hud-speed') as any).onclick = armSpeedCycle;
    ($('ctl-back') as any).onclick = armBack;
    ($('ctl-toc') as any).onclick = function () { openSheet('toc'); };
    ($('ctl-play') as any).onclick = armPlay;
    ($('ctl-settings') as any).onclick = function () { openSheet('display'); };
    ($('ctl-next') as any).onclick = armNextEp;
    ($('sheet-close') as any).onclick = closeSheet;
    ($('sheet-mask') as any).onclick = closeSheet;
    // Tab
    document.querySelectorAll('.stab').forEach(function (b: any) {
        b.onclick = function () { switchTab(b.dataset.tab); };
    });
    // 目录列表委托
    ($('toc-body') as any).addEventListener('click', function (e: any) {
        var epItem = e.target.closest('[data-ep]');
        if (epItem) {
            var i = parseInt(epItem.dataset.ep, 10);
            closeSheet();
            if (i !== R.epIdx) openEp(i, 0, true);
            return;
        }
        var chItem = e.target.closest('[data-ch]');
        if (chItem) {
            var start = parseInt(chItem.dataset.start, 10) || 0;
            closeSheet();
            armSeekSent(start);
            scrollToChapter(chItem.dataset.ch);
        }
    });
    // 自动连播
    var anRow: any = $('tg-autonext');
    if (anRow) anRow.onclick = armAutoNextToggle;
    var tgf: any = $('tg-follow'); if (tgf) tgf.onclick = armFollowToggle;
    var tgi: any = $('tg-indent'); if (tgi) tgi.onclick = armIndentToggle;
    // 进度
    var trSeek: any = $('tr-seek');
    if (trSeek) {
        trSeek.addEventListener('input', function () { armSeekPct(trSeek.value); });
        trSeek.addEventListener('change', armSeekDragEnd);
        trSeek.addEventListener('touchend', armSeekDragEnd);
    }
    ($('btn-seek-m15') as any).onclick = function () { armSeekRel(-15000); };
    ($('btn-seek-p15') as any).onclick = function () { armSeekRel(15000); };
    ($('tr-speed-btn') as any).onclick = function () { armSetSpeed(SPEEDS[(SPEEDS.indexOf(R.speed) + 1) % SPEEDS.length] || 1); };
    // 显示设置
    document.querySelectorAll('#theme-chips .theme-chip').forEach(function (b: any) {
        b.onclick = function () { armTheme(b.dataset.theme); };
    });
    document.querySelectorAll('#font-chips .opt-chip').forEach(function (b: any) {
        b.onclick = function () { armFont(b.dataset.font); };
    });
    ($('cc-bg') as any).addEventListener('input', function () { armBgColor(this.value); });
    ($('cc-fg') as any).addEventListener('input', function () { armFgColor(this.value); });
    ($('sz-mn') as any).onclick = function () { armSizeDelta(-1); };
    ($('sz-pl') as any).onclick = function () { armSizeDelta(1); };
    ($('sz-range') as any).addEventListener('input', function () { armSize(this.value); });
    ($('lh-range') as any).addEventListener('input', function () { armLh(this.value); });
    // 音效
    ($('tg-fx') as any).onclick = function () {
        var on = !($('tg-fx') as any).classList.contains('on');
        armFxEnabled(on);
    };
    document.querySelectorAll('#fx-presets .fx-chip').forEach(function (b: any) {
        b.onclick = function () { armFxPreset(b.dataset.preset); };
    });
    document.querySelectorAll('#fx-reverbs .fx-chip').forEach(function (b: any) {
        b.onclick = function () { armFxReverb(b.dataset.rev); };
    });
    [['fx-bass', 'bass'], ['fx-vocal', 'vocal'], ['fx-treble', 'treble'], ['fx-balance', 'balance']].forEach(function (kv: any) {
        var el: any = $(kv[0]);
        if (el) el.addEventListener('input', function () { armFxParam(kv[1], el.value); });
    });
    var wet: any = $('fx-wet'); if (wet) wet.addEventListener('input', function () { armFxWet(wet.value); });
    ($('fx-reset') as any).onclick = armFxReset;
}

// ================= 启动 =================
function boot() {
    loadP();
    applyDisplay();
    bindAudio();
    bindScroll();
    bindEvents();
    // 底部栏静态图标
    ($('ctl-back') as any).innerHTML = IC.back + '<span class="ctl-label">返回</span>';
    ($('ctl-toc') as any).innerHTML = IC.toc + '<span class="ctl-label">目录</span>';
    var disc: any = $('play-disc');
    if (disc) disc.innerHTML = IC.play;
    ($('ctl-settings') as any).innerHTML = IC.settings + '<span class="ctl-label">设置</span>';
    ($('ctl-next') as any).innerHTML = IC.next + '<span class="ctl-label">下集</span>';
    ($('hud-back') as any).innerHTML = IC.back;
    ($('hud-speed') as any).textContent = '1x';
    ($('sheet-close') as any).innerHTML = IC.close;
    // Tab 图标
    var tabIcons: any = { toc: IC.list, display: IC.font, fx: IC.eq };
    document.querySelectorAll('.stab').forEach(function (t: any) {
        var sp = document.createElement('span');
        sp.innerHTML = tabIcons[t.dataset.tab] || '';
        t.insertBefore(sp, t.firstChild);
    });
    // 显示设置：字体 chips 生成
    var fc: any = $('font-chips');
    if (fc) {
        var fh = '';
        FONTS.forEach(function (f: any) { fh += '<button class="opt-chip" data-font="' + f.id + '">' + f.name + '</button>'; });
        fc.innerHTML = fh;
        document.querySelectorAll('#font-chips .opt-chip').forEach(function (b: any) {
            b.onclick = function () { armFont(b.dataset.font); };
        });
    }
    // 初始显示信息条
    showHud(true);
    updateMetaLine('');
    syncTrUI();
    init();
}
if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', boot);
else boot();

// 导出全局（模板内联 onclick 使用）
window.armBack = armBack;
window.armRetry = armRetry;
window.armPlay = armPlay;
window.armNextEp = armNextEp;
window.armPrevEp = armPrevEp;
window.armOpenSheet = openSheet;
window.armCloseSheet = closeSheet;
window.armSpeedCycle = armSpeedCycle;
window.armToggleHud = armToggleHud;
window.armSeekRel = armSeekRel;
window.armSeekPct = armSeekPct;
window.armSeekDragEnd = armSeekDragEnd;
window.armSeekDragStart = armSeekDragStart;
window.armSetSpeed = armSetSpeed;
window.armOpenMenu = openSheet;
window.armCloseMenu = closeSheet;

})();
