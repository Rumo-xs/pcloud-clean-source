/**
 * filter/subtitle.js - 滤镜模式下的字幕覆盖层
 * 职责：滤镜启用时，把视频的原生字幕轨道渲染到 WebGL 画布之上的 DOM 层。
 * 加载顺序：由 filter.js 的 MODULES 决定（在 runtime 之后）。
 *
 * 为什么需要：
 * 滤镜开启时画面由 WebGL 画布呈现，video 元素被 clip-path 完全裁剪。
 * 原生字幕（::cue）属于 video 自身的渲染输出，会随 video 一起被裁掉、或落在
 * 画布（z-index:1）之下 → 表现为"一开滤镜字幕就没了/被盖住"。
 * 本层独立于 video 与画布，z-index 高于画布，故滤镜下字幕照常可见。
 */
'use strict';

(function () {
    var SUB_STYLE_KEY = 'xg_subtitle_style';
    var LAYER_CLASS = 'xg-custom-subtitles';
    var POLL_MS = 200;

    var _layer = null;        // { el, videoEl, container, owned }
    var _timer = null;
    var _cues = [];
    var _lastTime = -1;
    var _onResize = null;
    var _rescanTick = 0;

    function _escape(s) {
        return String(s == null ? '' : s)
            .replace(/&/g, '&amp;').replace(/</g, '&lt;')
            .replace(/>/g, '&gt;').replace(/"/g, '&quot;');
    }

    function _loadStyle() {
        try {
            var raw = localStorage.getItem(SUB_STYLE_KEY);
            if (raw) return JSON.parse(raw) || {};
        } catch (e) {}
        return {};
    }

    /** 字幕位置：0=顶部 … 100=底部；50 居中用 translateY(-50%)。 */
    function _applyStyleTo(el) {
        var st = _loadStyle();
        var size = parseInt(st.size, 10) || 18;
        var pos = parseInt(st.position, 10);
        if (isNaN(pos)) pos = 92;
        var bg = parseInt(st.bg, 10);
        if (isNaN(bg)) bg = 50;
        var stroke = st.stroke || 'none';
        var strokeParts = String(stroke).split(' ');
        var strokeW = strokeParts[0] || '0';
        var strokeColor = strokeParts[1] || 'black';

        el.style.top = pos + '%';
        el.style.bottom = 'auto';
        el.style.transform = (pos === 50) ? 'translateY(-50%)' : 'none';
        el.style.fontSize = size + 'px';
        el.style.fontFamily = st.font || 'inherit';
        el.style.color = st.color || '#ffffff';
        el.style.background = 'rgba(0,0,0,' + (bg / 100) + ')';
        el.style.textShadow = (stroke === 'none')
            ? 'none'
            : '0 0 2px ' + strokeColor + ', 0 0 2px ' + strokeColor;
        el.style.webkitTextStroke = (stroke === 'none') ? '' : (strokeW + ' ' + strokeColor);
    }

    function _currentCue(video) {
        if (!_cues.length) return null;
        var now = video.currentTime;
        for (var i = 0; i < _cues.length; i++) {
            var c = _cues[i];
            if (c.startTime <= now && now <= c.endTime) return c;
            if (c.startTime > now) break;
        }
        return null;
    }

    function _render() {
        if (!_layer) return;
        var v = _layer.videoEl;
        var el = _layer.el;
        if (!v || !v.isConnected || !el) return;
        try {
            // 字幕轨可能晚于滤镜加载/中途切换：空轨每轮重试；已有轨每 ~5s 复核一次
            _rescanTick++;
            if (!_cues.length || _rescanTick % 25 === 0) {
                _collectCues(v);
            }
            if (Math.abs(v.currentTime - _lastTime) < 0.05) return;
            _lastTime = v.currentTime;
            var cue = _currentCue(v);
            if (cue) {
                el.innerHTML = _escape(cue.text).replace(/\n/g, '<br>');
                el.style.opacity = '1';
            } else {
                el.innerHTML = '';
                el.style.opacity = '0';
            }
        } catch (e) {}
    }

    function _collectCues(video) {
        _cues = [];
        try {
            // 取最后一个处于 showing/hidden 的字幕轨（自定义 track 追加在末尾）
            var tracks = video.textTracks || [];
            for (var i = tracks.length - 1; i >= 0; i--) {
                var tt = tracks[i];
                if (!tt || tt.kind !== 'subtitles') continue;
                var cues = tt.cues;
                if (cues && cues.length) {
                    _cues = Array.prototype.slice.call(cues);
                    return true;
                }
            }
        } catch (e) { _cues = []; }
        return false;
    }

    var FilterSubtitle = {
        /** 在画布之上挂载字幕层。已有播放器自建层时复用，避免重复字幕。 */
        attach: function (videoEl) {
            if (!videoEl) return;
            if (_layer && _layer.videoEl === videoEl) return;
            this.detach();

            var container = (videoEl.closest && videoEl.closest('.xgplayer, .video-js'))
                || videoEl.parentElement;
            if (!container) return;

            var owned = true;
            var el = container.querySelector('.' + LAYER_CLASS);
            if (el) {
                owned = false;  // 播放器已自建（如 PC 端 xg.js 的自定义层），不重复创建
            } else {
                el = document.createElement('div');
                el.className = LAYER_CLASS;
                el.style.cssText = 'position:absolute;left:0;right:0;z-index:9999;' +
                    'pointer-events:none;text-align:center;transition:opacity 0.15s;opacity:0;' +
                    'padding:0 8%;line-height:1.4;word-break:break-word;text-wrap:balance;';
                _applyStyleTo(el);
                container.appendChild(el);
            }
            _layer = { el: el, videoEl: videoEl, container: container, owned: owned };
            if (!owned) return;   // 非自建层由播放器自行驱动渲染，交给它

            if (!_collectCues(videoEl)) {
                setTimeout(function () {
                    if (!_layer) return;
                    _collectCues(_layer.videoEl);
                }, 800);
            }
            _lastTime = -1;
            _timer = setInterval(_render, POLL_MS);
            _render();

            _onResize = function () { if (_layer) _applyStyleTo(_layer.el); };
            window.addEventListener('resize', _onResize);
        },

        /** 移除字幕层（仅移除本模块自建的）。 */
        detach: function () {
            if (_timer) { clearInterval(_timer); _timer = null; }
            if (_onResize) { window.removeEventListener('resize', _onResize); _onResize = null; }
            _cues = [];
            _lastTime = -1;
            if (!_layer) return;
            if (_layer.owned && _layer.el && _layer.el.parentNode) {
                _layer.el.parentNode.removeChild(_layer.el);
            }
            _layer = null;
        },

        /** 字幕样式/容器变化后刷新（外部可调用）。 */
        refresh: function () {
            if (_layer && _layer.owned) _applyStyleTo(_layer.el);
        }
    };

    window.FilterSubtitle = FilterSubtitle;
})();
