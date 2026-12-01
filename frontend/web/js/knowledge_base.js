/**
 * knowledge_base.ts — `frontend/web/js/knowledge_base.js` 的 TypeScript 源（唯一事实源）。
 *
 * 编译产物原地覆盖 `frontend/web/js/knowledge_base.js`，文件名/路径不变。
 * 加载点：`mtxt_workshop.html:389`。
 *
 * 跨文件依赖（运行期探测，非硬依赖）：
 *  - `window._mtxtToast`（mtxt_workshop 出口）—— `typeof ... === 'function'` 探测后降级 log。
 *  - `window._csrfHeaders`（csrf_guard / mtxt_workshop 出口）—— 同上探测。
 *    ⚠️ `_csrfHeaders` 是**函数**（返回请求头对象），不是对象 —— 见 globals.d.ts 注记。
 *
 * 迁移策略（token 级等价优先）：
 *  - 出口为 `window.loadKnowledge` / `window.knowledgeToHotword` / `window.toggleKnowledge` /
 *    `window.deleteKnowledge`（`Window.X` 形态，由模板内联 `onclick` 调用）。
 *    这些是**赋值表达式**产生的 window 成员，非顶层 `function` 声明 →
 *    需在 `globals.d.ts` 补 `Window.X`（**不能**补 `var X`，因为源码里没有裸 `X` 顶层标识符）。
 *  - 最小类型标注：仅给 `res`/`items`/局部变量与 `_api` 的 `opts` 加 `any`，
 *    `onclick` 内联串（含 `\'` 转义）**逐字节保留**，不改任何表达式结构。
 */
(function () {
    'use strict';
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
    function _esc(s) {
        if (!s)
            return '';
        return String(s).replace(/'/g, "\\'").replace(/</g, '&lt;').replace(/>/g, '&gt;');
    }
    function _time(ts) {
        if (!ts)
            return '';
        var d = new Date(ts * 1000);
        return d.getFullYear() + '-' + String(d.getMonth() + 1).padStart(2, '0') + '-' +
            String(d.getDate()).padStart(2, '0') + ' ' + String(d.getHours()).padStart(2, '0') + ':' +
            String(d.getMinutes()).padStart(2, '0');
    }
    // ===== 列表加载 =====
    window.loadKnowledge = function () {
        var keyword = (document.getElementById('knowledge-search') || {}).value || '';
        var qs = '?limit=500';
        if (keyword)
            qs += '&keyword=' + encodeURIComponent(keyword);
        _api('GET', '/api/mtxt/knowledge/list' + qs).then(function (res) {
            if (!res.success)
                return _toast(res.error || '加载失败', 'error');
            renderKnowledge(res.data.items || []);
            loadKnowledgeStats();
        }).catch(function (e) { _toast('网络错误: ' + e, 'error'); });
    };
    function loadKnowledgeStats() {
        _api('GET', '/api/mtxt/knowledge/stats').then(function (res) {
            if (!res.success)
                return;
            var s = res.data;
            var html = '<span>总数: ' + s.total + '</span>' +
                '<span>启用: ' + s.enabled + '</span>' +
                '<span>已转热词: ' + s.is_hotword + '</span>' +
                '<span>高频(>=3): ' + s.high_freq + '</span>';
            var el = document.getElementById('knowledge-stats');
            if (el)
                el.innerHTML = html;
        });
    }
    function renderKnowledge(items) {
        var container = document.getElementById('knowledge-list');
        if (!container)
            return;
        if (!items.length) {
            container.innerHTML = '<div style="grid-column:1/-1;text-align:center;padding:40px;color:var(--text3)">暂无替换对，校对文本时会自动记录</div>';
            return;
        }
        container.innerHTML = items.map(function (it) {
            var enabledCls = it.enabled ? '' : 'opacity:0.5';
            var freqBadge = it.count >= 3 ?
                '<span style="font-size:11px;padding:2px 6px;border-radius:4px;color:#fff;background:#ff6b6b">高频</span>' :
                '<span style="font-size:11px;padding:2px 6px;border-radius:4px;color:#fff;background:#4f8cff">低频</span>';
            var hotwordBadge = it.is_hotword ?
                '<span style="font-size:11px;padding:2px 6px;border-radius:4px;color:#fff;background:#36b37e">已转热词</span>' : '';
            var toHotwordBtn = it.is_hotword ? '' :
                '<button class="mtxt-btn mtxt-btn-primary" style="padding:2px 8px;font-size:11px" onclick="knowledgeToHotword(' + it.id + ',\'' + _esc(it.replaced) + '\')">转热词</button>';
            return '<div style="padding:12px;border:1px solid var(--border);border-radius:8px;background:var(--card);' + enabledCls + '">' +
                '<div style="display:flex;align-items:center;gap:6px;margin-bottom:6px;flex-wrap:wrap">' +
                '<span style="font-size:14px;color:#e74c3c;text-decoration:line-through">' + _esc(it.original) + '</span>' +
                '<span style="color:var(--text3)">→</span>' +
                '<span style="font-size:14px;color:#36b37e;font-weight:600">' + _esc(it.replaced) + '</span>' +
                '<span style="font-size:11px;color:var(--text3)">x' + it.count + '</span>' +
                freqBadge + hotwordBadge +
                '</div>' +
                (it.source_book ? '<div style="font-size:12px;color:var(--text3);margin-bottom:4px">来源: ' + _esc(it.source_book) + '</div>' : '') +
                '<div style="font-size:11px;color:var(--text3);margin-bottom:6px">最近: ' + _time(it.last_used) + '</div>' +
                '<div style="display:flex;gap:6px;font-size:12px">' +
                '<button class="mtxt-btn" style="padding:2px 8px;font-size:11px" onclick="toggleKnowledge(' + it.id + ',' + (!it.enabled) + ')">' + (it.enabled ? '禁用' : '启用') + '</button>' +
                toHotwordBtn +
                '<button class="mtxt-btn" style="padding:2px 8px;font-size:11px;color:#e74c3c" onclick="deleteKnowledge(' + it.id + ')">删除</button>' +
                '</div>' +
                '</div>';
        }).join('');
    }
    // ===== 操作 =====
    window.knowledgeToHotword = function (id, word) {
        if (!confirm('确认将「' + word + '」加入热词库？\n加入后该词在识别时将获得更高权重。'))
            return;
        _api('POST', '/api/mtxt/knowledge/to_hotword', { id: id }).then(function (res) {
            if (!res.success)
                return _toast(res.error || '操作失败', 'error');
            _toast(res.msg || '已加入热词库', 'success');
            loadKnowledge();
        }).catch(function (e) { _toast('网络错误: ' + e, 'error'); });
    };
    window.toggleKnowledge = function (id, enabled) {
        _api('POST', '/api/mtxt/knowledge/toggle', { id: id, enabled: enabled }).then(function (res) {
            if (!res.success)
                return _toast(res.error || '操作失败', 'error');
            loadKnowledge();
        });
    };
    window.deleteKnowledge = function (id) {
        if (!confirm('确认删除此替换对？'))
            return;
        _api('POST', '/api/mtxt/knowledge/delete', { id: id }).then(function (res) {
            if (!res.success)
                return _toast(res.error || '删除失败', 'error');
            _toast('替换对已删除', 'success');
            loadKnowledge();
        });
    };
})();
