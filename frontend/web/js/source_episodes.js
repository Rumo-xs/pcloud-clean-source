/**
 * source_episodes.js — 外部影视源播放页的「选集栏」组件（PC / 手机共用）
 *
 * 版本：20260918-source-1
 *
 * 数据来源：`GET /api/source/detail?u=src://<plugin>/<item>` 返回的
 *           `detail.seasons[].episodes[]`（每项 {vid, index, title, duration_sec}）。
 * 行为：在模板指定的容器里渲染「横向滚动的选集条」；手机端容器高约 300px，且可点
 *       栏右下角的「展开」按钮弹出一个「纵向滚动」的选集弹窗（多季时带季切换）。
 *
 * 切换走回调：点击某一集 → 调 `opts.onSelect(vid, episode, title)`，由模板负责改
 * `currentVideoPath` 并重跑取流 / 重播，本组件只管 UI 与高亮。
 *
 * 与宿主的关系：宿主播放页没有选集栏（本地媒体是单文件），这是外部源特有的导航需求。
 */
(function (window) {
    'use strict';

    var API = '/api/source';

    function parseRef(ref) {
        var s = String(ref || '');
        if (s.indexOf('src://') === 0) s = s.slice(6);
        var vid = '';
        var hash = s.indexOf('#');
        if (hash >= 0) { vid = s.slice(hash + 1); s = s.slice(0, hash); }
        var slash = s.indexOf('/');
        if (slash < 0) return { pluginId: '', itemId: s, vid: vid };
        return { pluginId: s.slice(0, slash), itemId: s.slice(slash + 1), vid: vid };
    }

    function apiGet(path) {
        return fetch(path, { method: 'GET', credentials: 'same-origin' })
            .then(function (r) {
                // 与 video_source.js 的 loadJSON 同款健壮度：先判 r.ok，再容错 json 解析。
                // 否则 502/504 返回的非 JSON 错误页会让 r.json() 抛错，被静默 catch 吞掉 → 空白选集。
                if (!r.ok) {
                    return r.json().catch(function () { return {}; }).then(function (d) {
                        throw new Error((d && d.error) || ('HTTP ' + r.status));
                    });
                }
                return r.json().catch(function () { return {}; });
            });
    }

    function esc(s) {
        return String(s == null ? '' : s).replace(/[&<>"]/g, function (c) {
            return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c];
        });
    }

    /** 扁平化所有季节的所有集，并标注每集的 seasonIndex */
    function flatten(seasons) {
        var list = [];
        (seasons || []).forEach(function (sn, si) {
            (sn.episodes || []).forEach(function (ep) {
                list.push({
                    vid: ep.vid, index: ep.index, title: ep.title || '',
                    duration: ep.duration_sec || 0, seasonIndex: si,
                    seasonName: sn.name || ('第 ' + (si + 1) + ' 季')
                });
            });
        });
        return list;
    }

    function fmtDur(sec) {
        if (!sec || sec <= 0) return '';
        var m = Math.floor(sec / 60), s = sec % 60;
        if (m >= 60) {
            var h = Math.floor(m / 60);
            return h + ':' + ('0' + (m % 60)).slice(-2) + ':' + ('0' + s).slice(-2);
        }
        return m + ':' + ('0' + s).slice(-2);
    }

    function EpisodeBar() {
        this.ref = '';
        this.onSelect = function () {};
        this.seasons = [];
        this.all = [];
        this.activeVid = '';
        this.activeSeason = 0;
        this.barEl = null;
        this.popupEl = null;
        this.openBtn = null;
        this.isMobile = false;
    }

    EpisodeBar.prototype.mount = function (opts) {
        this.ref = opts.ref || '';
        this.onSelect = opts.onSelect || function () {};
        this.barEl = opts.barEl || null;
        this.popupEl = opts.popupEl || null;
        this.openBtn = opts.openBtn || null;
        this.isMobile = !!opts.mobile;
        var self = this;
        var parts = parseRef(this.ref);
        this.activeVid = parts.vid;
        if (!parts.pluginId || !parts.itemId) {
            // ref 为空 / 不可解析：不白发请求，直接给可读错误（后端只会回“缺少寻址参数”）
            this.renderError('播放地址缺失，无法加载选集');
            return;
        }
        if (this.openBtn) {
            this.openBtn.addEventListener('click', function () { self.openPopup(); });
        }
        if (this.popupEl) {
            this.popupEl.addEventListener('click', function (e) {
                if (e.target === self.popupEl) self.closePopup();
            });
        }
        apiGet(API + '/detail?u=' + encodeURIComponent(
            'src://' + parts.pluginId + '/' + parts.itemId))
            .then(function (d) {
                if (!d || d.success === false || !d.detail) {
                    // 取数失败（缺参数 / 源不可用 / 鉴权）必须显式报错，不能静默留空
                    self.renderError((d && d.error) || '详情为空');
                    return;
                }
                var det = d.detail;
                self.seasons = (det && det.seasons) || [];
                self.all = flatten(self.seasons);
                if (self.all.length === 0) {
                    // 单集 / 无选集：隐藏整条选集栏与弹窗，避免空“选集”框
                    var wrap = self.barEl && self.barEl.closest('.src-ep-wrap');
                    if (wrap) wrap.style.display = 'none';
                    if (self.popupEl) self.popupEl.style.display = 'none';
                    return;
                }
                self.all.forEach(function (ep) {
                    if (ep.vid === self.activeVid) self.activeSeason = ep.seasonIndex;
                });
                self.renderBar();
                self.renderPopup();
            })
            .catch(function (err) {
                console.warn('[SourceEpisodes] 选集加载失败：', err && err.message);
                self.renderError((err && err.message) || '加载失败');
            });
    };

    EpisodeBar.prototype.seasonTabsHtml = function () {
        if (this.seasons.length <= 1) return '';
        var self = this;
        var html = '';
        this.seasons.forEach(function (sn, i) {
            html += '<button type="button" class="src-ep-season-tab' +
                (i === self.activeSeason ? ' active' : '') +
                '" data-season="' + i + '">' +
                esc(sn.name || ('第 ' + (i + 1) + ' 季')) + '</button>';
        });
        return html;
    };

    EpisodeBar.prototype.currentSeasonEps = function () {
        var sn = this.seasons[this.activeSeason] || { episodes: [], name: '' };
        var si = this.activeSeason;
        var sname = sn.name || ('第 ' + (si + 1) + ' 季');
        return (sn.episodes || []).map(function (ep) {
            return {
                vid: ep.vid, index: ep.index, title: ep.title || '',
                duration: ep.duration_sec || 0, seasonIndex: si, seasonName: sname
            };
        });
    };

    EpisodeBar.prototype.chipHtml = function (ep) {
        return '<button type="button" class="src-ep-chip' +
            (ep.vid === this.activeVid ? ' active' : '') +
            '" data-vid="' + esc(ep.vid) + '" data-title="' + esc(ep.title) + '">' +
            '<span class="src-ep-chip-idx">' + esc(ep.index) + '</span>' +
            (ep.title ? '<span class="src-ep-chip-name">' + esc(ep.title) + '</span>' : '') +
            '</button>';
    };

    EpisodeBar.prototype.renderBar = function () {
        if (!this.barEl) return;
        var self = this;
        var html = '<div class="src-ep-head"><span class="src-ep-title">选集</span>' +
            this.seasonTabsHtml() + '</div>';
        html += '<div class="src-ep-strip">';
        this.currentSeasonEps().forEach(function (ep) { html += self.chipHtml(ep); });
        html += '</div>';
        this.barEl.innerHTML = html;
        this.wireStrip(this.barEl);
        this.syncActive();
    };

    EpisodeBar.prototype.renderPopup = function () {
        if (!this.popupEl) return;
        var self = this;
        var html = '<div class="src-ep-popup"><div class="src-ep-popup-head">' +
            '<span>选集</span><button class="src-ep-close" type="button" aria-label="关闭">×</button></div>' +
            '<div class="src-ep-seasons">' + this.seasonTabsHtml() + '</div>' +
            '<div class="src-ep-list">';
        this.currentSeasonEps().forEach(function (ep) {
            html += '<button type="button" class="src-ep-row' +
                (ep.vid === self.activeVid ? ' active' : '') +
                '" data-vid="' + esc(ep.vid) + '" data-title="' + esc(ep.title) + '">' +
                '<span class="src-ep-row-idx">' + esc(ep.index) + '</span>' +
                '<span class="src-ep-row-name">' + esc(ep.title || ('第 ' + ep.index + ' 集')) + '</span>' +
                (ep.duration ? '<span class="src-ep-row-dur">' + fmtDur(ep.duration) + '</span>' : '') +
                '</button>';
        });
        html += '</div></div>';
        this.popupEl.innerHTML = html;
        var closeBtn = this.popupEl.querySelector('.src-ep-close');
        if (closeBtn) closeBtn.addEventListener('click', function () { self.closePopup(); });
        this.wireStrip(this.popupEl);
        this.syncActive();
    };

    /** 取数失败时的兜底渲染：给出可读错误 + 重试按钮，绝不留空白框 */
    EpisodeBar.prototype.renderError = function (msg) {
        if (!this.barEl) return;
        var self = this;
        var wrap = this.barEl.closest('.src-ep-wrap');
        if (wrap) wrap.style.display = '';
        this.barEl.innerHTML = '<div class="src-ep-head"><span class="src-ep-title">选集</span></div>' +
            '<div class="src-ep-error">选集加载失败：' + esc(msg) +
            ' <button type="button" class="src-ep-retry">重试</button></div>';
        var btn = this.barEl.querySelector('.src-ep-retry');
        if (btn) btn.addEventListener('click', function () {
            self.mount({
                ref: self.ref, barEl: self.barEl, popupEl: self.popupEl,
                openBtn: self.openBtn, mobile: self.isMobile, onSelect: self.onSelect
            });
        });
    };

    /** 给 bar / popup 里的元素挂点击：季 tab 切季，集 chip/row 触发选择 */
    EpisodeBar.prototype.wireStrip = function (root) {
        var self = this;
        root.querySelectorAll('.src-ep-season-tab').forEach(function (tab) {
            tab.addEventListener('click', function () {
                self.activeSeason = parseInt(tab.getAttribute('data-season'), 10) || 0;
                self.renderBar();
                self.renderPopup();
            });
        });
        root.querySelectorAll('.src-ep-chip, .src-ep-row').forEach(function (chip) {
            chip.addEventListener('click', function () {
                self.select(chip.getAttribute('data-vid'), chip.getAttribute('data-title') || '');
            });
        });
    };

    EpisodeBar.prototype.select = function (vid, title) {
        if (!vid || vid === this.activeVid) { this.closePopup(); return; }
        var self = this;
        this.activeVid = vid;
        this.all.forEach(function (ep) {
            if (ep.vid === vid) self.activeSeason = ep.seasonIndex;
        });
        this.syncActive();
        this.closePopup();
        this.onSelect(vid, title);
    };

    EpisodeBar.prototype.syncActive = function () {
        var vid = this.activeVid, season = this.activeSeason;
        [this.barEl, this.popupEl].forEach(function (root) {
            if (!root) return;
            root.querySelectorAll('.src-ep-chip, .src-ep-row').forEach(function (el) {
                el.classList.toggle('active', el.getAttribute('data-vid') === vid);
            });
            root.querySelectorAll('.src-ep-season-tab').forEach(function (tab) {
                tab.classList.toggle('active',
                    parseInt(tab.getAttribute('data-season'), 10) === season);
            });
        });
    };

    EpisodeBar.prototype.openPopup = function () {
        if (this.popupEl) { this.popupEl.style.display = 'flex'; this.renderPopup(); }
    };
    EpisodeBar.prototype.closePopup = function () {
        if (this.popupEl) this.popupEl.style.display = 'none';
    };

    window.SourceEpisodes = {
        create: function () { return new EpisodeBar(); },
        parseRef: parseRef
    };
})(window);
