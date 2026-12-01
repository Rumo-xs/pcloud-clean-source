/**
 * superres_settings — 设置页「超分推流」tab 逻辑 + 模型管理
 *
 * ⚠️ 本文件是 `frontend/web/js/superres_settings.js` 的 TypeScript 源（唯一事实源）。
 *    编译产物原地覆盖 `frontend/web/js/superres_settings.js`，文件名/路径不变。
 *    改 .ts → 跑 frontend_src\build_ts.bat → 手动重启服务。
 *    逻辑与原 .js 100% 等价，仅做最小类型标注（注解在 emit 阶段剥离，故产物 token 级等价）。
 *
 * 模块形态：**IIFE + 'use strict'**（与原文件一致）。不引入 import/export。
 *
 * 单一职责：
 *  - 懒加载：切换到超分 tab 时拉取设置与模型列表
 *  - 保存超分参数（默认模型/倍数/设备/后端/帧率/最大宽度/默认源/端口）
 *  - 模型管理：列表渲染、下载（预设/自定义仓库/自定义直链）、卸载
 *  - 下载进度轮询
 *
 * 后端：/api/superres/*  （见 backend/api/superres/routes.py）
 */
(function () {
    'use strict';
    /** 是否已初始化（当前实现只在闭包内保留，未做幂等守卫——保持原行为）。 */
    var _inited = false;
    /** 下载进度轮询定时器句柄。 */
    var _poll = null;
    /** 后端已保存的默认模型 id（用于首次加载时回填）。 */
    var _savedModelId = '';
    /** 按 id 取元素（简写）。 */
    function $(id) { return document.getElementById(id); }
    /** 在 `sr-model-msg` 区域显示一条消息（传空即清空）。 */
    function msg(t) { var e = $('sr-model-msg'); if (e)
        e.textContent = t || ''; }
    // 挂接 switchSettingTab：切到超分 tab 时初始化（保留原函数行为）
    var _orig = window.switchSettingTab;
    window.switchSettingTab = function (tab) {
        if (typeof _orig === 'function')
            _orig(tab);
        if (tab === 'superres')
            initSuperResSettings();
    };
    /** 初始化超分设置：启动轮询 + 串行加载设置与模型列表。 */
    function initSuperResSettings() {
        if (_poll)
            clearInterval(_poll);
        // 串行：先拉模型列表填充 sr-model 选项，再用已保存设置回填（含默认模型选中）。
        // 此前二者并发会导致「默认模型」在选项就绪前被写入而丢失，表现为保存无效。
        loadSettings(function () { loadModels(true); });
        _poll = setInterval(function () {
            // 仅当超分 tab 可见时轮询（不回填空值，避免覆盖用户当前选择）
            var t = $('tab-superres');
            if (t && t.style.display !== 'none')
                loadModels(false);
        }, 2500);
    }
    /**
     * 拉取超分设置并回填表单；完成后调用 cb。
     * @param cb 完成回调（成功/失败/异常均会调用）
     */
    function loadSettings(cb) {
        fetch('/api/superres/settings').then(function (r) { return r.json(); })
            .then(function (d) {
            if (!d.success) {
                if (typeof cb === 'function')
                    cb();
                return;
            }
            var s = d.settings || {};
            _savedModelId = s.model_id || '';
            setVal('sr-scale', String(s.scale || 2));
            setVal('sr-device', s.device || 'cuda');
            setVal('sr-backend', s.backend || 'auto');
            setVal('sr-fps', String(s.fps || 30));
            setVal('sr-maxwidth', String(s.max_width || 0));
            setVal('sr-source', s.default_source || '');
            setVal('sr-port', String(s.port || 8080));
            if (typeof cb === 'function')
                cb();
        }).catch(function () { if (typeof cb === 'function')
            cb(); });
    }
    /** 给指定 id 的控件设置 value（元素不存在则忽略）。 */
    function setVal(id, v) { var e = $(id); if (e)
        e.value = v; }
    /**
     * 拉取模型列表并渲染。
     * @param applySaved 为真时按已保存的默认模型回填 `sr-model`（仅初次加载）
     */
    function loadModels(applySaved) {
        fetch('/api/superres/models').then(function (r) { return r.json(); })
            .then(function (d) {
            if (!d.success)
                return;
            renderList(d.models, d.download);
            // 仅在初次加载（applySaved=true）时按已保存默认模型回填；轮询不回填空值
            if (applySaved && _savedModelId) {
                var sel = $('sr-model');
                if (sel)
                    sel.value = _savedModelId;
            }
            if (d.download && d.download.running) {
                msg('下载中: ' + (d.download.model_id || '') + ' ' + (d.download.progress || ''));
            }
            else if (!$('sr-model-msg').textContent) {
                msg('');
            }
        }).catch(function () { });
    }
    /**
     * 渲染模型列表（每行按已装/未装给出卸载/下载按钮）+ 默认模型下拉。
     * @param models 模型数组
     * @param dl 下载状态对象
     */
    function renderList(models, dl) {
        var box = $('sr-model-list');
        if (!box)
            return;
        box.innerHTML = '';
        models.forEach(function (m) {
            var row = document.createElement('div');
            row.className = 'setting-row';
            var info = document.createElement('div');
            info.className = 'setting-info';
            var desc = (m.installed ? '已安装' : '未安装') +
                (m.scale ? ' · x' + m.scale : '') +
                (m.note ? ' · ' + m.note : '');
            info.innerHTML = '<div class="setting-name">' + esc(m.name) + '</div>' +
                '<div class="setting-desc">' + esc(desc) + '</div>';
            var ctrl = document.createElement('div');
            ctrl.className = 'setting-control';
            if (m.installed) {
                var ub = document.createElement('button');
                ub.className = 'btn btn-secondary btn-sm';
                ub.textContent = '卸载';
                ub.onclick = function () { uninstallModel(m.id); };
                ctrl.appendChild(ub);
            }
            else {
                var db = document.createElement('button');
                db.className = 'btn btn-primary btn-sm';
                db.textContent = '下载';
                db.onclick = function () { downloadModel(m.id); };
                ctrl.appendChild(db);
            }
            row.appendChild(info);
            row.appendChild(ctrl);
            box.appendChild(row);
        });
        // 默认模型下拉
        var sel = $('sr-model');
        var prev = sel.value;
        sel.innerHTML = '<option value="">（未选择）</option>';
        models.filter(function (m) { return m.installed; })
            .forEach(function (m) {
            var o = document.createElement('option');
            o.value = m.id;
            o.textContent = m.name;
            sel.appendChild(o);
        });
        if (prev)
            sel.value = prev;
    }
    /** HTML 转义（& < > "）。 */
    function esc(s) {
        return String(s).replace(/[&<>"]/g, function (c) {
            return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c];
        });
    }
    /** 收集表单值并 POST 保存超分设置。 */
    function saveSuperResSettings() {
        var data = {
            model_id: $('sr-model').value,
            scale: parseInt($('sr-scale').value, 10) || 2,
            device: $('sr-device').value,
            backend: $('sr-backend').value,
            fps: parseInt($('sr-fps').value, 10) || 30,
            max_width: parseInt($('sr-maxwidth').value, 10) || 0,
            default_source: $('sr-source').value.trim(),
            port: parseInt($('sr-port').value, 10) || 8080,
        };
        fetch('/api/superres/settings', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(data)
        }).then(function (r) { return r.json(); }).then(function (d) {
            if (d.success) {
                _savedModelId = (data.model_id || '');
                msg('已保存 ✓');
            }
            else {
                msg('保存失败: ' + (d.error || ''));
            }
        }).catch(function (e) { msg('请求失败: ' + e); });
    }
    /**
     * 触发下载指定模型（source: auto）。
     * @param id 模型 id
     */
    function downloadModel(id) {
        msg('正在下载 ' + id + ' ...');
        fetch('/api/superres/models/download', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ model_id: id, source: 'auto' })
        }).then(function (r) { return r.json(); }).then(function (d) {
            if (!d.success)
                msg('下载失败: ' + (d.error || ''));
        }).catch(function (e) { msg('请求失败: ' + e); });
    }
    /**
     * 卸载指定模型（需确认），完成后刷新列表。
     * @param id 模型 id
     */
    function uninstallModel(id) {
        if (!confirm('确定卸载模型 ' + id + '？'))
            return;
        fetch('/api/superres/models/uninstall', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ model_id: id })
        }).then(function (r) { return r.json(); }).then(function (d) {
            msg(d.success ? '已卸载 ' + id : ('卸载失败: ' + (d.error || '')));
            loadModels();
        }).catch(function (e) { msg('请求失败: ' + e); });
    }
    /** 从 HuggingFace repo_id 下载模型（model_id 由 repo 名净化而来）。 */
    function downloadCustomRepo() {
        var v = $('sr-custom-repo').value.trim();
        if (!v) {
            msg('请填写 HuggingFace repo_id');
            return;
        }
        msg('正在下载 ' + v + ' ...');
        fetch('/api/superres/models/download', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ model_id: 'custom_' + v.replace(/[^a-z0-9_]/gi, '_'), custom_repo: v, source: 'auto' })
        }).then(function (r) { return r.json(); }).then(function (d) {
            if (!d.success)
                msg('下载失败: ' + (d.error || ''));
        }).catch(function (e) { msg('请求失败: ' + e); });
    }
    /** 从自定义直链下载模型（model_id 用时间戳保证唯一）。 */
    function downloadCustomUrl() {
        var v = $('sr-custom-url').value.trim();
        if (!v) {
            msg('请填写模型直链 URL');
            return;
        }
        msg('正在下载 ' + v + ' ...');
        fetch('/api/superres/models/download', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ model_id: 'custom_url_' + Date.now(), custom_url: v, source: 'auto' })
        }).then(function (r) { return r.json(); }).then(function (d) {
            if (!d.success)
                msg('下载失败: ' + (d.error || ''));
        }).catch(function (e) { msg('请求失败: ' + e); });
    }
    window.saveSuperResSettings = saveSuperResSettings;
    window.downloadCustomRepo = downloadCustomRepo;
    window.downloadCustomUrl = downloadCustomUrl;
    // 独立子页（/settings/superres）下 switchSettingTab 不一定存在，需显式暴露供页面初始化
    window.initSuperResSettings = initSuperResSettings;
    // 独立页自举：旧版靠 monolithic tab 切换触发，拆分后需自行初始化，否则模型下拉为空拉不出来
    if (document.getElementById('sr-model')) {
        if (document.readyState === 'loading') {
            document.addEventListener('DOMContentLoaded', initSuperResSettings);
        }
        else {
            initSuperResSettings();
        }
    }
})();
