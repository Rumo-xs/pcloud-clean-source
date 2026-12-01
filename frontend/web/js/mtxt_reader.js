/**
 * 有声小说阅读器交互逻辑
 *
 * 职责：加载 mtxt 文件、上下分栏拖拽、阅读区与音频同步、笔记 CRUD、校对模式
 * 单一职责：仅前端交互，所有数据通过 /api/mtxt/* 接口获取
 */
(function () {
    'use strict';
    // ===== 全局状态 =====
    var _state = {
        filename: '',
        meta: {},
        chapters: [],
        tracks: [],
        sentences: [], // 当前章节句子列表
        allSentences: [], // 全文句子列表（懒加载）
        paragraphs: [], // 当前章节段落列表（含 sentences 字段）
        paragraphMap: {}, // sentence_id -> paragraph_id 映射
        activeSentenceId: null,
        activeChapterId: null, // 当前播放所在章节（用于重划分/统计）
        activeTab: 'bookmarks',
        bookmarks: [],
        clips: [],
        annotations: [],
        proofMode: false,
        currentSentenceCtx: null, // 上下文菜单的目标句子
        audioReady: false,
        durationMs: 0,
        primaryTrack: null,
        // v2 校对相关
        proofHistory: [], // 校对历史列表
        proofStats: { total_chars: 0, proofread_sentences: 0, total_sentences: 0, paragraph_count: 0, history_count: 0 },
        memMatches: [], // 当前章节校对记忆命中 [{sentence_id, original, replaced, count, start, end}]
        undoStack: [], // 撤销栈 [{type, sentence_id, old_text, new_text, paragraph_id, ...}]
        selectedParagraphIds: new Set(), // 勾选的段落 id 集合
        memHoverTimer: null
    };
    // ===== 工具函数 =====
    // CSRF token：先读 meta，无则异步从 /api/auth/csrf_token 拉取
    var _csrfTokenCache = null;
    function _readMetaToken() {
        var meta = document.querySelector('meta[name="csrf-token"]');
        return meta ? meta.content : '';
    }
    function _csrfHeaders() {
        var h = {};
        var t = _csrfTokenCache || _readMetaToken();
        if (t)
            h['X-CSRF-Token'] = t;
        return h;
    }
    fetch('/api/auth/csrf_token').then(function (r) { return r.json(); }).then(function (d) {
        if (d && d.csrf_token)
            _csrfTokenCache = d.csrf_token;
    }).catch(function () { });
    function _escapeHtml(s) {
        if (s == null)
            return '';
        return String(s).replace(/[&<>"']/g, function (c) {
            return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
        });
    }
    function _formatTime(ms) {
        var s = Math.floor(ms / 1000);
        var m = Math.floor(s / 60);
        var sec = s % 60;
        var pad = function (n) { return n < 10 ? '0' + n : n; };
        return m + ':' + pad(sec);
    }
    function _toast(msg, type) {
        if (window.auroraToast) {
            window.auroraToast(msg, type || 'info', 2000);
            return;
        }
        // 简易 toast 兜底
        var el = document.createElement('div');
        el.textContent = msg;
        el.style.cssText = 'position:fixed;top:20px;right:20px;padding:10px 16px;border-radius:8px;background:var(--bg2);border:1px solid var(--border);color:var(--text);font-size:13px;z-index:3000;transition:opacity .3s';
        document.body.appendChild(el);
        setTimeout(function () { el.style.opacity = '0'; }, 1800);
        setTimeout(function () { el.remove(); }, 2200);
    }
    // ===== 初始化 =====
    function _init() {
        // 从 URL 读取文件名；也支持目录书：?book=_mtxt_书名
        var params = new URLSearchParams(window.location.search);
        var bookParam = params.get('book');
        if (bookParam) {
            _bindBookNav();
            _loadBookMode(bookParam);
            _initResizer();
            _initAudio();
            _initContextMenus();
            return;
        }
        _state.filename = params.get('file') || '';
        if (!_state.filename) {
            document.getElementById('reader-content').innerHTML = '<div style="text-align:center;color:#ef4444;padding:40px">缺少 file 参数</div>';
            return;
        }
        _loadMeta();
        _initResizer();
        _initAudio();
        _initContextMenus();
    }
    // ===== 目录书模式（_mtxt_书名 + book.json；每集为独立子 .mtxt） =====
    var _bookState = null; // {dirname, name, episodes:[...], index}
    function _loadBookMode(dirname) {
        var content = document.getElementById('reader-content');
        content.innerHTML = '<div style="text-align:center;color:var(--text3);padding:40px">正在加载目录书…</div>';
        fetch('/api/mtxt/book/' + encodeURIComponent(dirname) + '/meta')
            .then(function (r) { return r.json(); })
            .then(function (data) {
            if (!data.success) {
                content.innerHTML = '<div style="text-align:center;color:#ef4444;padding:40px">' + _escapeHtml(data.error || '加载失败') + '</div>';
                return;
            }
            var eps = data.episodes || [];
            _bookState = {
                dirname: data.dirname,
                name: (data.meta && data.meta.title) || dirname,
                narrator: (data.meta && data.meta.narrator) || '',
                episodes: eps,
                missing: data.missing || [],
                index: 0
            };
            document.title = _bookState.name + '（目录书） - PyCloud';
            if (!eps.length) {
                content.innerHTML = '<div style="text-align:center;color:var(--text3);padding:40px">目录书暂无已转写集' + (data.missing && data.missing.length ? '（缺失集：' + _escapeHtml(data.missing.join(',')) + '，请先在加工坊重试失败集）' : '') + '</div>';
                return;
            }
            document.getElementById('book-nav').style.display = 'flex';
            _openBookEpisode(0);
        })
            .catch(function (err) {
            content.innerHTML = '<div style="text-align:center;color:#ef4444;padding:40px">网络错误: ' + _escapeHtml(err.message) + '</div>';
        });
    }
    function _openBookEpisode(idx) {
        if (!_bookState || !_bookState.episodes.length)
            return;
        idx = Math.max(0, Math.min(idx, _bookState.episodes.length - 1));
        var ep = _bookState.episodes[idx];
        _bookState.index = idx;
        var label = document.getElementById('ep-label');
        if (label)
            label.textContent = (idx + 1) + ' / ' + _bookState.episodes.length;
        // 当前集子文件作为读取目标（_mtxt_书名/NNNN.mtxt），meta/句子/音频等接口按 filename 复用
        _state.filename = _bookState.dirname + '/' + ep.file;
        _loadMeta();
        // 标题展示 书名 · 第N集
        setTimeout(function () {
            var tt = document.getElementById('title-text');
            if (tt)
                tt.textContent = _bookState.name + ' · ' + ((ep.title && (!_state.meta || ep.title !== _state.meta.title)) ? ep.title : ('第 ' + ep.no + ' 集'));
        }, 50);
    }
    window.bookPrevEpisode = function () { if (_bookState)
        _openBookEpisode(_bookState.index - 1); };
    window.bookNextEpisode = function () { if (_bookState)
        _openBookEpisode(_bookState.index + 1); };
    window.bookFirstEpisode = function () { if (_bookState)
        _openBookEpisode(0); };
    window.bookLastEpisode = function () { if (_bookState)
        _openBookEpisode((_bookState.episodes || []).length - 1); };
    function _bindBookNav() {
        var map = { 'prev-ep-btn': 'bookPrevEpisode', 'next-ep-btn': 'bookNextEpisode',
            'book-first-btn': 'bookFirstEpisode', 'book-last-btn': 'bookLastEpisode' };
        Object.keys(map).forEach(function (id) {
            var el = document.getElementById(id);
            if (el)
                el.addEventListener('click', function () { window[map[id]](); });
        });
    }
    // ===== 加载元数据 =====
    function _loadMeta() {
        fetch('/api/mtxt/read/' + encodeURIComponent(_state.filename) + '/meta')
            .then(function (r) { return r.json(); })
            .then(function (data) {
            if (!data.success) {
                _toast(data.error || '加载失败', 'error');
                return;
            }
            _state.meta = data.meta || {};
            _state.chapters = data.chapters || [];
            _state.tracks = data.tracks || [];
            _state.bookmarks = data.bookmarks || [];
            _state.clips = data.clips || [];
            document.getElementById('title-text').textContent = _state.meta.title || _state.filename;
            document.title = (_state.meta.title || '有声小说') + ' - PyCloud';
            // 显示音轨信息
            _state.primaryTrack = _state.tracks.find(function (t) { return t.is_primary; }) || _state.tracks[0];
            if (_state.primaryTrack) {
                var info = document.getElementById('track-info');
                info.textContent = (_state.primaryTrack.name || '主音轨') + ' · ' + _formatTime(_state.primaryTrack.duration_ms);
                _state.durationMs = _state.primaryTrack.duration_ms || 0;
                _loadAudioSource();
            }
            // 加载所有句子（懒加载：先加载第一章）
            if (_state.chapters.length > 0) {
                _loadAllSentences();
                // 加载已保存的 AI 校对结果，自动恢复左栏详情区
                if (typeof window._loadSavedAiResult === 'function') {
                    var firstChId = _state.chapters[0].id;
                    // 延迟一拍，确保 allSentences 先加载完成（_loadAllSentences 异步）
                    setTimeout(function () {
                        window._loadSavedAiResult(firstChId);
                    }, 100);
                }
            }
            _renderNoteList();
        })
            .catch(function (err) {
            _toast('网络错误: ' + err.message, 'error');
        });
    }
    function _loadAudioSource() {
        if (!_state.primaryTrack)
            return;
        var url = '/api/mtxt/read/' + encodeURIComponent(_state.filename) +
            '/audio/' + _state.primaryTrack.id + '/0';
        var audio = document.getElementById('audio-el');
        audio.src = url;
        audio.load();
        audio.addEventListener('loadedmetadata', function () {
            _state.audioReady = true;
            if (_state.durationMs === 0 && audio.duration) {
                _state.durationMs = Math.round(audio.duration * 1000);
            }
            document.getElementById('total-time').textContent = _formatTime(_state.durationMs);
        }, { once: true });
    }
    // ===== 加载全文句子（一次性，便于阅读流畅） =====
    function _loadAllSentences() {
        fetch('/api/mtxt/read/' + encodeURIComponent(_state.filename) + '/all_sentences')
            .then(function (r) { return r.json(); })
            .then(function (data) {
            if (data.success) {
                _state.allSentences = data.sentences || [];
                _renderContent();
            }
        })
            .catch(function () {
            // 全文加载失败回退到按章加载
            _loadChapter(_state.chapters[0].id);
        });
    }
    function _loadChapter(chapterId) {
        fetch('/api/mtxt/read/' + encodeURIComponent(_state.filename) + '/chapter/' + chapterId)
            .then(function (r) { return r.json(); })
            .then(function (data) {
            if (data.success) {
                _state.sentences = data.sentences || [];
                _renderContent();
            }
        });
    }
    // ===== 渲染阅读区 =====
    function _renderContent() {
        var el = document.getElementById('reader-content');
        var sentences = _state.allSentences.length > 0 ? _state.allSentences : _state.sentences;
        if (sentences.length === 0) {
            el.innerHTML = '<div style="text-align:center;color:var(--text3);padding:40px">无内容</div>';
            return;
        }
        // 校对模式：按段落渲染（每段一个 row，含复选框）
        if (_state.proofMode) {
            _renderProofContent(sentences);
            return;
        }
        // 普通模式：按章节 + 段落分组渲染
        var html = '';
        var currentChapterId = -1;
        var currentParaId = null;
        var paraOpen = false;
        sentences.forEach(function (s) {
            // 章节切换：关闭上一段 + 上一章
            if (s.chapter_id !== currentChapterId) {
                if (paraOpen) {
                    html += '</div>';
                    paraOpen = false;
                }
                if (currentChapterId !== -1)
                    html += '</div>';
                var ch = _state.chapters.find(function (c) { return c.id === s.chapter_id; });
                var chTitle = (ch && ch.title) ? ch.title : ('第 ' + s.chapter_id + ' 章');
                html += '<h2 class="mtxt-chapter-title">' + _escapeHtml(chTitle) + '</h2><div class="mtxt-chapter-body">';
                currentChapterId = s.chapter_id;
                currentParaId = null;
            }
            // 段落切换：关闭上一段，开新段
            if (s.paragraph_id !== currentParaId) {
                if (paraOpen)
                    html += '</div>';
                html += '<div class="mtxt-para">';
                paraOpen = true;
                currentParaId = s.paragraph_id;
            }
            var cls = 'mtxt-sentence';
            if (s.id === _state.activeSentenceId)
                cls += ' active';
            if (s.highlight)
                cls += ' highlight';
            if (s.proofread)
                cls += ' proofread';
            var hasBookmark = _state.bookmarks.some(function (b) {
                return b.time_ms >= s.start_ms && b.time_ms <= s.end_ms;
            });
            if (hasBookmark)
                cls += ' bookmark';
            html += '<span class="' + cls + '" data-id="' + s.id + '" data-start="' + s.start_ms + '" data-end="' + s.end_ms + '"';
            html += ' onclick="onSentenceClick(' + s.id + ',' + s.start_ms + ',' + s.end_ms + ')"';
            html += ' oncontextmenu="onSentenceContext(event,' + s.id + ',' + s.start_ms + ',' + s.end_ms + ')"';
            html += '>' + _escapeHtml(s.text) + '</span>';
        });
        if (paraOpen)
            html += '</div>';
        if (currentChapterId !== -1)
            html += '</div>';
        el.innerHTML = html;
    }
    // 渲染校对模式：段落表格化 + 复选框 + 校对记忆命中高亮
    function _renderProofContent(sentences) {
        var el = document.getElementById('reader-content');
        // 按章节+段落分组
        var byChapter = {};
        sentences.forEach(function (s) {
            if (!byChapter[s.chapter_id])
                byChapter[s.chapter_id] = [];
            byChapter[s.chapter_id].push(s);
        });
        var html = '';
        Object.keys(byChapter).forEach(function (chIdStr) {
            var chId = parseInt(chIdStr, 10);
            var ch = _state.chapters.find(function (c) { return c.id === chId; });
            var chTitle = (ch && ch.title) ? ch.title : ('第 ' + chId + ' 章');
            html += '<h2 class="mtxt-chapter-title">' + _escapeHtml(chTitle) + '</h2>';
            var chSents = byChapter[chId];
            // 按段落分组（无段落归到 null）
            var byPara = {};
            var paraOrder = [];
            chSents.forEach(function (s) {
                var pid = s.paragraph_id;
                if (byPara[pid] === undefined) {
                    byPara[pid] = [];
                    paraOrder.push(pid);
                }
                byPara[pid].push(s);
            });
            // 无段落信息时，整章作为一虚拟段落
            if (paraOrder.length === 1 && paraOrder[0] === null) {
                paraOrder.forEach(function (pid) {
                    html += _renderParaRow(pid, byPara[pid]);
                });
                return;
            }
            paraOrder.forEach(function (pid) {
                html += _renderParaRow(pid, byPara[pid]);
            });
        });
        el.innerHTML = html;
        // 渲染完成后绑定记忆命中的 hover 事件
        _bindMemoryHitHover();
    }
    function _renderParaRow(paragraphId, sents) {
        var html = '<div class="mtxt-para-row" data-paragraph-id="' + (paragraphId || '') + '">';
        // 复选框
        var checked = _state.selectedParagraphIds.has(paragraphId) ? ' checked' : '';
        html += '<input type="checkbox" class="mtxt-para-checkbox" data-paragraph-id="' + (paragraphId || '') + '"' + checked + ' onchange="onParagraphCheckChange(this)">';
        html += '<div class="mtxt-para-content"><div class="mtxt-para">';
        sents.forEach(function (s) {
            var cls = 'mtxt-sentence';
            if (s.id === _state.activeSentenceId)
                cls += ' active';
            if (s.proofread)
                cls += ' proofread';
            if (s.original_text && s.original_text !== s.text)
                cls += ' diff-changed';
            // 命中校对记忆的句子标记
            var memHits = _getMemoryHitsForSentence(s.id);
            html += '<span class="' + cls + '" data-id="' + s.id + '" data-start="' + s.start_ms + '" data-end="' + s.end_ms + '" data-paragraph-id="' + (s.paragraph_id || '') + '"';
            html += ' onclick="onSentenceClick(' + s.id + ',' + s.start_ms + ',' + s.end_ms + ')"';
            html += ' ondblclick="onSentenceDblClick(' + s.id + ')"';
            html += ' oncontextmenu="onSentenceContext(event,' + s.id + ',' + s.start_ms + ',' + s.end_ms + ')"';
            html += ' title="单击播放音频 · 双击编辑 · 右键菜单">';
            html += '>' + _renderSentenceWithMemHits(s.text, memHits) + '</span>';
        });
        html += '</div></div></div>';
        return html;
    }
    // 把句子文本中的校对记忆命中词标红
    function _renderSentenceWithMemHits(text, memHits) {
        if (!memHits || memHits.length === 0)
            return _escapeHtml(text);
        // 找出所有命中位置 [{start, end, replaced}]
        var positions = [];
        memHits.forEach(function (m) {
            var original = m.original || '';
            if (!original)
                return;
            var idx = 0;
            while ((idx = text.indexOf(original, idx)) !== -1) {
                positions.push({ start: idx, end: idx + original.length, replaced: m.replaced, original: original });
                idx += original.length;
            }
        });
        if (positions.length === 0)
            return _escapeHtml(text);
        // 按位置排序，去重（重叠的取首个）
        positions.sort(function (a, b) { return a.start - b.start; });
        var filtered = [];
        var lastEnd = -1;
        positions.forEach(function (p) {
            if (p.start >= lastEnd) {
                filtered.push(p);
                lastEnd = p.end;
            }
        });
        var html = '';
        var cursor = 0;
        filtered.forEach(function (p) {
            if (p.start > cursor) {
                html += _escapeHtml(text.substring(cursor, p.start));
            }
            // 标红的命中词，包裹 span，便于 hover
            html += '<span class="mtxt-mem-hit" data-original="' + _escapeAttr(p.original) + '" data-replaced="' + _escapeAttr(p.replaced) + '">';
            html += _escapeHtml(text.substring(p.start, p.end));
            html += '</span>';
            cursor = p.end;
        });
        if (cursor < text.length) {
            html += _escapeHtml(text.substring(cursor));
        }
        return html;
    }
    function _escapeAttr(s) {
        if (s == null)
            return '';
        return String(s).replace(/"/g, '&quot;').replace(/'/g, '&#39;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
    }
    function _getMemoryHitsForSentence(sentenceId) {
        return _state.memMatches.filter(function (m) { return m.sentence_id === sentenceId; });
    }
    // ===== 句子点击与上下文菜单 =====
    // 校对模式：记录待播放的句子结束时间，供 timeupdate 监听自动暂停
    var _proofPlayEndSec = 0;
    window.onSentenceClick = function (sentenceId, startMs, endMs) {
        // 所有模式：点击句子都播放该句对应的音频段
        var audio = document.getElementById('audio-el');
        if (audio && _state.audioReady) {
            audio.currentTime = startMs / 1000;
            _proofPlayEndSec = endMs / 1000;
            if (audio.paused)
                audio.play();
        }
        _setActiveSentence(sentenceId);
    };
    // 校对模式：双击句子进入编辑
    window.onSentenceDblClick = function (sentenceId) {
        if (_state.proofMode) {
            _showEditPop(sentenceId);
        }
    };
    window.onSentenceContext = function (e, sentenceId, startMs, endMs) {
        e.preventDefault();
        _state.currentSentenceCtx = { sentenceId: sentenceId, startMs: startMs, endMs: endMs };
        var menu = document.getElementById('ctx-menu');
        menu.style.left = e.clientX + 'px';
        menu.style.top = e.clientY + 'px';
        menu.classList.add('show');
    };
    function _initContextMenus() {
        document.addEventListener('click', function () {
            document.getElementById('ctx-menu').classList.remove('show');
        });
        document.addEventListener('contextmenu', function (e) {
            if (!e.target.classList.contains('mtxt-sentence')) {
                document.getElementById('ctx-menu').classList.remove('show');
            }
        });
    }
    // 上下文菜单动作
    window.ctxAddBookmark = async function () {
        if (!_state.currentSentenceCtx)
            return;
        var ctx = _state.currentSentenceCtx;
        // Electron 壳不支持 window.prompt（不弹窗、返回 null）→ 统一走 uiPrompt
        var label = await uiPrompt({ title: '添加书签', desc: '名称可留空', placeholder: '书签名称（可选）' });
        if (label === null)
            return;
        fetch('/api/mtxt/read/' + encodeURIComponent(_state.filename) + '/bookmark', {
            method: 'POST',
            headers: Object.assign({ 'Content-Type': 'application/json' }, _csrfHeaders()),
            body: JSON.stringify({ time_ms: ctx.startMs, label: label || '', color: '#FFD700' })
        }).then(function (r) { return r.json(); }).then(function (data) {
            if (data.success) {
                _toast('已添加书签', 'success');
                _refreshBookmarks();
            }
            else {
                _toast(data.error || '添加失败', 'error');
            }
        });
    };
    window.ctxAddClip = async function () {
        if (!_state.currentSentenceCtx)
            return;
        var ctx = _state.currentSentenceCtx;
        var label = await uiPrompt({ title: '添加片段', desc: '标签可留空', placeholder: '片段标签（可选）' });
        if (label === null)
            return;
        var trackId = _state.primaryTrack ? _state.primaryTrack.id : 0;
        fetch('/api/mtxt/read/' + encodeURIComponent(_state.filename) + '/clip', {
            method: 'POST',
            headers: Object.assign({ 'Content-Type': 'application/json' }, _csrfHeaders()),
            body: JSON.stringify({
                track_id: trackId,
                start_ms: ctx.startMs,
                end_ms: ctx.endMs,
                label: label || '',
                note: ''
            })
        }).then(function (r) { return r.json(); }).then(function (data) {
            if (data.success) {
                _toast('已收藏片段', 'success');
                _refreshClips();
            }
            else {
                _toast(data.error || '收藏失败', 'error');
            }
        });
    };
    window.ctxToggleHighlight = function () {
        if (!_state.currentSentenceCtx)
            return;
        fetch('/api/mtxt/read/' + encodeURIComponent(_state.filename) + '/highlight/' + _state.currentSentenceCtx.sentenceId, {
            method: 'POST',
            headers: _csrfHeaders()
        }).then(function (r) { return r.json(); }).then(function (data) {
            if (data.success) {
                _toast(data.highlight ? '已高亮' : '已取消高亮', 'success');
                // 更新本地状态
                var sents = _state.allSentences.length > 0 ? _state.allSentences : _state.sentences;
                var s = sents.find(function (x) { return x.id === _state.currentSentenceCtx.sentenceId; });
                if (s)
                    s.highlight = data.highlight;
                _renderContent();
            }
            else {
                _toast(data.error || '操作失败', 'error');
            }
        });
    };
    window.ctxAddAnnotation = async function () {
        if (!_state.currentSentenceCtx)
            return;
        var content = await uiPrompt({
            title: '添加批注',
            multiline: true,
            placeholder: '批注内容（Ctrl+Enter 提交）'
        });
        if (!content)
            return;
        fetch('/api/mtxt/read/' + encodeURIComponent(_state.filename) + '/annotation', {
            method: 'POST',
            headers: Object.assign({ 'Content-Type': 'application/json' }, _csrfHeaders()),
            body: JSON.stringify({
                sentence_id: _state.currentSentenceCtx.sentenceId,
                content: content
            })
        }).then(function (r) { return r.json(); }).then(function (data) {
            if (data.success) {
                _toast('已添加批注', 'success');
                _refreshAnnotations();
            }
            else {
                _toast(data.error || '添加失败', 'error');
            }
        });
    };
    window.ctxRecognizeAgain = async function () {
        if (!_state.currentSentenceCtx)
            return;
        if (!confirm('使用所选引擎重新识别该片段，确认继续？'))
            return;
        var ctx = _state.currentSentenceCtx;
        var engine = await uiPrompt({
            title: '重新识别',
            desc: '引擎：auto / funasr / whisper / cloud_api（留空=auto）',
            defaultValue: 'auto'
        });
        if (engine === null)
            return;
        var meta = _state.meta || {};
        var audioPath = meta.source_audio || '';
        if (!audioPath) {
            _toast('源音频路径未知，无法重识别', 'error');
            return;
        }
        fetch('/api/mtxt/recognize/segment', {
            method: 'POST',
            headers: Object.assign({ 'Content-Type': 'application/json' }, _csrfHeaders()),
            body: JSON.stringify({
                audio_path: audioPath,
                start_ms: ctx.startMs,
                end_ms: ctx.endMs,
                engine: engine || 'auto'
            })
        }).then(function (r) { return r.json(); }).then(function (data) {
            if (data.success && data.sentences.length > 0) {
                var newText = data.sentences.map(function (s) { return s.text; }).join(' ');
                document.getElementById('edit-text').value = newText;
                _showEditPop(ctx.sentenceId);
                _toast('识别完成，请确认后保存', 'success');
            }
            else if (data.success) {
                _toast('未识别到内容', 'error');
            }
            else {
                _toast(data.error || '识别失败', 'error');
            }
        });
    };
    // ===== 校对模式：编辑句子 =====
    function _showEditPop(sentenceId) {
        var sents = _state.allSentences.length > 0 ? _state.allSentences : _state.sentences;
        var s = sents.find(function (x) { return x.id === sentenceId; });
        if (!s)
            return;
        var pop = document.getElementById('edit-pop');
        var textarea = document.getElementById('edit-text');
        var origEl = document.getElementById('edit-orig');
        textarea.value = s.text;
        pop.dataset.sentenceId = sentenceId;
        // 显示原文（若有）
        var origText = s.original_text || s.text;
        origEl.textContent = '原文：' + origText;
        origEl.style.display = (s.original_text && s.original_text !== s.text) ? 'block' : 'none';
        // 定位到句子附近
        var el = document.querySelector('.mtxt-sentence[data-id="' + sentenceId + '"]');
        if (el) {
            var rect = el.getBoundingClientRect();
            pop.style.left = Math.min(rect.left, window.innerWidth - 340) + 'px';
            pop.style.top = (rect.bottom + 5) + 'px';
            // 防止超出底部
            setTimeout(function () {
                var popRect = pop.getBoundingClientRect();
                if (popRect.bottom > window.innerHeight) {
                    pop.style.top = Math.max(10, rect.top - popRect.height - 5) + 'px';
                }
            }, 0);
        }
        pop.classList.add('show');
        textarea.focus();
        textarea.setSelectionRange(textarea.value.length, textarea.value.length);
    }
    window.closeEditPop = function () {
        document.getElementById('edit-pop').classList.remove('show');
    };
    // 编辑弹窗内：播放当前编辑句子的音频
    window.playCurrentEditingSentence = function () {
        var pop = document.getElementById('edit-pop');
        var sentenceId = parseInt(pop.dataset.sentenceId, 10);
        if (!sentenceId)
            return;
        var sents = _state.allSentences.length > 0 ? _state.allSentences : _state.sentences;
        var s = sents.find(function (x) { return x.id === sentenceId; });
        if (s) {
            onSentenceClick(s.id, s.start_ms, s.end_ms);
        }
    };
    window.saveSentenceEdit = function () {
        var pop = document.getElementById('edit-pop');
        var sentenceId = parseInt(pop.dataset.sentenceId, 10);
        var text = document.getElementById('edit-text').value.trim();
        if (!text) {
            _toast('文本不能为空', 'error');
            return;
        }
        // 取原文用于撤销栈
        var sents = _state.allSentences.length > 0 ? _state.allSentences : _state.sentences;
        var s = sents.find(function (x) { return x.id === sentenceId; });
        var oldText = s ? s.text : '';
        if (oldText === text) {
            _toast('文本未变化', 'info');
            closeEditPop();
            return;
        }
        // 调用新的校对接口（含历史+记忆）
        var bookTitle = _state.meta.title || '';
        fetch('/api/mtxt/proof/sentence/' + encodeURIComponent(_state.filename) + '/' + sentenceId, {
            method: 'POST',
            headers: Object.assign({ 'Content-Type': 'application/json' }, _csrfHeaders()),
            body: JSON.stringify({
                text: text,
                record_memory: true,
                source_book: bookTitle
            })
        }).then(function (r) { return r.json(); }).then(function (data) {
            if (data.success) {
                _toast('已保存', 'success');
                // 入撤销栈
                _state.undoStack.push({ type: 'edit', sentence_id: sentenceId, old_text: oldText, new_text: text });
                // 更新本地数据
                var s2 = sents.find(function (x) { return x.id === sentenceId; });
                if (s2) {
                    if (!s2.original_text)
                        s2.original_text = oldText;
                    s2.text = text;
                    s2.proofread = 1;
                }
                _renderContent();
                closeEditPop();
                // 刷新历史与统计
                _loadProofHistory();
                _refreshCurrentStats();
                // 重新加载当前章节的记忆命中
                _loadMemoryMatchesForCurrent();
            }
            else {
                _toast(data.error || '保存失败', 'error');
            }
        }).catch(function (err) {
            _toast('网络错误: ' + err.message, 'error');
        });
    };
    // ===== 校对模式切换 =====
    window.toggleProofMode = function () {
        _state.proofMode = !_state.proofMode;
        var btn = document.getElementById('proof-btn');
        var content = document.getElementById('reader-content');
        var sidebar = document.getElementById('proof-sidebar');
        var app = document.getElementById('reader-app');
        if (_state.proofMode) {
            content.classList.add('proof-mode');
            btn.classList.add('active');
            sidebar.classList.add('show');
            app.classList.add('proof-active');
            if (window.Keymap)
                window.Keymap.setContext('proof');
            _toast('校对模式：点击句子编辑，Ctrl+D 合并段落，Ctrl+Shift+D 拆分段落', 'info');
            // 加载校对相关数据
            _loadProofHistory();
            _refreshCurrentStats();
            _loadMemoryMatchesForCurrent();
            _registerProofKeymaps();
        }
        else {
            content.classList.remove('proof-mode');
            btn.classList.remove('active');
            sidebar.classList.remove('show');
            app.classList.remove('proof-active');
            if (window.Keymap)
                window.Keymap.setContext('');
            closeEditPop();
            _closeMemPopup();
        }
        _renderContent();
    };
    // ===== 段落复选框切换 =====
    window.onParagraphCheckChange = function (cb) {
        var pid = cb.dataset.paragraphId;
        pid = pid === '' ? null : parseInt(pid, 10);
        if (pid === null) {
            _toast('该段落无 id（可能是旧版数据），无法合并', 'error');
            cb.checked = false;
            return;
        }
        var row = cb.closest('.mtxt-para-row');
        if (cb.checked) {
            _state.selectedParagraphIds.add(pid);
            if (row)
                row.classList.add('selected');
        }
        else {
            _state.selectedParagraphIds.delete(pid);
            if (row)
                row.classList.remove('selected');
        }
    };
    // ===== 段落合并 =====
    window.mergeSelectedParagraphs = function () {
        if (_state.selectedParagraphIds.size < 2) {
            _toast('请勾选至少 2 个相邻段落', 'error');
            return;
        }
        var ids = Array.from(_state.selectedParagraphIds);
        if (!confirm('确认合并选中的 ' + ids.length + ' 个段落？'))
            return;
        fetch('/api/mtxt/proof/paragraph/merge/' + encodeURIComponent(_state.filename), {
            method: 'POST',
            headers: Object.assign({ 'Content-Type': 'application/json' }, _csrfHeaders()),
            body: JSON.stringify({ paragraph_ids: ids })
        }).then(function (r) { return r.json(); }).then(function (data) {
            if (data.success) {
                _toast('已合并', 'success');
                _state.undoStack.push({ type: 'merge', paragraph_ids: ids, merged_to: data.paragraph_id });
                _state.selectedParagraphIds.clear();
                _reloadAllSentences();
            }
            else {
                _toast(data.error || '合并失败', 'error');
            }
        }).catch(function (err) { _toast('网络错误: ' + err.message, 'error'); });
    };
    // ===== 段落拆分（基于光标位置） =====
    window.splitAtCursor = function () {
        // 找到当前焦点所在句子及光标偏移
        var sel = window.getSelection();
        if (!sel || sel.rangeCount === 0) {
            _toast('请先把光标放在要拆分的句子中', 'error');
            return;
        }
        var range = sel.getRangeAt(0);
        var sentenceEl = range.startContainer;
        // 向上找到 mtxt-sentence 元素
        while (sentenceEl && sentenceEl.nodeType === 3)
            sentenceEl = sentenceEl.parentNode;
        while (sentenceEl && !sentenceEl.classList.contains('mtxt-sentence')) {
            sentenceEl = sentenceEl.parentElement;
        }
        if (!sentenceEl) {
            _toast('光标不在句子中', 'error');
            return;
        }
        var sentenceId = parseInt(sentenceEl.dataset.id, 10);
        var paragraphId = sentenceEl.dataset.paragraphId;
        if (!paragraphId) {
            _toast('该句子无段落信息，无法拆分', 'error');
            return;
        }
        paragraphId = parseInt(paragraphId, 10);
        if (!confirm('确认在当前句子处拆分段落？拆分后该句子作为新段落的起始。'))
            return;
        fetch('/api/mtxt/proof/paragraph/split/' + encodeURIComponent(_state.filename), {
            method: 'POST',
            headers: Object.assign({ 'Content-Type': 'application/json' }, _csrfHeaders()),
            body: JSON.stringify({ paragraph_id: paragraphId, split_sentence_id: sentenceId })
        }).then(function (r) { return r.json(); }).then(function (data) {
            if (data.success) {
                _toast('已拆分', 'success');
                _state.undoStack.push({ type: 'split', old_id: paragraphId, new_id: data.paragraph_id, split_sentence_id: sentenceId });
                _reloadAllSentences();
            }
            else {
                _toast(data.error || '拆分失败', 'error');
            }
        }).catch(function (err) { _toast('网络错误: ' + err.message, 'error'); });
    };
    // ===== 章节段落重划分 =====
    window.resegmentCurrentChapter = function () {
        var chId = _state.activeChapterId || (_state.chapters[0] && _state.chapters[0].id);
        if (!chId) {
            _toast('未确定当前章节', 'error');
            return;
        }
        if (!confirm('确认按静音+标点重新划分当前章节的段落？原有段落结构将被替换。'))
            return;
        fetch('/api/mtxt/proof/paragraph/resegment/' + encodeURIComponent(_state.filename), {
            method: 'POST',
            headers: Object.assign({ 'Content-Type': 'application/json' }, _csrfHeaders()),
            body: JSON.stringify({ chapter_id: chId })
        }).then(function (r) { return r.json(); }).then(function (data) {
            if (data.success) {
                _toast('已重划分（共 ' + data.paragraph_count + ' 段）', 'success');
                _state.undoStack.push({ type: 'resegment', chapter_id: chId });
                _reloadAllSentences();
            }
            else {
                _toast(data.error || '重划分失败', 'error');
            }
        }).catch(function (err) { _toast('网络错误: ' + err.message, 'error'); });
    };
    // ===== 撤销 =====
    window.proofUndo = function () {
        if (_state.undoStack.length === 0) {
            _toast('无可撤销操作', 'info');
            return;
        }
        var last = _state.undoStack.pop();
        // 简化：仅支持单句编辑撤销（段落合并/拆分/重划分涉及多句子迁移，撤销复杂，提示用户）
        if (last.type === 'edit') {
            fetch('/api/mtxt/proof/sentence/' + encodeURIComponent(_state.filename) + '/' + last.sentence_id, {
                method: 'POST',
                headers: Object.assign({ 'Content-Type': 'application/json' }, _csrfHeaders()),
                body: JSON.stringify({ text: last.old_text, record_memory: false })
            }).then(function (r) { return r.json(); }).then(function (data) {
                if (data.success) {
                    _toast('已撤销', 'success');
                    var sents = _state.allSentences.length > 0 ? _state.allSentences : _state.sentences;
                    var s = sents.find(function (x) { return x.id === last.sentence_id; });
                    if (s) {
                        s.text = last.old_text;
                        // 若回退到原文，清除 proofread 标记
                        if (s.original_text && s.original_text === last.old_text)
                            s.proofread = 0;
                    }
                    _renderContent();
                    _loadProofHistory();
                    _refreshCurrentStats();
                }
                else {
                    _toast(data.error || '撤销失败', 'error');
                }
            });
        }
        else {
            _toast('段落合并/拆分/重划分暂不支持撤销，请手动恢复', 'info');
            // 重新放回栈
            _state.undoStack.push(last);
        }
    };
    // ===== 保存（提示用户校对自动保存） =====
    window.proofSave = function () {
        _toast('所有校对改动已自动保存到 mtxt 文件', 'success');
    };
    // ===== 繁简转换：当前活动句子 =====
    window.proofT2sSentence = function () {
        var sid = _state.activeSentenceId || (_state.currentSentenceCtx && _state.currentSentenceCtx.sentenceId);
        if (!sid) {
            _toast('请先点击选择一个句子', 'error');
            return;
        }
        if (!confirm('确认对该句子进行繁简转换？'))
            return;
        fetch('/api/mtxt/proof/t2s/sentence/' + encodeURIComponent(_state.filename) + '/' + sid, {
            method: 'POST',
            headers: Object.assign({ 'Content-Type': 'application/json' }, _csrfHeaders()),
            body: JSON.stringify({ record_history: true })
        }).then(function (r) { return r.json(); }).then(function (data) {
            if (data.success) {
                if (data.changed) {
                    _toast('已转换为简体', 'success');
                    _state.undoStack.push({ type: 'edit', sentence_id: sid, old_text: _getSentenceText(sid), new_text: data.text });
                    _setSentenceText(sid, data.text);
                    _renderContent();
                    _loadProofHistory();
                    _refreshCurrentStats();
                }
                else {
                    _toast('该句已是简体，无需转换', 'info');
                }
            }
            else {
                _toast(data.error || '转换失败', 'error');
            }
        }).catch(function (err) { _toast('网络错误: ' + err.message, 'error'); });
    };
    // 在编辑框中繁简转换
    window.proofT2sInEdit = function () {
        var ta = document.getElementById('edit-text');
        if (!ta)
            return;
        var text = ta.value;
        if (!text)
            return;
        fetch('/api/mtxt/proof/t2s', {
            method: 'POST',
            headers: Object.assign({ 'Content-Type': 'application/json' }, _csrfHeaders()),
            body: JSON.stringify({ text: text })
        }).then(function (r) { return r.json(); }).then(function (data) {
            if (data.success) {
                ta.value = data.result;
                _toast('已转换为简体', 'success');
            }
            else {
                _toast(data.error || '转换失败', 'error');
            }
        });
    };
    // ===== 上下文菜单：校对该句 / 繁简转换 =====
    window.ctxProofEdit = function () {
        if (!_state.currentSentenceCtx)
            return;
        _showEditPop(_state.currentSentenceCtx.sentenceId);
    };
    window.ctxT2sSentence = function () {
        if (!_state.currentSentenceCtx)
            return;
        _state.activeSentenceId = _state.currentSentenceCtx.sentenceId;
        proofT2sSentence();
    };
    // ===== 全文搜索替换弹窗 =====
    window.openReplaceModal = function () {
        document.getElementById('replace-modal').classList.add('show');
        setTimeout(function () { document.getElementById('replace-find').focus(); }, 100);
    };
    window.closeReplaceModal = function (e) {
        if (e && e.target !== e.currentTarget)
            return;
        document.getElementById('replace-modal').classList.remove('show');
    };
    window.executeReplaceAll = function () {
        var findText = document.getElementById('replace-find').value;
        var replaceText = document.getElementById('replace-replace').value;
        if (!findText) {
            _toast('请输入查找内容', 'error');
            return;
        }
        var useRegex = document.getElementById('replace-regex').checked;
        var caseSensitive = document.getElementById('replace-case').checked;
        var currentChapterOnly = document.getElementById('replace-current-chapter').checked;
        var writeMemory = document.getElementById('replace-memory').checked;
        var chapterId = currentChapterOnly ? (_state.activeChapterId || (_state.chapters[0] && _state.chapters[0].id)) : null;
        var infoEl = document.getElementById('replace-info');
        infoEl.textContent = '替换中...';
        fetch('/api/mtxt/proof/replace_all/' + encodeURIComponent(_state.filename), {
            method: 'POST',
            headers: Object.assign({ 'Content-Type': 'application/json' }, _csrfHeaders()),
            body: JSON.stringify({
                find: findText,
                replace: replaceText,
                use_regex: useRegex,
                case_sensitive: caseSensitive,
                chapter_id: chapterId,
                record_memory: writeMemory,
                source_book: _state.meta.title || ''
            })
        }).then(function (r) { return r.json(); }).then(function (data) {
            if (data.success) {
                infoEl.textContent = '已替换 ' + data.count + ' 处';
                _toast('已替换 ' + data.count + ' 处', 'success');
                _state.undoStack.push({ type: 'replace', affected: data.affected, find: findText, replace: replaceText });
                _reloadAllSentences();
                closeReplaceModal();
            }
            else {
                infoEl.textContent = data.error || '替换失败';
                _toast(data.error || '替换失败', 'error');
            }
        }).catch(function (err) {
            infoEl.textContent = '网络错误';
            _toast('网络错误: ' + err.message, 'error');
        });
    };
    // ===== 并排对比弹窗 =====
    window.openCompareModal = function () {
        var modal = document.getElementById('compare-modal');
        var leftEl = document.getElementById('compare-left');
        var rightEl = document.getElementById('compare-right');
        leftEl.innerHTML = '<div style="color:var(--text3);padding:20px;text-align:center">加载中...</div>';
        rightEl.innerHTML = '<div style="color:var(--text3);padding:20px;text-align:center">加载中...</div>';
        modal.classList.add('show');
        var sents = _state.allSentences.length > 0 ? _state.allSentences : _state.sentences;
        var html = '';
        var i = 0;
        sents.forEach(function (s) {
            var orig = s.original_text || s.text;
            var cur = s.text;
            var changed = orig !== cur;
            html += '<div class="mtxt-compare-sent' + (changed ? ' changed' : '') + '">';
            html += '<span class="ord">#' + s.id + '</span>';
            html += '<span class="' + (changed ? 'old' : '') + '">' + _escapeHtml(orig) + '</span>';
            html += '</div>';
            i++;
        });
        leftEl.innerHTML = html;
        html = '';
        sents.forEach(function (s) {
            var orig = s.original_text || s.text;
            var cur = s.text;
            var changed = orig !== cur;
            html += '<div class="mtxt-compare-sent' + (changed ? ' changed' : '') + '">';
            html += '<span class="ord">#' + s.id + '</span>';
            html += '<span class="' + (changed ? 'new' : '') + '">' + _escapeHtml(cur) + '</span>';
            html += '</div>';
        });
        rightEl.innerHTML = html;
    };
    window.closeCompareModal = function (e) {
        if (e && e.target !== e.currentTarget)
            return;
        document.getElementById('compare-modal').classList.remove('show');
    };
    // ===== 校对历史加载与渲染 =====
    function _loadProofHistory() {
        fetch('/api/mtxt/proof/history/' + encodeURIComponent(_state.filename) + '?limit=100')
            .then(function (r) { return r.json(); })
            .then(function (data) {
            if (data.success) {
                _state.proofHistory = data.history || [];
                _renderProofHistory();
            }
            else {
                console.warn('[proof history] 加载失败:', data.error);
            }
        }).catch(function (err) {
            console.error('[proof history] 网络错误:', err);
        });
    }
    // 计算两段文本的差异片段（剥离公共前缀和后缀，只保留中间变化部分）
    function _computeTextDiff(original, replaced) {
        if (!original || !replaced)
            return { o: original || '', r: replaced || '' };
        if (original === replaced)
            return { o: '', r: '' };
        var minLen = Math.min(original.length, replaced.length);
        var prefix = 0;
        while (prefix < minLen && original.charAt(prefix) === replaced.charAt(prefix))
            prefix++;
        var suffix = 0;
        while (suffix < minLen - prefix
            && original.charAt(original.length - 1 - suffix) === replaced.charAt(replaced.length - 1 - suffix)) {
            suffix++;
        }
        return {
            o: original.substring(prefix, original.length - suffix),
            r: replaced.substring(prefix, replaced.length - suffix)
        };
    }
    // 格式化为日期时间：YYYY-MM-DD HH:MM
    function _formatDateTime(ts) {
        if (!ts)
            return '';
        var d = new Date(ts);
        var pad = function (n) { return n < 10 ? '0' + n : n; };
        return d.getFullYear() + '-' + pad(d.getMonth() + 1) + '-' + pad(d.getDate())
            + ' ' + pad(d.getHours()) + ':' + pad(d.getMinutes());
    }
    // 根据 sentence_id 查找所属段落 id
    function _findParagraphIdBySentence(sentenceId) {
        var sents = _state.allSentences.length > 0 ? _state.allSentences : _state.sentences;
        for (var i = 0; i < sents.length; i++) {
            if (sents[i].id === sentenceId)
                return sents[i].paragraph_id || null;
        }
        return null;
    }
    function _renderProofHistory() {
        var el = document.getElementById('proof-history-list');
        var countEl = document.getElementById('history-count');
        if (!el) {
            console.error('[proof history] 容器 proof-history-list 不存在');
            return;
        }
        countEl.textContent = _state.proofHistory.length;
        if (_state.proofHistory.length === 0) {
            el.innerHTML = '<div class="mtxt-empty"><img src="/icons/ic_clock.svg" alt=""><div>暂无校对记录</div></div>';
            return;
        }
        var actionMap = { edit: '编辑', merge: '合并', split: '拆分', t2s: '繁简转换',
            replace: '全文替换', resegment: '重划分',
            ai_apply: 'AI校对', ai_undo: 'AI撤销' };
        var html = '';
        _state.proofHistory.forEach(function (h, idx) {
            // 文本类校对：显示词级 diff
            var isTextEdit = (h.action === 'edit' || h.action === 't2s' || h.action === 'replace' || h.action === 'ai_apply' || h.action === 'ai_undo');
            var paraId = _findParagraphIdBySentence(h.sentence_id);
            var paraLabel = paraId ? ('段落 #' + paraId) : '段落 -';
            var source = h.source || 'manual';
            var isAi = (source === 'ai' || h.action === 'ai_apply' || h.action === 'ai_undo');
            var sourceTag = isAi
                ? '<span class="hist-source-tag hist-source-ai">AI</span>'
                : '<span class="hist-source-tag hist-source-manual">人工</span>';
            html += '<div class="mtxt-history-item" data-sentence-id="' + (h.sentence_id || '') + '" data-history-id="' + (h.id || '') + '" data-action="' + (h.action || '') + '" data-source="' + source + '" onclick="_locateHistorySentence(' + (h.sentence_id || 0) + ')" title="点击定位到文本位置">';
            // 第一行：段落序号 + 来源标记 - 日期时间
            html += '<div class="hist-line">';
            html += '<span class="hist-para">' + _escapeHtml(paraLabel) + sourceTag + '</span>';
            html += '<span class="hist-time">' + _formatDateTime((h.created_at || 0) * 1000) + '</span>';
            html += '</div>';
            // 第二行："原词"修改为"新词"
            if (isTextEdit && h.original && h.replaced) {
                var diff = _computeTextDiff(h.original, h.replaced);
                var oText = diff.o || h.original;
                var rText = diff.r || h.replaced;
                if (oText.length > 50)
                    oText = oText.substring(0, 50) + '...';
                if (rText.length > 50)
                    rText = rText.substring(0, 50) + '...';
                // ai_undo 时方向反转：replaced 是还原后的原文
                var arrow = (h.action === 'ai_undo') ? '还原为' : '修改为';
                html += '<div class="hist-diff">';
                html += '<span class="diff-old">"' + _escapeHtml(oText) + '"</span>';
                html += '<span class="diff-arrow">' + arrow + '</span>';
                html += '<span class="diff-new">"' + _escapeHtml(rText) + '"</span>';
                html += '</div>';
            }
            else {
                var actionText = actionMap[h.action] || h.action;
                html += '<div class="hist-diff"><span class="hist-detail">' + _escapeHtml(actionText) + '</span></div>';
            }
            // AI 校对采用记录：支持撤销
            if (h.action === 'ai_apply' && h.id && h.sentence_id) {
                html += '<div class="hist-actions">';
                html += '<button class="hist-act-btn undo" onclick="event.stopPropagation();_undoAiHistory(' + h.id + ',' + h.sentence_id + ')">撤销</button>';
                html += '</div>';
            }
            html += '</div>';
        });
        el.innerHTML = html;
        el.scrollTop = 0;
    }
    // 点击历史记录定位到对应句子
    window._locateHistorySentence = function (sentenceId) {
        if (!sentenceId)
            return;
        _setActiveSentence(sentenceId);
        var el = document.querySelector('.mtxt-sentence[data-id="' + sentenceId + '"]');
        if (el) {
            el.scrollIntoView({ behavior: 'smooth', block: 'center' });
            // 短暂高亮闪烁
            el.classList.add('highlight');
            setTimeout(function () { el.classList.remove('highlight'); }, 1500);
        }
        // 通知 AI 详情区更新（若 ai_proofread.js 已注册回调）
        if (typeof window._onSentenceActivated === 'function') {
            window._onSentenceActivated(sentenceId);
        }
    };
    // 撤销一条 AI 校对历史
    window._undoAiHistory = function (historyId, sentenceId) {
        if (!historyId)
            return;
        if (!confirm('确认撤销这条 AI 校对？句子文本将还原。'))
            return;
        var filename = _state.filename;
        fetch('/api/mtxt/ai/undo', {
            method: 'POST',
            headers: Object.assign({ 'Content-Type': 'application/json' }, _csrfHeaders()),
            body: JSON.stringify({ filename: filename, history_id: historyId })
        }).then(function (r) { return r.json(); }).then(function (res) {
            if (!res.success) {
                _toast(res.error || '撤销失败', 'error');
                return;
            }
            _toast('已撤销 AI 校对', 'success');
            // 更新本地句子文本
            if (sentenceId && res.data && res.data.restored_text) {
                var sents = _state.allSentences.length > 0 ? _state.allSentences : _state.sentences;
                var target = sents.find(function (s) { return s.id === sentenceId; });
                if (target)
                    target.text = res.data.restored_text;
            }
            _loadProofHistory();
            _renderContent();
            _refreshCurrentStats();
            // 通知 AI 详情区刷新
            if (typeof window._onSentenceActivated === 'function' && sentenceId) {
                window._onSentenceActivated(sentenceId);
            }
        }).catch(function (err) {
            _toast('网络错误: ' + err.message, 'error');
        });
    };
    // ===== 统计信息加载 =====
    function _refreshCurrentStats() {
        var chId = _state.activeChapterId || (_state.chapters[0] && _state.chapters[0].id);
        if (!chId) {
            // 无章节信息时使用全文统计（取第一章）
            _renderProofStats(_state.proofStats);
            return;
        }
        fetch('/api/mtxt/proof/stats/' + encodeURIComponent(_state.filename) + '/' + chId)
            .then(function (r) { return r.json(); })
            .then(function (data) {
            if (data.success) {
                _state.proofStats = data;
                _renderProofStats(data);
            }
        }).catch(function () { });
    }
    function _renderProofStats(stats) {
        document.getElementById('stat-chars').textContent = stats.total_chars || 0;
        document.getElementById('stat-proofread').textContent = stats.proofread_sentences || 0;
        document.getElementById('stat-sentences').textContent = stats.total_sentences || 0;
        document.getElementById('stat-paragraphs').textContent = stats.paragraph_count || 0;
    }
    // ===== 校对记忆命中加载 =====
    function _loadMemoryMatchesForCurrent() {
        var sents = _state.allSentences.length > 0 ? _state.allSentences : _state.sentences;
        if (sents.length === 0)
            return;
        // 批量取文本
        var texts = sents.map(function (s) { return s.text; });
        fetch('/api/mtxt/proof/memory/match', {
            method: 'POST',
            headers: Object.assign({ 'Content-Type': 'application/json' }, _csrfHeaders()),
            body: JSON.stringify({ texts: texts })
        }).then(function (r) { return r.json(); }).then(function (data) {
            if (data.success && data.results) {
                // results 是按 texts 顺序的列表，每个元素是 matches 数组
                var allMatches = [];
                data.results.forEach(function (matches, idx) {
                    if (!matches)
                        return;
                    var sid = sents[idx] ? sents[idx].id : null;
                    matches.forEach(function (m) {
                        allMatches.push({
                            sentence_id: sid,
                            original: m.original,
                            replaced: m.replaced,
                            count: m.count || 1
                        });
                    });
                });
                _state.memMatches = allMatches;
                // 仅重渲染，不重新拉取
                _renderContent();
            }
        }).catch(function () { });
    }
    // ===== 校对记忆命中 hover 浮窗 =====
    function _bindMemoryHitHover() {
        var container = document.getElementById('reader-content');
        container.removeEventListener('mouseover', _memHoverHandler);
        container.removeEventListener('mouseout', _memOutHandler);
        container.addEventListener('mouseover', _memHoverHandler);
        container.addEventListener('mouseout', _memOutHandler);
    }
    function _memHoverHandler(e) {
        var target = e.target;
        if (!target || !target.classList || !target.classList.contains('mtxt-mem-hit'))
            return;
        clearTimeout(_state.memHoverTimer);
        _state.memHoverTimer = setTimeout(function () {
            _showMemPopup(target);
        }, 200);
    }
    function _memOutHandler(e) {
        var target = e.target;
        if (!target || !target.classList || !target.classList.contains('mtxt-mem-hit'))
            return;
        clearTimeout(_state.memHoverTimer);
        // 延迟关闭，便于鼠标移到浮窗上
        setTimeout(function () {
            var pop = document.getElementById('mem-popup');
            if (!pop.matches(':hover'))
                pop.classList.remove('show');
        }, 300);
    }
    function _showMemPopup(target) {
        var pop = document.getElementById('mem-popup');
        var optsEl = document.getElementById('mem-popup-options');
        var original = target.dataset.original;
        var replaced = target.dataset.replaced;
        // 查找所有可能的替换词（同 original 的不同 replaced）
        var candidates = [];
        var seen = {};
        _state.memMatches.forEach(function (m) {
            if (m.original === original && !seen[m.replaced]) {
                candidates.push(m.replaced);
                seen[m.replaced] = 1;
            }
        });
        if (candidates.length === 0)
            candidates = [replaced];
        var html = '';
        candidates.forEach(function (r) {
            html += '<button class="mtxt-mem-opt" onclick="quickReplaceMemHit(\'' + _escapeJs(original) + '\',\'' + _escapeJs(r) + '\')">';
            html += '替换为 <span class="opt-word">' + _escapeHtml(r) + '</span>';
            html += '</button>';
        });
        optsEl.innerHTML = html;
        // 定位浮窗
        var rect = target.getBoundingClientRect();
        pop.style.left = Math.min(rect.left, window.innerWidth - 340) + 'px';
        pop.style.top = (rect.bottom + 4) + 'px';
        pop.classList.add('show');
    }
    function _closeMemPopup() {
        document.getElementById('mem-popup').classList.remove('show');
    }
    function _escapeJs(s) {
        if (s == null)
            return '';
        return String(s).replace(/\\/g, '\\\\').replace(/'/g, "\\'").replace(/"/g, '\\"').replace(/\n/g, '\\n');
    }
    // 点击浮窗中的快速替换按钮
    window.quickReplaceMemHit = function (original, replaced) {
        // 找到当前句子的 id（基于 popup 位置附近的活动句子，简化为：用全局 activeSentenceId）
        // 实际上需要知道是哪个句子的哪个命中，这里简化：对当前 activeSentenceId 做全文替换
        var sid = _state.activeSentenceId;
        if (!sid) {
            // 退化：找页面中第一个 mtxt-mem-hit 的句子
            var hit = document.querySelector('.mtxt-mem-hit');
            if (hit) {
                var sentEl = hit.closest('.mtxt-sentence');
                if (sentEl)
                    sid = parseInt(sentEl.dataset.id, 10);
            }
        }
        if (!sid) {
            _toast('无法定位句子', 'error');
            return;
        }
        var sents = _state.allSentences.length > 0 ? _state.allSentences : _state.sentences;
        var s = sents.find(function (x) { return x.id === sid; });
        if (!s)
            return;
        var newText = s.text.split(original).join(replaced);
        if (newText === s.text) {
            _toast('未找到要替换的内容', 'info');
            return;
        }
        // 调用校对保存接口
        fetch('/api/mtxt/proof/sentence/' + encodeURIComponent(_state.filename) + '/' + sid, {
            method: 'POST',
            headers: Object.assign({ 'Content-Type': 'application/json' }, _csrfHeaders()),
            body: JSON.stringify({ text: newText, record_memory: false, source_book: _state.meta.title || '' })
        }).then(function (r) { return r.json(); }).then(function (data) {
            if (data.success) {
                _toast('已替换', 'success');
                _state.undoStack.push({ type: 'edit', sentence_id: sid, old_text: s.text, new_text: newText });
                if (!s.original_text)
                    s.original_text = s.text;
                s.text = newText;
                s.proofread = 1;
                _renderContent();
                _loadProofHistory();
                _refreshCurrentStats();
                _closeMemPopup();
            }
            else {
                _toast(data.error || '替换失败', 'error');
            }
        });
    };
    // ===== 工具：取/设句子文本 =====
    function _getSentenceText(sid) {
        var sents = _state.allSentences.length > 0 ? _state.allSentences : _state.sentences;
        var s = sents.find(function (x) { return x.id === sid; });
        return s ? s.text : '';
    }
    function _setSentenceText(sid, text) {
        var sents = _state.allSentences.length > 0 ? _state.allSentences : _state.sentences;
        var s = sents.find(function (x) { return x.id === sid; });
        if (s) {
            if (!s.original_text)
                s.original_text = s.text;
            s.text = text;
            s.proofread = 1;
        }
    }
    // ===== 重新加载全文句子（校对操作后刷新） =====
    function _reloadAllSentences() {
        fetch('/api/mtxt/read/' + encodeURIComponent(_state.filename) + '/all_sentences')
            .then(function (r) { return r.json(); })
            .then(function (data) {
            if (data.success) {
                _state.allSentences = data.sentences || [];
                _renderContent();
                _refreshCurrentStats();
                _loadMemoryMatchesForCurrent();
            }
        }).catch(function () { });
    }
    // ===== 注册校对模式快捷键 =====
    function _registerProofKeymaps() {
        if (!window.Keymap)
            return;
        if (window.__proofKeymapsRegistered)
            return; // 仅注册一次
        window.__proofKeymapsRegistered = true;
        // Ctrl+S 保存（实际已自动保存，这里给用户反馈）
        Keymap.register({
            keys: 'ctrl+s',
            handler: function () { proofSave(); },
            description: '保存校对',
            context: 'proof',
            allowInInput: true
        });
        // Ctrl+Z 撤销
        Keymap.register({
            keys: 'ctrl+z',
            handler: function () { proofUndo(); },
            description: '撤销最近改动',
            context: 'proof',
            allowInInput: true
        });
        // Ctrl+D 合并选中段落
        Keymap.register({
            keys: 'ctrl+d',
            handler: function () { mergeSelectedParagraphs(); },
            description: '合并选中段落',
            context: 'proof'
        });
        // Ctrl+Shift+D 拆分段落
        Keymap.register({
            keys: 'ctrl+shift+d',
            handler: function () { splitAtCursor(); },
            description: '在光标处拆分段落',
            context: 'proof'
        });
    }
    // 全局点击关闭浮窗
    document.addEventListener('click', function (e) {
        var pop = document.getElementById('mem-popup');
        if (!pop)
            return;
        if (pop.classList.contains('show') && !pop.contains(e.target) && !e.target.classList.contains('mtxt-mem-hit')) {
            pop.classList.remove('show');
        }
    });
    // ===== 设置当前句子高亮 =====
    function _setActiveSentence(sentenceId) {
        _state.activeSentenceId = sentenceId;
        // 只更新 className，不重渲染
        document.querySelectorAll('.mtxt-sentence.active').forEach(function (el) {
            el.classList.remove('active');
        });
        var el = document.querySelector('.mtxt-sentence[data-id="' + sentenceId + '"]');
        if (el) {
            el.classList.add('active');
            // 滚动到可见
            var rect = el.getBoundingClientRect();
            var container = document.getElementById('reader-content');
            if (rect.top < 80 || rect.bottom > container.clientHeight) {
                el.scrollIntoView({ behavior: 'smooth', block: 'center' });
            }
        }
        // 通知 AI 详情区更新（若 ai_proofread.js 已注册回调）
        if (typeof window._onSentenceActivated === 'function') {
            window._onSentenceActivated(sentenceId);
        }
    }
    // ===== 音频播放 =====
    function _initAudio() {
        var audio = document.getElementById('audio-el');
        audio.addEventListener('timeupdate', function () {
            var ms = audio.currentTime * 1000;
            document.getElementById('current-time').textContent = _formatTime(ms);
            var pct = _state.durationMs > 0 ? (ms / _state.durationMs) * 100 : 0;
            document.getElementById('progress-fill').style.width = Math.min(pct, 100) + '%';
            // 校对模式：到句子结尾自动暂停（仅对单击触发的单句播放生效）
            if (_state.proofMode && _proofPlayEndSec > 0 && audio.currentTime >= _proofPlayEndSec) {
                audio.pause();
                _proofPlayEndSec = 0;
            }
            // 同步当前句子
            var sents = _state.allSentences.length > 0 ? _state.allSentences : _state.sentences;
            var cur = null;
            for (var i = 0; i < sents.length; i++) {
                if (sents[i].start_ms <= ms && sents[i].end_ms >= ms) {
                    cur = sents[i];
                    break;
                }
            }
            if (cur && cur.id !== _state.activeSentenceId) {
                _setActiveSentence(cur.id);
            }
        });
        audio.addEventListener('ended', function () {
            document.getElementById('play-icon').src = '/icons/ic_play.svg';
        });
        audio.addEventListener('play', function () {
            document.getElementById('play-icon').src = '/icons/ic_pause.svg';
        });
        audio.addEventListener('pause', function () {
            document.getElementById('play-icon').src = '/icons/ic_play.svg';
        });
    }
    window.togglePlay = function () {
        var audio = document.getElementById('audio-el');
        if (!audio || !audio.src) {
            _toast('音频未就绪', 'error');
            return;
        }
        if (audio.paused)
            audio.play();
        else
            audio.pause();
    };
    window.seekTo = function (e) {
        var audio = document.getElementById('audio-el');
        var slider = document.getElementById('progress-slider');
        var rect = slider.getBoundingClientRect();
        var pct = (e.clientX - rect.left) / rect.width;
        if (audio && audio.duration) {
            audio.currentTime = audio.duration * Math.max(0, Math.min(1, pct));
        }
    };
    window.seekRel = function (deltaMs) {
        var audio = document.getElementById('audio-el');
        if (audio && audio.duration) {
            audio.currentTime = Math.max(0, Math.min(audio.duration, audio.currentTime + deltaMs / 1000));
        }
    };
    window.setPlaySpeed = function (speed) {
        var audio = document.getElementById('audio-el');
        if (audio)
            audio.playbackRate = parseFloat(speed);
    };
    window.setVolume = function (vol) {
        var audio = document.getElementById('audio-el');
        if (audio)
            audio.volume = vol / 100;
    };
    // ===== 上下分栏拖拽 =====
    function _initResizer() {
        var resizer = document.getElementById('resizer');
        var paneUp = document.getElementById('pane-up');
        var paneDown = document.querySelector('.mtxt-pane-down');
        var body = document.querySelector('.mtxt-reader-body');
        var dragging = false;
        var startY = 0;
        var startUpH = 0;
        resizer.addEventListener('mousedown', function (e) {
            dragging = true;
            startY = e.clientY;
            startUpH = paneUp.offsetHeight;
            resizer.classList.add('dragging');
            document.body.style.userSelect = 'none';
            document.body.style.cursor = 'row-resize';
        });
        // 触摸支持
        resizer.addEventListener('touchstart', function (e) {
            if (e.touches.length !== 1)
                return;
            dragging = true;
            startY = e.touches[0].clientY;
            startUpH = paneUp.offsetHeight;
            resizer.classList.add('dragging');
        }, { passive: true });
        document.addEventListener('mousemove', function (e) {
            if (!dragging)
                return;
            _applyDrag(e.clientY);
        });
        document.addEventListener('touchmove', function (e) {
            if (!dragging || e.touches.length !== 1)
                return;
            _applyDrag(e.touches[0].clientY);
        }, { passive: true });
        function _applyDrag(clientY) {
            var bodyH = body.offsetHeight;
            var delta = clientY - startY;
            var newUpH = Math.max(80, Math.min(bodyH - 80 - 6, startUpH + delta));
            paneUp.style.flex = 'none';
            paneUp.style.height = newUpH + 'px';
            paneDown.style.flex = 'none';
            paneDown.style.height = (bodyH - newUpH - 6) + 'px';
        }
        function _endDrag() {
            if (dragging) {
                dragging = false;
                resizer.classList.remove('dragging');
                document.body.style.userSelect = '';
                document.body.style.cursor = '';
            }
        }
        document.addEventListener('mouseup', _endDrag);
        document.addEventListener('touchend', _endDrag);
    }
    // ===== 笔记侧栏 =====
    window.toggleSidebar = function () {
        document.getElementById('sidebar').classList.toggle('show');
    };
    window.switchNoteTab = function (tab) {
        _state.activeTab = tab;
        document.querySelectorAll('.mtxt-sidebar-tab').forEach(function (el) {
            el.classList.toggle('active', el.dataset.tab === tab);
        });
        _renderNoteList();
    };
    function _refreshBookmarks() {
        fetch('/api/mtxt/read/' + encodeURIComponent(_state.filename) + '/bookmarks')
            .then(function (r) { return r.json(); })
            .then(function (data) { if (data.success) {
            _state.bookmarks = data.bookmarks || [];
            _renderNoteList();
        } });
    }
    function _refreshClips() {
        fetch('/api/mtxt/read/' + encodeURIComponent(_state.filename) + '/clips')
            .then(function (r) { return r.json(); })
            .then(function (data) { if (data.success) {
            _state.clips = data.clips || [];
            _renderNoteList();
        } });
    }
    function _refreshAnnotations() {
        // 批注按句子查询，这里获取所有有批注的句子（简化：获取当前 active 句子）
        if (!_state.activeSentenceId) {
            _state.annotations = [];
            _renderNoteList();
            return;
        }
        fetch('/api/mtxt/read/' + encodeURIComponent(_state.filename) + '/annotations/' + _state.activeSentenceId)
            .then(function (r) { return r.json(); })
            .then(function (data) { if (data.success) {
            _state.annotations = data.annotations || [];
            _renderNoteList();
        } });
    }
    function _renderNoteList() {
        var body = document.getElementById('sidebar-body');
        var tab = _state.activeTab;
        var items = [];
        if (tab === 'bookmarks')
            items = _state.bookmarks;
        else if (tab === 'clips')
            items = _state.clips;
        else
            items = _state.annotations;
        if (items.length === 0) {
            var tip = tab === 'bookmarks' ? '暂无书签，右键句子可添加' :
                tab === 'clips' ? '暂无片段收藏，右键句子可添加' :
                    '暂无批注，右键句子可添加';
            body.innerHTML = '<div class="mtxt-empty"><img src="/icons/ic_bookmark.svg" alt=""><div>' + tip + '</div></div>';
            return;
        }
        var html = '';
        items.forEach(function (item) {
            var timeLabel = _formatTime(item.time_ms || item.start_ms || 0);
            var label = item.label || item.content || item.note || '';
            var delFn = tab === 'bookmarks' ? 'deleteBookmark(' + item.id + ')' :
                tab === 'clips' ? 'deleteClip(' + item.id + ')' :
                    'deleteAnnotation(' + item.id + ')';
            html += '<div class="mtxt-note-item" onclick="seekToMs(' + (item.time_ms || item.start_ms || 0) + ')">';
            html += '<div class="mtxt-note-time">' + timeLabel + '</div>';
            html += '<div class="mtxt-note-label">' + _escapeHtml(label || '(无标签)') + '</div>';
            html += '<div class="mtxt-note-actions">';
            html += '<button onclick="event.stopPropagation();' + delFn + '" class="del">删除</button>';
            html += '</div>';
            html += '</div>';
        });
        body.innerHTML = html;
    }
    window.seekToMs = function (ms) {
        var audio = document.getElementById('audio-el');
        if (audio && audio.duration) {
            audio.currentTime = ms / 1000;
            if (audio.paused)
                audio.play();
        }
        // 关闭侧栏（移动端）
        if (window.innerWidth < 768) {
            document.getElementById('sidebar').classList.remove('show');
        }
    };
    window.deleteBookmark = function (id) {
        fetch('/api/mtxt/read/' + encodeURIComponent(_state.filename) + '/bookmark/' + id, {
            method: 'DELETE',
            headers: _csrfHeaders()
        }).then(function (r) { return r.json(); }).then(function (data) {
            if (data.success) {
                _toast('已删除', 'success');
                _refreshBookmarks();
            }
            else
                _toast(data.error || '删除失败', 'error');
        });
    };
    window.deleteClip = function (id) {
        fetch('/api/mtxt/read/' + encodeURIComponent(_state.filename) + '/clip/' + id, {
            method: 'DELETE',
            headers: _csrfHeaders()
        }).then(function (r) { return r.json(); }).then(function (data) {
            if (data.success) {
                _toast('已删除', 'success');
                _refreshClips();
            }
            else
                _toast(data.error || '删除失败', 'error');
        });
    };
    window.deleteAnnotation = function (id) {
        // 简化：批注暂不支持单独删除（接口未提供），刷新即可
        _toast('批注删除接口待扩展', 'info');
    };
    window.mtxtReaderBack = function () {
        if (history.length > 1)
            history.back();
        else
            location.href = '/settings#tab-mtxt-reader';
    };
    // 打开加工坊
    window.openMtxtWorkshop = function () {
        location.href = '/mtxt/workshop';
    };
    // 打开书库快速切换弹窗
    var _libraryCache = null;
    window.openLibraryQuick = function () {
        var overlay = document.getElementById('library-quick-overlay');
        if (!overlay) {
            // 创建弹窗
            overlay = document.createElement('div');
            overlay.id = 'library-quick-overlay';
            overlay.className = 'mtxt-modal-overlay';
            overlay.innerHTML =
                '<div class="mtxt-modal" style="width:420px;max-height:70vh;display:flex;flex-direction:column">' +
                    '  <div class="mtxt-modal-header" style="display:flex;justify-content:space-between;align-items:center;padding:14px 18px;border-bottom:1px solid var(--border)">' +
                    '    <span style="font-size:15px;font-weight:600"><img src="/icons/ic_book.svg" alt="" class="icon-sm"> 切换书籍</span>' +
                    '    <button class="mtxt-toolbar-btn" onclick="closeLibraryQuick()"><img src="/icons/ic_close.svg" alt=""></button>' +
                    '  </div>' +
                    '  <div id="library-quick-list" style="flex:1;overflow-y:auto;padding:12px"></div>' +
                    '</div>';
            document.body.appendChild(overlay);
            overlay.addEventListener('click', function (e) {
                if (e.target === overlay)
                    closeLibraryQuick();
            });
        }
        overlay.classList.add('show');
        // 加载书库列表
        var listEl = document.getElementById('library-quick-list');
        listEl.innerHTML = '<div style="text-align:center;padding:20px;color:var(--text3)">加载中...</div>';
        if (_libraryCache) {
            _renderLibraryQuick(listEl, _libraryCache);
            return;
        }
        fetch('/api/mtxt/library?page=1&page_size=100')
            .then(function (r) { return r.json(); })
            .then(function (res) {
            if (res.success) {
                _libraryCache = res.data || [];
                _renderLibraryQuick(listEl, _libraryCache);
            }
            else {
                listEl.innerHTML = '<div style="text-align:center;padding:20px;color:var(--text3)">加载失败</div>';
            }
        })
            .catch(function () {
            listEl.innerHTML = '<div style="text-align:center;padding:20px;color:var(--text3)">网络错误</div>';
        });
    };
    function _renderLibraryQuick(listEl, items) {
        if (!items || items.length === 0) {
            listEl.innerHTML = '<div style="text-align:center;padding:20px;color:var(--text3)">暂无书籍</div>';
            return;
        }
        var html = '';
        items.forEach(function (item) {
            var name = item.title || item.filename || item.name || '未知';
            var path = item.filename || item.path || '';
            var isCurrent = _state && _state.filename && _state.filename.indexOf(path) >= 0 || path.indexOf(_state && _state.filename || '') >= 0;
            html += '<div class="library-quick-item" style="padding:10px 14px;border-radius:8px;cursor:pointer;display:flex;align-items:center;gap:10px;' +
                (isCurrent ? 'background:var(--accent);color:#fff' : 'background:var(--bg2)') +
                '" onclick="switchToBook(\'' + path.replace(/'/g, "\\'") + '\')" title="点击打开' + name + '">' +
                '  <img src="/icons/ic_book.svg" alt="" style="width:16px;height:16px;flex-shrink:0">' +
                '  <span style="flex:1;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;font-size:13px">' + name + '</span>' +
                (isCurrent ? '<span style="font-size:11px;opacity:0.8">当前</span>' : '') +
                '</div>';
        });
        listEl.innerHTML = html;
    }
    window.closeLibraryQuick = function () {
        var overlay = document.getElementById('library-quick-overlay');
        if (overlay)
            overlay.classList.remove('show');
    };
    window.switchToBook = function (path) {
        closeLibraryQuick();
        // 跳转到新文件
        var current = _state.filename || '';
        // 提取文件名
        var filename = path.split('/').pop().split('\\').pop();
        if (filename && filename !== current) {
            location.href = '/mtxt/reader?file=' + encodeURIComponent(filename);
        }
    };
    // 启动
    document.addEventListener('DOMContentLoaded', _init);
    // ===== 暴露接口给流式识别模块（stream_sentence.js）=====
    window._reader_getSentenceCtx = function () {
        return _state.currentSentenceCtx ? {
            sentenceId: _state.currentSentenceCtx.sentenceId,
            startMs: _state.currentSentenceCtx.startMs,
            endMs: _state.currentSentenceCtx.endMs,
        } : null;
    };
    window._reader_getState = function () {
        return { meta: _state.meta, filename: _state.filename };
    };
    window._reader_reload = function () {
        _loadAllSentences();
    };
    window._toast = _toast;
    window._csrfHeaders = _csrfHeaders;
    // 暴露给 ai_proofread.js 复用的内部接口
    window._state = _state;
    window._renderContent = _renderContent;
    window._loadProofHistory = _loadProofHistory;
    window._refreshCurrentStats = _refreshCurrentStats;
})();
