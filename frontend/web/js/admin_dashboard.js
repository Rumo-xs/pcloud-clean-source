// 管理控制台前端逻辑
(function() {
'use strict';

var CSRF = document.querySelector('meta[name="csrf-token"]')?.content || '';
var loadedTabs = {};
var refreshTimer = null;
var logRefreshTimer = null;

// 安全数组化：确保返回数组，防止 .forEach 报错
function toArray(v) {
    if (Array.isArray(v)) return v;
    if (v && typeof v === 'object') return Object.keys(v).map(function(k) { return v[k]; });
    return [];
}

// 如果meta标签中没有CSRF token，从API获取
if (!CSRF) {
    fetch('/api/auth/csrf_token').then(function(r) { return r.json(); }).then(function(d) {
        CSRF = d.csrf_token || '';
    });
}

// ===== 工具函数 =====
function api(url, opts) {
    opts = opts || {};
    opts.headers = opts.headers || {};
    opts.headers['X-CSRF-Token'] = CSRF;
    if (opts.body && typeof opts.body === 'object') {
        opts.headers['Content-Type'] = 'application/json';
        opts.body = JSON.stringify(opts.body);
    }
    return fetch(url, opts).then(function(r) {
        if (r.status === 401) { location.href = '/login'; throw new Error('未登录'); }
        if (r.status === 403) { throw new Error('无权限或CSRF验证失败'); }
        return r.json();
    });
}

// ===== 网络与服务（端口 / 局域网开关） =====
function loadNetwork() {
    api('/api/admin/network').then(function (d) {
        var el = document.getElementById('net-port');
        if (el) el.value = d.port;
        setSwitch('sw-net-lan', !!d.lan);
        var cur = document.getElementById('net-current');
        if (cur) {
            cur.innerHTML = '当前配置：端口 <b>' + d.port + '</b> · 监听 <b>' + d.host + '</b>'
                + (d.lan ? '（允许局域网访问）' : '（仅本机）');
        }
        var hint = document.getElementById('net-save-hint');
        if (hint) hint.textContent = '';
    }).catch(function (e) {
        toast('读取网络配置失败：' + e.message, 'error');
    });
}
window.loadNetwork = loadNetwork;

function saveNetwork() {
    var input = document.getElementById('net-port');
    var port = parseInt(input && input.value, 10);
    if (!(port >= 1024 && port <= 65535)) {
        toast('端口范围 1024–65535', 'error');
        return;
    }
    var lan = isSwitchOn('sw-net-lan');
    api('/api/admin/network', { method: 'POST', body: { port: port, lan: lan } })
        .then(function (d) {
            toast('已保存，重启 Smedia 后生效', 'success');
            var cur = document.getElementById('net-current');
            if (cur) {
                cur.innerHTML = '已保存：端口 <b>' + d.port + '</b> · 监听 <b>' + d.host + '</b>'
                    + (d.lan ? '（允许局域网访问）' : '（仅本机）');
            }
            var hint = document.getElementById('net-save-hint');
            if (hint) hint.textContent = '重启后生效';
        })
        .catch(function (e) {
            toast('保存失败：' + e.message, 'error');
        });
}
window.saveNetwork = saveNetwork;

function toast(msg, type) {
    var el = document.createElement('div');
    el.className = 'toast toast-' + (type || 'success');
    el.textContent = msg;
    document.body.appendChild(el);
    setTimeout(function() { el.remove(); }, 3000);
}

function toggleSwitch(el) {
    el.classList.toggle('active');
}
window.toggleSwitch = toggleSwitch;

function isSwitchOn(id) {
    return document.getElementById(id)?.classList.contains('active') || false;
}

function setSwitch(id, val) {
    var el = document.getElementById(id);
    if (el) { el.classList.toggle('active', !!val); }
}

// ===== Tab切换 =====
function switchTab(name) {
    document.querySelectorAll('.sidebar-item').forEach(function(el) {
        el.classList.toggle('active', el.dataset.tab === name);
    });
    document.querySelectorAll('.tab-panel').forEach(function(el) {
        el.classList.toggle('active', el.id === 'tab-' + name);
    });
    // 停止之前的定时刷新
    if (logRefreshTimer) { clearInterval(logRefreshTimer); logRefreshTimer = null; }
    // 日志页每5秒自动刷新
    if (name === 'log') {
        logRefreshTimer = setInterval(function() {
            loadAccessLog();
        }, 5000);
    }
    if (!loadedTabs[name]) {
        loadedTabs[name] = true;
        loadTabData(name);
    }
}
window.switchTab = switchTab;

function loadTabData(name) {
    switch(name) {
        case 'hls': case 'download': loadConfig(); break;
        case 'network': loadNetwork(); break;
        case 'subtitle': loadConfig(); loadSubtitleAPIConfig(); break;
        case 'extservice': loadConfig(); break;
        case 'model': loadModels(); loadTranslateApiConfig(); break;
        case 'diag': runDiagnosis(false); break;
        case 'resource': loadResource(); break;
        case 'user': loadUsers(); break;
        case 'log': loadAccessLog(); loadSystemLogs(); break;
    }
}

// ===== 配置加载/保存 =====
function loadConfig() {
    api('/api/admin/config').then(function(data) {
        // 填充所有cfg-字段
        Object.keys(data).forEach(function(key) {
            var el = document.getElementById('cfg-' + key);
            if (el) el.value = data[key];
            var sw = document.getElementById('sw-' + key);
            if (sw) setSwitch('sw-' + key, data[key]);
        });
        // 清晰度复选框
        var quals = data.hls_qualities || [];
        document.querySelectorAll('#hls_qualities_group input').forEach(function(cb) {
            cb.checked = quals.indexOf(cb.value) >= 0;
        });
        // 下载源下拉（异步加载选项后恢复值）
        loadDownloadSources();
        // 字幕引擎→模型自适应：拉取各引擎实际模型清单并刷新模型下拉
        loadSubtitleEngineModels();
        // ASR/翻译API选项异步加载后恢复select值
        setTimeout(function() {
            var asrSel = document.getElementById('cfg-asr_cloud_provider');
            if (asrSel && data.asr_cloud_provider) asrSel.value = data.asr_cloud_provider;
            var transSel = document.getElementById('cfg-translate_api_provider_sub');
            if (transSel && data.translate_api_provider_sub) transSel.value = data.translate_api_provider_sub;
            var dlSel = document.getElementById('cfg-download_source');
            if (dlSel && data.download_source) dlSel.value = data.download_source;
        }, 1500);
    }).catch(function(e) { toast('加载配置失败: ' + e.message, 'error'); });
}
window.loadConfig = loadConfig;

// ===== 字幕引擎 ↔ 模型 自适应匹配 =====
// 各引擎的模型清单不同（faster-whisper: tiny~large-v3；Fun-ASR-Nano: Fun-ASR-Nano-2512；
// SenseVoice: SenseVoiceSmall；Paraformer: paraformer-zh），根据所选引擎动态刷新模型下拉。
var _subtitleEngineModels = {};  // engine_id -> [{name, downloaded}]

function loadSubtitleEngineModels() {
    api('/api/admin/engine').then(function(data) {
        _subtitleEngineModels = {};
        (data.engines || []).forEach(function(eng) {
            _subtitleEngineModels[eng.id] = eng.models || [];
        });
        populateSubtitleModelSelect();
    }).catch(function() { populateSubtitleModelSelect(); });
}
window.loadSubtitleEngineModels = loadSubtitleEngineModels;

function populateSubtitleModelSelect() {
    var engSel = document.getElementById('cfg-subtitle_engine');
    var sel = document.getElementById('cfg-subtitle_model');
    if (!engSel || !sel) return;
    var eng = engSel.value;
    var models = _subtitleEngineModels[eng] || [];
    var cur = sel.value;
    sel.innerHTML = '';
    if (!models.length) {
        // 该引擎无已知模型清单时回退到通用尺寸
        ['tiny', 'base', 'small', 'medium', 'large', 'large-v3'].forEach(function(m) {
            var o = document.createElement('option');
            o.value = m; o.textContent = m;
            sel.appendChild(o);
        });
    } else {
        models.forEach(function(m) {
            var o = document.createElement('option');
            o.value = m.name;
            o.textContent = m.name + (m.downloaded ? ' ✓已下载' : '');
            sel.appendChild(o);
        });
    }
    // 尽量保留当前选择；Fun-ASR-Nano 等单模型引擎会自动纠正旧的 'medium' 占位值
    if (cur && Array.prototype.some.call(sel.options, function(o) { return o.value === cur; })) {
        sel.value = cur;
    }
}
window.populateSubtitleModelSelect = populateSubtitleModelSelect;

function saveConfig() {
    var cfg = {};
    // 收集所有cfg-字段
    document.querySelectorAll('[id^="cfg-"]').forEach(function(el) {
        var key = el.id.substring(4);
        if (el.type === 'number') cfg[key] = parseFloat(el.value) || 0;
        else cfg[key] = el.value;
    });
    // 收集所有sw-开关
    document.querySelectorAll('[id^="sw-"]').forEach(function(el) {
        var key = el.id.substring(3);
        cfg[key] = el.classList.contains('active');
    });
    // 清晰度
    cfg.hls_qualities = [];
    document.querySelectorAll('#hls_qualities_group input:checked').forEach(function(cb) {
        cfg.hls_qualities.push(cb.value);
    });

    api('/api/admin/config', {method: 'POST', body: cfg}).then(function(r) {
        if (r.success) toast('配置已保存');
        else toast('保存失败: ' + (r.error || ''), 'error');
    }).catch(function(e) { toast('保存失败: ' + e.message, 'error'); });
}
window.saveConfig = saveConfig;

// ===== 下载源 =====
function loadDownloadSources() {
    api('/api/admin/models/mirrors').then(function(r) {
        if (!r.success) return;
        var sel = document.getElementById('cfg-download_source');
        if (!sel) return;
        sel.innerHTML = '';
        toArray(r.mirrors).forEach(function(m) {
            var opt = document.createElement('option');
            opt.value = m.key; opt.textContent = m.label;
            sel.appendChild(opt);
        });
        // 恢复当前值
        api('/api/admin/config').then(function(cfg) {
            if (cfg.download_source) sel.value = cfg.download_source;
        });
    }).catch(function(){});

    // 加载PyPI/PyTorch镜像
    api('/api/env/mirrors').then(function(r) {
        if (!r.success) return;
        var pypiDiv = document.getElementById('pypi-mirrors');
        var ptDiv = document.getElementById('pytorch-mirrors');
        if (pypiDiv) {
            pypiDiv.innerHTML = '';
            Object.keys(r.mirrors.pypi || {}).forEach(function(k) {
                pypiDiv.innerHTML += '<span style="display:inline-block;margin:2px 8px"><span class="badge badge-info">' + k + '</span> <span style="font-size:11px;color:var(--text3)">' + r.mirrors.pypi[k] + '</span></span>';
            });
        }
        if (ptDiv) {
            ptDiv.innerHTML = '';
            Object.keys(r.mirrors.pytorch || {}).forEach(function(k) {
                ptDiv.innerHTML += '<span style="display:inline-block;margin:2px 8px"><span class="badge badge-info">' + k + '</span> <span style="font-size:11px;color:var(--text3)">' + r.mirrors.pytorch[k] + '</span></span>';
            });
        }
    }).catch(function(){});
}

// ===== 模型管理 =====
function loadModels() {
    api('/api/admin/models/registry').then(function(r) {
        if (!r.success) return;
        var html = '';
        var engines = toArray(r.models);
        engines.forEach(function(eng) {
            var installedBadge = eng.installed
                ? '<span class="badge badge-success">已安装</span>'
                : '<span class="badge badge-danger">未安装</span>';
            html += '<div class="engine-card">';
            html += '<div class="engine-header"><span class="engine-name">' + (eng.display || eng.display_name || '') + '</span>' + installedBadge;
            html += '<div style="display:flex;gap:4px">';
            var eid = eng.engine_id || eng.id || '';
            if (!eng.installed) html += '<button class="btn btn-primary btn-sm" onclick="installEngine(\'' + eid + '\')">安装引擎</button>';
            else html += '<button class="btn btn-danger btn-sm" onclick="uninstallEngine(\'' + eid + '\')">卸载</button>';
            html += '</div></div>';
            html += '<div class="engine-desc">' + (eng.description || eng.desc || '') + '</div>';
            // 模型列表
            var modelList = toArray(eng.models);
            if (modelList.length > 0) {
                html += '<div class="model-list">';
                modelList.forEach(function(m) {
                    var dl = m.downloaded;
                    var mname = m.name || m.size || '';
                    html += '<div class="model-chip' + (dl ? ' downloaded' : '') + '">';
                    html += '<span>' + mname + '</span>';
                    if (dl) {
                        html += ' <span class="badge badge-success">已下载</span>';
                        html += ' <button class="btn btn-danger btn-sm" onclick="deleteModel(\'' + eid + '\',\'' + mname + '\')" style="margin-left:4px">删除</button>';
                    } else {
                        html += ' <button class="btn btn-primary btn-sm" onclick="downloadModel(\'' + eid + '\',\'' + mname + '\')" style="margin-left:4px">下载</button>';
                    }
                    html += '</div>';
                });
                html += '</div>';
            }
            html += '</div>';
        });
        document.getElementById('engine-list').innerHTML = html || '<p style="color:var(--text3);font-size:12px">无可用引擎</p>';
    }).catch(function(e) {
        document.getElementById('engine-list').innerHTML = '<p style="color:var(--danger);font-size:12px">加载失败: ' + e.message + '</p>';
    });

    // 翻译模型
    api('/api/admin/translate/models').then(function(r) {
        if (r.error) return;
        var html = '';
        var models = r.models || {};
        Object.keys(models).forEach(function(key) {
            var has = models[key];
            html += '<div class="engine-card"><div class="engine-header"><span class="engine-name">' + key + '</span>';
            if (has) html += '<span class="badge badge-success">已下载</span></div>';
            else html += '<span class="badge badge-danger">未下载</span></div>';
            html += '<div style="margin-top:6px">';
            if (has) html += '<button class="btn btn-danger btn-sm" onclick="deleteTranslateModel(\'' + key + '\')">删除</button>';
            else html += '<button class="btn btn-primary btn-sm" onclick="downloadTranslateModel(\'' + key + '\')">下载</button>';
            html += '</div></div>';
        });
        document.getElementById('translate-model-list').innerHTML = html || '<p style="color:var(--text3);font-size:12px">无翻译模型</p>';
    }).catch(function(){});
}
window.loadModels = loadModels;

function installEngine(id) {
    api('/api/admin/models/install', {method: 'POST', body: {engine_id: id}}).then(function(r) {
        toast(r.success ? '安装中...' : '安装失败: ' + (r.message || ''), r.success ? 'success' : 'error');
        setTimeout(loadModels, 2000);
    }).catch(function(e) { toast(e.message, 'error'); });
}
window.installEngine = installEngine;

function uninstallEngine(id) {
    showConfirm('确认卸载引擎 ' + id + '?', function() {
        api('/api/admin/models/uninstall', {method: 'POST', body: {engine_id: id}}).then(function(r) {
            toast(r.success ? '卸载中...' : '卸载失败', r.success ? 'success' : 'error');
            setTimeout(loadModels, 2000);
        }).catch(function(e) { toast(e.message, 'error'); });
    });
}
window.uninstallEngine = uninstallEngine;

function downloadModel(engineId, modelName) {
    var source = document.getElementById('cfg-download_source')?.value || 'auto';
    api('/api/admin/models/download', {method: 'POST', body: {engine_id: engineId, model_size: modelName, source: source}}).then(function(r) {
        toast(r.success ? '下载中...' : '下载失败: ' + (r.message || ''), r.success ? 'success' : 'error');
        setTimeout(loadModels, 3000);
    }).catch(function(e) { toast(e.message, 'error'); });
}
window.downloadModel = downloadModel;

function deleteModel(engineId, modelName) {
    showConfirm('确认删除模型 ' + modelName + '?', function() {
        api('/api/admin/models/delete', {method: 'POST', body: {engine_id: engineId, model_size: modelName}}).then(function(r) {
            toast(r.success ? '已删除' : '删除失败', r.success ? 'success' : 'error');
            loadModels();
        }).catch(function(e) { toast(e.message, 'error'); });
    });
}
window.deleteModel = deleteModel;

function downloadTranslateModel(key) {
    var source = document.getElementById('cfg-download_source')?.value || 'auto';
    api('/api/admin/translate/model/download', {method: 'POST', body: {model: key, source: source}}).then(function(r) {
        toast(r.success ? '下载中...' : '下载失败', r.success ? 'success' : 'error');
        setTimeout(loadModels, 3000);
    }).catch(function(e) { toast(e.message, 'error'); });
}
window.downloadTranslateModel = downloadTranslateModel;

function deleteTranslateModel(key) {
    showConfirm('确认删除翻译模型 ' + key + '?', function() {
        api('/api/admin/translate/model/delete', {method: 'POST', body: {model: key}}).then(function(r) {
            toast(r.success ? '已删除' : '删除失败', r.success ? 'success' : 'error');
            loadModels();
        }).catch(function(e) { toast(e.message, 'error'); });
    });
}
window.deleteTranslateModel = deleteTranslateModel;

// ===== 翻译API配置 =====
var translateProviders = [];
// 注：loadTranslateApiConfig 定义在下方"提示词预设管理"区域，包含 provider + prompts 完整加载逻辑。
// 此处不再重复定义早期精简版，避免函数声明覆盖造成混淆。

function loadProviderFields(configs) {
    var provider = document.getElementById('cfg-translate_api_provider')?.value || '';
    var p = translateProviders.find(function(x) { return x.key === provider; });
    var div = document.getElementById('api-config-fields');
    if (!p || !div) return;
    var cfg = (configs && configs[provider]) || {};
    if (Array.isArray(cfg) && cfg.length > 0) cfg = cfg[0];
    div.innerHTML = '';
    (p.auth_fields || []).forEach(function(field) {
        var row = document.createElement('div');
        row.className = 'form-row';
        row.innerHTML = '<span class="form-label">' + field.label + '</span>' +
            '<input class="form-input" data-field="' + field.key + '" value="' + (cfg[field.key] || '') + '" style="flex:1;min-width:300px"' + (field.type === 'password' ? ' type="password"' : '') + '>';
        div.appendChild(row);
    });
}
window.loadProviderFields = loadProviderFields;

function saveTranslateApiConfig() {
    var provider = document.getElementById('cfg-translate_api_provider').value;
    var fields = {};
    document.querySelectorAll('#api-config-fields input[data-field]').forEach(function(inp) {
        fields[inp.dataset.field] = inp.value;
    });
    var configs = {}; configs[provider] = [fields];
    api('/api/admin/translate/api/config', {method: 'POST', body: {
        enabled: isSwitchOn('sw-translate_api_enabled'),
        provider: provider,
        configs: configs
    }}).then(function(r) {
        toast(r.success ? 'API配置已保存' : '保存失败', r.success ? 'success' : 'error');
    }).catch(function(e) { toast(e.message, 'error'); });
}
window.saveTranslateApiConfig = saveTranslateApiConfig;

function testTranslateApi() {
    var provider = document.getElementById('cfg-translate_api_provider').value;
    var fields = {};
    document.querySelectorAll('#api-config-fields input[data-field]').forEach(function(inp) {
        fields[inp.dataset.field] = inp.value;
    });
    toast('测试中...', 'success');
    api('/api/admin/translate/api/test', {method: 'POST', body: {provider: provider, config: fields}}).then(function(r) {
        toast(r.message || (r.success ? '连接成功' : '连接失败'), r.success ? 'success' : 'error');
    }).catch(function(e) { toast(e.message, 'error'); });
}
window.testTranslateApi = testTranslateApi;

// ===== 提示词预设管理 =====
var currentPromptName = '';
var currentPromptCategory = 'general';
var translatePrompts = [];
var promptDefaultsByCat = {};
var promptGlobalDefault = '';

var PROMPT_CATEGORY_LABELS = {
    'general': '通用',
    'subtitle': '字幕翻译',
    'scrape_title': '刮削-标题',
    'scrape_description': '刮削-简介',
    'scrape_tags': '刮削-标签',
};

function loadTranslateApiConfig() {
    api('/api/admin/translate/api/providers').then(function(r) {
        if (!r.success) return;
        translateProviders = r.providers || [];
        var sel = document.getElementById('cfg-translate_api_provider');
        sel.innerHTML = '';
        translateProviders.forEach(function(p) {
            var opt = document.createElement('option');
            opt.value = p.key; opt.textContent = p.name;
            sel.appendChild(opt);
        });
        api('/api/admin/translate/api/config').then(function(cfg) {
            if (!cfg.success) return;
            setSwitch('sw-translate_api_enabled', cfg.enabled);
            if (cfg.provider) sel.value = cfg.provider;
            loadProviderFields(cfg.configs || {});
        });
    }).catch(function(){});

    api('/api/admin/translate/prompts').then(function(r) {
        if (!r.success) return;
        translatePrompts = r.prompts || [];
        promptDefaultsByCat = r.defaults_by_category || {};
        promptGlobalDefault = r.global_default || '';
        var sel = document.getElementById('cfg-translate_prompt');
        if (!sel) return;
        sel.innerHTML = '<option value="">默认提示词</option>';
        translatePrompts.forEach(function(p) {
            var opt = document.createElement('option');
            opt.value = p.name;
            var label = p.name;
            if (p.category && p.category !== 'general' && PROMPT_CATEGORY_LABELS[p.category]) {
                label = '[' + PROMPT_CATEGORY_LABELS[p.category] + '] ' + p.name;
            }
            opt.textContent = label;
            sel.appendChild(opt);
        });
        if (promptGlobalDefault) sel.value = promptGlobalDefault;
    }).catch(function(){});
}
window.loadTranslateApiConfig = loadTranslateApiConfig;

function loadPromptContent() {
    var name = document.getElementById('cfg-translate_prompt').value;
    api('/api/admin/translate/prompts', {method: 'POST', body: {
        action: 'set_default',
        name: name || ''
    }}).then(function(r) {
        if (r.success) toast(name ? '全局默认提示词已切换' : '已设为默认提示词');
    }).catch(function(e) { toast(e.message, 'error'); });
}

function showPromptManager() {
    document.getElementById('prompt-modal').classList.add('active');
    var filterSel = document.getElementById('prompt-category-filter');
    if (filterSel) filterSel.value = '';
    loadPromptList();
}
window.showPromptManager = showPromptManager;

function closePromptModal() {
    document.getElementById('prompt-modal').classList.remove('active');
}
window.closePromptModal = closePromptModal;

function loadPromptList() {
    var filterSel = document.getElementById('prompt-category-filter');
    var categoryFilter = filterSel ? filterSel.value : '';
    var url = '/api/admin/translate/prompts';
    if (categoryFilter) url += '?category=' + encodeURIComponent(categoryFilter);

    api(url).then(function(r) {
        if (!r.success) return;
        translatePrompts = r.prompts || [];
        promptDefaultsByCat = r.defaults_by_category || {};
        promptGlobalDefault = r.global_default || '';
        var list = document.getElementById('prompt-list');
        if (!list) return;
        list.innerHTML = '';
        if (translatePrompts.length === 0) {
            var emptyDiv = document.createElement('div');
            emptyDiv.style.cssText = 'padding:8px;text-align:center;color:var(--text3);font-size:12px';
            emptyDiv.textContent = '暂无预设';
            list.appendChild(emptyDiv);
            return;
        }
        translatePrompts.forEach(function(p) {
            var div = document.createElement('div');
            div.style.cssText = 'padding:8px;cursor:pointer;border-radius:4px;color:var(--text2);font-size:12px;display:flex;justify-content:space-between;align-items:center;gap:6px';
            if (currentPromptName === p.name) {
                div.style.background = 'var(--active)';
                div.style.color = 'var(--accent)';
                div.style.fontWeight = '600';
            }
            var nameSpan = document.createElement('span');
            nameSpan.textContent = p.name;
            nameSpan.style.flex = '1';
            nameSpan.style.overflow = 'hidden';
            nameSpan.style.textOverflow = 'ellipsis';
            nameSpan.style.whiteSpace = 'nowrap';
            div.appendChild(nameSpan);

            // 分类标签
            var catLabel = document.createElement('span');
            catLabel.style.cssText = 'font-size:10px;padding:1px 6px;border-radius:3px;background:var(--glass);color:var(--text3);flex-shrink:0';
            var catKey = p.category || 'general';
            catLabel.textContent = PROMPT_CATEGORY_LABELS[catKey] || catKey;
            if (catKey === 'general') catLabel.style.opacity = '0.5';
            div.appendChild(catLabel);

            // 默认标记
            var isDefaultForCat = promptDefaultsByCat[catKey] === p.name;
            var isGlobalDefault = promptGlobalDefault === p.name;
            if (isDefaultForCat || isGlobalDefault) {
                var defLabel = document.createElement('span');
                defLabel.style.cssText = 'font-size:10px;color:var(--accent);flex-shrink:0';
                defLabel.textContent = isDefaultForCat ? '默认' : '全局';
                if (isGlobalDefault && !isDefaultForCat) defLabel.textContent = '全局默认';
                div.appendChild(defLabel);
            }

            div.onmouseover = function() { div.style.background = 'var(--glass-hover)'; };
            div.onmouseout = function() {
                div.style.background = currentPromptName === p.name ? 'var(--active)' : '';
            };
            div.onclick = function() { selectPrompt(p.name, p.content || '', p.category || 'general'); };
            list.appendChild(div);
        });
    }).catch(function(e) { toast(e.message, 'error'); });
}

function selectPrompt(name, content, category) {
    currentPromptName = name;
    currentPromptCategory = category || 'general';
    document.getElementById('prompt-name').value = name;
    document.getElementById('prompt-content').value = content;
    var catSel = document.getElementById('prompt-category');
    if (catSel) catSel.value = currentPromptCategory;
    document.getElementById('prompt-delete-btn').style.display = '';
    document.getElementById('prompt-set-default-btn').style.display = '';
    loadPromptList();
}

function addNewPrompt() {
    currentPromptName = '';
    var filterSel = document.getElementById('prompt-category-filter');
    currentPromptCategory = (filterSel && filterSel.value) ? filterSel.value : 'general';
    document.getElementById('prompt-name').value = '';
    document.getElementById('prompt-content').value = '';
    var catSel = document.getElementById('prompt-category');
    if (catSel) catSel.value = currentPromptCategory;
    document.getElementById('prompt-delete-btn').style.display = 'none';
    document.getElementById('prompt-set-default-btn').style.display = 'none';
}

function savePrompt() {
    var name = document.getElementById('prompt-name').value.trim();
    var content = document.getElementById('prompt-content').value.trim();
    var catSel = document.getElementById('prompt-category');
    var category = catSel ? catSel.value : 'general';
    if (!name) {
        toast('请输入预设名称', 'error');
        return;
    }
    var action = currentPromptName ? 'update' : 'add';
    api('/api/admin/translate/prompts', {method: 'POST', body: {
        action: action,
        name: name,
        content: content,
        category: category || 'general'
    }}).then(function(r) {
        if (r.success) {
            toast(action === 'add' ? '添加成功' : '保存成功');
            currentPromptName = name;
            currentPromptCategory = category || 'general';
            loadPromptList();
            loadTranslateApiConfig();
        } else {
            toast(r.error || '保存失败', 'error');
        }
    }).catch(function(e) { toast(e.message, 'error'); });
}

function deleteCurrentPrompt() {
    if (!currentPromptName) return;
    showConfirm('确认删除提示词预设 "' + currentPromptName + '"?', function() {
        api('/api/admin/translate/prompts', {method: 'POST', body: {
            action: 'delete',
            name: currentPromptName
        }}).then(function(r) {
            if (r.success) {
                toast('已删除');
                addNewPrompt();
                loadPromptList();
                loadTranslateApiConfig();
            } else {
                toast('删除失败', 'error');
            }
        }).catch(function(e) { toast(e.message, 'error'); });
    });
}

function setPromptDefaultForCategory() {
    if (!currentPromptName) return;
    var catSel = document.getElementById('prompt-category');
    var category = catSel ? catSel.value : 'general';
    if (!category) {
        toast('请先选择用途分类', 'error');
        return;
    }
    api('/api/admin/translate/prompts', {method: 'POST', body: {
        action: 'set_default_by_category',
        category: category,
        name: currentPromptName
    }}).then(function(r) {
        if (r.success) {
            toast('已设为「' + (PROMPT_CATEGORY_LABELS[category] || category) + '」分类的默认提示词');
            loadPromptList();
            loadTranslateApiConfig();
        } else {
            toast(r.error || '设置失败', 'error');
        }
    }).catch(function(e) { toast(e.message, 'error'); });
}

window.loadPromptContent = loadPromptContent;
window.selectPrompt = selectPrompt;
window.addNewPrompt = addNewPrompt;
window.savePrompt = savePrompt;
window.deleteCurrentPrompt = deleteCurrentPrompt;
window.setPromptDefaultForCategory = setPromptDefaultForCategory;

// ===== 字幕页面API配置 =====
var asrProviders = [];
var transProvidersSub = [];

function loadSubtitleAPIConfig() {
    api('/api/admin/asr/cloud/providers').then(function(r) {
        if (!r.success) return;
        asrProviders = r.providers || [];
        var sel = document.getElementById('cfg-asr_cloud_provider');
        if (sel) {
            sel.innerHTML = '<option value="">请选择</option>';
            asrProviders.forEach(function(p) {
                var opt = document.createElement('option');
                opt.value = p.key; opt.textContent = p.name;
                sel.appendChild(opt);
            });
        }
        api('/api/admin/asr/cloud/config').then(function(cfg) {
            if (cfg.success) {
                var modeSel = document.getElementById('cfg-asr_mode');
                if (modeSel) modeSel.value = cfg.asr_mode || 'local';
                toggleASRMode();
                if (sel && cfg.provider) sel.value = cfg.provider;
                loadASRProviderFields(cfg.configs || {});
            }
        });
    }).catch(function(){});

    api('/api/admin/translate/api/providers').then(function(r) {
        if (!r.success) return;
        transProvidersSub = r.providers || [];
        var sel = document.getElementById('cfg-translate_api_provider_sub');
        if (sel) {
            sel.innerHTML = '<option value="">请选择</option>';
            transProvidersSub.forEach(function(p) {
                var opt = document.createElement('option');
                opt.value = p.key; opt.textContent = p.name;
                sel.appendChild(opt);
            });
        }
        api('/api/admin/translate/api/config').then(function(cfg) {
            if (!cfg.success) return;
            var modeSel = document.getElementById('cfg-translate_mode');
            if (modeSel && modeSel.value === 'api') {
                document.getElementById('translate-api-config').style.display = 'block';
            }
            if (sel && cfg.provider) sel.value = cfg.provider;
            loadTransApiFieldsSub(cfg.configs || {});
        });
    }).catch(function(){});
}

function toggleASRMode() {
    var mode = document.getElementById('cfg-asr_mode').value;
    var cfgBox = document.getElementById('asr-api-config');
    var engineRow = document.getElementById('cfg-subtitle_engine').parentElement.parentElement;
    var modelRow = document.getElementById('cfg-subtitle_model').parentElement.parentElement;
    var deviceRow = document.getElementById('cfg-subtitle_device').parentElement.parentElement;
    if (mode === 'cloud') {
        cfgBox.style.display = 'block';
        engineRow.style.opacity = '0.5';
        modelRow.style.opacity = '0.5';
        deviceRow.style.opacity = '0.5';
    } else {
        cfgBox.style.display = 'none';
        engineRow.style.opacity = '1';
        modelRow.style.opacity = '1';
        deviceRow.style.opacity = '1';
    }
}
window.toggleASRMode = toggleASRMode;

function loadASRProviderFields(configs) {
    var provider = document.getElementById('cfg-asr_cloud_provider')?.value || '';
    var p = asrProviders.find(function(x) { return x.key === provider; });
    var div = document.getElementById('asr-api-fields');
    if (!p || !div) return;
    var cfg = (configs && configs[provider]) || {};
    if (Array.isArray(cfg) && cfg.length > 0) cfg = cfg[0];
    div.innerHTML = '';
    (p.auth_fields || []).forEach(function(field) {
        var row = document.createElement('div');
        row.className = 'form-row';
        row.innerHTML = '<span class="form-label">' + field.label + '</span>' +
            '<input class="form-input" data-asr-field="' + field.key + '" value="' + (cfg[field.key] || '') + '" style="flex:1;min-width:300px"' + (field.type === 'password' ? ' type="password"' : '') +
            (field.placeholder ? ' placeholder="' + field.placeholder + '"' : '') + '>';
        div.appendChild(row);
    });
}
window.loadASRProviderFields = loadASRProviderFields;

function saveASRCloudConfig() {
    var provider = document.getElementById('cfg-asr_cloud_provider').value;
    if (!provider) { toast('请选择服务商', 'error'); return; }
    var fields = {};
    document.querySelectorAll('#asr-api-fields input[data-asr-field]').forEach(function(inp) {
        fields[inp.dataset.asrField] = inp.value;
    });
    var configs = {}; configs[provider] = [fields];
    api('/api/admin/asr/cloud/config', {method: 'POST', body: {
        enabled: true,
        provider: provider,
        configs: configs
    }}).then(function(r) {
        toast(r.success ? 'ASR配置已保存' : '保存失败', r.success ? 'success' : 'error');
    }).catch(function(e) { toast(e.message, 'error'); });
}
window.saveASRCloudConfig = saveASRCloudConfig;

function testASRCloud() {
    var provider = document.getElementById('cfg-asr_cloud_provider').value;
    if (!provider) { toast('请选择服务商', 'error'); return; }
    var fields = {};
    document.querySelectorAll('#asr-api-fields input[data-asr-field]').forEach(function(inp) {
        fields[inp.dataset.asrField] = inp.value;
    });
    toast('测试中...', 'success');
    api('/api/admin/asr/cloud/test', {method: 'POST', body: {provider: provider, config: fields}}).then(function(r) {
        toast(r.message || (r.success ? '连接成功' : '连接失败'), r.success ? 'success' : 'error');
    }).catch(function(e) { toast(e.message, 'error'); });
}
window.testASRCloud = testASRCloud;

function loadTransApiFieldsSub(configs) {
    var provider = document.getElementById('cfg-translate_api_provider_sub')?.value || '';
    var p = transProvidersSub.find(function(x) { return x.key === provider; });
    var div = document.getElementById('trans-api-fields-sub');
    if (!p || !div) return;
    var cfg = (configs && configs[provider]) || {};
    if (Array.isArray(cfg) && cfg.length > 0) cfg = cfg[0];
    div.innerHTML = '';
    (p.auth_fields || []).forEach(function(field) {
        var row = document.createElement('div');
        row.className = 'form-row';
        row.innerHTML = '<span class="form-label">' + field.label + '</span>' +
            '<input class="form-input" data-trans-field="' + field.key + '" value="' + (cfg[field.key] || '') + '" style="flex:1;min-width:300px"' + (field.type === 'password' ? ' type="password"' : '') + '>';
        div.appendChild(row);
    });
}
window.loadTransApiFieldsSub = loadTransApiFieldsSub;

function saveTransApiConfigSub() {
    var provider = document.getElementById('cfg-translate_api_provider_sub').value;
    if (!provider) { toast('请选择服务商', 'error'); return; }
    var fields = {};
    document.querySelectorAll('#trans-api-fields-sub input[data-trans-field]').forEach(function(inp) {
        fields[inp.dataset.transField] = inp.value;
    });
    var configs = {}; configs[provider] = [fields];
    api('/api/admin/translate/api/config', {method: 'POST', body: {
        enabled: true,
        provider: provider,
        configs: configs
    }}).then(function(r) {
        toast(r.success ? '翻译API配置已保存' : '保存失败', r.success ? 'success' : 'error');
    }).catch(function(e) { toast(e.message, 'error'); });
}
window.saveTransApiConfigSub = saveTransApiConfigSub;

function testTransApiSub() {
    var provider = document.getElementById('cfg-translate_api_provider_sub').value;
    if (!provider) { toast('请选择服务商', 'error'); return; }
    var fields = {};
    document.querySelectorAll('#trans-api-fields-sub input[data-trans-field]').forEach(function(inp) {
        fields[inp.dataset.transField] = inp.value;
    });
    toast('测试中...', 'success');
    api('/api/admin/translate/api/test', {method: 'POST', body: {provider: provider, config: fields}}).then(function(r) {
        toast(r.message || (r.success ? '连接成功' : '连接失败'), r.success ? 'success' : 'error');
    }).catch(function(e) { toast(e.message, 'error'); });
}
window.testTransApiSub = testTransApiSub;

// 翻译模式切换时显示/隐藏API配置
document.addEventListener('change', function(e) {
    if (e.target.id === 'cfg-translate_mode') {
        var cfgBox = document.getElementById('translate-api-config');
        if (cfgBox) {
            cfgBox.style.display = e.target.value === 'api' ? 'block' : 'none';
        }
    }
});

// ===== 环境诊断 =====
function runDiagnosis(refresh) {
    api('/api/env/diagnose' + (refresh ? '?refresh=1' : '')).then(function(r) {
        if (!r.success) return;
        var data = r.result || {};
        renderDiagScore(data.overall);
        renderDiagSystem(data.system);
        renderDiagGpu(data.gpu);
        renderDiagPackages(data.python_packages);
        renderDiagFFmpeg(data.binary_files);
        renderDiagModels(data.model_files);
    }).catch(function(e) {
        document.getElementById('diag-score').innerHTML = '<p style="color:var(--danger)">诊断失败: ' + e.message + '</p>';
    });
}
window.runDiagnosis = runDiagnosis;

function renderDiagScore(overall) {
    if (!overall) return;
    var score = overall.score || 0;
    var cls = score >= 80 ? 'good' : (score >= 50 ? 'warn' : 'bad');
    var html = '<div class="score-circle ' + cls + '">' + score + '</div>';
    html += '<div><div style="font-size:13px;font-weight:600;color:var(--text)">' + (overall.summary || '') + '</div>';
    if (overall.suggestions && overall.suggestions.length > 0) {
        html += '<div style="font-size:11px;color:var(--text3);margin-top:4px">建议: ' + overall.suggestions.join('; ') + '</div>';
    }
    html += '</div>';
    document.getElementById('diag-score').innerHTML = html;
}

function renderDiagSystem(sys) {
    if (!sys) return;
    var html = '';
    Object.keys(sys).forEach(function(k) {
        html += '<div class="diag-item"><span class="di-label">' + k + '</span><span class="di-value">' + sys[k] + '</span></div>';
    });
    document.getElementById('diag-system').innerHTML = html;
}

function renderDiagGpu(gpu) {
    if (!gpu) { document.getElementById('diag-gpu').innerHTML = '<p style="color:var(--text3)">未检测到GPU</p>'; return; }
    var html = '';
    Object.keys(gpu).forEach(function(k) {
        html += '<div class="diag-item"><span class="di-label">' + k + '</span><span class="di-value">' + gpu[k] + '</span></div>';
    });
    document.getElementById('diag-gpu').innerHTML = html;
}

function renderDiagPackages(packages) {
    if (!packages) return;
    var html = '';
    var required = packages.required || packages.critical || {};
    var optional = packages.optional || {};
    function renderGroup(title, group) {
        if (!group) return;
        html += '<div class="diag-section"><h4>' + title + '</h4>';
        Object.keys(group).forEach(function(name) {
            var pkg = group[name];
            var installed = pkg.installed !== false;
            var badge = installed ? '<span class="badge badge-success">已安装</span>' : '<span class="badge badge-danger">缺失</span>';
            html += '<div class="diag-item"><span class="di-label">' + (pkg.label || name) + '</span><span>' + badge + '</span></div>';
        });
        html += '</div>';
    }
    renderGroup('必需依赖', required);
    renderGroup('可选依赖', optional);
    document.getElementById('diag-packages').innerHTML = html;
}

function renderDiagFFmpeg(bin) {
    if (!bin) return;
    var html = '';
    Object.keys(bin).forEach(function(k) {
        var v = bin[k];
        var ok = typeof v === 'object' ? v.found : !!v;
        var badge = ok ? '<span class="badge badge-success">正常</span>' : '<span class="badge badge-danger">缺失</span>';
        html += '<div class="diag-item"><span class="di-label">' + k + '</span><span>' + badge + '</span></div>';
    });
    document.getElementById('diag-ffmpeg').innerHTML = html || '<p style="color:var(--text3)">无数据</p>';
}

function renderDiagModels(models) {
    if (!models) return;
    var html = '';
    Object.keys(models).forEach(function(k) {
        var v = models[k];
        var ok = typeof v === 'object' ? (v.found || v.exists) : !!v;
        var badge = ok ? '<span class="badge badge-success">已下载</span>' : '<span class="badge badge-warning">未下载</span>';
        html += '<div class="diag-item"><span class="di-label">' + k + '</span><span>' + badge + '</span></div>';
    });
    document.getElementById('diag-models').innerHTML = html || '<p style="color:var(--text3)">无数据</p>';
}

// ===== 资源占用 =====
function loadResource() {
    // 硬件信息
    api('/api/admin/hardware').then(function(r) {
        if (r.error) return;
        var s = r.static || {};
        var d = r.dynamic || {};
        // 统计卡片
        var cpu = d.cpu || s.cpu || {};
        var mem = d.memory || s.memory || {};
        var gpu = s.gpu || {};
        var html = '';
        html += makeStatCard('CPU使用率', (cpu.usage_percent || 0).toFixed(1), '%', cpu.usage_percent || 0);
        html += makeStatCard('CPU核心', (s.cpu || {}).cores_logical || 0, '核', 0);
        html += makeStatCard('内存使用率', (mem.usage_percent || 0).toFixed(1), '%', mem.usage_percent || 0);
        html += makeStatCard('可用内存', (mem.available_mb || 0), 'MB', 0);
        html += makeStatCard('GPU', gpu.available ? gpu.name : '无', '', 0);
        if (gpu.available) {
            var vramPct = gpu.vram_total_mb ? (gpu.vram_used_mb / gpu.vram_total_mb * 100) : 0;
            html += makeStatCard('显存', (gpu.vram_used_mb || 0) + '/' + (gpu.vram_total_mb || 0), 'MB', vramPct);
        }
        document.getElementById('resource-stats').innerHTML = html;
        // 硬件详情
        var hwHtml = '';
        hwHtml += '<div class="diag-item"><span class="di-label">物理核心</span><span class="di-value">' + ((s.cpu || {}).cores_physical || '?') + '</span></div>';
        hwHtml += '<div class="diag-item"><span class="di-label">逻辑核心</span><span class="di-value">' + ((s.cpu || {}).cores_logical || '?') + '</span></div>';
        hwHtml += '<div class="diag-item"><span class="di-label">推荐FFmpeg线程</span><span class="di-value">' + ((s.cpu || {}).recommended_threads || '?') + '</span></div>';
        hwHtml += '<div class="diag-item"><span class="di-label">总内存</span><span class="di-value">' + ((s.memory || {}).total_mb || 0) + ' MB</span></div>';
        hwHtml += '<div class="diag-item"><span class="di-label">NVENC编码</span><span class="di-value">' + (gpu.encoder_nvenc ? '支持' : '不支持') + '</span></div>';
        document.getElementById('hardware-info').innerHTML = hwHtml;
    }).catch(function(){});

    // 系统监控
    api('/api/admin/monitor/system').then(function(r) {
        if (r.error) return;
        var html = '';
        html += makeStatCard('CPU频率', r.cpu ? (r.cpu.frequency || 0) : 0, 'MHz', 0);
        html += makeStatCard('磁盘使用', r.disk ? (r.disk.percent || 0).toFixed(1) : 0, '%', r.disk ? r.disk.percent : 0);
        html += makeStatCard('进程内存', r.process ? (r.process.memory_mb || 0).toFixed(0) : 0, 'MB', 0);
        html += makeStatCard('进程线程', r.process ? (r.process.threads || 0) : 0, '', 0);
        var existing = document.getElementById('resource-stats').innerHTML;
        document.getElementById('resource-stats').innerHTML = existing + html;
    }).catch(function(){});

    // 目录大小
    api('/api/admin/monitor/disk_usage').then(function(r) {
        if (r.error) return;
        var dirs = r.directories || {};
        var html = '';
        Object.keys(dirs).forEach(function(k) {
            var size = dirs[k].size || 0;
            var sizeStr = size > 1073741824 ? (size / 1073741824).toFixed(2) + ' GB' :
                          size > 1048576 ? (size / 1048576).toFixed(2) + ' MB' :
                          size > 1024 ? (size / 1024).toFixed(2) + ' KB' : size + ' B';
            html += '<div class="diag-item"><span class="di-label">' + k + ' (' + dirs[k].path + ')</span><span class="di-value">' + sizeStr + '</span></div>';
        });
        document.getElementById('disk-usage').innerHTML = html || '<p style="color:var(--text3)">无数据</p>';
    }).catch(function(){});

    // 限速（服务端只对下载节流：上传的字节在到达前无法被服务端限制）
    api('/api/admin/config').then(function(cfg) {
        var dnEl = document.getElementById('cfg-download_speed_limit_kb');
        if (dnEl) dnEl.value = cfg.download_speed_limit_kb || 0;
    }).catch(function(){});
}
window.loadResource = loadResource;

function makeStatCard(label, value, unit, pct) {
    var barColor = pct > 80 ? '#ff4757' : pct > 50 ? '#ffa502' : '#43e97b';
    var bar = pct > 0 ? '<div class="progress-bar"><div class="progress-fill" style="width:' + pct + '%;background:' + barColor + '"></div></div>' : '';
    return '<div class="stat-card"><div class="stat-label">' + label + '</div><div class="stat-value">' + value + '<span class="stat-unit">' + unit + '</span></div>' + bar + '</div>';
}

function toggleAutoRefresh() {
    var cb = document.getElementById('auto-refresh-resource');
    if (cb.checked) {
        refreshTimer = setInterval(loadResource, 3000);
    } else {
        if (refreshTimer) { clearInterval(refreshTimer); refreshTimer = null; }
    }
}
window.toggleAutoRefresh = toggleAutoRefresh;

function saveSpeedLimit() {
    var dn = parseFloat(document.getElementById('cfg-download_speed_limit_kb').value) || 0;
    api('/api/admin/config/speed', {method: 'POST', body: {download_speed_limit_kb: dn}}).then(function(r) {
        toast(r.success ? '限速已保存' : '保存失败', r.success ? 'success' : 'error');
    }).catch(function(e) { toast(e.message, 'error'); });
}
window.saveSpeedLimit = saveSpeedLimit;

// ===== 用户管理 =====
function loadUsers() {
    api('/api/admin/users').then(function(users) {
        var html = '';
        users.forEach(function(u) {
            var role = u.role === 'admin' ? '<span class="badge badge-info">管理员</span>' : '<span class="badge">用户</span>';
            var perms = [];
            if (u.permissions) {
                Object.keys(u.permissions).forEach(function(k) { if (u.permissions[k]) perms.push(k); });
            }
            var paths = (u.allowed_paths || []).join('; ');
            html += '<tr><td>' + u.username + '</td><td>' + role + '</td><td>' + perms.join(', ') + '</td><td style="max-width:200px;overflow:hidden;text-overflow:ellipsis">' + paths + '</td>';
            html += '<td><button class="btn btn-ghost btn-sm" onclick="showEditUserModal(\'' + u.username + '\')">编辑</button>';
            if (u.username !== 'admin') html += ' <button class="btn btn-danger btn-sm" onclick="deleteUser(\'' + u.username + '\')">删除</button>';
            html += '</td></tr>';
        });
        document.getElementById('user-tbody').innerHTML = html || '<tr><td colspan="5" style="color:var(--text3)">无用户</td></tr>';
    }).catch(function(e) { toast(e.message, 'error'); });
}
window.loadUsers = loadUsers;

var _userPaths = [];

function renderPathTags() {
    var container = document.getElementById('um-paths-tags');
    if (!container) return;
    container.innerHTML = '';
    _userPaths.forEach(function(p, i) {
        var tag = document.createElement('span');
        tag.style.cssText = 'display:inline-flex;align-items:center;gap:4px;padding:3px 8px;border-radius:14px;background:var(--accent);color:#fff;font-size:12px;white-space:nowrap';
        tag.textContent = p;
        var rm = document.createElement('span');
        rm.style.cssText = 'cursor:pointer;opacity:0.7;font-weight:bold';
        rm.textContent = '✕';
        rm.onclick = function() { _userPaths.splice(i, 1); renderPathTags(); };
        tag.appendChild(rm);
        container.appendChild(tag);
    });
}

function addPathTag() {
    var input = document.getElementById('um-path-input');
    if (!input) return;
    var val = input.value.trim();
    if (!val) return;
    if (_userPaths.indexOf(val) === -1) {
        _userPaths.push(val);
        renderPathTags();
    }
    input.value = '';
    input.focus();
}
window.addPathTag = addPathTag;

function browseForPath() {
    var input = document.getElementById('um-path-input');
    if (!input) return;
    input.value = 'C:/';
    input.focus();
    input.select();
}
window.browseForPath = browseForPath;

function _initPathInput() {
    var input = document.getElementById('um-path-input');
    if (!input || input._initialized) return;
    input._initialized = true;
    input.addEventListener('keydown', function(e) {
        if (e.key === 'Enter') {
            e.preventDefault();
            addPathTag();
        }
    });
}

function showAddUserModal() {
    _userPaths = [];
    _initPathInput();
    document.getElementById('user-modal-title').textContent = '添加用户';
    document.getElementById('um-username').value = '';
    document.getElementById('um-username').disabled = false;
    document.getElementById('um-password').value = '';
    document.getElementById('um-password-row').style.display = 'flex';
    ['upload', 'download', 'video', 'gallery', 'torrent'].forEach(function(p) {
        document.getElementById('um-perm-' + p).checked = false;
    });
    renderPathTags();
    var input = document.getElementById('um-path-input');
    if (input) input.value = '';
    document.getElementById('user-modal').classList.add('active');
    document.getElementById('user-modal').dataset.mode = 'add';
}
window.showAddUserModal = showAddUserModal;

function showEditUserModal(username) {
    api('/api/admin/users/' + username).then(function(u) {
        _initPathInput();
        _userPaths = u.allowed_paths || [];
        document.getElementById('user-modal-title').textContent = '编辑用户';
        document.getElementById('um-username').value = username;
        document.getElementById('um-username').disabled = true;
        document.getElementById('um-password').value = '';
        document.getElementById('um-password-row').style.display = 'none';
        var perms = u.permissions || {};
        ['upload', 'download', 'video', 'gallery', 'torrent'].forEach(function(p) {
            document.getElementById('um-perm-' + p).checked = !!perms[p];
        });
        renderPathTags();
        var input = document.getElementById('um-path-input');
        if (input) input.value = '';
        document.getElementById('user-modal').classList.add('active');
        document.getElementById('user-modal').dataset.mode = 'edit';
    }).catch(function(e) { toast(e.message, 'error'); });
}
window.showEditUserModal = showEditUserModal;

function closeUserModal() {
    var modal = document.getElementById('user-modal');
    if (modal) modal.classList.remove('active');
}
window.closeUserModal = closeUserModal;

function submitUserModal() {
    var modal = document.getElementById('user-modal');
    if (!modal) return;
    var mode = modal.dataset.mode;
    var username = document.getElementById('um-username').value.trim();
    if (!username) { toast('用户名不能为空', 'error'); return; }
    var perms = {};
    ['upload', 'download', 'video', 'gallery', 'torrent'].forEach(function(p) {
        perms[p] = document.getElementById('um-perm-' + p).checked;
    });
    var paths = _userPaths.join('; ');
    if (mode === 'add') {
        var password = document.getElementById('um-password').value;
        api('/api/admin/users/add', {method: 'POST', body: {username: username, password: password, permissions: perms, paths: paths}}).then(function(r) {
            toast(r.success ? '用户已添加' : '添加失败: ' + (r.error || ''), r.success ? 'success' : 'error');
            if (r.success) { closeUserModal(); loadUsers(); }
        }).catch(function(e) { toast(e.message, 'error'); });
    } else {
        api('/api/admin/users/edit', {method: 'POST', body: {username: username, permissions: perms, paths: paths}}).then(function(r) {
            toast(r.success ? '用户已更新' : '更新失败: ' + (r.error || ''), r.success ? 'success' : 'error');
            if (r.success) { closeUserModal(); loadUsers(); }
        }).catch(function(e) { toast(e.message, 'error'); });
    }
}
window.submitUserModal = submitUserModal;

function deleteUser(username) {
    showConfirm('确认删除用户 ' + username + '?', function() {
        api('/api/admin/users/delete', {method: 'POST', body: {username: username}}).then(function(r) {
            toast(r.success ? '已删除' : '删除失败', r.success ? 'success' : 'error');
            loadUsers();
        }).catch(function(e) { toast(e.message, 'error'); });
    });
}
window.deleteUser = deleteUser;

// ===== 访问日志 =====
function loadAccessLog() {
    api('/api/admin/access_log?limit=200').then(function(logs) {
        var html = '';
        logs.forEach(function(entry) {
            html += '<tr><td>' + (entry.username || '') + '</td><td>' + (entry.action || '') + '</td><td>' + (entry.ip || '') + '</td><td>' + (entry.time || '') + '</td></tr>';
        });
        document.getElementById('access-log-tbody').innerHTML = html || '<tr><td colspan="4" style="color:var(--text3)">无日志</td></tr>';
    }).catch(function(e) { toast(e.message, 'error'); });
}
window.loadAccessLog = loadAccessLog;

function exportLog() {
    window.location.href = '/api/admin/access_log/export';
}
window.exportLog = exportLog;

function clearAccessLog() {
    showConfirm('确认清空所有访问日志?', function() {
        api('/api/admin/access_log/clear', {method: 'POST'}).then(function(r) {
            toast(r.success ? '已清空' : '清空失败', r.success ? 'success' : 'error');
            loadAccessLog();
        }).catch(function(e) { toast(e.message, 'error'); });
    });
}
window.clearAccessLog = clearAccessLog;

function loadSystemLogs() {
    api('/api/admin/logs?lines=200').then(function(r) {
        if (r.error) return;
        var html = '';
        (r.logs || []).forEach(function(line) {
            var cls = '';
            if (line.indexOf('[ERROR]') >= 0) cls = 'error';
            else if (line.indexOf('[WARNING]') >= 0) cls = 'warning';
            html += '<p class="log-line ' + cls + '">' + line + '</p>';
        });
        document.getElementById('system-log-viewer').innerHTML = html || '<p style="color:var(--text3)">无日志</p>';
        var viewer = document.getElementById('system-log-viewer');
        viewer.scrollTop = viewer.scrollHeight;
    }).catch(function(e) { toast(e.message, 'error'); });
}
window.loadSystemLogs = loadSystemLogs;
window.toast = toast;

// ===== 初始化 =====
loadConfig();
})();
