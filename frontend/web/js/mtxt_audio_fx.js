/**
 * 有声小说音效系统
 *
 * 职责：
 * 1. 用 Web Audio API 构建音频处理节点链
 * 2. 支持单/双声道输出切换
 * 3. 提供 6 种环绕音效预设（标准/立体宽广/环绕声/影院/演唱会/人声增强）
 * 4. 音量增益控制
 * 5. 设置跨设备同步
 *
 * 节点链：audioEl -> source -> gainNode -> eqFilter -> convolver -> panner -> destination
 * 单声道时用 channelSplitter + channelMerger 将左声道复制到双通道
 *
 * 依赖：mtxt_reader.html 中的 audio-el 元素 + fx-* 系列 DOM
 * 单一职责：仅处理音频效果，不涉及阅读器外观
 */
(function () {
    'use strict';
    var LS_KEY = 'mtxt_audio_fx';
    var DEFAULTS = {
        enabled: false,
        channels: 'stereo',
        preset: 'standard',
        gain: 100,
    };
    // 环绕音效预设参数
    // freq=频率, gain=增益dB, pan=声道相位[-1,1], reverb=混响强度[0,1], reverbDecay=混响衰减秒数
    var PRESETS = {
        standard: { eq: [], pan: 0, reverb: 0, reverbDecay: 0 },
        'stereo-wide': { eq: [], pan: 0, reverb: 0.15, reverbDecay: 0.3 },
        surround: { eq: [], pan: 0, reverb: 0.45, reverbDecay: 1.2 },
        cinema: { eq: [{ type: 'lowshelf', freq: 200, gain: 4 }], pan: 0, reverb: 0.25, reverbDecay: 0.6 },
        concert: { eq: [{ type: 'peaking', freq: 1000, gain: -3 }], pan: 0, reverb: 0.55, reverbDecay: 2.0 },
        vocal: { eq: [{ type: 'highpass', freq: 100, gain: 0 }, { type: 'peaking', freq: 2500, gain: 5 }], pan: 0, reverb: 0.1, reverbDecay: 0.2 },
    };
    var _settings = null;
    var _saveTimer = null;
    // Web Audio 节点
    var _ctx = null;
    var _source = null;
    var _gainNode = null;
    var _eqNodes = [];
    var _convolver = null;
    var _dryGain = null; // 干声（直通）
    var _wetGain = null; // 湿声（混响）
    var _splitter = null;
    var _merger = null;
    var _panner = null;
    var _connected = false; // 音频元素是否已连接到节点链
    function _csrf() {
        if (typeof window._csrfHeaders === 'function')
            return window._csrfHeaders();
        return {};
    }
    // ===== 设置持久化（跨设备同步） =====
    function _loadLocal() {
        try {
            var s = localStorage.getItem(LS_KEY);
            if (s)
                return Object.assign({}, DEFAULTS, JSON.parse(s));
        }
        catch (e) { }
        return Object.assign({}, DEFAULTS);
    }
    function _saveLocal(settings) {
        try {
            localStorage.setItem(LS_KEY, JSON.stringify(settings));
        }
        catch (e) { }
    }
    function _loadRemote() {
        fetch('/api/user/mtxt_audio_fx')
            .then(function (r) { return r.json(); })
            .then(function (res) {
            if (!res.success || !res.settings)
                return;
            _settings = Object.assign({}, DEFAULTS, res.settings);
            _saveLocal(_settings);
            _applyAll(_settings);
            _syncUI(_settings);
        })
            .catch(function () { });
    }
    function _saveRemote(settings) {
        if (_saveTimer)
            clearTimeout(_saveTimer);
        _saveTimer = setTimeout(function () {
            fetch('/api/user/mtxt_audio_fx', {
                method: 'POST',
                headers: Object.assign({ 'Content-Type': 'application/json' }, _csrf()),
                body: JSON.stringify(settings),
            }).catch(function () { });
        }, 600);
    }
    function _update(key, value) {
        if (!_settings)
            return;
        _settings[key] = value;
        _saveLocal(_settings);
        _saveRemote(_settings);
        _applyAll(_settings);
    }
    // ===== Web Audio 节点链构建 =====
    function _ensureContext() {
        if (_ctx)
            return _ctx;
        try {
            var AC = window.AudioContext || window.webkitAudioContext;
            if (!AC)
                return null;
            _ctx = new AC();
        }
        catch (e) {
            return null;
        }
        return _ctx;
    }
    // 连接 audio 元素到节点链（仅连接一次）
    function _connectAudioEl() {
        if (_connected)
            return true;
        var ctx = _ensureContext();
        if (!ctx)
            return false;
        var audioEl = document.getElementById('audio-el');
        if (!audioEl)
            return false;
        try {
            _source = ctx.createMediaElementSource(audioEl);
        }
        catch (e) {
            // 已连接过或其他错误
            return false;
        }
        // 主音量增益
        _gainNode = ctx.createGain();
        // EQ 节点（BiquadFilter 链）
        // 混响：convolver + 干湿声混合
        _convolver = ctx.createConvolver();
        _dryGain = ctx.createGain();
        _wetGain = ctx.createGain();
        // 声道分离/合并（单声道用）
        _splitter = ctx.createChannelSplitter(2);
        _merger = ctx.createChannelMerger(2);
        // 立体声相位
        _panner = ctx.createStereoPanner ? ctx.createStereoPanner() : null;
        // 默认连接：source -> gain -> [eq链] -> dry/wet 分支
        // dry 直通 -> panner -> destination
        // wet 经 convolver -> panner -> destination
        _source.connect(_gainNode);
        _gainNode.connect(_dryGain);
        _gainNode.connect(_convolver);
        _convolver.connect(_wetGain);
        if (_panner) {
            _dryGain.connect(_panner);
            _wetGain.connect(_panner);
            _panner.connect(ctx.destination);
        }
        else {
            _dryGain.connect(ctx.destination);
            _wetGain.connect(ctx.destination);
        }
        _connected = true;
        return true;
    }
    // 生成混响 impulse response（脉冲响应）
    function _createImpulseResponse(ctx, decay, duration) {
        var sampleRate = ctx.sampleRate;
        var length = Math.max(1, Math.floor(sampleRate * duration));
        var impulse = ctx.createBuffer(2, length, sampleRate);
        for (var ch = 0; ch < 2; ch++) {
            var data = impulse.getChannelData(ch);
            for (var i = 0; i < length; i++) {
                data[i] = (Math.random() * 2 - 1) * Math.pow(1 - i / length, decay * 4);
            }
        }
        return impulse;
    }
    // ===== 应用设置到节点链 =====
    function _applyAll(s) {
        if (!_connected || !_ctx) {
            // 未连接时只标记，等连接后应用
            return;
        }
        // 启用/禁用
        if (!s.enabled) {
            // 禁用时：增益按原始音量，混响全干声，EQ 直通
            if (_gainNode)
                _gainNode.gain.value = 1;
            if (_dryGain)
                _dryGain.gain.value = 1;
            if (_wetGain)
                _wetGain.gain.value = 0;
            _clearEqNodes();
            if (_panner)
                _panner.pan.value = 0;
            _applyChannels('stereo'); // 禁用时恢复立体声
            return;
        }
        // 音量增益（100 = 1.0）
        if (_gainNode)
            _gainNode.gain.value = (s.gain || 100) / 100;
        // 预设参数
        var preset = PRESETS[s.preset] || PRESETS.standard;
        // EQ 节点重建
        _clearEqNodes();
        var lastNode = _gainNode;
        preset.eq.forEach(function (eqCfg) {
            var filter = _ctx.createBiquadFilter();
            filter.type = eqCfg.type;
            filter.frequency.value = eqCfg.freq;
            if (eqCfg.gain !== undefined)
                filter.gain.value = eqCfg.gain;
            lastNode.connect(filter);
            lastNode = filter;
            _eqNodes.push(filter);
        });
        // EQ 链输出到干湿分支
        lastNode.disconnect(_dryGain);
        lastNode.disconnect(_convolver);
        lastNode.connect(_dryGain);
        lastNode.connect(_convolver);
        // 混响
        if (preset.reverb > 0 && _convolver) {
            _convolver.buffer = _createImpulseResponse(_ctx, preset.reverbDecay, preset.reverbDecay);
            _wetGain.gain.value = preset.reverb;
            _dryGain.gain.value = 1 - preset.reverb * 0.5;
        }
        else {
            _wetGain.gain.value = 0;
            _dryGain.gain.value = 1;
        }
        // 立体声相位
        if (_panner && typeof preset.pan === 'number') {
            _panner.pan.value = preset.pan;
        }
        // 声道切换
        _applyChannels(s.channels);
    }
    // 清除 EQ 节点链
    function _clearEqNodes() {
        _eqNodes.forEach(function (n) {
            try {
                n.disconnect();
            }
            catch (e) { }
        });
        _eqNodes = [];
        // 重新连接 gain -> dry/wet
        if (_gainNode && _dryGain && _convolver) {
            try {
                _gainNode.disconnect();
            }
            catch (e) { }
            _gainNode.connect(_dryGain);
            _gainNode.connect(_convolver);
        }
    }
    // 声道切换：mono 将左声道复制到双通道；stereo 保持原始立体声
    function _applyChannels(channels) {
        if (!_connected || !_ctx)
            return;
        // 由于 createMediaElementSource 已接管音频，声道切换通过重建末端连接实现
        // mono: 从 panner/dry+wet 输出取左声道 -> merger 复制到双通道
        // stereo: 直通到 destination
        // 此处简化实现：mono 时用 channelSplitter 取左声道再合并
        if (channels === 'mono') {
            // 断开 panner/dry+wet 到 destination，改经 splitter+merger
            try {
                if (_panner) {
                    _panner.disconnect();
                    _panner.connect(_splitter);
                }
                else {
                    _dryGain.disconnect(_ctx.destination);
                    _wetGain.disconnect(_ctx.destination);
                    _dryGain.connect(_splitter);
                    _wetGain.connect(_splitter);
                }
                _splitter.disconnect();
                _splitter.connect(_merger, 0, 0); // 左 -> 左
                _splitter.connect(_merger, 0, 1); // 左 -> 右
                _merger.disconnect();
                _merger.connect(_ctx.destination);
            }
            catch (e) { }
        }
        else {
            // stereo：恢复 panner/dry+wet 直接到 destination
            try {
                if (_panner) {
                    _panner.disconnect();
                    _panner.connect(_ctx.destination);
                }
                else {
                    _dryGain.disconnect(_splitter);
                    _wetGain.disconnect(_splitter);
                    _dryGain.connect(_ctx.destination);
                    _wetGain.connect(_ctx.destination);
                }
                _splitter.disconnect();
                _merger.disconnect();
            }
            catch (e) { }
        }
    }
    // ===== 首次播放时连接节点链 =====
    function _onFirstPlay() {
        if (_connected)
            return;
        var audioEl = document.getElementById('audio-el');
        if (!audioEl)
            return;
        if (_connectAudioEl()) {
            // resume context（浏览器自动暂停策略）
            if (_ctx && _ctx.state === 'suspended') {
                _ctx.resume().catch(function () { });
            }
            _applyAll(_settings);
        }
    }
    // ===== UI 同步 =====
    function _syncUI(s) {
        var enabledToggle = document.getElementById('fx-enabled-toggle');
        if (enabledToggle)
            enabledToggle.classList.toggle('on', s.enabled);
        var chBtns = document.querySelectorAll('#fx-channel-group .mtxt-channel-btn');
        chBtns.forEach(function (btn) {
            btn.classList.toggle('active', btn.dataset.channels === s.channels);
        });
        var presetBtns = document.querySelectorAll('#fx-preset-group .mtxt-fx-preset-btn');
        presetBtns.forEach(function (btn) {
            btn.classList.toggle('active', btn.dataset.preset === s.preset);
        });
        var gainEl = document.getElementById('fx-gain');
        var gainVal = document.getElementById('fx-gain-val');
        if (gainEl)
            gainEl.value = s.gain;
        if (gainVal)
            gainVal.textContent = s.gain + '%';
    }
    // ===== 事件绑定 =====
    function _bindEvents() {
        // 启用开关
        var enabledToggle = document.getElementById('fx-enabled-toggle');
        if (enabledToggle) {
            enabledToggle.addEventListener('click', function () {
                var newVal = !enabledToggle.classList.contains('on');
                enabledToggle.classList.toggle('on', newVal);
                _update('enabled', newVal);
                // 首次启用时触发连接
                if (newVal) {
                    _onFirstPlay();
                    if (_ctx && _ctx.state === 'suspended')
                        _ctx.resume().catch(function () { });
                }
            });
        }
        // 声道切换
        var chBtns = document.querySelectorAll('#fx-channel-group .mtxt-channel-btn');
        chBtns.forEach(function (btn) {
            btn.addEventListener('click', function () {
                chBtns.forEach(function (b) { b.classList.remove('active'); });
                btn.classList.add('active');
                _update('channels', btn.dataset.channels);
            });
        });
        // 预设切换
        var presetBtns = document.querySelectorAll('#fx-preset-group .mtxt-fx-preset-btn');
        presetBtns.forEach(function (btn) {
            btn.addEventListener('click', function () {
                presetBtns.forEach(function (b) { b.classList.remove('active'); });
                btn.classList.add('active');
                _update('preset', btn.dataset.preset);
                // 切换预设时确保已连接
                if (_settings.enabled)
                    _onFirstPlay();
            });
        });
        // 音量增益
        var gainEl = document.getElementById('fx-gain');
        var gainVal = document.getElementById('fx-gain-val');
        if (gainEl) {
            gainEl.addEventListener('input', function () {
                var v = parseInt(gainEl.value, 10);
                if (gainVal)
                    gainVal.textContent = v + '%';
                _update('gain', v);
            });
        }
        // 监听 audio 元素首次播放，连接节点链
        var audioEl = document.getElementById('audio-el');
        if (audioEl) {
            audioEl.addEventListener('play', _onFirstPlay, { once: false });
        }
    }
    // ===== 面板显示/隐藏 =====
    function _showPanel() {
        var sheet = document.getElementById('audio-fx-sheet');
        var mask = document.getElementById('audio-fx-mask');
        if (sheet)
            sheet.classList.add('show');
        if (mask)
            mask.classList.add('show');
        if (_settings)
            _syncUI(_settings);
    }
    function _hidePanel() {
        var sheet = document.getElementById('audio-fx-sheet');
        var mask = document.getElementById('audio-fx-mask');
        if (sheet)
            sheet.classList.remove('show');
        if (mask)
            mask.classList.remove('show');
    }
    // ===== 初始化 =====
    function _init() {
        _settings = _loadLocal();
        _bindEvents();
        // 异步从服务端同步
        _loadRemote();
    }
    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', _init);
    }
    else {
        _init();
    }
    window.MtxtAudioFx = {
        togglePanel: function () {
            var sheet = document.getElementById('audio-fx-sheet');
            if (sheet && sheet.classList.contains('show'))
                _hidePanel();
            else
                _showPanel();
        },
        showPanel: _showPanel,
        hidePanel: _hidePanel,
        getSettings: function () { return _settings; },
    };
})();
