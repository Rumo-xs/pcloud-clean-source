/* player_pc/superres.js - PC 播放器超分推流弹窗控制
 *
 * 单一职责：
 *  - 打开/关闭超分弹窗
 *  - 拉取已安装模型列表填入下拉
 *  - 拉取运行状态并刷新 UI（点状态灯 / 启停按钮 / 手机页按钮）
 *  - 以「当前播放视频」为源启动 / 停止超分推流
 *  - 打开手机接收页（WebRTC）
 *
 * 与后端约定：/api/superres/* （见 backend/api/superres/routes.py）
 */
(function () {
    'use strict';
    var _timer = null;
    function el(id) { return document.getElementById(id); }
    function toggleSuperResMenu() {
        var m = el('superres-menu-modal');
        if (!m)
            return;
        if (m.style.display === 'none' || !m.style.display) {
            m.style.display = 'flex';
            refreshSuperRes();
            if (_timer)
                clearInterval(_timer);
            _timer = setInterval(refreshSuperRes, 2000);
        }
        else {
            closeSuperResMenu();
        }
    }
    function closeSuperResMenu() {
        var m = el('superres-menu-modal');
        if (m)
            m.style.display = 'none';
        if (_timer) {
            clearInterval(_timer);
            _timer = null;
        }
    }
    function setMsg(t) { var e = el('superres-msg'); if (e)
        e.textContent = t || ''; }
    // 解析当前视频源：按优先级 5 路兜底，避免被 let 不进 window 坑掉
    //   1) window.currentVideoPath（若有其它脚本挂到 window）
    //   2) XgHelper.getCurrentVideoPath() (xgplayer 版本真实来源)
    //   3) XgHelper.getCurrentVideoName() 退化为 basename（其它模板可能只存了名字）
    //   4) URL ?video=/?path=/?v= 三种参数键
    //   5) URL pathname 路径段（极少见，但兜底）
    function resolveVideoSource() {
        var src = (window.currentVideoPath || '').trim();
        if (src)
            return src;
        try {
            if (window.XgHelper && XgHelper.getCurrentVideoPath) {
                var p = (XgHelper.getCurrentVideoPath() || '').trim();
                if (p)
                    return p;
            }
        }
        catch (e) { }
        try {
            if (window.XgHelper && XgHelper.getCurrentVideoName) {
                var n = (XgHelper.getCurrentVideoName() || '').trim();
                if (n)
                    return n;
            }
        }
        catch (e) { }
        try {
            var u = new URLSearchParams(location.search);
            src = (u.get('video') || u.get('path') || u.get('v') || '').trim();
            if (src)
                return src;
        }
        catch (e) { }
        try {
            var seg = (location.pathname || '').split('/').filter(Boolean);
            if (seg.length)
                return seg[seg.length - 1];
        }
        catch (e) { }
        return '';
    }
    function basename(p) {
        if (!p)
            return '';
        try {
            return decodeURIComponent(String(p).split('?')[0].split('#')[0].split('/').pop() || p);
        }
        catch (e) {
            return String(p);
        }
    }
    function refreshSuperRes() {
        fetch('/api/superres/models').then(function (r) { return r.json(); })
            .then(function (d) {
            if (d.success)
                fillModels(d.models, d.download);
        }).catch(function () { });
        fetch('/api/superres/status').then(function (r) { return r.json(); })
            .then(function (d) { if (d.success)
            applyStatus(d); })
            .catch(function () { });
        // 实时刷新「当前视频」指示，让用户看到抓到的源
        refreshSourceIndicator();
    }
    function refreshSourceIndicator() {
        var nameEl = el('superres-source-name');
        if (!nameEl)
            return;
        var src = resolveVideoSource();
        if (src) {
            nameEl.textContent = basename(src);
            nameEl.style.color = 'var(--text2)';
        }
        else {
            nameEl.textContent = '未打开视频';
            nameEl.style.color = 'var(--text3)';
        }
    }
    function fillModels(models, dl) {
        var sel = el('superres-model');
        if (!sel)
            return;
        var prev = sel.value;
        sel.innerHTML = '';
        var installed = models.filter(function (m) { return m.installed; });
        if (installed.length === 0) {
            var opt = document.createElement('option');
            opt.value = '';
            opt.textContent = '（无已安装模型，去设置下载）';
            sel.appendChild(opt);
        }
        else {
            installed.forEach(function (m) {
                var o = document.createElement('option');
                o.value = m.id;
                o.textContent = m.name + ' (x' + (m.scale || '?') + ')';
                sel.appendChild(o);
            });
        }
        if (prev)
            sel.value = prev;
        if (dl && dl.running)
            setMsg('模型下载中: ' + (dl.model_id || '') + ' ' + (dl.progress || ''));
    }
    function applyStatus(d) {
        var dot = el('superres-dot'), txt = el('superres-status-text');
        var startBtn = el('superres-start-btn'), stopBtn = el('superres-stop-btn');
        var phoneBtn = el('superres-phone-btn');
        if (!txt)
            return;
        if (d.running) {
            if (dot)
                dot.style.background = 'var(--accent)';
            txt.textContent = '运行中 · 端口 ' + (d.port || '?') +
                (d.uptime ? ' · ' + d.uptime + 's' : '');
            if (startBtn)
                startBtn.disabled = true;
            if (stopBtn)
                stopBtn.disabled = false;
            if (phoneBtn) {
                phoneBtn.disabled = false;
                phoneBtn._port = d.port;
            }
        }
        else {
            if (dot)
                dot.style.background = 'var(--text3)';
            txt.textContent = '未运行';
            if (startBtn)
                startBtn.disabled = false;
            if (stopBtn)
                stopBtn.disabled = true;
            if (phoneBtn)
                phoneBtn.disabled = true;
        }
        var st = d.stats || {};
        if (st.processed != null)
            setMsg('已处理 ' + st.processed + ' 帧' + (st.fps ? ' · ' + st.fps + ' fps' : ''));
    }
    function startSuperRes() {
        var sel = el('superres-model');
        var modelId = sel ? sel.value : '';
        if (!modelId) {
            setMsg('请先在设置中安装超分模型');
            return;
        }
        // 优先使用手动粘的路径，其次自动解析
        var manualEl = el('superres-manual-src');
        var src = (manualEl && manualEl.value ? manualEl.value.trim() : '') || resolveVideoSource();
        if (!src) {
            var diag = '当前 URL: ' + (location.search || '<空>');
            setMsg('未获取到当前视频源：请在弹窗下方手动粘贴视频路径（' + diag + '）');
            return;
        }
        setMsg('正在启动... (源：' + basename(src) + ')');
        fetch('/api/superres/start', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ source: src, model_id: modelId })
        }).then(function (r) { return r.json(); }).then(function (d) {
            if (d.success) {
                setMsg('已启动 (源：' + basename(src) + ')，端口 ' + d.port);
                refreshSuperRes();
            }
            else
                setMsg('启动失败: ' + (d.error || '未知'));
        }).catch(function (e) { setMsg('请求失败: ' + e); });
    }
    function stopSuperRes() {
        setMsg('正在停止...');
        fetch('/api/superres/stop', { method: 'POST' }).then(function (r) {
            return r.json();
        }).then(function (d) {
            setMsg(d.success ? '已停止' : ('停止失败: ' + (d.error || '')));
            refreshSuperRes();
        }).catch(function (e) { setMsg('请求失败: ' + e); });
    }
    function openSuperResPhone() {
        var port = (el('superres-phone-btn') || {})._port;
        if (!port)
            return;
        var url = location.protocol + '//' + location.hostname + ':' + port + '/';
        window.open(url, '_blank');
    }
    // 暴露到全局供模板 onclick 调用
    window.toggleSuperResMenu = toggleSuperResMenu;
    window.closeSuperResMenu = closeSuperResMenu;
    window.startSuperRes = startSuperRes;
    window.stopSuperRes = stopSuperRes;
    window.openSuperResPhone = openSuperResPhone;
})();
