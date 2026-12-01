/**
 * hotword_manage.ts — `frontend/web/js/hotword_manage.js` 的 TypeScript 源（唯一事实源）。
 *
 * 编译产物原地覆盖 `frontend/web/js/hotword_manage.js`，文件名/路径不变。
 * 挂载在 mtxt 工坊的「热词管理」tab 下。
 *
 * 跨文件依赖（运行期探测，非硬依赖）：
 *  - `window._mtxtToast`（mtxt_workshop 出口）—— `typeof ... === 'function'` 探测后降级 log。
 *  - `window._csrfHeaders`（csrf_guard / mtxt_workshop 出口）—— 同上探测。
 *    ⚠️ `_csrfHeaders` 是**函数**（返回请求头对象），不是对象 —— 见 globals.d.ts 注记。
 *
 * 迁移策略（token 级等价优先）：
 *  - 出口为 6 个 `window.X = function(){...}` 赋值形态（`Window.X` 形态，供模板内联
 *    `onclick` / 其它脚本调用），已在 globals.d.ts 补 `Window.X`。
 *  - 最小类型标注：仅给局部变量与 `_api` 的 `opts` 加 `any`；`onclick` 内联串
 *    （含 `\'` 转义）**逐字节保留**，不改任何表达式结构。
 */
(function () {
    'use strict';
    var CATEGORY_LABELS = {
        person: '人名', place: '地名', term: '术语',
        particle: '语气词', other: '其他'
    };
    var CATEGORY_COLORS = {
        person: '#4f8cff', place: '#36b37e', term: '#6554c0',
        particle: '#ff8b00', other: '#6b778c'
    };
    // 复用 mtxt_workshop 暴露的全局函数
    function _toast(msg, type) {
        if (typeof window._mtxtToast === 'function')
            return window._mtxtToast(msg, type);
        console.log('[' + (type || 'info') + '] ' + msg);
    }
    function _csrf() {
        return (typeof window._csrfHeaders === 'function') ? window._csrfHeaders() : {};
    }
    function _api(method, url, body) {
        var opts = { method: method, headers: Object.assign({ 'Content-Type': 'application/json' }, _csrf()) };
        if (body)
            opts.body = JSON.stringify(body);
        return fetch(url, opts).then(function (r) { return r.json(); });
    }
    // ===== 列表加载 =====
    window.loadHotwords = function () {
        var keyword = (document.getElementById('hotword-search') || {}).value || '';
        var cat = (document.getElementById('hotword-filter-cat') || {}).value || '';
        var qs = '?limit=500';
        if (keyword)
            qs += '&keyword=' + encodeURIComponent(keyword);
        if (cat)
            qs += '&category=' + encodeURIComponent(cat);
        _api('GET', '/api/mtxt/hotword/list' + qs).then(function (res) {
            if (!res.success)
                return _toast(res.error || '加载失败', 'error');
            renderHotwords(res.data.items || []);
            loadHotwordStats();
        }).catch(function (e) { _toast('网络错误: ' + e, 'error'); });
    };
    function loadHotwordStats() {
        _api('GET', '/api/mtxt/hotword/stats').then(function (res) {
            if (!res.success)
                return;
            var s = res.data;
            var html = '<span>总数: ' + s.total + '</span>' +
                '<span>启用: ' + s.enabled + '</span>';
            var byCat = s.by_category || {};
            Object.keys(CATEGORY_LABELS).forEach(function (k) {
                if (byCat[k])
                    html += '<span>' + CATEGORY_LABELS[k] + ': ' + byCat[k] + '</span>';
            });
            var el = document.getElementById('hotword-stats');
            if (el)
                el.innerHTML = html;
        });
    }
    function renderHotwords(items) {
        var container = document.getElementById('hotword-list');
        if (!container)
            return;
        if (!items.length) {
            container.innerHTML = '<div style="grid-column:1/-1;text-align:center;padding:40px;color:var(--text3)">暂无热词，点击右上角「添加热词」</div>';
            return;
        }
        container.innerHTML = items.map(function (it) {
            var color = CATEGORY_COLORS[it.category] || '#6b778c';
            var label = CATEGORY_LABELS[it.category] || it.category;
            var enabledCls = it.enabled ? '' : 'opacity:0.5';
            return '<div style="padding:12px;border:1px solid var(--border);border-radius:8px;background:var(--card);' + enabledCls + '">' +
                '<div style="display:flex;align-items:center;gap:8px;margin-bottom:6px">' +
                '<span style="font-size:15px;font-weight:600;color:var(--text)">' + _esc(it.word) + '</span>' +
                '<span style="font-size:11px;padding:2px 6px;border-radius:4px;color:#fff;background:' + color + '">' + label + '</span>' +
                '<span style="font-size:11px;color:var(--text3)">P' + it.priority + '</span>' +
                '</div>' +
                (it.note ? '<div style="font-size:12px;color:var(--text3);margin-bottom:4px">' + _esc(it.note) + '</div>' : '') +
                '<div style="display:flex;gap:6px;font-size:12px">' +
                '<span style="color:var(--text3)">使用 ' + it.count + ' 次</span>' +
                '<button class="mtxt-btn" style="margin-left:auto;padding:2px 8px;font-size:11px" onclick="toggleHotword(' + it.id + ',' + (!it.enabled) + ')">' + (it.enabled ? '禁用' : '启用') + '</button>' +
                '<button class="mtxt-btn" style="padding:2px 8px;font-size:11px" onclick="editHotword(' + it.id + ',\'' + _esc(it.word) + '\',\'' + it.category + '\',' + it.priority + ',\'' + _esc(it.note) + '\')">编辑</button>' +
                '<button class="mtxt-btn" style="padding:2px 8px;font-size:11px;color:#e74c3c" onclick="deleteHotword(' + it.id + ',\'' + _esc(it.word) + '\')">删除</button>' +
                '</div>' +
                '</div>';
        }).join('');
    }
    function _esc(s) {
        if (!s)
            return '';
        return String(s).replace(/'/g, "\\'").replace(/</g, '&lt;').replace(/>/g, '&gt;');
    }
    // ===== 添加/编辑 =====
    window.showHotwordEditor = function () {
        _openEditor('', 'other', 5, '');
    };
    window.editHotword = function (id, word, category, priority, note) {
        _openEditor(word, category, priority, note, id);
    };
    function _openEditor(word, category, priority, note, id) {
        id = id || 0;
        var overlay = document.createElement('div');
        overlay.style.cssText = 'position:fixed;inset:0;background:rgba(0,0,0,.5);z-index:9999;display:flex;align-items:center;justify-content:center';
        overlay.innerHTML = '<div style="background:var(--card);border-radius:12px;padding:24px;width:400px;max-width:90vw">' +
            '<h3 style="margin:0 0 16px">' + (id ? '编辑热词' : '添加热词') + '</h3>' +
            '<div style="margin-bottom:12px"><label style="font-size:13px;color:var(--text3)">热词 *</label>' +
            '<input type="text" id="hw-word" value="' + _esc(word) + '" style="width:100%;padding:8px;margin-top:4px;border:1px solid var(--border);border-radius:6px;background:var(--bg);color:var(--text)" placeholder="如：哈哈、emmm、人名"></div>' +
            '<div style="display:grid;grid-template-columns:1fr 1fr;gap:12px;margin-bottom:12px">' +
            '<div><label style="font-size:13px;color:var(--text3)">分类</label>' +
            '<select id="hw-cat" style="width:100%;padding:8px;margin-top:4px;border:1px solid var(--border);border-radius:6px;background:var(--bg);color:var(--text)">' +
            Object.keys(CATEGORY_LABELS).map(function (k) {
                return '<option value="' + k + '"' + (k === category ? ' selected' : '') + '>' + CATEGORY_LABELS[k] + '</option>';
            }).join('') + '</select></div>' +
            '<div><label style="font-size:13px;color:var(--text3)">优先级 (1-10)</label>' +
            '<input type="number" id="hw-pri" value="' + priority + '" min="1" max="10" style="width:100%;padding:8px;margin-top:4px;border:1px solid var(--border);border-radius:6px;background:var(--bg);color:var(--text)"></div>' +
            '</div>' +
            '<div style="margin-bottom:16px"><label style="font-size:13px;color:var(--text3)">备注</label>' +
            '<input type="text" id="hw-note" value="' + _esc(note) + '" style="width:100%;padding:8px;margin-top:4px;border:1px solid var(--border);border-radius:6px;background:var(--bg);color:var(--text)" placeholder="可选"></div>' +
            '<div style="display:flex;gap:8px;justify-content:flex-end">' +
            '<button class="mtxt-btn" onclick="this.closest(\'div[style*=fixed]\').remove()">取消</button>' +
            '<button class="mtxt-btn mtxt-btn-primary" onclick="saveHotword(' + id + ', this)">保存</button>' +
            '</div></div>';
        document.body.appendChild(overlay);
    }
    window.saveHotword = function (id, btn) {
        var word = document.getElementById('hw-word').value.trim();
        var category = document.getElementById('hw-cat').value;
        var priority = parseInt(document.getElementById('hw-pri').value) || 5;
        var note = document.getElementById('hw-note').value.trim();
        if (!word)
            return _toast('热词不能为空', 'error');
        var url = id ? '/api/mtxt/hotword/update' : '/api/mtxt/hotword/add';
        var body = id ? { id: id, word: word, category: category, priority: priority, note: note }
            : { word: word, category: category, priority: priority, note: note };
        _api('POST', url, body).then(function (res) {
            if (!res.success)
                return _toast(res.error || '保存失败', 'error');
            _toast(id ? '热词已更新' : '热词已添加', 'success');
            btn.closest('div[style*="fixed"]').remove();
            loadHotwords();
        }).catch(function (e) { _toast('网络错误: ' + e, 'error'); });
    };
    // ===== 启用/禁用/删除 =====
    window.toggleHotword = function (id, enabled) {
        _api('POST', '/api/mtxt/hotword/update', { id: id, enabled: enabled }).then(function (res) {
            if (!res.success)
                return _toast(res.error || '操作失败', 'error');
            loadHotwords();
        });
    };
    window.deleteHotword = function (id, word) {
        if (!confirm('确认删除热词「' + word + '」？'))
            return;
        _api('POST', '/api/mtxt/hotword/delete', { id: id }).then(function (res) {
            if (!res.success)
                return _toast(res.error || '删除失败', 'error');
            _toast('热词已删除', 'success');
            loadHotwords();
        });
    };
})();
