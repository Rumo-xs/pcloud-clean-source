/**
 * plugin_settings — 插件管理页（/settings/plugin）
 *
 * ⚠️ 本文件是 `frontend/web/js/plugin_settings.js` 的 TypeScript 源（唯一事实源）。
 *    编译产物原地覆盖 `frontend/web/js/plugin_settings.js`，文件名/路径不变。
 *    改 .ts → 跑 frontend_src\build_ts.bat → 手动重启服务。
 *    逻辑与原 .js 100% 等价，仅做最小类型标注（注解在 emit 阶段剥离，故产物 token 级等价）。
 *
 * 模块形态：**IIFE**（与原文件一致，无 'use strict'——原文亦无）。不引入 import/export。
 *
 * 职责：仅展示与操作插件本身；不干预软件其它功能。插件缺失时页面呈现"未发现插件"。
 *
 * 依赖（跨文件全局，由 globals.d.ts 登记）：
 *   - `window._pluginPost(url, body)` → Promise<Response>（plugin 页公共请求器）
 *   - `window._pluginToast(msg, type)`（plugin 页公共提示）
 * 本文件出口：`loadPluginStatus` / `loadVivoAccount` / `probeVivo` /
 *            `vivoLogin` / `vivoLogout` / `vivoAccountStatus`（均挂 window）。
 */
(function () {
    /** 插件列表容器。 */
    var listEl = document.getElementById('plugin-list');
    /** 插件详细面板容器（面板内容由「当前 ASR 插件」的能力驱动）。 */
    var vivoSection = document.getElementById('vivo-section');
    /** 当前详情面板对应的插件 id（按 kind=asr 从清单里发现，不写死）。 */
    var _detailPluginId: string = '';
    /** 账号区是否已脏（当前实现仅赋值未读取——保持原行为）。 */
    var _accDirty: boolean = false;

    /**
     * HTML 转义（& < > " '）；null/undefined 返回空串。
     * @param s 任意值
     */
    function esc(s: any): string {
        if (s == null) return '';
        return String(s).replace(/[&<>"']/g, function (c: string): any {
            return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
        });
    }

    /**
     * 生成可用性徽标（绿勾 / 灰叹号）。
     * @param ok 是否可用
     * @param okText 可用文案
     * @param failText 不可用文案（缺省「不可用」）
     */
    function badge(ok: boolean, okText: string, failText?: string): string {
        return ok
            ? '<span style="color:#22c55e"><img src="/icons/ic_check.svg" alt="" class="icon-sm"> ' + okText + '</span>'
            : '<span style="color:var(--text3)"><img src="/icons/ic_error.svg" alt="" class="icon-sm"> ' + (failText || '不可用') + '</span>';
    }

    /**
     * 把能力 key 数组渲染成一串中文标签。
     * @param caps 能力 key 数组（空/缺省显示「未声明能力」）
     */
    function capsLabel(caps: any): string {
        if (!caps || !caps.length) return '<span style="color:var(--text3)">未声明能力</span>';
        var labels: any = {
            'asr_file_zh_en': '语音转写(中/英)',
            'asr_stream_zh_en_ja_ko': '实时语音字幕(中/英/日/韩)',
            'asr_translate_multi': '翻译机同传(英/日/韩/俄/法/德/西/泰)',
            'asr_langdetect': '语种自动判定',
            'translate': '文本翻译(翻译机/LLM)',
            'audio_transcribe': '音频转写'
        };
        return caps.map(function (c: string): string {
            var t = labels[c] || c;
            return '<span style="display:inline-block;margin:2px 6px 2px 0;padding:2px 8px;border-radius:10px;background:var(--bg3);border:1px solid var(--border);font-size:12px;color:var(--text2)">' + esc(t) + '</span>';
        }).join('');
    }

    /** 拉取并渲染插件总览（含 vivo 详细面板）。 */
    window.loadPluginStatus = function (): void {
        if (listEl) listEl.innerHTML = '<div style="padding:20px;text-align:center;color:var(--text3);font-size:13px">正在检测...</div>';
        fetch('/api/plugin/status')
            .then(function (r: Response): any { return r.json(); })
            .then(function (data: any): void {
                if (!data.success) {
                    if (listEl) listEl.innerHTML = '<div style="padding:20px;color:var(--danger);font-size:13px">检测失败: ' + esc(data.error || '') + '</div>';
                    return;
                }
                var plugins = data.plugins || [];
                if (!plugins.length) {
                    if (listEl) listEl.innerHTML = '<div style="padding:20px;text-align:center;color:var(--text3);font-size:13px">未发现任何外部应用插件。请将插件放入 external/Plugin 目录后重启软件。</div>';
                    if (vivoSection) vivoSection.style.display = 'none';
                    return;
                }
                var html = '';
                plugins.forEach(function (p: any): void {
                    html += '<div style="padding:10px 12px;border:1px solid var(--border);border-radius:10px;margin-bottom:8px;background:var(--glass)">' +
                        '<div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap">' +
                        '<b style="font-size:14px">' + esc(p.name || p.id) + '</b>' +
                        (p.version ? '<span style="font-size:12px;color:var(--text3)">v' + esc(p.version) + '</span>' : '') +
                        '<span style="margin-left:auto">' + badge(p.available, '可用', p.error || '不可用') + '</span>' +
                        '</div>' +
                        (p.summary ? '<div style="font-size:13px;color:var(--text2);margin-top:6px">' + esc(p.summary) + '</div>' : '') +
                        '<div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;margin-top:8px;font-size:12px;color:var(--text3)">' +
                        '<span>ID: <code>' + esc(p.id) + '</code></span>' +
                        (p.exec ? '<span>可执行: <code>' + esc(p.exec) + '</code></span>' : '') +
                        (p.builtin_adapter ? '<span style="color:var(--accent)">内置适配模块</span>' : '') +
                        '</div>' +
                        '<div style="margin-top:6px">' + capsLabel(p.capabilities) + '</div>' +
                        '</div>';
                });
                if (listEl) listEl.innerHTML = html;

                // 插件详细面板：按 kind=asr 取第一个插件（宿主不写死插件 id）
                var _allPlugins: any[] = (data && data.plugins) || [];
                var _asrPlugin: any = null;
                for (var _pi = 0; _pi < _allPlugins.length; _pi++) {
                    var _p = _allPlugins[_pi];
                    if (_p && _p.kind === 'asr') { _asrPlugin = _p; break; }
                }
                _detailPluginId = _asrPlugin ? _asrPlugin.id : '';
                var caps = _detailPluginId ? ((data.capabilities || {})[_detailPluginId]) : null;
                if (caps && caps.available) {
                    if (vivoSection) vivoSection.style.display = 'block';
                    var box = document.getElementById('vivo-caps');
                    if (box) {
                        var rows = '';
                        (caps.engines || []).forEach(function (e: any): void {
                            rows += '<div style="border:1px solid var(--border);border-radius:8px;padding:8px 10px;background:var(--bg3)">' +
                                '<div style="font-size:13px;font-weight:600">' + esc(e.name) + '</div>' +
                                '<div style="font-size:12px;color:var(--text2);margin-top:4px">语种: ' + esc(e.languages) + '</div>' +
                                '<div style="font-size:12px;color:var(--text2);margin-top:2px">' + (e.login_required ? '需登录账号' : '免账号') + '</div>' +
                                '</div>';
                        });
                        box.innerHTML = rows || '<span style="color:var(--text3)">无引擎信息</span>';
                    }
                    loadVivoAccount();
                } else {
                    if (vivoSection) vivoSection.style.display = 'none';
                }
            })
            .catch(function (err: any): void {
                if (listEl) listEl.innerHTML = '<div style="padding:20px;color:var(--danger);font-size:13px">检测异常: ' + esc(String(err)) + '</div>';
            });
    };

    /**
     * 拉取并渲染当前插件的账号状态。
     * @param force 为真走实时状态接口（/api/plugin/<id>/account/status），否则走详情接口
     */
    window.loadVivoAccount = function (force?: boolean): void {
        if (!_detailPluginId) return;
        var url = force
            ? '/api/plugin/' + _detailPluginId + '/account/status'
            : '/api/plugin/detail?id=' + _detailPluginId;
        fetch(url)
            .then(function (r: Response): any { return r.json(); })
            .then(function (data: any): void {
                var acct = data.account || {};
                var descEl = document.getElementById('vivo-account-desc');
                var tipEl = document.getElementById('vivo-account-tip');
                if (acct.logged_in) {
                    var parts: string[] = [];
                    parts.push('已登录' + (acct.vivotoken_captured ? '（实时引擎可用）' : '（实时引擎不可用）'));
                    if (acct.openid) parts.push('openid: ' + acct.openid);
                    if (descEl) descEl.innerHTML = parts.join(' · ') +
                        '<div style="font-size:11px;margin-top:2px">' + esc(acct.config_path || '') + '</div>';
                    if (tipEl) tipEl.textContent = '实时引擎（中/英/日/韩）需 vivotoken；未登录时日/韩自动改用翻译机同传（免登录）。';
                } else {
                    if (descEl) descEl.textContent = acct.error ? ('未登录（' + acct.error + '）') : '未登录';
                    if (tipEl) tipEl.textContent = '未登录不影响转写：文件引擎（中/英）与翻译机同传（英/日/韩/俄/法/德/西/泰）均免账号，登录后额外获得实时引擎。';
                }
            })
            .catch(function (): void {
                var descEl = document.getElementById('vivo-account-desc');
                if (descEl) descEl.textContent = '状态获取失败';
            });
    };

    /** 触发 vivo 插件自检（联网校验）并渲染结果。 */
    window.probeVivo = function (): void {
        var box = document.getElementById('vivo-probe-result');
        if (box) { box.innerHTML = '<span style="color:var(--text3)">自检中（联网校验，请稍候）...</span>'; }
        if (!_detailPluginId) return;
        window._pluginPost('/api/plugin/' + _detailPluginId + '/probe', {})
            .then(function (r: Response): any { return r.json(); })
            .then(function (data: any): void {
                if (!data.success) {
                    if (box) box.innerHTML = '<span style="color:#ef4444">自检失败: ' + esc(data.error || '') + '</span>';
                    return;
                }
                var r = data.result || {};
                var rows: string[] = [];
                var okMap: any = { ok: '通过', signature: '签名', account: '账号', llm_configured: 'LLM(翻译)配置' };
                Object.keys(okMap).forEach(function (k: string): void {
                    if (k in r) {
                        rows.push(okMap[k] + ': ' + (r[k] ? '<span style="color:#22c55e">正常</span>' : '<span style="color:#f59e0b">未就绪</span>'));
                    }
                });
                if (box) box.innerHTML = '<span style="color:var(--text2)">' + rows.join(' · ') + '</span>';
                window._pluginToast('自检完成', 'success');
            })
            .catch(function (err: any): void {
                if (box) box.innerHTML = '<span style="color:#ef4444">自检异常: ' + esc(String(err)) + '</span>';
            });
    };

    /** 打开本机浏览器登录 vivo 账号（最长等待约 10 分钟）。 */
    window.vivoLogin = function (): void {
        var tip = document.getElementById('vivo-account-tip');
        if (tip) tip.textContent = '正在打开本机浏览器登录 vivo 账号，完成后自动回到本页（最长等待约 10 分钟，请勿重复点击）...';
        if (!_detailPluginId) return;
        window._pluginPost('/api/plugin/' + _detailPluginId + '/account/login', { web: true })
            .then(function (r: Response): any { return r.json(); })
            .then(function (data: any): void {
                if (data.success) {
                    window._pluginToast('登录流程完成', 'success');
                } else {
                    window._pluginToast('登录失败: ' + (data.error || ''), 'error');
                }
                loadVivoAccount(true);
            })
            .catch(function (err: any): void {
                if (tip) tip.textContent = '';
                window._pluginToast('请求异常: ' + err, 'error');
            });
    };

    /** 退出 vivo 账号登录（需确认），完成后刷新账号状态。 */
    window.vivoLogout = function (): void {
        if (!confirm('确认退出 vivo 插件账号？退出后日/韩实时引擎将不可用（文件引擎与翻译机同传不受影响）。')) return;
        if (!_detailPluginId) return;
        window._pluginPost('/api/plugin/' + _detailPluginId + '/account/logout', {})
            .then(function (r: Response): any { return r.json(); })
            .then(function (data: any): void {
                window._pluginToast(data.success ? '已退出登录' : ('退出失败: ' + (data.error || '')), data.success ? 'success' : 'error');
                loadVivoAccount(true);
            })
            .catch(function (err: any): void { window._pluginToast('请求异常: ' + err, 'error'); });
    };

    /** 强制刷新 vivo 账号状态（供页面按钮调用）。 */
    window.vivoAccountStatus = function (): void { loadVivoAccount(true); };

    // 页面初始化
    document.addEventListener('DOMContentLoaded', function (): void {
        loadPluginStatus();
    });
})();
