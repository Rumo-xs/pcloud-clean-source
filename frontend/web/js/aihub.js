// ========== 识别与模型 中心页（/settings/aihub）==========
// 统一展示/管理：视频字幕与有声小说共用的识别引擎、模型与翻译。
// 管理员可修改全局配置并安装/下载模型；普通用户只读状态。
(function () {
    'use strict';
    var S = null;                       // summary 数据
    var admin = false;

    function esc(s) {
        if (s == null) return '';
        return String(s).replace(/[&<>"']/g, function (c) {
            return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
        });
    }
    function chip(ok, okText, failText, colorOk, colorFail) {
        var cOk = colorOk || '#22c55e', cFail = colorFail || 'var(--text3)';
        return ok
            ? '<span style="display:inline-block;margin:2px 6px 2px 0;padding:2px 10px;border-radius:12px;background:rgba(34,197,94,.08);border:1px solid ' + cOk + ';color:' + cOk + ';font-size:12px">' + esc(okText) + '</span>'
            : '<span style="display:inline-block;margin:2px 6px 2px 0;padding:2px 10px;border-radius:12px;background:var(--bg3);border:1px solid var(--border);color:' + cFail + ';font-size:12px">' + esc(failText || '不可用') + '</span>';
    }
    function pbtn(label, icon, fn, cls) {
        var c = cls || 'btn-primary';
        return '<button class="btn btn-sm ' + c + '" onclick="' + fn + '">' + (icon ? '<img src="/icons/' + icon + '" alt="" class="icon-sm"> ' : '') + esc(label) + '</button>';
    }

    // ---- 全局操作（暴露 window，供 onclick 使用）----
    function refresh(fn) {
        var url = '/api/aihub/summary';
        if (fn === true) url += '?refresh=1';
        fetch(url)
            .then(function (r) { return r.json(); })
            .then(function (d) { if (d && d.success) { S = d; admin = !!d.is_admin; renderAll(); } })
            .catch(function (err) { window._aihToast('状态加载失败: ' + err, 'error'); });
    }
    window.aihRefresh = function () { refresh(true); };

    window.aihSaveConfig = function (updates, cb) {
        if (!admin) { window._aihToast('仅管理员可修改全局配置', 'warning'); return; }
        window._aihPost('/api/aihub/config', { updates: updates })
            .then(function (r) { return r.json(); })
            .then(function (d) {
                if (d && d.success) {
                    window._aihToast('已保存并即时生效', 'success');
                    if (cb) cb();
                    refresh(true);
                } else {
                    window._aihToast('保存失败: ' + (d && d.error || ''), 'error');
                }
            })
            .catch(function (err) { window._aihToast('保存异常: ' + err, 'error'); });
    };
    window.aihSaveSingle = function (key, val) {
        var u = {};
        u[key] = val;
        window.aihSaveConfig(u);
    };

    // ---- 管理员模型操作（复用管理后台接口）----
    window.aihModelAct = function (act, engineId, model) {
        if (!admin) { window._aihToast('模型安装/下载仅管理员可操作', 'warning'); return; }
        var url = '', body = {};
        if (act === 'engine_install') { url = '/api/admin/engine/install'; body = { engine: engineId }; }
        else if (act === 'engine_uninstall') { url = '/api/admin/engine/uninstall'; body = { engine: engineId }; }
        else if (act === 'model_download') { url = '/api/admin/engine/model/download'; body = { engine: engineId, model: model, source: 'auto' }; }
        else if (act === 'model_delete') { url = '/api/admin/engine/model/delete'; body = { engine: engineId, model: model }; }
        else if (act === 'tm_download') { url = '/api/admin/translate/model/download'; body = { model: engineId, source: 'auto' }; }
        else if (act === 'tm_delete') { url = '/api/admin/translate/model/delete'; body = { model: engineId }; }
        if (!url) return;
        window._aihToast(act.indexOf('download') >= 0 || act.indexOf('install') >= 0 ? '任务已开始，完成后自动刷新' : '处理中...', 'success');
        window._aihPost(url, body)
            .then(function (r) { return r.json(); })
            .then(function (d) {
                if (d && d.success === false) {
                    window._aihToast('操作失败: ' + (d.error || ''), 'error');
                    return;
                }
                setTimeout(function () { refresh(true); }, act.indexOf('download') >= 0 || act.indexOf('install') >= 0 ? 2500 : 800);
            })
            .catch(function (err) { window._aihToast('操作异常: ' + err, 'error'); });
    };

    // ---- 渲染 ----
    function renderAll() {
        renderDiagnose();
        renderSubtitleAsr();
        renderLocalModels();
        renderCloud();
        renderMtxt();
        renderTranslate();
        renderVivoTranslate();
    }

    function renderDiagnose() {
        var box = document.getElementById('aih-diagnose');
        if (!box) return;
        var issues = S.issues || [];
        if (!issues.length) {
            box.style.display = 'none';
            return;
        }
        box.style.display = 'block';
        var html = '<div style="padding:0 12px 6px">' +
            '<div style="font-size:13px;font-weight:600;color:var(--text);display:flex;align-items:center;gap:6px">' +
            '<img src="/icons/ic_warning.svg" alt="" class="icon-sm"> 诊断</div>';
        issues.forEach(function (it) {
            var col = it.level === 'error' ? '#ef4444' : '#f59e0b';
            html += '<div style="margin-top:6px;padding:6px 12px;border-radius:8px;background:var(--bg3);border-left:3px solid ' + col + ';font-size:13px;color:var(--text2)">' + esc(it.msg) + '</div>';
        });
        html += '</div>';
        box.innerHTML = html;
    }

    function renderSubtitleAsr() {
        var asr = S.asr || {};
        var desc = document.getElementById('aih-sub-desc');
        var ctrl = document.getElementById('aih-sub-control');
        if (desc) {
            desc.innerHTML = (asr.subtitle_enabled === false ? '⚠ 字幕功能当前关闭' : '') +
                (asr.subtitle_enabled === false ? '<br>' : '') +
                '引擎: <b>' + esc(asr.default_engine || '-') + '</b> / 模型: <b>' + esc(asr.default_model || '-') + '</b> · ' +
                chip(asr.engine_installed, '引擎已安装', '引擎未安装', '#22c55e', '#ef4444') +
                chip(asr.model_available, '模型就绪', '模型未下载', '#22c55e', '#ef4444') +
                '<div style="margin-top:4px">设备: ' + esc(asr.device || 'auto') + ' · 格式: ' + esc(asr.format || 'vtt') +
                ' · ASR 模式: ' + esc(asr.asr_mode === 'cloud' ? '云端API' : '本地模型') + '</div>';
        }
        if (!ctrl) return;
        if (!admin) { ctrl.innerHTML = '<span style="font-size:12px;color:var(--text3)">修改引擎/模型/设备/格式需管理员权限（在左侧打开为只读）</span>'; return; }

        var engineOpts = '', modelOpts = '';
        var curEngine = asr.default_engine || '';
        var curModel = asr.default_model || '';
        (asr.engines || []).forEach(function (e) {
            engineOpts += '<option value="' + esc(e.id) + '"' + (e.id === curEngine ? ' selected' : '') + '>' + esc(e.display || e.id) + '</option>';
            (e.models || []).forEach(function (m) {
                if (!modelOpts) modelOpts = '';
            });
        });
        // 当前引擎若不在目录中（如未识别引擎）也补一个占位项
        if (engineOpts.indexOf('value="' + esc(curEngine) + '"') < 0 && curEngine) {
            engineOpts = '<option value="' + esc(curEngine) + '" selected>' + esc(curEngine) + '</option>' + engineOpts;
        }
        var selectedModels = [];
        (asr.engines || []).forEach(function (e) {
            if (e.id === curEngine) {
                (e.models || []).forEach(function (m) { selectedModels.push(m.name); });
            }
        });
        var modelList = selectedModels.length ? selectedModels : ['tiny', 'base', 'small', 'medium', 'large'];
        modelList.forEach(function (m) {
            modelOpts += '<option value="' + esc(m) + '"' + (String(m) === String(curModel) ? ' selected' : '') + '>' + esc(m) + '</option>';
        });
        ctrl.innerHTML =
            '<select id="aih-eng" style="padding:6px 8px;border:1px solid var(--border);border-radius:var(--radius-sm);background:var(--bg);color:var(--text);font-size:12px">' + engineOpts + '</select>' +
            '<select id="aih-model" style="margin-left:4px;padding:6px 8px;border:1px solid var(--border);border-radius:var(--radius-sm);background:var(--bg);color:var(--text);font-size:12px">' + modelOpts + '</select>' +
            '<select id="aih-device" style="margin-left:4px;padding:6px 8px;border:1px solid var(--border);border-radius:var(--radius-sm);background:var(--bg);color:var(--text);font-size:12px">' +
            '<option value="auto"' + (asr.device === 'auto' ? ' selected' : '') + '>设备:自动</option>' +
            '<option value="cpu"' + (asr.device === 'cpu' ? ' selected' : '') + '>设备:CPU</option>' +
            '<option value="cuda"' + (asr.device === 'cuda' ? ' selected' : '') + '>设备:CUDA GPU</option></select>' +
            '<select id="aih-fmt" style="margin-left:4px;padding:6px 8px;border:1px solid var(--border);border-radius:var(--radius-sm);background:var(--bg);color:var(--text);font-size:12px">' +
            '<option value="vtt"' + (asr.format === 'vtt' ? ' selected' : '') + '>VTT</option>' +
            '<option value="srt"' + (asr.format === 'srt' ? ' selected' : '') + '>SRT</option></select>' +
            '<select id="aih-asrmode" style="margin-left:4px;padding:6px 8px;border:1px solid var(--border);border-radius:var(--radius-sm);background:var(--bg);color:var(--text);font-size:12px">' +
            '<option value="local"' + (asr.asr_mode === 'local' ? ' selected' : '') + '>ASR:本地模型</option>' +
            '<option value="cloud"' + (asr.asr_mode === 'cloud' ? ' selected' : '') + '>ASR:云端API</option></select>' +
            '<div style="margin-top:6px">' +
            pbtn('保存字幕默认', 'ic_download.svg', 'aihSaveSubtitleDefaults()', 'btn-primary') +
            ' <label style="font-size:12px;color:var(--text3);margin-left:6px">切换引擎后模型下拉自动跟随该引擎已下载/可选模型</label></div>';
        // 仅保留 flex-wrap 与间距，避免与窄屏媒体规则（column + flex-start）冲突
        ctrl.style.cssText = 'display:flex;flex-wrap:wrap;gap:6px';
    }

    window.aihSaveSubtitleDefaults = function () {
        var updates = {
            subtitle_engine: (document.getElementById('aih-eng') || {}).value,
            subtitle_model: (document.getElementById('aih-model') || {}).value,
            subtitle_device: (document.getElementById('aih-device') || {}).value,
            subtitle_format: (document.getElementById('aih-fmt') || {}).value,
            asr_mode: (document.getElementById('aih-asrmode') || {}).value
        };
        window.aihSaveConfig(updates);
    };

    function renderLocalModels() {
        var box = document.getElementById('aih-asr-models');
        if (!box) return;
        var asr = S.asr || {};
        var engines = asr.engines || [];
        if (!engines.length) { box.innerHTML = '<span style="font-size:12px;color:var(--text3)">未获取到引擎目录（管理服务不可用）</span>'; return; }
        var html = '';
        engines.forEach(function (e) {
            var isDefault = e.id === (asr.default_engine || '');
            html += '<div style="padding:8px 12px;border:1px solid var(--border);border-radius:10px;margin:6px 0;background:var(--glass);min-width:340px">' +
                '<div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap;font-size:13px">' +
                '<b>' + esc(e.display || e.id) + '</b>' +
                chip(e.installed, '已安装', '未安装') +
                (isDefault ? '<span style="font-size:11px;color:var(--accent)">默认</span>' : '') +
                '<span style="margin-left:auto"></span>' +
                (admin
                    ? (e.installed
                        ? pbtn('卸载', 'ic_delete.svg', 'aihModelAct(\'engine_uninstall\',\'' + esc(e.id) + '\',null)', 'btn-danger btn-sm')
                        : pbtn('安装', 'ic_download.svg', 'aihModelAct(\'engine_install\',\'' + esc(e.id) + '\',null)', 'btn-primary'))
                    : '') +
                '</div>' +
                '<div style="margin-top:6px;display:flex;flex-wrap:wrap;gap:6px">' +
                (e.models || []).map(function (m) {
                    return '<span style="display:inline-flex;align-items:center;gap:6px;padding:3px 10px;border-radius:14px;border:1px solid ' + (m.downloaded ? '#22c55e' : 'var(--border)') + ';background:' + (m.downloaded ? 'rgba(34,197,94,.06)' : 'var(--bg3)') + ';font-size:12px">' +
                        esc(m.name) +
                        '<span style="color:' + (m.downloaded ? '#22c55e' : 'var(--text3)') + '">' + (m.downloaded ? '已下载' : '未下载') + '</span>' +
                        (admin
                            ? (m.downloaded
                                ? '<a style="cursor:pointer;color:#ef4444;font-size:11px" onclick="aihModelAct(\'model_delete\',\'' + esc(e.id) + '\',\'' + esc(m.name) + '\')">删除</a>'
                                : '<a style="cursor:pointer;color:var(--accent);font-size:11px" onclick="aihModelAct(\'model_download\',\'' + esc(e.id) + '\',\'' + esc(m.name) + '\')">下载</a>')
                            : '') +
                        '</span>';
                }).join('') +
                '</div>' +
                (e.desc ? '<div style="font-size:11px;color:var(--text3);margin-top:4px">' + esc(e.desc) + '</div>' : '') +
                '</div>';
        });
        box.innerHTML = html;
    }

    function renderCloud() {
        var cloud = (S.asr || {}).cloud || {};
        var desc = document.getElementById('aih-cloud-desc');
        var ctrl = document.getElementById('aih-cloud-control');
        if (desc) {
            desc.innerHTML = (cloud.configured ? chip(true, '已配置 ' + esc(cloud.provider_name || ''), '', '#22c55e') : chip(false, '未配置密钥', '未配置密钥', '#f59e0b', '#f59e0b')) +
                (cloud.enabled ? '  ·  云端已启用' : '');
            if (!cloud.configured) desc.innerHTML += '<div style="margin-top:2px">共享云 ASR：视频字幕与有声小说共用同一套云端密钥</div>';
        }
        if (ctrl) {
            ctrl.innerHTML = admin
                ? '<a class="btn btn-secondary btn-sm" href="/admin" target="_blank"><img src="/icons/ic_link.svg" alt="" class="icon-sm"> 打开管理员·云端ASR 配置</a>'
                : '<span style="font-size:12px;color:var(--text3)">需管理员配置</span>';
        }
    }

    function renderMtxt() {
        var mtxt = S.mtxt || {};
        var sel = document.getElementById('aih-mtxt-engine');
        var info = document.getElementById('aih-mtxt-engines');
        if (sel) {
            var cur = mtxt.default_engine || 'auto';
            sel.innerHTML = '<option value="auto">自动（本地优先 → 云端兜底）</option>' +
                (mtxt.available_engines || []).filter(function (e) { return e.id !== 'auto'; }).map(function (e) {
                    return '<option value="' + esc(e.id) + '"' + (e.id === cur ? ' selected' : '') + '>' + esc(e.label || e.id) + '</option>';
                }).join('');
            sel.disabled = !admin;
            if (!admin) sel.title = '仅管理员可修改默认引擎';
        }
        if (info) {
            var tags = (mtxt.available_engines || []).map(function (e) { return e.label || e.id; }).join('、');
            info.innerHTML = '当前可用: ' + (tags ? esc(tags) : '仅 auto');
        }
    }

    function renderTranslate() {
        var t = S.translate || {};
        var rt = t.runtime || {};
        var desc = document.getElementById('aih-trans-api-desc');
        if (desc) {
            var api = t.api || {};
            desc.innerHTML = (api.enabled ? chip(true, 'API 翻译已启用', '', '#22c55e') : chip(false, 'API 翻译未启用')) +
                (api.configured ? chip(true, '已配置 ' + esc(api.provider_name || api.provider || ''), '', '#22c55e') : chip(false, '未配置密钥', '未配置密钥', '#f59e0b', '#f59e0b')) +
                '<div style="margin-top:2px">当前服务商: ' + esc(api.provider_name || api.provider || '-') +
                ' · 翻译用途与字幕 API 翻译、AI 校对共用</div>';
        }
        // 运行时模式/目标/日语模型（admin 可改）
        var box = document.getElementById('aih-trans-runtime');
        if (box) {
            var mode = rt.translate_mode === 'api' ? 'api' : 'local';
            var target = rt.translate_target || 'zh';
            var ja = rt.translate_ja_model || 'nllb200';
            box.innerHTML = admin
                ? '<select id="aih-tmode" style="padding:6px 8px;border:1px solid var(--border);border-radius:var(--radius-sm);background:var(--bg);color:var(--text);font-size:12px">' +
                '<option value="local"' + (mode === 'local' ? ' selected' : '') + '>翻译:本地模型</option>' +
                '<option value="api"' + (mode === 'api' ? ' selected' : '') + '>翻译:API</option></select>' +
                '<select id="aih-ttarget" style="margin-left:4px;padding:6px 8px;border:1px solid var(--border);border-radius:var(--radius-sm);background:var(--bg);color:var(--text);font-size:12px">' +
                '<option value="zh"' + (target === 'zh' ? ' selected' : '') + '>目标:中文</option>' +
                '<option value="en"' + (target === 'en' ? ' selected' : '') + '>目标:英文</option>' +
                '<option value="ja"' + (target === 'ja' ? ' selected' : '') + '>目标:日文</option></select>' +
                '<select id="aih-tja" style="margin-left:4px;padding:6px 8px;border:1px solid var(--border);border-radius:var(--radius-sm);background:var(--bg);color:var(--text);font-size:12px">' +
                '<option value="nllb200"' + (ja === 'nllb200' ? ' selected' : '') + '>日语模型:NLLB-200</option>' +
                '<option value="m2m100"' + (ja === 'm2m100' ? ' selected' : '') + '>日语模型:M2M-100</option></select>' +
                '<div style="margin-top:6px">' + pbtn('保存字幕翻译', 'ic_download.svg', 'aihSaveTrans()', 'btn-primary') + '</div>'
                : '<span style="font-size:12px;color:var(--text3)">当前: ' + esc(mode === 'api' ? 'API翻译' : '本地翻译') + ' → ' + esc(target === 'zh' ? '中文' : target) + ' · 日语模型 ' + esc(ja) + '（修改需管理员）</span>';
            // desktop 右对齐、窄屏 column；媒体规则给 .setting-control 自动 column
            box.style.cssText = 'display:flex;flex-direction:column;align-items:flex-end;gap:6px';
        }
        renderTransModels();
    }

    window.aihSaveTrans = function () {
        window.aihSaveConfig({
            translate_mode: (document.getElementById('aih-tmode') || {}).value,
            translate_target: (document.getElementById('aih-ttarget') || {}).value,
            translate_ja_model: (document.getElementById('aih-tja') || {}).value
        });
    };

    function renderTransModels() {
        var box = document.getElementById('aih-trans-models');
        if (!box) return;
        var local = (S.translate || {}).local_models || {};
        var items = [
            { key: 'nllb200', label: 'NLLB-200（多语）' },
            { key: 'm2m100', label: 'M2M-100' },
            { key: 'opus-mt-en-zh', label: 'OpusMT 英→中' }
        ];
        var html = '';
        items.forEach(function (it) {
            var ok = !!local[it.key];
            html += '<div style="display:flex;align-items:center;gap:8px;padding:4px 0;flex-wrap:wrap">' +
                '<span style="font-size:13px;color:var(--text2)">' + esc(it.label) + '</span>' +
                chip(ok, '已下载', '未下载') +
                (admin
                    ? (ok
                        ? pbtn('删除', 'ic_delete.svg', 'aihModelAct(\'tm_delete\',\'' + it.key + '\',null)', 'btn-danger')
                        : pbtn('下载', 'ic_download.svg', 'aihModelAct(\'tm_download\',\'' + it.key + '\',null)', 'btn-primary'))
                    : '') +
                '</div>';
        });
        var dev = (S.translate || {}).local_device || '';
        box.innerHTML = html + (dev ? '<div style="font-size:11px;color:var(--text3);margin-top:4px">推理设备: ' + esc(dev) + '</div>' : '');
    }

    function renderVivoTranslate() {
        var box = document.getElementById('aih-vivo-translate');
        if (!box) return;
        var vivo = (S.translate || {}).vivo || {};
        var plugin = ((S.asr || {}).plugins || [])[0] || {};
        if (!vivo.available && !plugin.available) { box.style.display = 'none'; return; }
        box.style.display = 'block';
        var logged = (plugin.account || {}).logged_in;
        // 引擎与源语种由后端能力矩阵下发（跟随插件版本自动更新，前端不硬编码）
        var engText = (plugin.engines || []).map(function (e) {
            return esc(e.languages_text || '') + '（' + esc(e.name || e.id) +
                (e.login_required ? (logged ? '，已登录' : '，需登录') : '，免登录') + '）';
        }).join(' · ');
        if (!engText) {
            engText = '中/英（文件引擎，免登录）· 中/英/日/韩（实时引擎，需登录）' +
                ' · 英/日/韩/俄/法/德/西/泰（翻译机同传，免登录）';
        }
        box.innerHTML = '<div class="setting-row" style="padding:6px 12px">' +
            '<div class="setting-info"><div class="setting-name">vivo 语音转写插件（外部应用）</div>' +
            '<div class="setting-desc">识别源语种: ' + engText +
            '。翻译: 插件内置 vivo 翻译机后端（免密钥，39 种目标语种）+ 可选 LLM 翻译，' +
            '适合短文本/校对辅助，不替代本地/API 字幕翻译</div></div>' +
            '<div class="setting-control"><a class="btn btn-secondary btn-sm" href="/settings/plugin"><img src="/icons/ic_package.svg" alt="" class="icon-sm"> 插件管理</a></div></div>';
    }

    // 启动
    document.addEventListener('DOMContentLoaded', function () { refresh(false); });
})();
